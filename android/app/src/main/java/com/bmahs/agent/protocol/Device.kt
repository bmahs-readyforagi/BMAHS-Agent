package com.bmahs.agent.protocol

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonPrimitive

/** 从 control URI 提取 host:port（v6 保留方括号）；为空时返回空串。 */
fun endpointOf(control: String): String {
    val text = control.trim()
    if (text.isEmpty()) return ""
    val rest = if ("://" in text) text.substringAfter("://") else text
    return rest.trim().trimEnd('/')
}

/** 行身份：有 control 端点时为 `id@host:port`，否则退化为纯 id。 */
fun rowKey(deviceId: String, control: String): String {
    val ident = deviceId.trim()
    val endpoint = endpointOf(control)
    return if (ident.isNotEmpty() && endpoint.isNotEmpty()) "$ident@$endpoint" else ident
}

/**
 * rowKey 的逆运算 → (设备 id, control URI 或空串)。
 * 仅最后一个 `@` 且尾段含 `:` 才视为端点，纯设备 id（[A-Za-z0-9-]）永不被拆开。
 */
fun splitRowKey(key: String): Pair<String, String> {
    val text = key.trim()
    val at = text.lastIndexOf('@')
    if (at > 0 && at < text.length - 1) {
        val ident = text.substring(0, at)
        val tail = text.substring(at + 1)
        if (ident.isNotEmpty() && ":" in tail) return ident to "tcp://$tail"
    }
    return text to ""
}

/** 该条 announce 将设置的 control URI（只读 msg 计算，不改动设备状态）。 */
fun announceControl(msg: JsonObject): String {
    msg.str("control")?.takeIf { it.isNotBlank() }?.let { return it }
    val ip = msg.str("ip")?.takeIf { it.isNotBlank() && !it.startsWith("127.") }
    val port = msg.int("port")
    if (ip != null && port != null) return "tcp://$ip:$port"
    val ipv6 = msg.str("ipv6")?.takeIf { it.isNotBlank() }?.split("%", limit = 2)?.get(0)
    if (ipv6 != null && port != null) return "tcp://[$ipv6]:$port"
    return ""
}

data class Device(
    var id: String,
    var type: String = "",
    var svc: String = "",
    var name: String = "",
    var summary: String = "",
    var hint: String = "",
    var model: String = "",
    var ip: String? = null,
    var ipv6: String? = null,
    var port: Int? = null,
    var control: String = "",
    var caps: List<String> = emptyList(),
    var sec: Map<String, String> = emptyMap(),
    var state: String = "online",
    var event: String = "",
    var busy: Boolean = false,
    var holder: String? = null,
    var until: Long? = null,
    var hb: Double? = null,
    var proto: String = "",
    var lastSeen: Long = System.currentTimeMillis(),
    var source: String = "udp",
    var bonjourAlive: Boolean = false,
    var controlUnreachable: Boolean = false,
    var ops: List<Op> = emptyList(),
    var security: Security? = null,
    var endpoints: List<JsonObject> = emptyList(),
    var hello: JsonObject? = null,
    var seenHello: Boolean = false,
    var listSpeaker: Boolean = false,
    /** 由 DeviceCatalog.list() 设置：目录中还有另一行共用这个 id（孪生行）。 */
    var twin: Boolean = false,
) {
    val displayName: String get() = name.ifBlank { id }

    /** control 端点 host:port（v6 保留方括号），无 control 时为空串。 */
    val endpoint: String get() = endpointOf(control)

    /** 目录中的唯一行身份：`id@host:port`，无地址时为纯 id。 */
    val rowKey: String get() = rowKey(id, control)

    /** 模型/UI 面向的 id：仅孪生行才带 @host:port 后缀，唯一设备保持纯 id。 */
    val effectiveId: String get() = if (twin) rowKey else id

    val occupancy: String
        get() = security?.occupancy?.let { normalizeOccupancy(it) }
            ?: normalizeOccupancy(sec["occupancy"])

    val requiresOccupy: Boolean get() = occupancy != OCCUPANCY_LAST_WINS

    /** True when this device's control channel is JSON-RPC 2.0 (§19). */
    val usesJsonRpc: Boolean get() = protoUsesJsonRpc(proto)

    fun isHeldByOther(agentId: String): Boolean {
        if (!requiresOccupy) return false
        val h = holder ?: return false
        return h.isNotBlank() && h != agentId
    }

    val hasUI: Boolean
        get() {
            val capSet = caps.map { it.lowercase() }.toSet()
            if ("ui" in capSet || "ui.start" in capSet) return true
            val names = ops.map { it.name }.toSet()
            return "ui" in names || "ui.start" in names
        }

    fun staleTimeoutMs(): Long = staleAfterMs(hb)

    private fun applyStateFields(msg: JsonObject) {
        if ("state" in msg && msg["state"] != null) {
            val busyArg = if ("busy" in msg) msg.bool("busy") else null
            val (canon, busyVal) = normalizeDeviceState(msg.str("state"), busyArg)
            state = canon
            busy = busyVal
        } else if ("busy" in msg) {
            busy = msg.bool("busy", false)
        }
    }

    fun applyAnnounce(msg: JsonObject, source: String = "udp") {
        msg.pickStr("protocol", "proto")?.takeIf { it.isNotBlank() }?.let { proto = it }
        type = msg.str("type") ?: type
        msg.pickStr("service", "svc")?.let { if (it.isNotBlank()) svc = it }
        name = msg.str("name") ?: name
        msg.pickStr("summary")?.trim()?.takeIf { it.isNotEmpty() }?.let { summary = it }
        msg.pickStr("hint")?.trim()?.takeIf { it.isNotEmpty() }?.let { hint = it }
        model = msg.str("model") ?: model
        msg.str("ip")?.let { if (it.isNotBlank() && !it.startsWith("127.")) ip = it }
        msg.str("ipv6")?.let { if (it.isNotBlank()) ipv6 = it.split("%", limit = 2)[0] }
        msg.int("port")?.let { port = it }
        msg.str("control")?.let { if (it.isNotBlank()) control = it }
        if (control.isBlank() && ip != null && port != null) control = "tcp://$ip:$port"
        if (control.isBlank() && ipv6 != null && port != null) control = "tcp://[$ipv6]:$port"
        val capsIn = capsOf(msg.pick("capabilities", "caps"))
        if (capsIn.isNotEmpty()) caps = capsIn
        msg.pick("security", "sec")?.let { sec = secSummary(it) }
        msg.pick("hb")?.let { el ->
            val v = (el as? JsonPrimitive)?.doubleOrNull
                ?: (el as? JsonPrimitive)?.contentOrNull?.toDoubleOrNull()
            if (v != null && v > 0) hb = v
        }
        lastSeen = System.currentTimeMillis()
        this.source = source
        if (source == "bonjour") bonjourAlive = true
        // Fresh discovery clears sticky TCP-unreachable (mirror desktop client).
        if (controlUnreachable) controlUnreachable = false
        applyStateFields(msg)
        event = msg.str("event") ?: event
        if ("holder" in msg) holder = msg.str("holder")
        if ("until" in msg) until = msg.long("until")
    }

    fun markUnreachable() {
        controlUnreachable = true
        state = "offline"
        event = "offline"
        busy = false
        holder = null
        until = null
    }

    /** Apply a 1.2 `event` notification (§8.5) without touching the hello snapshot. */
    fun applyEvent(msg: JsonObject) {
        applyStateFields(msg)
        msg.str("event")?.let { event = it }
        if ("holder" in msg) holder = msg.str("holder")
        if ("until" in msg) until = msg.long("until")
        lastSeen = System.currentTimeMillis()
    }

    fun applyHello(hello: JsonObject) {
        hello.pickStr("protocol", "proto")?.takeIf { it.isNotBlank() }?.let { proto = it }
        controlUnreachable = false
        this.hello = hello
        seenHello = true
        type = hello.str("type") ?: type
        hello.pickStr("service", "svc")?.let { if (it.isNotBlank()) svc = it }
        name = hello.str("name") ?: name
        hello.pickStr("summary")?.trim()?.takeIf { it.isNotEmpty() }?.let { summary = it }
        hello.pickStr("hint")?.trim()?.takeIf { it.isNotEmpty() }?.let { hint = it }
        val capsIn = capsOf(hello.pick("capabilities", "caps"))
        if (capsIn.isNotEmpty()) caps = capsIn
        val incoming = parseOps(hello.pick("operations", "ops"))
        if (incoming.isNotEmpty()) ops = incoming
        hello["security"]?.let {
            security = Security.from(it)
            sec = mapOf(
                "scope" to (security?.scope ?: "lan"),
                "auth" to (security?.auth ?: "none"),
                "occupancy" to (security?.occupancy ?: OCCUPANCY_EXCLUSIVE),
            )
        }
        hello.str("occupancy")?.let { raw ->
            val occ = normalizeOccupancy(raw)
            sec = sec + ("occupancy" to occ)
            security = security?.copy(occupancy = occ)
        }
        val eps = hello.arr("endpoints")
        if (eps != null) {
            endpoints = eps.mapNotNull { it as? JsonObject }
        }
        applyStateFields(hello)
        event = hello.str("event") ?: event
        if ("holder" in hello) holder = hello.str("holder")
        if ("until" in hello) until = hello.long("until")
        hello.str("control")?.let { if (it.isNotBlank()) control = it }
        hello.str("id")?.let { if (it.isNotBlank()) id = it }
    }

    fun publicDict(): JsonObject = buildJsonObject {
        put("id", JsonPrimitive(id))
        put("key", JsonPrimitive(rowKey))
        put("endpoint", JsonPrimitive(endpoint))
        put("effective_id", JsonPrimitive(effectiveId))
        put("twin", JsonPrimitive(twin))
        put("type", JsonPrimitive(type))
        put("svc", JsonPrimitive(svc))
        put("service", JsonPrimitive(svc))
        put("name", JsonPrimitive(displayName))
        put("summary", JsonPrimitive(summary))
        put("hint", JsonPrimitive(hint))
        put("model", JsonPrimitive(model))
        ip?.let { put("ip", JsonPrimitive(it)) }
        ipv6?.let { put("ipv6", JsonPrimitive(it)) }
        port?.let { put("port", JsonPrimitive(it)) }
        put("control", JsonPrimitive(control))
        put("caps", buildJsonArray { caps.forEach { add(JsonPrimitive(it)) } })
        put("capabilities", buildJsonArray { caps.forEach { add(JsonPrimitive(it)) } })
        put(
            "sec",
            buildJsonObject {
                put("scope", JsonPrimitive(sec["scope"] ?: "lan"))
                put("auth", JsonPrimitive(sec["auth"] ?: "none"))
                put("occupancy", JsonPrimitive(occupancy))
            },
        )
        put("occupancy", JsonPrimitive(occupancy))
        put("state", JsonPrimitive(state))
        put("event", JsonPrimitive(event))
        put("busy", JsonPrimitive(busy))
        holder?.let { put("holder", JsonPrimitive(it)) }
        until?.let { put("until", JsonPrimitive(it)) }
        hb?.let { put("hb", JsonPrimitive(it)) }
        put("protocol", JsonPrimitive(proto))
        put("source", JsonPrimitive(source))
        put("ops", buildJsonArray { ops.forEach { add(it.toPublic()) } })
        put("operations", buildJsonArray { ops.forEach { add(it.toPublic()) } })
        security?.let { put("security", it.toPublic()) }
        put("endpoints", buildJsonArray { endpoints.forEach { add(it) } })
        put("seen_hello", JsonPrimitive(seenHello))
        put("has_ui", JsonPrimitive(hasUI))
        put("requires_occupy", JsonPrimitive(requiresOccupy))
        put("uses_jsonrpc", JsonPrimitive(usesJsonRpc))
    }
}

class DeviceCatalog {
    /**
     * 目录内按 (id, control) 行键存储：`id@host:port`。
     * 两台物理设备共用一个 id（发布侧配置错误）或一台设备经多个 control
     * 端点可达时，各自占一行。纯 id 查询仍然可用：唯一行直接命中，
     * 孪生时按确定规则选最优行（对齐桌面端 DeviceCatalog 语义）。
     */
    private val devices = linkedMapOf<String, Device>()

    fun upsertAnnounce(msg: JsonObject, source: String = "udp"): Device {
        val id = msg.str("id") ?: error("missing id")
        val control = announceControl(msg)
        var key = rowKey(id, control)
        var device = devices[key]
        if (device == null && control.isNotBlank()) {
            // 地址首次出现：把此前只有裸 id 键的条目迁移到行键上。
            device = devices.remove(id)
        }
        if (device == null && control.isBlank()) {
            // 无地址 announce：该 id 恰好只有一行时复用那一行。
            val twins = devices.values.filter { it.id == id }
            if (twins.size == 1) {
                device = twins[0]
                key = device.rowKey.ifBlank { id }
            }
        }
        val target = device ?: Device(id)
        devices[key] = target
        target.applyAnnounce(msg, source)
        return target
    }

    /**
     * 按行键 / (id, control) / 纯 id 删行。
     * 纯 id 会删掉该 id 的全部孪生行，同时清理 device.id 曾被改写为
     * 该值的旧条目（对齐桌面端 remove 语义）。
     */
    fun remove(idOrKey: String): Device? {
        val ident = idOrKey.trim()
        if (ident.isEmpty()) return null
        val (deviceId, control) = splitRowKey(ident)
        var removed = devices.remove(ident)
        for ((key, device) in devices.toList()) {
            if (device.id == deviceId && (control.isBlank() || device.control == control)) {
                removed = devices.remove(key) ?: removed
            }
        }
        return removed
    }

    /**
     * 按行键、纯 id 或 `id@host:port` 串解析行。
     * 孪生共用 id 时取最优行：非回环 control > 已握手且非不可达 > online > 最近 sighting。
     */
    fun get(idOrKey: String): Device? {
        val ident = idOrKey.trim()
        if (ident.isEmpty()) return null
        devices[ident]?.let { return it }
        val (deviceId, control) = splitRowKey(ident)
        if (control.isNotBlank()) {
            devices.values.firstOrNull { it.id == deviceId && it.control == control }
                ?.let { return it }
        }
        val matches = devices.values.filter { it.id == deviceId }
        if (matches.size == 1) return matches[0]
        if (matches.isEmpty()) return null
        return matches.sortedWith(
            compareBy(
                { if ("127.0.0.1" in it.control || it.control.startsWith("tcp://[::1]")) 1 else 0 },
                { if (it.seenHello && !it.controlUnreachable) 0 else 1 },
                { if (it.state == "online") 0 else 1 },
                { -it.lastSeen },
            ),
        ).first()
    }

    /**
     * Drop devices that haven't been seen for their heartbeat window.
     * UDP uses each announce's `hb` (§4.8). Bonjour-only uses a longer fallback.
     */
    fun pruneStale(
        timeoutMs: Long? = null,
        bonjourTimeoutMs: Long = BONJOUR_STALE_AFTER_MS,
    ): List<Device> {
        val now = System.currentTimeMillis()
        val dropped = devices.entries.filter { (_, device) ->
            val threshold = when {
                device.source == "bonjour" -> bonjourTimeoutMs
                timeoutMs != null -> timeoutMs
                else -> device.staleTimeoutMs()
            }
            now - device.lastSeen > threshold
        }
        dropped.forEach { devices.remove(it.key) }
        return dropped.map { it.value }
    }

    /** mDNS said the service left. Drop if it had no recent UDP announce. */
    fun bonjourGone(keyOrId: String): Device? {
        val (deviceId, control) = splitRowKey(keyOrId)
        var targetKey: String? = null
        for ((key, device) in devices) {
            if (key == keyOrId ||
                (device.id == deviceId && control.isNotBlank() && device.control == control)
            ) {
                targetKey = key
                break
            }
        }
        if (targetKey == null) {
            // 旧调用方只传纯 id：仅处理 source 为 bonjour 的行。
            for ((key, device) in devices) {
                if (device.id == keyOrId && device.source == "bonjour") {
                    targetKey = key
                    break
                }
            }
        }
        val key = targetKey ?: return null
        val device = devices[key] ?: return null
        device.bonjourAlive = false
        if (device.source == "bonjour" || System.currentTimeMillis() - device.lastSeen > device.staleTimeoutMs()) {
            return devices.remove(key)
        }
        return null
    }

    fun list(): List<Device> {
        val sorted = devices.values.sortedWith(
            compareBy({ it.type }, { it.name }, { it.id }, { it.control }),
        )
        val counts = sorted.groupingBy { it.id }.eachCount()
        sorted.forEach { it.twin = (counts[it.id] ?: 0) > 1 }
        return sorted
    }

    fun publicList(): List<JsonObject> = list().map { it.publicDict() }
}

private fun capsOf(raw: kotlinx.serialization.json.JsonElement?): List<String> = when (raw) {
    is JsonArray -> raw.mapNotNull { it.jsonPrimitive.contentOrNull }.filter { it.isNotBlank() }
    is JsonPrimitive -> raw.content.split(",").map { it.trim() }.filter { it.isNotEmpty() }
    else -> emptyList()
}

private fun secSummary(raw: kotlinx.serialization.json.JsonElement): Map<String, String> = when (raw) {
    is JsonObject -> mapOf(
        "scope" to (raw.str("scope") ?: "lan"),
        "auth" to (raw.str("auth") ?: "none"),
        "occupancy" to normalizeOccupancy(raw.str("occupancy")),
    )
    is JsonPrimitive -> {
        val parts = raw.content.split(",").map { it.trim() }
        when {
            parts.size >= 3 -> mapOf(
                "scope" to parts[0].ifBlank { "lan" },
                "auth" to parts[1].ifBlank { "none" },
                "occupancy" to normalizeOccupancy(parts[2]),
            )
            parts.size == 2 -> mapOf(
                "scope" to parts[0].ifBlank { "lan" },
                "auth" to parts[1].ifBlank { "none" },
                "occupancy" to OCCUPANCY_EXCLUSIVE,
            )
            else -> mapOf(
                "scope" to "lan",
                "auth" to "none",
                "occupancy" to OCCUPANCY_EXCLUSIVE,
            )
        }
    }
    else -> mapOf(
        "scope" to "lan",
        "auth" to "none",
        "occupancy" to OCCUPANCY_EXCLUSIVE,
    )
}
