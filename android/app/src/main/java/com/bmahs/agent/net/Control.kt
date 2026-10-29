package com.bmahs.agent.net

import android.util.Log
import com.bmahs.agent.data.TokenStore
import com.bmahs.agent.protocol.DEFAULT_LEASE_SEC
import com.bmahs.agent.protocol.Device
import com.bmahs.agent.protocol.JSON
import com.bmahs.agent.protocol.JSONRPC
import com.bmahs.agent.protocol.MAX_TCP_BYTES
import com.bmahs.agent.protocol.READONLY_ACTIONS
import com.bmahs.agent.protocol.bmahsCodeForJsonRpc
import com.bmahs.agent.protocol.bmahsErrorRetryable
import com.bmahs.agent.protocol.clampOccupyTtl
import com.bmahs.agent.protocol.jsonStatus
import com.bmahs.agent.protocol.jsonOf
import com.bmahs.agent.protocol.parseControlUri
import com.bmahs.agent.protocol.parseJsonObject
import com.bmahs.agent.protocol.splitRowKey
import com.bmahs.agent.protocol.str
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.net.InetSocketAddress
import java.net.Socket

class ControlError(message: String, val payload: JsonObject? = null) : RuntimeException(message)

fun isTransportError(exc: Throwable): Boolean {
    if (exc is ControlError) {
        val text = exc.message.orEmpty().lowercase()
        return "connect failed" in text ||
            "connection reset" in text ||
            "timed out" in text ||
            "timeout waiting" in text ||
            "first line was not hello" in text ||
            "not connected" in text
    }
    return exc is java.io.IOException
}

class DeviceSession(
    var device: Device,
    private val agentId: String,
    private val tokens: TokenStore,
    var maxOccupyTtl: Int = DEFAULT_LEASE_SEC,
) {
    private val mutex = Mutex()
    private var socket: Socket? = null
    private var input: BufferedInputStream? = null
    private var output: BufferedOutputStream? = null
    private var token: String? = tokens.load(agentId, device.rowKey) ?: tokens.load(agentId, device.id)
    // Envelope detected from the last successful hello: JSON-RPC 2.0 or legacy.
    private var jsonRpc: Boolean? = device.usesJsonRpc.takeIf { it }
    private var reqId = 0

    val occupied: Boolean get() = token != null
    val occupyToken: String? get() = token
    val usesJsonRpc: Boolean get() = jsonRpc ?: device.usesJsonRpc

    private fun nextId(): Int {
        reqId += 1
        return reqId
    }

    fun reloadToken(): String? {
        val stored = tokens.load(agentId, device.rowKey) ?: tokens.load(agentId, device.id)
        if (!stored.isNullOrBlank()) token = stored
        return token
    }

    private fun rememberToken(value: String?) {
        token = value?.takeIf { it.isNotBlank() }
        tokens.save(agentId, device.rowKey, token)
    }

    suspend fun connect(): JsonObject = mutex.withLock { connectLocked() }

    private fun socketAlive(): Boolean {
        val sock = socket ?: return false
        return !sock.isClosed && sock.isConnected
    }

    private suspend fun connectLocked(): JsonObject {
        if (socketAlive()) return device.hello ?: JsonObject(emptyMap())
        if (socket != null) closeLocked()
        val control = device.control
        if (control.isBlank()) throw ControlError("device has no control uri")
        val (host, port) = parseControlUri(control)
        try {
            open(host, port)
        } catch (exc: Exception) {
            val alt = altControl()
            if (alt == null) {
                lost(exc)
            }
            val (h2, p2) = parseControlUri(alt)
            try {
                open(h2, p2)
            } catch (exc2: Exception) {
                lost(exc2)
            }
        }
        Log.i(TAG, "connected ${device.id} $control")
        val hello = try {
            readObjLocked()
        } catch (exc: ControlError) {
            throw exc
        } catch (exc: Exception) {
            lost(exc)
        }
        val parsed = parseHello(hello)
        if (parsed == null) {
            closeLocked()
            device.markUnreachable()
            throw ControlError("first line was not hello", hello)
        }
        val (cleaned, isRpc) = parsed
        jsonRpc = isRpc
        device.applyHello(cleaned)
        return cleaned
    }

    /** Parse the first line into `(normalized hello, usesJsonRpc)`, or null if not hello. */
    private fun parseHello(first: JsonObject): Pair<JsonObject, Boolean>? {
        if (first.str("jsonrpc") == JSONRPC) {
            if (first.str("method") != "hello") return null
            val params = first["params"] as? JsonObject ?: JsonObject(emptyMap())
            val cleaned = JsonObject(params.filterKeys { it != "token" })
            val body = buildJsonObject {
                put("ok", JsonPrimitive(true))
                put("action", JsonPrimitive("hello"))
                for ((k, v) in cleaned) put(k, v)
            }
            return body to true
        }
        if (first.str("action") == "hello") {
            return JsonObject(first.filterKeys { it != "token" }) to false
        }
        return null
    }

    private fun lost(exc: Exception): Nothing {
        device.markUnreachable()
        closeLocked()
        throw ControlError("connect failed: ${exc.message}")
    }

    private fun altControl(): String? {
        val d = device
        if (d.ipv6 != null && d.port != null && d.ip != null) {
            return if (!d.control.startsWith("tcp://[")) "tcp://[${d.ipv6}]:${d.port}" else "tcp://${d.ip}:${d.port}"
        }
        return null
    }

    private suspend fun open(host: String, port: Int) = withContext(Dispatchers.IO) {
        val sock = Socket()
        sock.tcpNoDelay = true
        sock.soTimeout = 8_000
        sock.connect(InetSocketAddress(host, port), 4_000)
        socket = sock
        input = BufferedInputStream(sock.getInputStream())
        output = BufferedOutputStream(sock.getOutputStream())
    }

    suspend fun close() = mutex.withLock { closeLocked() }

    private fun closeLocked() {
        try {
            socket?.close()
        } catch (_: Exception) {
        }
        socket = null
        input = null
        output = null
        // Keep occupy token: reconnect / release still need it after a dropped TCP.
    }

    suspend fun call(
        action: String,
        args: Map<String, kotlinx.serialization.json.JsonElement> = emptyMap(),
        timeoutMs: Long = 8_000,
    ): JsonObject =
        mutex.withLock {
            if (!socketAlive()) {
                closeLocked()
                connectLocked()
            }
            val sentToken = token
            val sendToken = sentToken != null && action !in READONLY_ACTIONS && device.requiresOccupy
            try {
                val reply = if (usesJsonRpc) {
                    callJsonRpcLocked(action, args, sentToken, timeoutMs)
                } else {
                    callLegacyLocked(action, args, if (sendToken) sentToken else null, timeoutMs)
                }
                Log.i(TAG, "recv ${device.id} action=$action ok=${reply["ok"]} code=${reply.str("code")}")
                val newToken = reply.str("token")
                val ok = reply["ok"]?.jsonPrimitive?.booleanOrNull == true
                if (!newToken.isNullOrBlank() && action !in READONLY_ACTIONS) rememberToken(newToken)
                if (action == "release" && ok) rememberToken(null)
                // Only drop a local token when the device rejected the token we actually sent.
                if (!ok && reply.str("code") == "unauthorized" && sentToken != null) rememberToken(null)
                reply
            } catch (exc: ControlError) {
                throw exc
            } catch (exc: Exception) {
                lost(exc)
            }
        }

    private suspend fun callLegacyLocked(
        action: String,
        args: Map<String, kotlinx.serialization.json.JsonElement>,
        token: String?,
        timeoutMs: Long,
    ): JsonObject {
        val payload = buildJsonObject {
            put("action", JsonPrimitive(action))
            put("agent", JsonPrimitive(agentId))
            for ((k, v) in args) {
                if (k in setOf("action", "agent", "token")) continue
                put(k, v)
            }
            if (token != null) put("token", JsonPrimitive(token))
        }
        writeObjLocked(payload)
        return readObjLocked(timeoutMs)
    }

    private suspend fun callJsonRpcLocked(
        action: String,
        args: Map<String, kotlinx.serialization.json.JsonElement>,
        token: String?,
        timeoutMs: Long,
    ): JsonObject {
        val params = buildJsonObject {
            put("agent", JsonPrimitive(agentId))
            for ((k, v) in args) {
                if (k in setOf("action", "agent", "token")) continue
                put(k, v)
            }
            if (token != null && action !in READONLY_ACTIONS && device.requiresOccupy) {
                put("token", JsonPrimitive(token))
            }
        }
        val id = nextId()
        val payload = buildJsonObject {
            put("jsonrpc", JsonPrimitive(JSONRPC))
            put("id", JsonPrimitive(id))
            put("method", JsonPrimitive(action))
            put("params", params)
        }
        writeObjLocked(payload)
        val message = readReplyLocked(id, timeoutMs)
        val error = message["error"]
        return if (error != null && error !is kotlinx.serialization.json.JsonNull) {
            jsonRpcErrorBody(action, error)
        } else {
            jsonRpcResultBody(action, message["result"])
        }
    }

    /** Read until the response matching [id]; apply notifications in between (§8.5). */
    private suspend fun readReplyLocked(id: Int, timeoutMs: Long): JsonObject {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (true) {
            val remaining = deadline - System.currentTimeMillis()
            if (remaining <= 0) failRead("timeout waiting for device reply")
            val message = readObjLocked(remaining.coerceAtLeast(1_000))
            val method = message.str("method")
            if (message.str("jsonrpc") == JSONRPC && "id" !in message && method != null) {
                applyNotification(method, message)
                continue
            }
            val msgId = message["id"]?.jsonPrimitive?.intOrNull
                ?: message["id"]?.jsonPrimitive?.contentOrNull?.toIntOrNull()
            if (msgId == id) return message
            Log.d(TAG, "ignore out-of-band message on ${device.id}: $message")
        }
    }

    private fun applyNotification(method: String, message: JsonObject) {
        val params = message["params"] as? JsonObject ?: JsonObject(emptyMap())
        when (method) {
            "hello" -> parseHello(message)?.let { (body, isRpc) ->
                jsonRpc = isRpc
                device.applyHello(body)
            }
            "event" -> device.applyEvent(params)
            else -> Log.d(TAG, "ignore unknown notification method=$method from ${device.id}")
        }
    }

    private fun jsonRpcResultBody(action: String, result: kotlinx.serialization.json.JsonElement?): JsonObject {
        val obj = result as? JsonObject
            ?: return jsonOf(
                "ok" to false,
                "action" to action,
                "code" to "internal-error",
                "error" to "result must be an object",
                "retryable" to false,
            )
        return buildJsonObject {
            put("ok", JsonPrimitive(true))
            put("action", JsonPrimitive(action))
            for ((k, v) in obj) put(k, v)
        }
    }

    private fun jsonRpcErrorBody(action: String, error: kotlinx.serialization.json.JsonElement): JsonObject {
        val err = error as? JsonObject
            ?: return jsonOf(
                "ok" to false,
                "action" to action,
                "code" to "internal-error",
                "error" to error.toString(),
                "retryable" to false,
            )
        val data = err["data"] as? JsonObject ?: JsonObject(emptyMap())
        val rawCode = err["code"]?.jsonPrimitive?.intOrNull
        val bmahsCode = data.str("bmahs_code") ?: rawCode?.let { bmahsCodeForJsonRpc(it) } ?: "internal-error"
        val retryable = data["retryable"]?.jsonPrimitive?.booleanOrNull ?: bmahsErrorRetryable(bmahsCode)
        return buildJsonObject {
            put("ok", JsonPrimitive(false))
            put("action", JsonPrimitive(action))
            put("code", JsonPrimitive(bmahsCode))
            put("error", JsonPrimitive(err.str("message") ?: bmahsCode))
            put("retryable", JsonPrimitive(retryable))
            if (rawCode != null) put("jsonrpc_code", JsonPrimitive(rawCode))
            for ((k, v) in data) {
                if (k in setOf("bmahs_code", "retryable")) continue
                put(k, v)
            }
        }
    }

    suspend fun occupy(
        ttl: Int = DEFAULT_LEASE_SEC,
        retries: Int = 2,
        timeoutMs: Long = 30_000,
    ): JsonObject {
        val lease = clampOccupyTtl(ttl, maxOccupyTtl)
        val args = mapOf("ttl" to JsonPrimitive(lease))
        for (attempt in 0..retries) {
            try {
                val reply = call("occupy", args, timeoutMs)
                val ok = reply["ok"]?.jsonPrimitive?.booleanOrNull == true
                if (
                    !ok &&
                    reply.str("code") == "unauthorized" &&
                    (reply.str("holder") == agentId || device.holder == agentId) &&
                    attempt < retries
                ) {
                    Log.i(TAG, "occupy unauthorized same-holder, retry ${attempt + 1}/$retries")
                    delay(300L * (attempt + 1))
                    continue
                }
                return reply
            } catch (exc: Exception) {
                if (!isTransportError(exc) || attempt >= retries) throw exc
                Log.i(TAG, "occupy retry ${attempt + 1}/$retries after: $exc")
                delay(300L * (attempt + 1))
            }
        }
        throw ControlError("occupy failed after retries")
    }

    suspend fun release(): JsonObject? {
        reloadToken()
        if (token == null) return null
        return try {
            call("release")
        } catch (exc: Exception) {
            Log.d(TAG, "release failed: $exc")
            null
        } finally {
            rememberToken(null)
        }
    }

    private suspend fun writeObjLocked(obj: JsonObject) = withContext(Dispatchers.IO) {
        val line = JSON.encodeToString(JsonObject.serializer(), obj) + "\n"
        val out = output ?: throw ControlError("not connected")
        try {
            out.write(line.toByteArray(Charsets.UTF_8))
            out.flush()
        } catch (exc: Exception) {
            lost(exc)
        }
    }

    private suspend fun readObjLocked(timeoutMs: Long = 8_000): JsonObject = withContext(Dispatchers.IO) {
        val chunks = mutableListOf<String>()
        var total = 0
        val wait = timeoutMs.coerceAtLeast(1_000)
        val deadline = System.currentTimeMillis() + wait
        socket?.soTimeout = wait.toInt().coerceAtMost(Int.MAX_VALUE)
        while (true) {
            val remaining = deadline - System.currentTimeMillis()
            if (remaining <= 0) failRead("timeout waiting for device reply")
            socket?.soTimeout = remaining.toInt().coerceAtLeast(1)
            val raw = readLineLocked()
            if (raw == null) {
                failRead("device sent non-json", chunks.joinToString("\n").take(160))
            }
            total += raw!!.size
            if (total > MAX_TCP_BYTES) failRead("device reply too large")
            val piece = raw.toString(Charsets.UTF_8).trimEnd('\r', '\n')
            if (piece.isNotBlank()) chunks += piece
            val joined = chunks.joinToString("\n")
            when (jsonStatus(joined)) {
                "empty", "incomplete" -> continue
                "ok" -> {
                    val data = parseJsonObject(joined) ?: failRead("device sent non-json", joined)
                    return@withContext data
                }
                else -> failRead("device sent non-json", joined)
            }
        }
        error("unreachable")
    }

    private fun readLineLocked(): ByteArray? {
        val inp = input ?: throw ControlError("not connected")
        val buf = java.io.ByteArrayOutputStream()
        while (true) {
            val b = inp.read()
            if (b < 0) {
                return if (buf.size() == 0) null else buf.toByteArray()
            }
            buf.write(b)
            if (b == '\n'.code) return buf.toByteArray()
            if (buf.size() > MAX_TCP_BYTES) throw ControlError("device line too long")
        }
    }

    private fun failRead(message: String, preview: String = ""): Nothing {
        if (preview.isNotBlank()) Log.w(TAG, "non-json from ${device.id}: ${preview.take(160)}")
        closeLocked()
        device.markUnreachable()
        throw ControlError(message)
    }

    companion object {
        private const val TAG = "bmahs.control"
    }
}

class SessionPool(
    var agentId: String,
    private val tokens: TokenStore,
    var maxOccupyTtl: Int = DEFAULT_LEASE_SEC,
) {
    /** 按 (id, control) 行键存会话；同 id 的孪生设备各自持有连接与令牌。 */
    private val sessions = linkedMapOf<String, DeviceSession>()

    fun sessionFor(device: Device): DeviceSession {
        val key = device.rowKey.ifBlank { device.id }
        val existing = sessions[key]
        if (existing != null) {
            existing.device = device
            existing.maxOccupyTtl = maxOccupyTtl
            return existing
        }
        val session = DeviceSession(device, agentId, tokens, maxOccupyTtl = maxOccupyTtl)
        sessions[key] = session
        return session
    }

    /** 按行键解析会话；传纯 id 时仅在无歧义（唯一同 id 会话）时返回。 */
    fun get(identifier: String): DeviceSession? {
        val ident = identifier.trim()
        if (ident.isEmpty()) return null
        sessions[ident]?.let { return it }
        val deviceId = splitRowKey(ident).first
        val matches = sessions.entries.filter { splitRowKey(it.key).first == deviceId }
        return matches.singleOrNull()?.value
    }

    /** Reconnect + read hello so catalog ops/state match the device (PC scan ping). */
    suspend fun pingDevices(devices: List<Device>, concurrency: Int = 8) {
        val targets = devices.filter { it.control.isNotBlank() }
        if (targets.isEmpty()) return
        coroutineScope {
            val sem = Semaphore(concurrency)
            targets.map { device ->
                async {
                    sem.withPermit {
                        val session = sessionFor(device)
                        try {
                            session.close()
                            session.connect()
                        } catch (exc: Exception) {
                            device.markUnreachable()
                            Log.i("bmahs.control", "ping unreachable ${device.id}: $exc")
                        }
                    }
                }
            }.awaitAll()
        }
    }

    suspend fun releaseAll() {
        for (session in sessions.values.toList()) {
            try {
                session.release()
            } catch (_: Exception) {
            }
            session.close()
        }
        sessions.clear()
    }

    /** 按行键精确删；传纯 id 时回退删除该 id 的全部会话（对齐桌面端 drop）。 */
    suspend fun drop(identifier: String) {
        val ident = identifier.trim()
        val exact = sessions.remove(ident)
        if (exact != null) {
            try {
                exact.release()
            } catch (_: Exception) {
            }
            exact.close()
            return
        }
        val deviceId = splitRowKey(ident).first
        val dropped = sessions.keys.filter { splitRowKey(it).first == deviceId }
        for (key in dropped) {
            val session = sessions.remove(key) ?: continue
            try {
                session.release()
            } catch (_: Exception) {
            }
            session.close()
        }
    }
}
