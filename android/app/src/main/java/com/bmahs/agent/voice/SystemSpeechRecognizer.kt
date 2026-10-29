package com.bmahs.agent.voice

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 系统听写（Google / 厂商 RecognitionService）。
 * 点击开始后持续听，直到 [stop]；中间静音结束会自动续听。
 */
class SystemSpeechRecognizer(
    private val context: Context,
) {
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private val active = AtomicBoolean(false)
    private val parts = mutableListOf<String>()
    private var partial: String = ""
    private var language: String = "zh-CN"
    private var stopWait: CompletableDeferred<String>? = null
    private var onPartial: ((String) -> Unit)? = null
    private var onFatal: ((String) -> Unit)? = null
    private var restartScheduled = false

    fun start(
        language: String,
        onPartial: (String) -> Unit = {},
        onFatal: (String) -> Unit = {},
    ) {
        if (!isAvailable(context)) {
            throw IllegalStateException("系统听写不可用")
        }
        this.language = language.ifBlank { "zh-CN" }
        this.onPartial = onPartial
        this.onFatal = onFatal
        parts.clear()
        partial = ""
        active.set(true)
        stopWait = null
        main.post {
            destroyRecognizerLocked()
            val sr = SpeechRecognizer.createSpeechRecognizer(context.applicationContext)
            recognizer = sr
            sr.setRecognitionListener(listener)
            startListeningLocked()
        }
    }

    /** 结束听写并返回已识别文字（可能为空）。 */
    suspend fun stop(): String = withContext(Dispatchers.Main) {
        if (!active.getAndSet(false)) {
            return@withContext joinedText()
        }
        val wait = CompletableDeferred<String>()
        stopWait = wait
        try {
            recognizer?.stopListening()
        } catch (exc: Exception) {
            Log.w(TAG, "stopListening: $exc")
        }
        // 给系统一点时间吐出最终结果；超时则用已有内容。
        main.postDelayed({
            if (wait.isActive) wait.complete(joinedText())
        }, 1_200)
        val text = wait.await()
        destroyRecognizerLocked()
        stopWait = null
        text.trim()
    }

    fun cancel() {
        active.set(false)
        stopWait?.let { if (it.isActive) it.complete(joinedText()) }
        stopWait = null
        main.post { destroyRecognizerLocked() }
    }

    private fun joinedText(): String {
        val base = parts.joinToString("").trim()
        val p = partial.trim()
        return when {
            base.isEmpty() -> p
            p.isEmpty() -> base
            base.endsWith(p) -> base
            else -> "$base$p"
        }.trim()
    }

    private fun startListeningLocked() {
        val sr = recognizer ?: return
        if (!active.get()) return
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, language)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
            // 拉长静音判定，减少一句没说完就被切断
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 2_500L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 2_000L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_MINIMUM_LENGTH_MILLIS, 800L)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, context.packageName)
        }
        try {
            sr.startListening(intent)
            Log.i(TAG, "startListening lang=$language")
        } catch (exc: Exception) {
            Log.e(TAG, "startListening failed", exc)
            failOrFinish("无法启动系统听写：${exc.message ?: exc.javaClass.simpleName}")
        }
    }

    private fun scheduleRestart() {
        if (!active.get() || restartScheduled) return
        restartScheduled = true
        main.postDelayed({
            restartScheduled = false
            if (active.get()) startListeningLocked()
        }, 200)
    }

    private fun appendFinal(text: String) {
        val t = text.trim()
        if (t.isEmpty()) return
        if (parts.lastOrNull() == t) return
        parts += t
        partial = ""
        onPartial?.invoke(joinedText())
    }

    private fun failOrFinish(reason: String) {
        Log.w(TAG, reason)
        val wasActive = active.getAndSet(false)
        stopWait?.let { if (it.isActive) it.complete(joinedText()) }
        destroyRecognizerLocked()
        if (wasActive) {
            main.post { onFatal?.invoke(reason) }
        }
    }

    private fun destroyRecognizerLocked() {
        try {
            recognizer?.setRecognitionListener(null)
            recognizer?.cancel()
            recognizer?.destroy()
        } catch (_: Exception) {
        }
        recognizer = null
    }

    private val listener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {
            Log.d(TAG, "ready")
        }

        override fun onBeginningOfSpeech() {}

        override fun onRmsChanged(rmsdB: Float) {}

        override fun onBufferReceived(buffer: ByteArray?) {}

        override fun onEndOfSpeech() {
            Log.d(TAG, "endOfSpeech")
        }

        override fun onError(error: Int) {
            val name = errorName(error)
            Log.i(TAG, "error $name ($error) active=${active.get()}")
            when (error) {
                SpeechRecognizer.ERROR_NO_MATCH,
                SpeechRecognizer.ERROR_SPEECH_TIMEOUT,
                SpeechRecognizer.ERROR_RECOGNIZER_BUSY,
                -> {
                    if (active.get()) scheduleRestart()
                    else stopWait?.let { if (it.isActive) it.complete(joinedText()) }
                }
                SpeechRecognizer.ERROR_CLIENT -> {
                    // 部分机型 stopListening 后会回调 CLIENT；若已在 stop，交结果即可
                    if (active.get()) scheduleRestart()
                    else stopWait?.let { if (it.isActive) it.complete(joinedText()) }
                }
                SpeechRecognizer.ERROR_NETWORK,
                SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
                -> {
                    // 需要联网的引擎失败时结束，交给上层回退 Vosk
                    failOrFinish("系统听写网络错误")
                }
                else -> failOrFinish("系统听写错误：$name")
            }
        }

        override fun onResults(results: Bundle?) {
            val text = bestResult(results)
            Log.i(TAG, "results chars=${text.length}")
            appendFinal(text)
            if (active.get()) {
                scheduleRestart()
            } else {
                stopWait?.let { if (it.isActive) it.complete(joinedText()) }
            }
        }

        override fun onPartialResults(partialResults: Bundle?) {
            val text = bestResult(partialResults).trim()
            if (text.isEmpty()) return
            partial = text
            onPartial?.invoke(joinedText())
        }

        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    private fun bestResult(bundle: Bundle?): String {
        val list = bundle?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
        return list?.firstOrNull().orEmpty()
    }

    private fun errorName(code: Int): String = when (code) {
        SpeechRecognizer.ERROR_NETWORK_TIMEOUT -> "NETWORK_TIMEOUT"
        SpeechRecognizer.ERROR_NETWORK -> "NETWORK"
        SpeechRecognizer.ERROR_AUDIO -> "AUDIO"
        SpeechRecognizer.ERROR_SERVER -> "SERVER"
        SpeechRecognizer.ERROR_CLIENT -> "CLIENT"
        SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "SPEECH_TIMEOUT"
        SpeechRecognizer.ERROR_NO_MATCH -> "NO_MATCH"
        SpeechRecognizer.ERROR_RECOGNIZER_BUSY -> "BUSY"
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "PERMISSIONS"
        SpeechRecognizer.ERROR_TOO_MANY_REQUESTS -> "TOO_MANY"
        SpeechRecognizer.ERROR_SERVER_DISCONNECTED -> "SERVER_DISCONNECTED"
        SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED -> "LANG_UNSUPPORTED"
        SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE -> "LANG_UNAVAILABLE"
        else -> "UNKNOWN_$code"
    }

    companion object {
        private const val TAG = "bmahs.stt.system"

        fun isAvailable(context: Context): Boolean =
            SpeechRecognizer.isRecognitionAvailable(context)
    }
}
