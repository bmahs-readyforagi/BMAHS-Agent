package com.bmahs.agent.voice

import android.util.Log
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import java.io.File
import java.io.FileInputStream

object VoskTranscriber {
    @Volatile private var cachedKey: String? = null
    @Volatile private var cachedModel: Model? = null

    suspend fun transcribe(modelDir: File, wavFile: File): String = withContext(Dispatchers.IO) {
        val model = loadModel(modelDir)
        val recognizer = Recognizer(model, WavRecorder.SAMPLE_RATE.toFloat())
        try {
            FileInputStream(wavFile).use { fis ->
                val skip = fis.skip(44)
                if (skip < 44) Log.w(TAG, "wav header short=$skip")
                val buf = ByteArray(4096)
                while (true) {
                    val n = fis.read(buf)
                    if (n < 0) break
                    if (n > 0) recognizer.acceptWaveForm(buf, n)
                }
            }
            parseText(recognizer.finalResult.orEmpty()).also {
                Log.i(TAG, "stt chars=${it.length}")
            }
        } finally {
            recognizer.close()
        }
    }

    @Synchronized
    internal fun loadModel(modelDir: File): Model {
        val key = modelDir.absolutePath
        cachedModel?.let { if (cachedKey == key) return it }
        cachedModel?.close()
        val model = Model(key)
        cachedKey = key
        cachedModel = model
        return model
    }

    internal fun parseText(raw: String): String = jsonField(raw, "text")

    internal fun parsePartial(raw: String): String = jsonField(raw, "partial")

    private fun jsonField(raw: String, key: String): String {
        if (raw.isBlank()) return ""
        return try {
            JSONObject(raw).optString(key, "").trim()
        } catch (_: Exception) {
            raw.trim()
        }
    }

    private const val TAG = "bmahs.vosk"
}
