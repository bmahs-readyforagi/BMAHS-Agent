package com.bmahs.agent.voice

import android.util.Log
import com.bmahs.agent.data.LlmConfig
import com.bmahs.agent.protocol.parseJsonObject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import java.io.File
import java.util.concurrent.TimeUnit

class AsrError(message: String) : RuntimeException(message)

/**
 * OpenAI 兼容 `/audio/transcriptions`。
 * 智谱走 GLM-ASR-2512（约 0.06 元/分钟）；硅基流动可用免费 SenseVoice。
 */
object OnlineAsrClient {
    private const val TAG = "bmahs.stt.online"
    private val wavType = "audio/wav".toMediaType()
    private val http = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(45, TimeUnit.SECONDS)
        .writeTimeout(45, TimeUnit.SECONDS)
        .build()

    fun resolve(cfg: LlmConfig): Pair<String, String>? {
        val key = cfg.apiKey.trim()
        val base = cfg.baseUrl.trim().trimEnd('/')
        if (base.isEmpty()) return null
        val host = base.lowercase()
        if (host.contains("bigmodel.cn") || host.contains("open.bigmodel") || host.contains("z.ai")) {
            if (key.isBlank()) return null
            return "https://open.bigmodel.cn/api/paas/v4/audio/transcriptions" to "glm-asr-2512"
        }
        if (host.contains("siliconflow")) {
            if (key.isBlank()) return null
            val origin = if (base.endsWith("/v1")) base else "$base/v1"
            return "$origin/audio/transcriptions" to "FunAudioLLM/SenseVoiceSmall"
        }
        if (key.isBlank() && !host.contains("127.0.0.1") && !host.contains("localhost")) return null
        return "$base/audio/transcriptions" to "whisper-1"
    }

    suspend fun transcribe(file: File, configs: List<LlmConfig>): String = withContext(Dispatchers.IO) {
        val targets = configs.mapNotNull { cfg -> resolve(cfg)?.let { cfg to it } }
        if (targets.isEmpty()) {
            throw AsrError("没有可用的在线识别接口。请在设置里填写智谱 API Key。")
        }
        var last: Exception? = null
        for ((cfg, pair) in targets) {
            val (url, model) = pair
            try {
                val text = post(file, url, model, cfg.apiKey)
                if (text.isNotBlank()) return@withContext text
                last = AsrError("在线识别返回空文本")
            } catch (exc: Exception) {
                Log.w(TAG, "asr failed ${cfg.label()} $url: $exc")
                last = exc
            }
        }
        throw last ?: AsrError("在线识别失败")
    }

    private fun post(file: File, url: String, model: String, apiKey: String): String {
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart("model", model)
            .addFormDataPart("stream", "false")
            .addFormDataPart("file", file.name.ifBlank { "speech.wav" }, file.asRequestBody(wavType))
            .build()
        val req = Request.Builder().url(url).post(body).also { builder ->
            if (apiKey.isNotBlank()) builder.addHeader("Authorization", "Bearer $apiKey")
        }.build()
        http.newCall(req).execute().use { resp ->
            val raw = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                throw AsrError(errorMessage(raw, resp.code))
            }
            val obj = parseJsonObject(raw) ?: throw AsrError("识别结果无法解析")
            val text = obj["text"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
            if (text.isNotEmpty()) return text
            throw AsrError("在线识别没有返回文字")
        }
    }

    private fun errorMessage(raw: String, code: Int): String {
        val obj = parseJsonObject(raw)
        val nested = obj?.get("error")?.jsonObject
        val msg = nested?.get("message")?.jsonPrimitive?.contentOrNull
            ?: obj?.get("message")?.jsonPrimitive?.contentOrNull
        return msg?.takeIf { it.isNotBlank() } ?: "在线识别 HTTP $code"
    }
}
