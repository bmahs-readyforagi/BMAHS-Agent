package com.bmahs.agent.agent

import android.util.Log
import com.bmahs.agent.data.LlmConfig
import com.bmahs.agent.protocol.JSON
import com.bmahs.agent.protocol.parseJsonObject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.job
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit

private const val TAG = "bmahs.agent.llm"
private const val MAX_TODO_ARGS_CHARS = 1200

class LlmError(message: String) : RuntimeException(message)

private val MEDIA = "application/json; charset=utf-8".toMediaType()

class LlmClient(
    var config: LlmConfig,
    private val http: OkHttpClient = defaultClient(),
) {
    private fun url(path: String) = config.baseUrl.trimEnd('/') + path

    private fun headers(builder: Request.Builder): Request.Builder {
        builder.addHeader("Content-Type", "application/json")
        if (config.apiKey.isNotBlank()) {
            builder.addHeader("Authorization", "Bearer ${config.apiKey}")
        }
        return builder
    }

    suspend fun listModels(): List<String> = withContext(Dispatchers.IO) {
        val names = mutableListOf<String>()
        var origin = config.baseUrl.trimEnd('/')
        if (origin.endsWith("/v1")) origin = origin.dropLast(3)
        runCatching {
            val req = Request.Builder().url("$origin/api/tags").get().build()
            http.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val body = resp.body?.string().orEmpty()
                    val obj = parseJsonObject(body)
                    obj?.get("models")?.jsonArray?.forEach { item ->
                        val name = (item as? JsonObject)?.get("name")?.jsonPrimitive?.contentOrNull
                        if (!name.isNullOrBlank()) names += name
                    }
                }
            }
        }
        runCatching {
            val req = headers(Request.Builder().url(url("/models"))).get().build()
            http.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    val body = resp.body?.string().orEmpty()
                    val obj = parseJsonObject(body)
                    obj?.get("data")?.jsonArray?.forEach { item ->
                        val id = (item as? JsonObject)?.get("id")?.jsonPrimitive?.contentOrNull
                        if (!id.isNullOrBlank() && id !in names) names += id
                    }
                }
            }
        }
        names
    }

    fun chatStream(messages: List<JsonObject>, tools: JsonArray?): Flow<JsonObject> = flow {
        if (config.model.isBlank()) {
            emit(jsonErr("未配置模型。请在设置中填写模型名。"))
            return@flow
        }
        val body = buildJsonObject {
            put("model", JsonPrimitive(config.model))
            put("messages", JsonArray(messages))
            put("temperature", JsonPrimitive(config.temperature))
            put("max_tokens", JsonPrimitive(config.maxTokens))
            put("stream", JsonPrimitive(true))
            if (tools != null) {
                put("tools", tools)
            }
        }
        Log.i(TAG, "chat_stream model=${config.model} messages=${messages.size}")
        val req = headers(Request.Builder().url(url("/chat/completions")))
            .post(JSON.encodeToString(JsonObject.serializer(), body).toRequestBody(MEDIA))
            .build()
        val call = http.newCall(req)
        currentCoroutineContext().job.invokeOnCompletion { call.cancel() }
        try {
            call.execute().use { resp ->
                currentCoroutineContext().ensureActive()
                if (!resp.isSuccessful) {
                    val text = resp.body?.string().orEmpty().take(400)
                    emit(jsonErr("模型接口错误 ${resp.code}: $text"))
                    return@use
                }
                val source = resp.body?.source() ?: run {
                    emit(jsonErr("${config.label()} 没有返回内容"))
                    return@use
                }
                val toolAcc = linkedMapOf<Int, MutableMap<String, Any>>()
                var produced = false
                while (!source.exhausted()) {
                    currentCoroutineContext().ensureActive()
                    val line = source.readUtf8Line() ?: break
                    if (line.isBlank() || line.startsWith(":")) continue
                    if (!line.startsWith("data:")) continue
                    val payload = line.removePrefix("data:").trim()
                    if (payload == "[DONE]") break
                    val chunk = parseJsonObject(payload) ?: continue
                    val choice = (chunk["choices"] as? JsonArray)?.firstOrNull() as? JsonObject ?: continue
                    val delta = choice["delta"] as? JsonObject ?: JsonObject(emptyMap())
                    delta["content"]?.jsonPrimitive?.contentOrNull?.let { text ->
                        if (text.isNotEmpty()) {
                            produced = true
                            emit(buildJsonObject {
                                put("type", JsonPrimitive("text"))
                                put("text", JsonPrimitive(text))
                            })
                        }
                    }
                    (delta["tool_calls"] as? JsonArray)?.forEach { tcEl ->
                        val tc = tcEl as? JsonObject ?: return@forEach
                        val idx = tc["index"]?.jsonPrimitive?.content?.toIntOrNull() ?: 0
                        val slot = toolAcc.getOrPut(idx) {
                            mutableMapOf("id" to "", "name" to "", "arguments" to "")
                        }
                        tc["id"]?.jsonPrimitive?.contentOrNull?.let { slot["id"] = it }
                        val fn = tc["function"] as? JsonObject
                        fn?.get("name")?.jsonPrimitive?.contentOrNull?.let { slot["name"] = (slot["name"] as String) + it }
                        fn?.get("arguments")?.jsonPrimitive?.contentOrNull?.let { chunk ->
                            val cur = slot["arguments"] as String
                            val toolName = slot["name"] as String
                            slot["arguments"] = when {
                                toolName == "bmahs_todo" && cur.length >= MAX_TODO_ARGS_CHARS -> cur
                                toolName == "bmahs_todo" && cur.length + chunk.length > MAX_TODO_ARGS_CHARS ->
                                    cur + chunk.take((MAX_TODO_ARGS_CHARS - cur.length).coerceAtLeast(0))
                                else -> cur + chunk
                            }
                        }
                    }
                }
                if (toolAcc.isNotEmpty()) {
                    produced = true
                    val calls = buildJsonArray {
                        toolAcc.toSortedMap().values.forEach { slot ->
                            add(
                                buildJsonObject {
                                    put("id", JsonPrimitive(slot["id"] as String))
                                    put("type", JsonPrimitive("function"))
                                    put(
                                        "function",
                                        buildJsonObject {
                                            put("name", JsonPrimitive(slot["name"] as String))
                                            put("arguments", JsonPrimitive(slot["arguments"] as String))
                                        },
                                    )
                                },
                            )
                        }
                    }
                    emit(buildJsonObject {
                        put("type", JsonPrimitive("tool_calls"))
                        put("tool_calls", calls)
                    })
                }
                if (!produced) {
                    emit(jsonErr("${config.label()} 没有返回内容"))
                }
            }
        } catch (exc: kotlinx.coroutines.CancellationException) {
            throw exc
        } catch (exc: Exception) {
            currentCoroutineContext().ensureActive()
            Log.w(TAG, "chat_stream connect failed model=${config.model} url=${config.baseUrl} err=$exc")
            emit(jsonErr("无法连接 ${config.label()}（${config.baseUrl}）：${exc.explain()}"))
        }
    }.flowOn(Dispatchers.IO)

    companion object {
        private const val TAG = "bmahs.agent"
        fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(120, TimeUnit.SECONDS)
            .writeTimeout(60, TimeUnit.SECONDS)
            .build()
    }
}

class FailoverLlmClient(configs: List<LlmConfig>) {
    private val clients = configs.map { LlmClient(it) }.ifEmpty { listOf(LlmClient(LlmConfig())) }
    var config: LlmConfig = clients.first().config
        private set

    suspend fun listModels(): List<String> = clients.first().listModels()

    fun chatStream(messages: List<JsonObject>, tools: JsonArray?): Flow<JsonObject> = flow {
        val started = System.currentTimeMillis()
        val outcome = runClients(messages, tools) { event -> emit(event) }
        if (outcome.succeeded) {
            val ms = System.currentTimeMillis() - started
            Log.i(TAG, "llm_round result=ok ms=$ms")
        } else {
            val err = outcome.lastError ?: exhaustedFallback(clients)
            emit(err)
            val ms = System.currentTimeMillis() - started
            Log.i(TAG, "llm_round result=fail reason=${errorReason(err)} ms=$ms")
        }
    }

    private data class RoundOutcome(val succeeded: Boolean, val lastError: JsonObject?)

    private data class Pass(val succeeded: Boolean, val error: JsonObject?)

    /**
     * 按列表从上到下调用。当前模型连得上时不改用下一项。
     * 同一模型先重试一次，只有连不上、超时或 5xx 才切换。
     */
    private suspend fun runClients(
        messages: List<JsonObject>,
        tools: JsonArray?,
        emitEvent: suspend (JsonObject) -> Unit,
    ): RoundOutcome {
        var lastError: JsonObject? = null
        for ((index, client) in clients.withIndex()) {
            currentCoroutineContext().ensureActive()
            Log.i(TAG, "llm try index=$index model=${client.config.model} url=${client.config.baseUrl}")
            var switched = false
            for (tryNo in 1..2) {
                currentCoroutineContext().ensureActive()
                val pass = consume(client, messages, tools, emitEvent)
                if (pass.succeeded) return RoundOutcome(true, null)
                lastError = pass.error ?: lastError
                val reason = errorReason(lastError)
                Log.i(TAG, "llm fail index=$index try=$tryNo model=${client.config.model} reason=$reason")
                val retrySame = tryNo == 1 && (shouldFailOver(reason) || reason == "empty" || reason == "cancel")
                if (retrySame) {
                    if (isNetworkHint(reason)) {
                        emitEvent(
                            buildJsonObject {
                                put("type", JsonPrimitive("failover"))
                                put("message", JsonPrimitive("${client.config.label()} 连接不稳，正在重试…"))
                            },
                        )
                    }
                    kotlinx.coroutines.delay(300)
                    continue
                }
                if (!shouldFailOver(reason)) {
                    return RoundOutcome(false, lastError)
                }
                switched = index + 1 < clients.size
            }
            if (switched && index + 1 < clients.size) {
                val next = clients[index + 1]
                val why = shortWhy(lastError)
                val hint = if (why.isEmpty()) {
                    "改用 ${next.config.label()}"
                } else {
                    "${client.config.label()} 连不上（$why），改用 ${next.config.label()}"
                }
                emitEvent(
                    buildJsonObject {
                        put("type", JsonPrimitive("failover"))
                        put("model", JsonPrimitive(next.config.model))
                        put("message", JsonPrimitive(hint))
                    },
                )
            }
        }
        return RoundOutcome(false, lastError)
    }

    private suspend fun consume(
        client: LlmClient,
        messages: List<JsonObject>,
        tools: JsonArray?,
        emitEvent: suspend (JsonObject) -> Unit,
    ): Pass {
        var produced = false
        var error: JsonObject? = null
        client.chatStream(messages, tools).collect { event ->
            if (event["type"]?.jsonPrimitive?.contentOrNull == "error" && !produced) {
                error = event
                return@collect
            }
            produced = true
            config = client.config
            emitEvent(event)
        }
        return if (produced) Pass(true, null) else Pass(false, error)
    }

    companion object {
        private const val TAG = "bmahs.agent"
    }
}

private fun exhaustedFallback(clients: List<LlmClient>): JsonObject {
    val hasModel = clients.any { it.config.model.isNotBlank() }
    return if (hasModel) {
        jsonErr("模型调用失败，请稍后重试")
    } else {
        jsonErr("未配置模型。请在设置中添加模型。")
    }
}

internal fun isRecoverable(error: JsonObject?): Boolean {
    val msg = error?.get("message")?.jsonPrimitive?.contentOrNull.orEmpty()
    if (msg.isEmpty()) return false
    if ("未配置模型" in msg || "填写模型名" in msg) return false
    if ("接口地址无效" in msg) return false
    if (Regex("""模型接口错误 4\d{2}""").containsMatchIn(msg)) return false
    if ("请求被中断" in msg) return true
    if ("没有返回内容" in msg) return true
    if ("无法连接" in msg) return true
    if ("连接超时" in msg || "连接被拒绝" in msg || "无法解析主机" in msg) return true
    if (Regex("""模型接口错误 5\d{2}""").containsMatchIn(msg)) return true
    return false
}

/** 只有当前模型连不上、超时或 5xx 时才改用下一项。 */
internal fun shouldFailOver(reason: String): Boolean =
    reason == "connect" || reason == "timeout" || reason.startsWith("http_5")

private fun isNetworkHint(reason: String): Boolean =
    reason == "cancel" || reason == "connect" || reason == "timeout" || reason.startsWith("http_5")

private fun shortWhy(error: JsonObject?): String = when (val reason = errorReason(error)) {
    "cancel" -> "请求中断"
    "empty" -> "没有返回"
    "connect" -> "连不上"
    "timeout" -> "超时"
    "unknown" -> ""
    else -> if (reason.startsWith("http_")) "接口 ${reason.removePrefix("http_")}" else ""
}

private fun errorReason(error: JsonObject?): String {
    val msg = error?.get("message")?.jsonPrimitive?.contentOrNull.orEmpty()
    if (msg.isEmpty()) return "unknown"
    if ("请求被中断" in msg) return "cancel"
    if ("没有返回内容" in msg) return "empty"
    Regex("""模型接口错误 (\d{3})""").find(msg)?.groupValues?.getOrNull(1)?.let { return "http_$it" }
    if ("无法连接" in msg || "连接被拒绝" in msg || "无法解析主机" in msg) return "connect"
    if ("连接超时" in msg || "超时" in msg) return "timeout"
    return msg.take(40)
}

private fun jsonErr(message: String) = buildJsonObject {
    put("type", JsonPrimitive("error"))
    put("message", JsonPrimitive(message))
}

internal fun Throwable.explain(): String {
    message?.takeIf { it.isNotBlank() }?.let { return it }
    return when (this) {
        is java.net.UnknownHostException -> "无法解析主机，请检查接口地址"
        is java.net.ConnectException -> "连接被拒绝，请确认服务已启动且地址可访问"
        is java.net.SocketTimeoutException -> "连接超时"
        is javax.net.ssl.SSLException -> "TLS 握手失败"
        else -> this::class.simpleName ?: "未知错误"
    }
}
