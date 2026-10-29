package com.bmahs.agent.ui

import android.app.Application
import android.util.Log
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.bmahs.agent.BmahsApp
import com.bmahs.agent.agent.AgentRuntime
import com.bmahs.agent.agent.FailoverLlmClient
import com.bmahs.agent.agent.parseOpToolName
import com.bmahs.agent.data.LlmConfig
import com.bmahs.agent.data.Settings
import com.bmahs.agent.data.TokenStore
import com.bmahs.agent.net.Discovery
import com.bmahs.agent.net.SessionPool
import com.bmahs.agent.protocol.DEFAULT_AGENT_ID
import com.bmahs.agent.protocol.Device
import com.bmahs.agent.protocol.DeviceCatalog
import com.bmahs.agent.protocol.PROTO
import com.bmahs.agent.protocol.QUERY_WAIT_MS
import com.bmahs.agent.protocol.prettyJson
import com.bmahs.agent.protocol.str
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ProcessLifecycleOwner

data class ChatEntry(
    val id: Long,
    val kind: String, // user, assistant, tool, error
    val text: String,
    val detail: String? = null,
    val expanded: Boolean = false,
)

data class ConfirmRequest(val deviceId: String, val action: String, val wait: CompletableDeferred<Boolean>)

data class UiState(
    val settings: Settings = Settings(),
    val devices: List<Device> = emptyList(),
    val entries: List<ChatEntry> = emptyList(),
    val input: String = "",
    val busy: Boolean = false,
    val recording: Boolean = false,
    /** 简洁模式常驻听麦，条纹据此闪烁。 */
    val wakeListening: Boolean = false,
    val status: String = "协议 $PROTO",
    val modelLabel: String = "",
    val confirm: ConfirmRequest? = null,
    val showSettings: Boolean = false,
    val showDevices: Boolean = false,
    val deviceRevision: Long = 0,
)

class MainViewModel(app: Application) : AndroidViewModel(app) {
    private val store = (app as BmahsApp).settingsStore
    private val catalog = DeviceCatalog()
    private lateinit var discovery: Discovery
    private var pool = SessionPool(DEFAULT_AGENT_ID, TokenStore(app))
    private var runtime: AgentRuntime? = null
    private var nextId = 1L
    private var chatJob: Job? = null
    private val speakerVolumeLevels = mutableMapOf<String, Int>()
    private var volumeTarget: VolumeTarget? = null
    private var volumePump: Job? = null
    private val volumeUnsupported = mutableSetOf<String>()

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state

    init {
        viewModelScope.launch {
            val settings = store.load()
            _state.update { it.copy(settings = settings, modelLabel = settings.modelLabel()) }
            startSession(settings)
            append(
                ChatEntry(
                    nextId++,
                    "assistant",
                    "你好！我是设备管家智能体，发现并帮助你使用家里的电子设备，我们可以从音频设备开始。",
                ),
            )
        }
    }

    private fun startSession(settings: Settings) {
        if (this::discovery.isInitialized) {
            discovery.close()
        }
        pool = SessionPool(
            settings.agent.id,
            TokenStore(getApplication()),
            maxOccupyTtl = settings.agent.normalizedMaxOccupyTtl(),
        )
        discovery = Discovery(
            context = getApplication(),
            agentId = settings.agent.id,
            want = settings.agent.want,
            catalog = catalog,
            enableBonjour = settings.agent.enableBonjour,
        )
        discovery.onChange = { emitDevices() }
        discovery.onRemove = {
            viewModelScope.launch { pool.drop(it); emitDevices() }
        }
        runtime = AgentRuntime(
            llm = FailoverLlmClient(settings.llmChain()),
            catalog = catalog,
            discovery = discovery,
            pool = pool,
            agentId = settings.agent.id,
            autoRelease = settings.agent.autoRelease,
            appContext = getApplication(),
        ).also { it.tools.onCatalogChange = { emitDevices() } }
        viewModelScope.launch(Dispatchers.IO) {
            runCatching { discovery.start() }
                .onFailure { Log.w(TAG, "discovery start failed: $it") }
            kotlinx.coroutines.delay(QUERY_WAIT_MS)
            runCatching { pool.pingDevices(catalog.list()) }
                .onFailure { Log.w(TAG, "startup ping failed: $it") }
            emitDevices()
        }
    }

    private fun emitDevices(openList: Boolean = false) {
        catalog.list().forEach { device ->
            if (speakerTransport(device) != null) device.listSpeaker = true
        }
        val snapshot = catalog.list().map { it.copy() }
        _state.update {
            it.copy(
                devices = snapshot,
                deviceRevision = it.deviceRevision + 1,
                status = "协议 $PROTO · ${snapshot.size} 台设备",
                showDevices = if (openList) true else it.showDevices,
            )
        }
    }

    fun setInput(text: String) {
        _state.update { it.copy(input = text) }
    }

    fun appendVoice(text: String) {
        _state.update { it.copy(input = (it.input + text).trim(), recording = false) }
    }

    /** 简洁模式底部日志追加一行（听写状态 / 失败提示等）。 */
    fun appendSimpleLog(kind: String, text: String) {
        val line = text.trim()
        if (line.isEmpty()) return
        append(ChatEntry(nextId++, kind, line))
    }

    /**
     * 更新底部日志中「同前缀」的最新一行（如下载进度），没有则追加。
     * 避免进度每变一次就多刷一行。
     */
    fun upsertSimpleLog(kind: String, text: String, replacePrefix: String) {
        val line = text.trim()
        if (line.isEmpty()) return
        _state.update { st ->
            val idx = st.entries.indexOfLast {
                it.kind == kind && it.text.startsWith(replacePrefix)
            }
            if (idx < 0) {
                st.copy(entries = st.entries + ChatEntry(nextId++, kind, line))
            } else {
                st.copy(
                    entries = st.entries.mapIndexed { i, e ->
                        if (i == idx) e.copy(text = line) else e
                    },
                )
            }
        }
    }

    /**
     * 简洁模式：识别结果写入底部执行日志，并直接作为用户命令发送给智能体。
     * 文字一定会先出现在最下部小窗口，再发起对话。
     */
    fun sendVoiceCommand(text: String) {
        val spoken = text.trim()
        _state.update { it.copy(recording = false) }
        // 去掉「正在听 / 识别中」类临时提示，避免刷屏
        _state.update { st ->
            st.copy(
                entries = st.entries.filterNot {
                    it.kind == "tool" && it.text.startsWith("语音 ›") &&
                        (it.text.contains("正在听") || it.text.contains("识别中") ||
                            it.text.contains("下载") || it.text.contains("准备下载") ||
                            it.text.contains("解压") || it.text.contains("模型就绪") ||
                            it.text.contains("唤醒"))
                },
            )
        }
        if (spoken.isEmpty()) {
            append(ChatEntry(nextId++, "tool", "语音 › 未识别到文字"))
            return
        }
        append(ChatEntry(nextId++, "user", spoken))
        if (_state.value.busy) {
            append(ChatEntry(nextId++, "tool", "上一轮仍在执行，本条未发送"))
            return
        }
        // 听写刚释放麦克风，稍等再发模，降低静默取消概率
        viewModelScope.launch {
            delay(250)
            if (_state.value.busy) {
                append(ChatEntry(nextId++, "tool", "上一轮仍在执行，本条未发送"))
                return@launch
            }
            send(textOverride = spoken, userAlreadyLogged = true)
        }
    }

    fun setWakeListening(on: Boolean) {
        _state.update { if (it.wakeListening == on) it else it.copy(wakeListening = on) }
    }

    fun setRecording(on: Boolean) {
        val was = _state.value.recording
        _state.update { it.copy(recording = on) }
        if (on && !was && _state.value.settings.app.uiMode != "full") {
            append(ChatEntry(nextId++, "tool", "语音 › 正在听…"))
        }
    }

    fun setUiMode(mode: String) {
        val normalized = if (mode == "full") "full" else "simple"
        viewModelScope.launch {
            val updated = _state.value.settings.let { s ->
                s.copy(app = s.app.copy(uiMode = normalized))
            }
            store.save(updated)
            _state.update { it.copy(settings = updated) }
        }
    }

    fun setSimpleLogVisible(visible: Boolean) {
        viewModelScope.launch {
            val updated = _state.value.settings.let { s ->
                s.copy(app = s.app.copy(simpleLogVisible = visible))
            }
            store.save(updated)
            _state.update { it.copy(settings = updated) }
        }
    }

    fun toggleDevices() {
        _state.update { it.copy(showDevices = !it.showDevices) }
    }

    fun openSettings() {
        _state.update { it.copy(showSettings = true) }
    }

    fun closeSettings() {
        _state.update { it.copy(showSettings = false) }
    }

    fun devicePrompt(device: Device) {
        _state.update {
            it.copy(
                input = "请描述设备 ${device.id}（${device.displayName}）能做什么，并告诉我当前状态。",
                showDevices = false,
            )
        }
    }

    fun scan() {
        viewModelScope.launch {
            _state.update { it.copy(status = "扫描中…") }
            withContext(Dispatchers.IO) {
                // 硬恢复：leave+join / 重建 socket + 重启 NSD + query，再 TCP hello ping 拉齐 ops。
                runCatching { discovery.hardRediscover(restartBonjour = true) }
                kotlinx.coroutines.delay(QUERY_WAIT_MS)
                runCatching { pool.pingDevices(catalog.list()) }
            }
            emitDevices(openList = true)
            _state.update { it.copy(status = "扫描完成 · ${it.devices.size} 台设备") }
        }
    }

    fun resetChat() {
        runtime?.reset()
        _state.update { it.copy(entries = emptyList()) }
        append(
            ChatEntry(
                nextId++,
                "assistant",
                "你好！我是设备管家智能体，发现并帮助你使用家里的电子设备，我们可以从音频设备开始。",
            ),
        )
    }

    fun send(textOverride: String? = null, userAlreadyLogged: Boolean = false) {
        val text = (textOverride ?: _state.value.input).trim()
        if (text.isEmpty() || _state.value.busy) return
        if (!isAppInForeground()) {
            if (userAlreadyLogged) {
                append(ChatEntry(nextId++, "tool", "请回到前台后再说一次"))
            } else {
                append(ChatEntry(nextId++, "error", "请回到前台后再发送"))
            }
            return
        }
        _state.update { it.copy(input = "", busy = true) }
        if (!userAlreadyLogged) {
            append(ChatEntry(nextId++, "user", text))
        }
        val rt = runtime ?: return
        chatJob = viewModelScope.launch {
            var assistantId: Long? = null
            try {
                rt.run(text, confirm = { deviceId, action ->
                    val wait = CompletableDeferred<Boolean>()
                    _state.update { it.copy(confirm = ConfirmRequest(deviceId, action, wait)) }
                    wait.await()
                }).collect { event ->
                    when (event.str("type")) {
                        "text" -> {
                            val piece = event.str("text").orEmpty()
                            if (assistantId == null) {
                                val id = nextId++
                                assistantId = id
                                append(ChatEntry(id, "assistant", piece))
                            } else {
                                val id = assistantId!!
                                _state.update { st ->
                                    st.copy(
                                        entries = st.entries.map {
                                            if (it.id == id) it.copy(text = it.text + piece) else it
                                        },
                                    )
                                }
                            }
                        }
                        "tool" -> {
                            val name = event.str("name").orEmpty()
                            val args = event.str("arguments").orEmpty()
                            append(
                                ChatEntry(
                                    id = nextId++,
                                    kind = "tool",
                                    text = "调用 ${toolLabel(name)}",
                                    detail = formatToolDetail(args, null),
                                ),
                            )
                        }
                        "tool_result" -> {
                            val name = event.str("name").orEmpty()
                            val result = event["result"] as? JsonObject
                            val last = _state.value.entries.lastOrNull { it.kind == "tool" && it.text.startsWith("调用 ") }
                            if (last != null) {
                                _state.update { st ->
                                    st.copy(
                                        entries = st.entries.map { entry ->
                                            if (entry.id != last.id) entry
                                            else entry.copy(
                                                text = "${toolLabel(name)} → ${toolResultMark(result)}",
                                                detail = formatToolDetail(null, result, existing = entry.detail),
                                            )
                                        },
                                    )
                                }
                            } else {
                                append(
                                    ChatEntry(
                                        id = nextId++,
                                        kind = "tool",
                                        text = "${toolLabel(name)} → ${toolResultMark(result)}",
                                        detail = formatToolDetail(null, result),
                                    ),
                                )
                            }
                        }
                        "failover" -> append(ChatEntry(nextId++, "tool", event.str("message").orEmpty()))
                        "todo" -> {
                            val status = event.str("status").orEmpty()
                            val title = when (status) {
                                "continue" -> "任务未完成，继续执行清单"
                                "incomplete" -> "任务清单仍有未完成步骤"
                                else -> "已更新任务清单"
                            }
                            val board = event["board"] as? JsonObject
                            val detail = buildString {
                                val boardText = formatTodoBoard(board)
                                if (boardText.isNotBlank()) append(boardText)
                                val nudge = event.str("text").orEmpty().trim()
                                if (nudge.isNotEmpty()) {
                                    if (isNotEmpty()) append('\n')
                                    append(nudge)
                                }
                            }.ifBlank { null }
                            append(ChatEntry(nextId++, "tool", title, detail = detail))
                        }
                        "error" -> append(ChatEntry(nextId++, "error", event.str("message").orEmpty()))
                    }
                }
            } catch (_: kotlinx.coroutines.CancellationException) {
                append(ChatEntry(nextId++, "tool", "已中止本轮对话"))
            } catch (exc: Exception) {
                append(ChatEntry(nextId++, "error", exc.message ?: "对话失败"))
            } finally {
                _state.update { it.copy(busy = false, confirm = null) }
            }
        }
    }

    private fun isAppInForeground(): Boolean =
        ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)

    /** 中止当前正在进行的对话（模型请求、工具调用、确认等待）。 */
    fun stopChat() {
        if (!_state.value.busy) return
        val job = chatJob
        chatJob = null
        job?.cancel()
        val pending = _state.value.confirm
        _state.update { it.copy(confirm = null) }
        pending?.wait?.complete(false)
    }

    fun answerConfirm(ok: Boolean) {
        val req = _state.value.confirm ?: return
        _state.update { it.copy(confirm = null) }
        req.wait.complete(ok)
    }

    fun saveSettings(settings: Settings) {
        viewModelScope.launch {
            store.save(settings)
            _state.update { it.copy(settings = settings, modelLabel = settings.modelLabel(), showSettings = false) }
            withContext(Dispatchers.IO) { pool.releaseAll() }
            startSession(settings)
        }
    }

    suspend fun fetchModels(cfg: LlmConfig): List<String> =
        FailoverLlmClient(listOf(cfg)).listModels()

    fun toggleEntry(id: Long) {
        _state.update { st ->
            st.copy(
                entries = st.entries.map { entry ->
                    if (entry.id == id) entry.copy(expanded = !entry.expanded) else entry
                },
            )
        }
    }

    private fun append(entry: ChatEntry) {
        _state.update { it.copy(entries = it.entries + entry) }
    }

    /** 0…100。未知时从一半开始，之后记住上次滑到的位置。 */
    fun speakerVolumeBaseline(deviceId: String): Int = speakerVolumeLevels[deviceId] ?: 50

    /** 滑动过程中反复调用；同一时刻只发一路，松手时 release 为 true。 */
    fun pushSpeakerVolume(deviceId: String, percent: Int, release: Boolean) {
        val level = percent.coerceIn(0, 100)
        speakerVolumeLevels[deviceId] = level
        volumeTarget = VolumeTarget(deviceId, level, release)
        if (volumePump?.isActive == true) return
        volumePump = viewModelScope.launch { drainSpeakerVolume() }
    }

    private suspend fun drainSpeakerVolume() {
        var releaseAfter = false
        while (true) {
            val target = volumeTarget ?: break
            volumeTarget = null
            releaseAfter = target.release
            applySpeakerVolume(target.deviceId, target.percent)
        }
        if (releaseAfter && volumeTarget == null) {
            withContext(Dispatchers.IO) {
                runCatching { runtime?.tools?.releaseTurn() }
            }
        }
        volumePump = null
        if (volumeTarget != null) {
            volumePump = viewModelScope.launch { drainSpeakerVolume() }
        }
    }

    private suspend fun applySpeakerVolume(deviceId: String, percent: Int) {
        val tools = runtime?.tools ?: return
        if (_state.value.busy) {
            _state.update { it.copy(status = "对话进行中，请稍后再调音量") }
            return
        }
        if (deviceId in volumeUnsupported) {
            _state.update { it.copy(status = "该音箱未声明音量操作") }
            return
        }
        val result = withContext(Dispatchers.IO) {
            var device = catalog.get(deviceId)
                ?: return@withContext errJson("未发现设备 $deviceId")
            var spec = volumeSpec(device)
            if (spec == null && device.ops.isEmpty()) {
                tools.execute(
                    "bmahs_describe",
                    buildJsonObject { put("device_id", JsonPrimitive(deviceId)) },
                )
                device = catalog.get(deviceId) ?: device
                spec = volumeSpec(device)
            }
            val resolved = spec ?: return@withContext errJson("该音箱未声明音量操作", "no-volume")
            val pct = percent.coerceIn(0, 100)
            val mapped = resolved.min + (resolved.max - resolved.min) * (pct / 100.0)
            val argValue = if (resolved.integer) {
                JsonPrimitive(kotlin.math.round(mapped).toInt())
            } else {
                JsonPrimitive(kotlin.math.round(mapped * 1000.0) / 1000.0)
            }
            tools.execute(
                "bmahs_call",
                buildJsonObject {
                    put("device_id", JsonPrimitive(deviceId))
                    put("action", JsonPrimitive(resolved.action))
                    put("args", buildJsonObject { put(resolved.arg, argValue) })
                },
            )
        }
        if (result.str("code") == "no-volume") volumeUnsupported += deviceId
        val ok = result["ok"]?.jsonPrimitive?.booleanOrNull != false
        if (!ok) {
            _state.update { it.copy(status = result.str("error") ?: result.str("code") ?: "调音量失败") }
        }
    }

    private data class VolumeTarget(val deviceId: String, val percent: Int, val release: Boolean)

    private data class VolumeSpec(
        val action: String,
        val arg: String,
        val min: Double,
        val max: Double,
        val integer: Boolean,
    )

    private fun volumeSpec(device: Device): VolumeSpec? {
        val exact = setOf("volume", "set_volume", "setvolume", "vol")
        val op = device.ops.firstOrNull { it.name in exact }
            ?: device.ops.firstOrNull { "volume" in it.name && "get" !in it.name }
            ?: return null
        val preferred = listOf("level", "volume", "value", "vol", "percent")
        val numeric = setOf("int", "integer", "number", "float")
        val arg = op.args.firstOrNull { it.name in preferred }
            ?: op.args.firstOrNull { it.type.lowercase() in numeric }
        val lo = arg?.min ?: 0.0
        var hi = arg?.max ?: 100.0
        if (hi <= lo) hi = lo + 100.0
        val kind = (arg?.type ?: "int").lowercase()
        val integer = arg == null || kind == "int" || kind == "integer"
        return VolumeSpec(op.name, arg?.name ?: "level", lo, hi, integer)
    }

    private fun errJson(message: String, code: String? = null): JsonObject = buildJsonObject {
        put("ok", JsonPrimitive(false))
        put("error", JsonPrimitive(message))
        if (code != null) put("code", JsonPrimitive(code))
    }

    override fun onCleared() {
        super.onCleared()
        viewModelScope.launch {
            runCatching { pool.releaseAll() }
            if (this@MainViewModel::discovery.isInitialized) discovery.close()
        }
    }

    companion object {
        private const val TAG = "bmahs.app"
    }
}

private fun toolLabel(name: String): String {
    parseOpToolName(name)?.let { (deviceId, action) -> return "$deviceId.$action" }
    return name.ifBlank { "工具" }
}

private fun toolResultMark(result: JsonObject?): String {
    if (result == null) return "完成"
    val ok = result["ok"]?.jsonPrimitive?.booleanOrNull
    return when (ok) {
        true -> "成功"
        false -> listOfNotNull(result.str("code"), result.str("error"))
            .joinToString(" ")
            .ifBlank { "失败" }
        null -> "完成"
    }
}

private fun formatToolDetail(argsRaw: String?, result: JsonObject?, existing: String? = null): String {
    val parts = mutableListOf<String>()
    val kept = existing?.trim().orEmpty()
    if (kept.isNotEmpty()) parts += kept
    if (!argsRaw.isNullOrBlank()) {
        val pretty = prettyJson(argsRaw)
        if (pretty.isNotBlank() && pretty != "{}" && parts.none { it.startsWith("参数") }) {
            parts += "参数\n$pretty"
        }
    }
    if (result != null) {
        parts.removeAll { it.startsWith("结果") }
        parts += "结果\n${prettyJson(result)}"
    }
    return parts.joinToString("\n\n")
}

private fun formatTodoBoard(board: JsonObject?): String {
    if (board == null) return ""
    val goal = board.str("goal")?.trim().orEmpty().ifBlank { "（未写）" }
    val steps = board["steps"] as? JsonArray
    val lines = mutableListOf("goal=$goal")
    if (steps == null || steps.isEmpty()) {
        lines += "（无步骤）"
        return lines.joinToString("\n")
    }
    for (el in steps) {
        val step = el as? JsonObject ?: continue
        val status = step.str("status")?.trim().orEmpty().ifBlank { "pending" }
        val mark = when (status) {
            "done" -> "[x]"
            "blocked" -> "[!]"
            "running" -> "[~]"
            else -> "[ ]"
        }
        val sid = step.str("id")?.trim().orEmpty().ifBlank { "?" }
        val title = step.str("title")?.trim().orEmpty().ifBlank { sid }
        val note = step.str("note")?.trim().orEmpty()
        val extra = if (note.isNotEmpty()) " — $note" else ""
        lines += "$mark $sid: $title ($status)$extra"
    }
    return lines.joinToString("\n")
}
