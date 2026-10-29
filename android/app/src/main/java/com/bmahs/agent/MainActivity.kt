package com.bmahs.agent

import android.Manifest
import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.bmahs.agent.ui.ChatScreen
import com.bmahs.agent.ui.DayColors
import com.bmahs.agent.ui.MainViewModel
import com.bmahs.agent.ui.NightColors
import com.bmahs.agent.ui.SettingsScreen
import com.bmahs.agent.ui.SimpleModeScreen
import com.bmahs.agent.voice.OnlineAsrClient
import com.bmahs.agent.voice.SystemSpeechRecognizer
import com.bmahs.agent.voice.SystemWakeListener
import com.bmahs.agent.voice.VoskModelStore
import com.bmahs.agent.voice.VoskTranscriber
import com.bmahs.agent.voice.WakeListener
import com.bmahs.agent.voice.WavRecorder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * 语音只是辅助：默认离线 Vosk；可选在线 ASR 或系统听写。
 * 简洁模式常驻听「Bella Bella」。按住说话优先：先让出麦克风再录音。
 */
class MainActivity : ComponentActivity() {
    private val vm: MainViewModel by viewModels()
    private val recorder = WavRecorder()
    private val wake = WakeListener()
    private var voiceJob: Job? = null
    private var wakeJob: Job? = null
    private var captureJob: Job? = null
    /** 按住说话时手指还按着。松手后若录音还没开始，就不要再开麦。 */
    private var holdWanted = false
    private var dictating = false
    /** 按住说话或识别进行中，不要把常驻唤醒抢回去。 */
    private var wakeSuppressed = false
    private var autoSendVoice = false
    private var systemSpeech: SystemSpeechRecognizer? = null
    private var systemWake: SystemWakeListener? = null
    /** 系统唤醒听写失败后，本次进程改走离线。 */
    private var wakePreferVosk = false
    private var usingSystem = false
    /** 系统听写空结果后，下一次语音优先走 Vosk。 */
    private var preferVoskOnce = false
    /** 网络错误等致命失败后，本进程内不再尝试系统听写。 */
    private var preferVoskSticky = false

    private val permission = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { granted ->
        if (granted[Manifest.permission.RECORD_AUDIO] == true) armWake()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        permission.launch(
            arrayOf(
                Manifest.permission.RECORD_AUDIO,
                Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.NEARBY_WIFI_DEVICES,
            ),
        )
        setContent {
            val state by vm.state.collectAsState()
            val night = state.settings.app.theme != "day"
            MaterialTheme(colorScheme = if (night) NightColors else DayColors) {
                when {
                    state.showSettings -> SettingsScreen(
                        initial = state.settings,
                        onSave = vm::saveSettings,
                        onCancel = vm::closeSettings,
                        fetchModels = vm::fetchModels,
                    )
                    state.settings.app.uiMode == "full" -> ChatScreen(
                        vm,
                        onVoice = { toggleVoice(autoSend = false) },
                    )
                    else -> {
                        SimpleModeScreen(
                            vm = vm,
                            holdToTalk = state.settings.app.simpleMic == "hold",
                            onPttClick = {
                                if (vm.state.value.busy) vm.stopChat()
                                else toggleVoice(autoSend = true)
                            },
                            onPttDown = {
                                when {
                                    vm.state.value.busy -> vm.stopChat()
                                    usingSystem || recorder.isRecording || captureJob?.isActive == true -> Unit
                                    voiceJob?.isActive == true ->
                                        vm.appendSimpleLog("tool", "语音 › 仍在识别，请稍候")
                                    else -> {
                                        holdWanted = true
                                        startListening(autoSend = true, fromHold = true)
                                    }
                                }
                            },
                            onPttUp = {
                                holdWanted = false
                                if (dictating || usingSystem || recorder.isRecording) {
                                    stopAndTranscribe()
                                } else if (captureJob?.isActive != true) {
                                    wakeSuppressed = false
                                    armWake()
                                }
                            },
                            onPttCancel = { cancelHoldVoice() },
                        )
                        LaunchedEffect(state.busy, state.recording) {
                            if (dictating) return@LaunchedEffect
                            if (state.busy || state.recording) {
                                haltWake()
                            } else {
                                armWake()
                            }
                        }
                        DisposableEffect(Unit) {
                            onDispose { haltWake() }
                        }
                    }
                }
            }
        }
    }

    private fun toggleVoice(autoSend: Boolean) {
        if (voiceJob?.isActive == true) {
            if (autoSend) vm.appendSimpleLog("tool", "语音 › 仍在识别，请稍候")
            else Toast.makeText(this, "仍在识别，请稍候", Toast.LENGTH_SHORT).show()
            return
        }
        if (dictating || usingSystem || recorder.isRecording) {
            stopAndTranscribe()
        } else {
            startListening(autoSend)
        }
    }

    private fun startListening(autoSend: Boolean, fromHold: Boolean = false) {
        if (vm.state.value.busy) return
        if (!ensureMicPermission()) return
        if (captureJob?.isActive == true || dictating) return
        if (captureOnLiveMic(autoSend)) return
        autoSendVoice = autoSend
        captureJob = lifecycleScope.launch {
            var started = false
            try {
                releaseWakeForCapture()
                if (!isActive || vm.state.value.busy) return@launch
                if (fromHold && !holdWanted) return@launch
                startCaptureNow(autoSend)
                started = usingSystem || recorder.isRecording
            } finally {
                if (!started && fromHold && !holdWanted && !recorder.isRecording && !usingSystem) {
                    wakeSuppressed = false
                    armWake()
                }
            }
        }
    }

    /** 麦克风已经开着就直接记这一句，不再另开一路录音。 */
    private fun captureOnLiveMic(autoSend: Boolean): Boolean {
        val sys = systemWake
        val useSystem = sys != null && sys.isRunning
        val useVosk = !useSystem && wake.isLooping
        if (!useSystem && !useVosk) return false
        if (useSystem) sys?.beginDictation() else wake.beginDictation()
        dictating = true
        autoSendVoice = autoSend
        vm.setRecording(true)
        if (autoSend) vm.appendSimpleLog("tool", "语音 › 正在听…")
        return true
    }

    /** 唤醒已经停下。按住仍按着才开麦，避免把松手后的空录音送去识别。 */
    private fun startCaptureNow(autoSend: Boolean) {
        val engine = voiceEngine()
        if (engine == "system" && !preferVoskSticky && !preferVoskOnce) {
            val lang = vm.state.value.settings.app.voiceLanguage.ifBlank { "zh-CN" }
            if (SystemSpeechRecognizer.isAvailable(this)) {
                try {
                    usingSystem = true
                    val session = SystemSpeechRecognizer(this)
                    systemSpeech = session
                    session.start(
                        lang,
                        onPartial = { partial ->
                            if (autoSend && partial.isNotBlank()) {
                                vm.upsertSimpleLog("tool", "语音 › $partial", "语音 ›")
                            }
                        },
                        onFatal = { reason ->
                            usingSystem = false
                            systemSpeech = null
                            preferVoskSticky = true
                            preferVoskOnce = false
                            val msg = "语音 › $reason，已改用离线识别，请继续说"
                            if (autoSend) vm.appendSimpleLog("tool", msg)
                            else Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
                            lifecycleScope.launch {
                                delay(180)
                                if (!recorder.isRecording && !usingSystem) {
                                    startWavRecording(autoSend, online = false)
                                }
                            }
                        },
                    )
                    vm.setRecording(true)
                    if (autoSend) vm.appendSimpleLog("tool", "语音 › 正在听（系统）…")
                    return
                } catch (exc: Exception) {
                    usingSystem = false
                    systemSpeech?.cancel()
                    systemSpeech = null
                    preferVoskSticky = true
                    Log.w(TAG, "system stt start failed, fallback wav: $exc")
                    if (autoSend) {
                        vm.appendSimpleLog("tool", "语音 › 系统听写不可用，改用离线识别")
                    }
                }
            } else if (autoSend) {
                vm.appendSimpleLog("tool", "语音 › 无系统听写，使用离线识别")
            }
            startWavRecording(autoSend, online = false)
            return
        }

        preferVoskOnce = false
        startWavRecording(autoSend, online = engine != "vosk")
    }

    private fun voiceEngine(): String {
        val raw = vm.state.value.settings.app.voiceEngine.lowercase()
        return when (raw) {
            "system", "online" -> raw
            else -> "vosk"
        }
    }

    private fun startWavRecording(autoSend: Boolean, online: Boolean) {
        usingSystem = false
        val wav = File(cacheDir, "ptt-${System.currentTimeMillis()}.wav")
        try {
            recorder.start(wav)
            vm.setRecording(true)
            if (autoSend) {
                vm.appendSimpleLog("tool", if (online) "语音 › 正在听（在线）…" else "语音 › 正在听（离线）…")
            }
        } catch (exc: Exception) {
            vm.setRecording(false)
            unsuppressWake()
            val msg = "语音 › 无法打开麦克风：${exc.message ?: exc.javaClass.simpleName}"
            if (autoSend) vm.appendSimpleLog("error", msg)
            else Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
        }
    }

    private fun stopAndTranscribe() {
        val shouldSend = autoSendVoice
        if (dictating) {
            dictating = false
            vm.setRecording(false)
            if (systemWake?.isRunning == true) {
                deliverText(systemWake?.endDictation().orEmpty(), shouldSend)
                return
            }
            val pcm = wake.takeDictationPcm()
            if (pcm.size < WavRecorder.SAMPLE_RATE / 5 * 2) {
                if (shouldSend) vm.appendSimpleLog("tool", "语音 › 录音太短，请再说久一点")
                else Toast.makeText(this, "录音太短", Toast.LENGTH_SHORT).show()
                return
            }
            val wav = File(cacheDir, "hold-${System.currentTimeMillis()}.wav")
            voiceJob = lifecycleScope.launch {
                try {
                    if (shouldSend) vm.appendSimpleLog("tool", "语音 › 离线识别中…")
                    WavRecorder.pcmToWav(wav, pcm)
                    val lang = vm.state.value.settings.app.voiceLanguage.ifBlank { "zh-CN" }
                    val modelDir = VoskModelStore.ensureModel(this@MainActivity, lang)
                    val text = withContext(Dispatchers.Default) {
                        VoskTranscriber.transcribe(modelDir, wav)
                    }
                    deliverText(text, shouldSend)
                } catch (exc: Exception) {
                    val msg = "语音 › 识别失败：${exc.message ?: exc.javaClass.simpleName}"
                    if (shouldSend) vm.appendSimpleLog("error", msg)
                    else Toast.makeText(this@MainActivity, msg, Toast.LENGTH_LONG).show()
                } finally {
                    wav.delete()
                }
            }
            return
        }
        if (usingSystem) {
            val session = systemSpeech
            usingSystem = false
            systemSpeech = null
            vm.setRecording(false)
            if (session == null) {
                unsuppressWake()
                return
            }
            voiceJob = lifecycleScope.launch {
                try {
                    if (shouldSend) vm.appendSimpleLog("tool", "语音 › 识别中…")
                    val text = session.stop()
                    if (text.isNotBlank()) {
                        deliverText(text, shouldSend)
                    } else {
                        preferVoskOnce = true
                        if (shouldSend) {
                            vm.appendSimpleLog(
                                "tool",
                                "语音 › 系统未识别到文字；请再说一次（将改用离线识别）",
                            )
                        } else {
                            Toast.makeText(this@MainActivity, "没有识别出文字", Toast.LENGTH_SHORT).show()
                        }
                    }
                } catch (exc: Exception) {
                    preferVoskOnce = true
                    val msg = "语音 › 系统听写失败：${exc.message ?: exc.javaClass.simpleName}"
                    if (shouldSend) vm.appendSimpleLog("error", msg)
                    else Toast.makeText(this@MainActivity, msg, Toast.LENGTH_LONG).show()
                } finally {
                    unsuppressWake()
                }
            }
            return
        }

        if (!recorder.isRecording) {
            vm.setRecording(false)
            unsuppressWake()
            return
        }
        val wav = runCatching { recorder.stop() }.getOrNull()
        vm.setRecording(false)
        if (wav == null) {
            unsuppressWake()
            if (shouldSend) vm.appendSimpleLog("tool", "语音 › 录音太短，请再说久一点")
            else Toast.makeText(this, "录音太短", Toast.LENGTH_SHORT).show()
            return
        }
        voiceJob = lifecycleScope.launch {
            try {
                val wantOnline = voiceEngine() != "vosk" && voiceEngine() != "system"
                var text = ""
                if (wantOnline) {
                    if (shouldSend) vm.appendSimpleLog("tool", "语音 › 在线识别中…")
                    try {
                        text = OnlineAsrClient.transcribe(wav, vm.state.value.settings.llmChain())
                    } catch (exc: Exception) {
                        Log.w(TAG, "online asr failed: $exc")
                        if (shouldSend) {
                            vm.appendSimpleLog(
                                "tool",
                                "语音 › 在线识别失败（${exc.message ?: exc.javaClass.simpleName}），改用离线",
                            )
                        }
                    }
                }
                if (text.isBlank()) {
                    if (shouldSend) vm.appendSimpleLog("tool", "语音 › 离线识别中…")
                    val lang = vm.state.value.settings.app.voiceLanguage.ifBlank { "zh-CN" }
                    val modelDir = VoskModelStore.ensureModel(this@MainActivity, lang) { status ->
                        if (shouldSend) {
                            when {
                                status.contains("准备下载") || status.contains("断点续传") ->
                                    vm.upsertSimpleLog("tool", status, "语音 ›")
                                status.startsWith("语音 › 下载") ->
                                    vm.upsertSimpleLog("tool", status, "语音 › 下载")
                                status.startsWith("语音 › 已有完整") ->
                                    vm.upsertSimpleLog("tool", status, "语音 ›")
                                else -> vm.appendSimpleLog("tool", status)
                            }
                        }
                    }
                    text = withContext(Dispatchers.Default) {
                        VoskTranscriber.transcribe(modelDir, wav)
                    }
                }
                deliverText(text, shouldSend)
            } catch (exc: Exception) {
                val msg = "语音 › 识别失败：${exc.message ?: exc.javaClass.simpleName}"
                if (shouldSend) vm.appendSimpleLog("error", msg)
                else Toast.makeText(this@MainActivity, msg, Toast.LENGTH_LONG).show()
            } finally {
                wav.delete()
                unsuppressWake()
            }
        }
    }

    private fun cancelHoldVoice() {
        if (dictating) {
            dictating = false
            systemWake?.cancelDictation()
            wake.cancelDictation()
            vm.setRecording(false)
            vm.appendSimpleLog("tool", "语音 › 已取消")
            return
        }
        if (usingSystem) {
            usingSystem = false
            systemSpeech?.cancel()
            systemSpeech = null
            vm.setRecording(false)
            vm.appendSimpleLog("tool", "语音 › 已取消")
            unsuppressWake()
            return
        }
        if (recorder.isRecording) {
            runCatching { recorder.cancel() }
            vm.setRecording(false)
            vm.appendSimpleLog("tool", "语音 › 已取消")
            unsuppressWake()
        }
    }

    private fun deliverText(text: String, shouldSend: Boolean) {
        if (shouldSend) {
            vm.sendVoiceCommand(text)
        } else if (text.isNotBlank()) {
            vm.appendVoice(text)
        } else {
            Toast.makeText(this, "没有识别出文字", Toast.LENGTH_SHORT).show()
        }
    }

    private fun ensureMicPermission(): Boolean {
        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED
        if (!granted) {
            permission.launch(arrayOf(Manifest.permission.RECORD_AUDIO))
            Toast.makeText(this, "需要麦克风权限才能听写", Toast.LENGTH_SHORT).show()
        }
        return granted
    }

    override fun onStart() {
        super.onStart()
        armWake()
    }

    override fun onStop() {
        haltWake()
        super.onStop()
    }

    override fun onDestroy() {
        voiceJob?.cancel()
        haltWake()
        systemSpeech?.cancel()
        systemSpeech = null
        recorder.cancel()
        super.onDestroy()
    }

    private fun suppressWake() {
        wakeSuppressed = true
        haltWake()
    }

    private fun unsuppressWake() {
        wakeSuppressed = false
        armWake()
    }

    /** 按住优先：先在后台放开唤醒占用的麦克风，再开始录音。 */
    private suspend fun releaseWakeForCapture() {
        wakeSuppressed = true
        wakeJob?.cancel()
        systemWake?.stop()
        systemWake = null
        vm.setWakeListening(false)
        wake.requestStop()
        withContext(Dispatchers.IO) {
            wake.awaitStopped()
        }
        delay(280)
    }

    private fun haltWake() {
        wakeJob?.cancel()
        wake.requestStop()
        systemWake?.stop()
        systemWake = null
        vm.setWakeListening(false)
    }

    private fun armWake() {
        if (wakeSuppressed) return
        if (vm.state.value.settings.app.uiMode == "full" || vm.state.value.showSettings) return
        if (vm.state.value.busy || vm.state.value.recording) return
        if (recorder.isRecording || usingSystem || voiceJob?.isActive == true) return
        if (!hasMicPermission()) return
        if (systemWake != null || wakeJob?.isActive == true || wake.isLooping) {
            vm.setWakeListening(true)
            return
        }
        if (wake.isRunning) return
        vm.setWakeListening(true)
        if (!wakePreferVosk && SystemSpeechRecognizer.isAvailable(this)) {
            startSystemWake()
        } else {
            startVoskWake()
        }
    }

    private fun startSystemWake() {
        val listener = SystemWakeListener(this)
        systemWake = listener
        listener.start(
            language = vm.state.value.settings.app.voiceLanguage.ifBlank { "zh-CN" },
            onListening = { vm.setWakeListening(true) },
            onStatus = { line -> vm.upsertSimpleLog("tool", line, "语音 › 唤醒") },
            onCommand = { text -> vm.sendVoiceCommand(text) },
            onFallback = { reason ->
                Log.w(TAG, "system wake fallback: $reason")
                systemWake = null
                wakePreferVosk = true
                if (!wakeSuppressed) {
                    vm.appendSimpleLog("tool", "语音 › 唤醒改用离线识别")
                    startVoskWake()
                } else {
                    vm.setWakeListening(false)
                }
            },
        )
    }

    private fun startVoskWake() {
        if (wake.isRunning || wakeJob?.isActive == true) return
        wakeJob = lifecycleScope.launch {
            val scope = this
            try {
                val lang = vm.state.value.settings.app.voiceLanguage.ifBlank { "zh-CN" }
                val modelDir = VoskModelStore.ensureModel(this@MainActivity, lang) { status ->
                    if (!scope.isActive || wakeSuppressed) return@ensureModel
                    if (status.contains("准备下载") || status.contains("断点续传") ||
                        status.startsWith("语音 › 下载") || status.startsWith("语音 › 已有完整") ||
                        status.contains("解压")
                    ) {
                        vm.upsertSimpleLog("tool", status, "语音 ›")
                    }
                }
                if (!scope.isActive || wakeSuppressed) return@launch
                if (vm.state.value.busy || vm.state.value.recording) return@launch
                if (vm.state.value.settings.app.uiMode == "full" || vm.state.value.showSettings) return@launch
                wake.start(
                    modelDir,
                    onListening = { vm.setWakeListening(true) },
                    onStatus = { line ->
                        vm.upsertSimpleLog("tool", line, "语音 › 唤醒")
                    },
                    onCommand = { text -> vm.sendVoiceCommand(text) },
                )
            } catch (exc: Exception) {
                Log.w(TAG, "arm wake failed", exc)
                vm.setWakeListening(false)
                if (scope.isActive) {
                    vm.appendSimpleLog(
                        "error",
                        "语音 › 唤醒失败：${exc.message ?: exc.javaClass.simpleName}",
                    )
                }
            }
        }
    }

    private fun hasMicPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED

    companion object {
        private const val TAG = "bmahs.voice"
    }
}
