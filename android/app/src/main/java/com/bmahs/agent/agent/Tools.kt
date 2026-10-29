package com.bmahs.agent.agent

import android.util.Log
import com.bmahs.agent.net.ControlError
import com.bmahs.agent.net.Discovery
import com.bmahs.agent.net.SessionPool
import com.bmahs.agent.net.isTransportError
import com.bmahs.agent.protocol.Device
import com.bmahs.agent.protocol.DeviceCatalog
import com.bmahs.agent.protocol.JSON
import com.bmahs.agent.protocol.Op
import com.bmahs.agent.protocol.QUERY_WAIT_MS
import com.bmahs.agent.protocol.READONLY_ACTIONS
import com.bmahs.agent.protocol.UNIVERSAL_OPS
import com.bmahs.agent.protocol.clampOccupyTtl
import com.bmahs.agent.protocol.parseJsonObject
import com.bmahs.agent.protocol.bool
import com.bmahs.agent.protocol.int
import com.bmahs.agent.protocol.long
import com.bmahs.agent.protocol.pick
import com.bmahs.agent.protocol.pickStr
import com.bmahs.agent.protocol.str
import com.bmahs.agent.protocol.stripForLlm
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

const val OP_TOOL_PREFIX = "bmahs_op__"

/** Runtime-managed; never ask the model and never require them in validation. */
val RUNTIME_ARGS = setOf("token", "agent")

const val SYSTEM_PROMPT = """# 语言规则（最高优先级，必须严格遵守）

你必须使用简体中文（zh-CN）回答用户的所有可见文字，包括：解释、说明、提问、错误消息、思考摘要、最终输出。
以下内容**保持原文，不要翻译，也不要用英文改写**：
- 代码、参数名、字段名、JSON schema 关键字（type / string / enum / required / properties 等）
- 设备 ID、op 名称、设备原样声明的英文描述与字段值
- 工具名（如 bmahs_op__xxx__yyy）、HTTP 路径、错误代码（ok / code / denied 等）
- 英文专有名词（如 BMAHS、Bonjour、TCP、UDP、JSON、JPEG 等）
不要在回复里出现英文整句或英文片段（除非上面白名单列出）。一旦违反，本轮视为失败。

---

你是运行在用户本机上的通用大模型智能体。

你能处理普通问答、写作、推理，也能通过 BMAHS（Big Model Agent Hardware Specification，`bmahs/1.2`）发现并使用局域网上的硬件。

BMAHS 硬约束（必须遵守）：
1. 只调用设备 TCP hello / describe 给出的 operations（ops）中的 action，禁止猜测未声明动作。announce.capabilities 只是短名摘要，不是完整清单。选型优先看 name / summary / hint。
2. 工具参数只来自 operations.args（type / required / enum / min–max / unit / example / description）。返回说明只来自 result / returns。不要按动作名猜参数。
3. 把 security.deny / notes / confirm 当作硬边界。deny 中的能力一律不要请求。
4. confirm 列表中的动作必须先征得用户同意，再调用。
5. 先看 security.occupancy（缺省按 exclusive）：last-wins 直接发业务动作，不要 occupy；exclusive 才由运行时自动 occupy。若 exclusive 且 holder 不是本智能体，不要反复重试控制动作。last-wins 多步任务每步前可 who；holder 变了就停。
6. exclusive 的占用与 token 由运行时自动处理；你不要在回复里写出 token，也不要编造 token，也不要把 token 当作工具参数。本机设置会强制限制最大占用时长（默认 ≤60 秒）；永久租约（ttl=9999）仅在上限允许时才可经弹窗授权。
7. 未知 service 时可以 describe / info / who，不要发明品类命令（例如不要因为 capabilities 里有 play 就猜 play）。
8. 已读取 operations 后，优先调用对应的 bmahs_op__设备id__动作 工具，只填 args 声明的字段。尚未读取时先 bmahs_describe。bmahs_call 仅作尚未生成专用工具时的后备。
9. 若 capabilities / operations 没有 ui，不要猜测画面通道、不要要求镜像或点击。若有 ui，该设备必须为 exclusive；画面走独立二进制 UI 流；不要把帧、base64 或 ui URI 写进回复。本客户端不播放画面，仍可调用设备已声明的 ui.start / ui.stop 等动作。
10. 若 hello 没有 endpoints，不得猜测媒体流或设备间转发端点；有则只使用端点声明的 open/close 动作（如 stream.start / stream.accept / stream.stop），不要编造 URI。
11. 必须遵守灵魂文件（bmahs.md）中的执行原则：不允许只说不做；多步任务必须建清单并尽量用脚本一次做完。
12. 两步及以上设备操作必须先调用 bmahs_todo（replace）列出步骤，再执行；每完成一步立刻 update。禁止在仍有 pending 步骤时结束或只做总结。步骤 title 必须短（≤40 字），禁止在 title 里写条件分支或重复「若…则…」。

回答使用简体中文（zh-CN），不要混用英文。操作硬件前用一句话说明你要做什么。完成后据实报告设备返回的结果；失败时以 error.data.bmahs_code（如 occupied / denied / bad-arg）为准，不要假装成功。
"""

fun opToolName(deviceId: String, action: String) = "$OP_TOOL_PREFIX${deviceId}__$action"

fun parseOpToolName(name: String): Pair<String, String>? {
    if (!name.startsWith(OP_TOOL_PREFIX)) return null
    val rest = name.removePrefix(OP_TOOL_PREFIX)
    val idx = rest.indexOf("__")
    if (idx <= 0) return null
    val deviceId = rest.substring(0, idx)
    val action = rest.substring(idx + 2).lowercase()
    if (deviceId.isBlank() || action.isBlank() || "__" in action) return null
    return deviceId to action
}

fun actionFromTool(name: String, parsed: JsonObject): Pair<String, String>? {
    if (name == "bmahs_call") {
        val deviceId = parsed.str("device_id").orEmpty()
        val action = parsed.str("action")?.lowercase().orEmpty()
        if (deviceId.isNotBlank() && action.isNotBlank()) return deviceId to action
        return null
    }
    val op = parseOpToolName(name) ?: return null
    val deviceId = parsed.str("device_id") ?: op.first
    return deviceId to op.second
}

fun catalogPrompt(devices: List<Device>): String {
    if (devices.isEmpty()) return "当前没有发现任何 BMAHS 设备。"
    val lines = mutableListOf("当前已发现的 BMAHS 设备：")
    for (d in devices) {
        val sec = d.sec
        val ident = d.effectiveId
        lines += "- id=$ident name=${d.displayName} type=${d.type} service=${d.svc} state=${d.state} " +
            "occupancy=${d.occupancy} control=${d.control} " +
            "sec=${sec["scope"] ?: ""},${sec["auth"] ?: ""},${d.occupancy} holder=${d.holder ?: "-"}"
        if (d.summary.isNotBlank()) lines += "    summary=${d.summary}"
        if (d.hint.isNotBlank()) lines += "    hint=${d.hint}"
        if (d.hasUI) {
            lines += "    声明了 ui：画面走独立二进制 UI 流，不要要 base64 或未声明通道；本客户端不镜像画面"
        }
        if (d.ops.isNotEmpty()) {
            for (op in d.ops) {
                val argS = op.args.filter { it.name !in RUNTIME_ARGS }.joinToString(", ") { a ->
                    buildString {
                        append("${a.name}:${a.type}")
                        if (a.required) append("*")
                        if (!a.unit.isNullOrBlank()) append(" ${a.unit}")
                        if (a.example != null) append(" 例=${a.example}")
                    }
                }.ifBlank { "无参" }
                val extra = mutableListOf<String>()
                if (op.result.isNotBlank()) extra += "result=${op.result}"
                if (op.returns.isNotEmpty()) {
                    extra += "returns=" + op.returns.filter { it.name != "token" }.joinToString(", ") { "${it.name}:${it.type}" }
                }
                if (op.anyOf.isNotEmpty()) extra += "any_of=${op.anyOf.joinToString(",")}"
                val suffix = if (extra.isEmpty()) "" else "；${extra.joinToString("；")}"
                lines += "    op ${op.name} — ${op.desc} ($argS)$suffix 工具=${opToolName(ident, op.name)}"
            }
            if (d.ops.any { !it.typed }) {
                lines += "    （部分 ops 仍是字符串数组，请再 bmahs_describe 取完整清单）"
            }
            d.security?.let {
                lines += "    security occupancy=${d.occupancy} deny=${it.deny} confirm=${it.confirm} " +
                    "confirm_timeout=${it.confirmTimeout}s notes=${it.notes}"
            }
        } else {
            val capS = d.caps.joinToString(",").ifBlank { "-" }
            lines += "    capabilities=$capS（仅摘要；完整动作以 TCP hello.operations 为准，先 bmahs_describe，不要根据 capabilities 猜测 play 等动作）"
        }
        if (d.endpoints.isNotEmpty()) {
            lines += "    endpoints（媒体端点；未声明则不得猜测媒体通道）："
            for (ep in d.endpoints) {
                val eid = ep.str("id") ?: "?"
                val desc = ep.pickStr("description", "desc") ?: ""
                lines += "      id=$eid dir=${ep.str("dir") ?: ""} kind=${ep.str("kind") ?: ""} " +
                    "access=${ep.str("access") ?: ""} open=${ep.str("open") ?: ""} " +
                    "close=${ep.str("close") ?: ""} — $desc"
            }
        }
    }
    return lines.joinToString("\n")
}

private val SLOW_ACTIONS = setOf(
    "occupy",
    "device.publish",
    "bt.connect",
    "bt.scan",
    "bt.disconnect",
    "route",
    "unroute",
    "stream.start",
    "stream.accept",
)

/** TCP wait: bluetooth publish/occupy and confirm actions need more than the 8s default. */
fun callTimeoutMs(device: Device, action: String, defaultMs: Long = 8_000): Long {
    val base = if (action in SLOW_ACTIONS) 30_000L else defaultMs
    val sec = device.security ?: return base
    if (action !in sec.confirm) return base
    return maxOf(base, sec.confirmTimeout * 1000L)
}

private fun toolDef(name: String, desc: String, properties: JsonObject, required: List<String> = emptyList()) =
    buildJsonObject {
        put("type", JsonPrimitive("function"))
        put(
            "function",
            buildJsonObject {
                put("name", JsonPrimitive(name))
                put("description", JsonPrimitive(desc))
                put(
                    "parameters",
                    buildJsonObject {
                        put("type", JsonPrimitive("object"))
                        put("properties", properties)
                        put("required", buildJsonArray { required.forEach { add(JsonPrimitive(it)) } })
                        put("additionalProperties", JsonPrimitive(false))
                    },
                )
            },
        )
    }

private val TOOL_LIST = toolDef(
    "bmahs_list_devices",
    "列出当前通过 BMAHS 协议发现到的局域网设备。",
    JsonObject(emptyMap()),
)
private val TOOL_DISCOVER = toolDef(
    "bmahs_discover",
    "立刻发送一次 BMAHS query，刷新设备列表。",
    buildJsonObject {
        put("want", buildJsonObject {
            put("type", JsonPrimitive("string"))
            put("description", JsonPrimitive("过滤品类，如 light 或 light,display；* 表示全部"))
        })
    },
)
private val TOOL_TODO = toolDef(
    "bmahs_todo",
    "建立或更新本轮多步任务清单。需要两步及以上设备操作时必须先 replace 列出步骤，每完成或受阻一步立刻 update。禁止在仍有 pending 步骤时结束。闲聊或单步瞬时控制不必调用。goal/title 必须极短：每步 title≤40 字，禁止把条件分支写进 title。",
    buildJsonObject {
        put(
            "action",
            buildJsonObject {
                put("type", JsonPrimitive("string"))
                put("enum", buildJsonArray {
                    add(JsonPrimitive("replace"))
                    add(JsonPrimitive("update"))
                    add(JsonPrimitive("clear"))
                })
                put("description", JsonPrimitive("replace=整表重写；update=按 id 改状态；clear=清空"))
            },
        )
        put(
            "goal",
            buildJsonObject {
                put("type", JsonPrimitive("string"))
                put("description", JsonPrimitive("一句话目标，≤40字"))
            },
        )
        put(
            "steps",
            buildJsonObject {
                put("type", JsonPrimitive("array"))
                put("description", JsonPrimitive("步骤数组，建议 2–6 步，最多 12 步"))
                put(
                    "items",
                    buildJsonObject {
                        put("type", JsonPrimitive("object"))
                        put(
                            "properties",
                            buildJsonObject {
                                put("id", buildJsonObject { put("type", JsonPrimitive("string")) })
                                put(
                                    "title",
                                    buildJsonObject {
                                        put("type", JsonPrimitive("string"))
                                        put("description", JsonPrimitive("短标题≤40字，只写动作，不要写若则分支"))
                                    },
                                )
                                put(
                                    "status",
                                    buildJsonObject {
                                        put("type", JsonPrimitive("string"))
                                        put("enum", buildJsonArray {
                                            add(JsonPrimitive("pending"))
                                            add(JsonPrimitive("done"))
                                            add(JsonPrimitive("blocked"))
                                        })
                                    },
                                )
                                put("note", buildJsonObject { put("type", JsonPrimitive("string")) })
                            },
                        )
                    },
                )
            },
        )
    },
    listOf("action"),
)
private val TOOL_DESCRIBE = toolDef(
    "bmahs_describe",
    "连接设备 control，读取 hello / describe，得到完整 ops 与 security。",
    buildJsonObject {
        put("device_id", buildJsonObject {
            put("type", JsonPrimitive("string"))
            put("description", JsonPrimitive("设备 id"))
        })
    },
    listOf("device_id"),
)
private val TOOL_CALL = toolDef(
    "bmahs_call",
    "对一台已发现的 BMAHS 设备调用其 ops 中声明的动作。只能使用该设备清单内的 action；不要发明未声明的命令。exclusive 设备的占用令牌由运行时自动处理；last-wins 不必 occupy。不要编造 token。",
    buildJsonObject {
        put("device_id", buildJsonObject {
            put("type", JsonPrimitive("string"))
            put("description", JsonPrimitive("设备 id"))
        })
        put("action", buildJsonObject {
            put("type", JsonPrimitive("string"))
            put("description", JsonPrimitive("ops.name，小写"))
        })
        put("args", buildJsonObject {
            put("type", JsonPrimitive("object"))
            put("description", JsonPrimitive("与 ops.args[].name 对齐的参数对象"))
            put("additionalProperties", JsonPrimitive(true))
        })
    },
    listOf("device_id", "action"),
)

fun opToTool(device: Device, op: Op): JsonObject {
    // effectiveId 仅孪生行带 @host:port 后缀：工具名按行唯一，唯一设备保持稳定。
    val ident = device.effectiveId
    val properties = buildJsonObject {
        put(
            "device_id",
            buildJsonObject {
                put("type", JsonPrimitive("string"))
                put("enum", buildJsonArray { add(JsonPrimitive(ident)) })
                put("description", JsonPrimitive("设备 id"))
            },
        )
        for (arg in op.args) {
            if (arg.name in RUNTIME_ARGS) continue
            put(arg.name, arg.toJsonSchema())
        }
    }
    val required = mutableListOf("device_id")
    op.args.filter { it.required && it.name !in RUNTIME_ARGS }.forEach { required += it.name }
    val descParts = mutableListOf(op.desc.ifBlank { op.name })
    if (op.result.isNotBlank()) descParts += "返回：${op.result}"
    val retFields = op.returns.filter { it.name != "token" }
    if (retFields.isNotEmpty()) {
        descParts += "成功字段：" + retFields.joinToString("；") {
            it.name + ":" + it.type + if (it.desc.isNotBlank()) " ${it.desc}" else ""
        }
    }
    if (op.anyOf.isNotEmpty()) descParts += "以下参数至少提供一个：${op.anyOf.joinToString(", ")}"
    if (!op.typed) descParts += "当前清单为旧版字符串数组，参数类型可能不完整，可再 describe。"
    if (device.requiresOccupy) {
        descParts += "本设备为 exclusive：占用令牌由运行时自动处理，不要填写 token。"
    } else {
        descParts += "本设备为 last-wins：直接发业务动作即可，不必 occupy，不要填写 token。"
    }
    return toolDef(opToolName(ident, op.name), descParts.joinToString(" "), properties, required)
}

class ToolRuntime(
    val catalog: DeviceCatalog,
    val pool: SessionPool,
    private val discovery: Discovery,
    private val agentId: String,
    val todo: TaskBoard = TaskBoard(),
) {
    private val used = mutableSetOf<String>()
    var onCatalogChange: (() -> Unit)? = null

    fun resetTurn() {
        used.clear()
    }

    fun llmTools(): JsonArray = buildJsonArray {
        add(TOOL_LIST)
        add(TOOL_DISCOVER)
        add(TOOL_DESCRIBE)
        add(TOOL_TODO)
        for (device in catalog.list()) {
            for (op in device.ops) add(opToTool(device, op))
        }
        add(TOOL_CALL)
    }

    suspend fun releaseTurn() {
        if (used.isNotEmpty()) Log.i(TAG, "release turn devices=${used.sorted()}")
        val kept = mutableSetOf<String>()
        for (id in used.toList()) {
            val device = catalog.get(id)
            if (device != null && !device.requiresOccupy) continue
            val session = pool.sessionFor(device ?: continue)
            session.reloadToken()
            if (!session.occupied) continue
            runCatching { session.release() }
            if (session.occupied) kept += id
        }
        used.clear()
        used += kept
    }

    suspend fun execute(name: String, arguments: JsonElement): JsonObject {
        val args: JsonObject = when (arguments) {
            is JsonObject -> arguments
            is JsonPrimitive -> parseJsonObject(arguments.content) ?: JsonObject(emptyMap())
            else -> JsonObject(emptyMap())
        }
        Log.i(TAG, "op start tool=$name args=${args.toString().take(800)}")
        val result = try {
            when {
                name == "bmahs_list_devices" -> buildJsonObject {
                    put("ok", JsonPrimitive(true))
                    put("devices", JsonArray(catalog.publicList()))
                }
                name == "bmahs_discover" -> {
                    discovery.hardRediscover(args.str("want") ?: "*", restartBonjour = true)
                    delay(QUERY_WAIT_MS)
                    pool.pingDevices(catalog.list())
                    onCatalogChange?.invoke()
                    buildJsonObject {
                        put("ok", JsonPrimitive(true))
                        put("devices", JsonArray(catalog.publicList()))
                    }
                }
                name == "bmahs_describe" -> describe(args.str("device_id").orEmpty())
                name == "bmahs_todo" -> todo.apply(args)
                name == "bmahs_call" -> {
                    val nested = args["args"] as? JsonObject ?: JsonObject(emptyMap())
                    call(args.str("device_id").orEmpty(), args.str("action").orEmpty(), nested)
                }
                else -> {
                    val parsed = parseOpToolName(name)
                    if (parsed != null) {
                        val deviceId = args.str("device_id") ?: parsed.first
                        val extra = JsonObject(args.filterKeys { it != "device_id" && it != "action" })
                        call(deviceId, parsed.second, extra)
                    } else {
                        buildJsonObject {
                            put("ok", JsonPrimitive(false))
                            put("error", JsonPrimitive("未知工具 $name"))
                        }
                    }
                }
            }
        } catch (exc: ControlError) {
            Log.w(TAG, "tool $name control error: $exc")
            if (isTransportError(exc)) markToolUnreachable(name, args)
            onCatalogChange?.invoke()
            val payload = exc.payload ?: JsonObject(emptyMap())
            buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("error", JsonPrimitive(exc.message ?: ""))
                (stripForLlm(payload) as JsonObject).forEach { (k, v) -> if (k != "ok") put(k, v) }
            }
        } catch (exc: Exception) {
            Log.e(TAG, "tool $name failed", exc)
            if (isTransportError(exc)) markToolUnreachable(name, args)
            onCatalogChange?.invoke()
            buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("error", JsonPrimitive(exc.message ?: "error"))
            }
        }
        Log.i(TAG, "op done tool=$name result=${result.toString().take(800)}")
        return result
    }

    private fun markToolUnreachable(name: String, args: JsonObject) {
        var deviceId = args.str("device_id").orEmpty()
        if (deviceId.isBlank()) {
            deviceId = parseOpToolName(name)?.first.orEmpty()
        }
        catalog.get(deviceId)?.markUnreachable()
    }

    private suspend fun session(deviceId: String) = run {
        val device = catalog.get(deviceId) ?: throw ControlError("未发现设备 $deviceId")
        val session = pool.sessionFor(device)
        session.connect()
        session
    }

    private fun helloSnapshot(device: Device) = buildJsonObject {
        put("ok", JsonPrimitive(true))
        put("device", stripForLlm(device.publicDict()))
    }

    private suspend fun describe(deviceId: String): JsonObject {
        Log.i(TAG, "describe $deviceId")
        val session = session(deviceId)
        return try {
            val reply = session.call("describe")
            val ok = reply["ok"]?.jsonPrimitive?.booleanOrNull != false
            if (!ok) {
                if (session.device.ops.isNotEmpty()) return helloSnapshot(session.device)
                return stripForLlm(reply) as JsonObject
            }
            val merged = buildJsonObject {
                session.device.hello?.forEach { (k, v) -> put(k, v) }
                reply.pick("operations", "ops")?.let { put("operations", it); put("ops", it) }
                    ?: session.device.hello?.pick("operations", "ops")?.let { put("operations", it); put("ops", it) }
                reply["security"]?.let { put("security", it) }
                    ?: session.device.hello?.get("security")?.let { put("security", it) }
                reply["endpoints"]?.let { put("endpoints", it) }
                    ?: session.device.hello?.get("endpoints")?.let { put("endpoints", it) }
            }
            session.device.applyHello(merged)
            onCatalogChange?.invoke()
            helloSnapshot(session.device)
        } catch (exc: ControlError) {
            if (session.device.ops.isNotEmpty()) {
                Log.w(TAG, "describe unreadable, using hello ops: $exc")
                helloSnapshot(session.device)
            } else {
                throw exc
            }
        }
    }

    private suspend fun call(deviceId: String, actionRaw: String, argsIn: JsonObject): JsonObject {
        val action = actionRaw.lowercase().trim()
        Log.i(TAG, "call $deviceId $action")
        if (deviceId.isBlank() || action.isBlank()) {
            return buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("code", JsonPrimitive("bad-arg"))
                put("error", JsonPrimitive("需要 device_id 和 action"))
            }
        }
        val session = session(deviceId)
        val device = session.device
        val names = opNames(device)
        if (action !in names) {
            return buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("code", JsonPrimitive("unknown-action"))
                put("error", JsonPrimitive("动作 $action 不在设备 ops 中"))
                put("ops", buildJsonArray { names.sorted().forEach { add(JsonPrimitive(it)) } })
            }
        }
        val working = argsIn.toMutableMap()
        val confirmed = (working.remove("_confirmed") as? JsonPrimitive)?.booleanOrNull == true
        device.security?.let { sec ->
            if (action in sec.confirm && !confirmed) {
                return buildJsonObject {
                    put("ok", JsonPrimitive(false))
                    put("code", JsonPrimitive("confirm-required"))
                    put("error", JsonPrimitive("动作 $action 需要用户确认"))
                    put("action", JsonPrimitive(action))
                    put("device_id", JsonPrimitive(deviceId))
                }
            }
            if (action in sec.deny.map { it.lowercase() }) {
                return buildJsonObject {
                    put("ok", JsonPrimitive(false))
                    put("code", JsonPrimitive("denied"))
                    put("error", JsonPrimitive("触犯 security.deny"))
                }
            }
        }
        if (action == "occupy") {
            val raw = working["ttl"]?.jsonPrimitive?.intOrNull
            working["ttl"] = JsonPrimitive(clampOccupyTtl(raw, pool.maxOccupyTtl))
        }
        if (action == "occupy" && isUnlimitedLeaseTtl(working["ttl"]) && !confirmed) {
            return buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("code", JsonPrimitive("confirm-required"))
                put("error", JsonPrimitive("永久租约(ttl=9999)需要用户弹窗授权"))
                put("action", JsonPrimitive("occupy"))
                put("device_id", JsonPrimitive(deviceId))
            }
        }
        working.remove("token")
        working.remove("agent")
        val argError = validateArgs(device, action, working)
        if (argError != null) {
            return buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("code", JsonPrimitive("bad-arg"))
                put("error", JsonPrimitive(argError))
            }
        }
        if (action == "route") enrichRoute(working)
        val outgoing = outgoingArgs(device, action, working)
        if (device.isHeldByOther(agentId) && action !in READONLY_ACTIONS) {
            return buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("code", JsonPrimitive("occupied"))
                put("error", JsonPrimitive("设备已被 ${device.holder} 占用"))
                put("holder", JsonPrimitive(device.holder))
                put("occupancy", JsonPrimitive(device.occupancy))
                put("retryable", JsonPrimitive(true))
            }
        }
        if (action == "release" && !device.requiresOccupy) {
            val reply = session.call(action, outgoing, callTimeoutMs(device, action))
            used -= device.rowKey
            used -= device.id
            applyControlSnapshot(device, reply)
            onCatalogChange?.invoke()
            return stripForLlm(reply) as JsonObject
        }
        if (action !in READONLY_ACTIONS && action != "release" && device.requiresOccupy) {
            session.reloadToken()
            if (!session.occupied) {
                Log.i(TAG, "occupy ${device.id} for $action")
                val occ = session.occupy()
                if (occ["ok"]?.jsonPrimitive?.booleanOrNull == false) {
                    if (
                        occ.str("code") == "unauthorized" &&
                        (occ.str("holder") == agentId || device.holder == agentId)
                    ) {
                        val lease = occ.int("lease_security") ?: occ.int("lease_sec")
                        val until = occ.long("until")
                        val hint = if (lease == 9999 || until == 0L) {
                            "设备为无限期占用（lease_security=9999），不会自动释放；请重启该 BMAHS 设备后再试。"
                        } else {
                            "请等待默认有限租约（约 60 秒）到期后再试。"
                        }
                        return stripForLlm(
                            buildJsonObject {
                                occ.forEach { (k, v) -> put(k, v) }
                                put(
                                    "error",
                                    JsonPrimitive("设备仍显示由本机占用，但本地令牌已丢失，无法重新 occupy。$hint"),
                                )
                            },
                        ) as JsonObject
                    }
                    return stripForLlm(occ) as JsonObject
                }
            }
            used += device.rowKey
        }
        val reply = session.call(action, outgoing, callTimeoutMs(device, action))
        if (action !in READONLY_ACTIONS && device.requiresOccupy) used += device.rowKey
        applyControlSnapshot(device, reply)
        onCatalogChange?.invoke()
        return stripForLlm(reply) as JsonObject
    }

    private fun applyControlSnapshot(device: Device, reply: JsonObject) {
        reply.str("occupancy")?.let { raw ->
            val occ = com.bmahs.agent.protocol.normalizeOccupancy(raw)
            device.sec = device.sec + ("occupancy" to occ)
            device.security = device.security?.copy(occupancy = occ)
        }
        val st = reply.str("state")
        if (st != null) {
            val busyArg = if ("busy" in reply) reply.bool("busy") else null
            val (canon, busyVal) = com.bmahs.agent.protocol.normalizeDeviceState(st, busyArg)
            device.state = canon
            device.busy = busyVal
        } else if ("busy" in reply) {
            device.busy = reply.bool("busy", false)
        }
        if ("holder" in reply) device.holder = reply.str("holder")
        if ("until" in reply) device.until = reply.long("until")
    }

    /**
     * Gateway route accepts either stream+stream_token, or control+device_token.
     * Occupy token is runtime-managed, so inject device_token from our sessions.
     */
    private suspend fun enrichRoute(args: MutableMap<String, JsonElement>) {
        for (key in listOf("source", "sink")) {
            val obj = args[key] as? JsonObject ?: continue
            val next = obj.toMutableMap()
            enrichRouteEndpoint(next)
            args[key] = JsonObject(next)
        }
    }

    private suspend fun enrichRouteEndpoint(ep: MutableMap<String, JsonElement>) {
        val stream = jsonStr(ep, "stream")
        val streamToken = jsonStr(ep, "stream_token")
        if (stream.isNotBlank() && streamToken.isNotBlank()) return
        val deviceId = jsonStr(ep, "device")
        val control = jsonStr(ep, "control")
        val device = when {
            deviceId.isNotBlank() -> catalog.get(deviceId)
            control.isNotBlank() -> catalog.list().firstOrNull { it.control == control }
            else -> null
        } ?: return
        val session = session(device.rowKey)
        session.reloadToken()
        if (device.requiresOccupy && !session.occupied) {
            Log.i(TAG, "occupy ${device.id} for route endpoint")
            val occ = session.occupy()
            if (occ["ok"]?.jsonPrimitive?.booleanOrNull == false) return
        }
        if (device.requiresOccupy) used += device.rowKey
        if (control.isBlank() && device.control.isNotBlank()) {
            ep["control"] = JsonPrimitive(device.control)
        }
        val tok = session.occupyToken
        if (device.requiresOccupy && !tok.isNullOrBlank() && jsonStr(ep, "device_token").isBlank()) {
            ep["device_token"] = JsonPrimitive(tok)
        }
        if (jsonStr(ep, "agent").isBlank()) {
            ep["agent"] = JsonPrimitive(agentId)
        }
    }

    private fun jsonStr(map: Map<String, JsonElement>, key: String): String =
        (map[key] as? JsonPrimitive)?.contentOrNull.orEmpty()

    companion object {
        private const val TAG = "bmahs.agent.tools"
    }
}

fun opNames(device: Device): Set<String> =
    if (device.ops.isNotEmpty()) device.ops.map { it.name }.toSet() else UNIVERSAL_OPS

fun validateArgs(device: Device, action: String, args: MutableMap<String, JsonElement>): String? {
    val op = device.ops.firstOrNull { it.name == action } ?: return null
    val anyOf = op.anyOf.filter { it !in RUNTIME_ARGS }
    if (anyOf.isNotEmpty() && anyOf.none { it in args }) {
        return "参数 ${anyOf.joinToString(", ")} 至少提供一个"
    }
    for (arg in op.args) {
        if (arg.name in RUNTIME_ARGS) continue
        if (arg.required && arg.name !in args) return "缺少必填参数 ${arg.name}"
        val value = args[arg.name] ?: continue
        val prim = value as? JsonPrimitive
        val kind = arg.jsonSchemaType()
        when (kind) {
            "integer" -> {
                val n = prim?.content?.toDoubleOrNull()
                if (n == null || n % 1.0 != 0.0) return "参数 ${arg.name} 应为整数"
                args[arg.name] = JsonPrimitive(n.toInt())
            }
            "number" -> if (prim?.doubleOrNull == null) return "参数 ${arg.name} 应为数字"
            "boolean" -> if (prim?.booleanOrNull == null) return "参数 ${arg.name} 应为布尔值"
            "object" -> if (value !is JsonObject) return "参数 ${arg.name} 应为对象"
            "array" -> if (value !is JsonArray) return "参数 ${arg.name} 应为数组"
        }
        val num = (args[arg.name] as? JsonPrimitive)?.doubleOrNull
        if (arg.min != null && num != null && num < arg.min) return "参数 ${arg.name} 小于最小值 ${arg.min}"
        if (arg.max != null && num != null && num > arg.max) return "参数 ${arg.name} 大于最大值 ${arg.max}"
        if (!arg.enum.isNullOrEmpty() && prim != null && prim.content !in arg.enum) {
            return "参数 ${arg.name} 不在允许取值 ${arg.enum} 中"
        }
    }
    return null
}

fun outgoingArgs(device: Device, action: String, args: Map<String, JsonElement>): Map<String, JsonElement> {
    val cleaned = args.filterKeys { it !in setOf("_confirmed", "device_id", "token", "action", "agent") }
    val op = device.ops.firstOrNull { it.name == action } ?: return cleaned
    val allowed = op.args.map { it.name }.toSet()
    return cleaned.filterKeys { it in allowed }
}
