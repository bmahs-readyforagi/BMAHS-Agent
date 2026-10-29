package com.bmahs.agent.voice

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.util.Log
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 简洁模式常驻系统听写。静音结束会自动续听；网络失败时交给上层改走离线。
 */
class SystemWakeListener(
    context: Context,
) {
    private val appContext = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val active = AtomicBoolean(false)
    private var recognizer: SpeechRecognizer? = null
    private var language = "zh-CN"
    private var onListening: (() -> Unit)? = null
    private var onStatus: ((String) -> Unit)? = null
    private var onCommand: ((String) -> Unit)? = null
    private var onFallback: ((String) -> Unit)? = null
    private var awaiting = false
    private var awaitUntil = 0L
    private var lastSent = ""
    private var lastSentAt = 0L
    private var restartScheduled = false
    private var announced = false
    private var pending: Runnable? = null
    private var skipRestart = false
    private var heardReady = false
    private var lastHeard = ""
    @Volatile private var dictating = false
    private val dictated = StringBuilder()
    private var dictatePartial = ""

    fun beginDictation() {
        dictating = true
        dictated.clear()
        dictatePartial = ""
        pending?.let { main.removeCallbacks(it) }
        pending = null
        awaiting = false
    }

    /** 按住期间听到的整句。不关闭麦克风。 */
    fun endDictation(): String {
        dictating = false
        val text = joinHeard(dictated.toString(), dictatePartial)
        dictated.clear()
        dictatePartial = ""
        return text
    }

    fun cancelDictation() {
        dictating = false
        dictated.clear()
        dictatePartial = ""
    }

    val isRunning: Boolean get() = active.get()

    fun start(
        language: String,
        onListening: () -> Unit,
        onStatus: (String) -> Unit,
        onCommand: (String) -> Unit,
        onFallback: (String) -> Unit,
    ) {
        if (!SpeechRecognizer.isRecognitionAvailable(appContext)) {
            onFallback("系统听写不可用")
            return
        }
        this.language = language.ifBlank { "zh-CN" }
        this.onListening = onListening
        this.onStatus = onStatus
        this.onCommand = onCommand
        this.onFallback = onFallback
        active.set(true)
        val launch = Runnable {
            if (!active.get()) return@Runnable
            destroyLocked()
            val sr = SpeechRecognizer.createSpeechRecognizer(appContext)
            recognizer = sr
            sr.setRecognitionListener(listener)
            listenLocked()
            onStatus(LISTENING)
            main.postDelayed({
                if (active.get() && !heardReady) fallback("系统听写没有开始")
            }, 4_000)
        }
        if (Looper.myLooper() == Looper.getMainLooper()) launch.run() else main.post(launch)
    }

    fun stop() {
        active.set(false)
        pending?.let { main.removeCallbacks(it) }
        pending = null
        val halt = Runnable { destroyLocked() }
        if (Looper.myLooper() == Looper.getMainLooper()) halt.run() else main.post(halt)
    }

    private fun listenLocked() {
        val sr = recognizer ?: return
        if (!active.get()) return
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, language)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_PREFERENCE, language)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1_600L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_POSSIBLY_COMPLETE_SILENCE_LENGTH_MILLIS, 1_200L)
            putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_MINIMUM_LENGTH_MILLIS, 400L)
            putExtra(RecognizerIntent.EXTRA_CALLING_PACKAGE, appContext.packageName)
        }
        try {
            sr.startListening(intent)
        } catch (exc: Exception) {
            Log.w(TAG, "startListening", exc)
            fallback("无法启动系统听写")
        }
    }

    private fun scheduleRestart() {
        if (!active.get() || restartScheduled) return
        restartScheduled = true
        main.postDelayed({
            restartScheduled = false
            if (active.get()) listenLocked()
        }, 180)
    }

    private fun note(text: String, isFinal: Boolean) {
        val spoken = text.trim()
        if (spoken.isEmpty() || spoken.equals("[unk]", ignoreCase = true)) return
        if (dictating) {
            if (isFinal) {
                if (dictated.isNotEmpty()) dictated.append(' ')
                dictated.append(spoken)
                dictatePartial = ""
            } else {
                dictatePartial = spoken
            }
            onStatus?.invoke("语音 › $spoken")
            return
        }
        Log.i(TAG, "heard final=$isFinal text=$spoken")
        if (spoken != lastHeard) {
            lastHeard = spoken
            onStatus?.invoke("语音 › 唤醒 › $spoken")
        }
        val now = SystemClock.elapsedRealtime()
        if (awaiting && now > awaitUntil) {
            awaiting = false
            announced = false
        }
        val command = WakeWord.commandAfter(spoken)
        when {
            command != null && command.isNotBlank() -> {
                if (isFinal) fire(command, now) else scheduleFire(command)
            }
            command != null -> {
                awaiting = true
                awaitUntil = now + 8_000
                if (!announced) {
                    announced = true
                    onStatus?.invoke(AWAKE)
                }
            }
            awaiting -> {
                if (isFinal) fire(spoken, now) else scheduleFire(spoken)
            }
        }
    }

    private fun scheduleFire(command: String) {
        pending?.let { main.removeCallbacks(it) }
        val job = Runnable {
            pending = null
            if (active.get()) fire(command, SystemClock.elapsedRealtime())
        }
        pending = job
        main.postDelayed(job, 700)
    }

    private fun fire(command: String, now: Long) {
        pending?.let { main.removeCallbacks(it) }
        pending = null
        val spoken = command.trim()
        if (spoken.isEmpty()) return
        if (spoken == lastSent && now - lastSentAt < 1_500) return
        lastSent = spoken
        lastSentAt = now
        awaiting = false
        announced = false
        Log.i(TAG, "wake command chars=${spoken.length}")
        onCommand?.invoke(spoken)
        onStatus?.invoke(LISTENING)
        skipRestart = true
        destroyLocked()
        if (!active.get()) return
        val sr = SpeechRecognizer.createSpeechRecognizer(appContext)
        recognizer = sr
        sr.setRecognitionListener(listener)
        listenLocked()
    }

    private fun fallback(reason: String) {
        if (!active.getAndSet(false)) return
        destroyLocked()
        onFallback?.invoke(reason)
    }

    private fun destroyLocked() {
        try {
            recognizer?.setRecognitionListener(null)
            recognizer?.cancel()
            recognizer?.destroy()
        } catch (_: Exception) {
        }
        recognizer = null
    }

    private fun joinHeard(base: String, partial: String): String {
        val b = base.trim()
        val p = partial.trim()
        return when {
            b.isEmpty() -> p
            p.isEmpty() -> b
            p.startsWith(b) -> p
            b.endsWith(p) -> b
            else -> "$b $p"
        }.trim()
    }

    private val listener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {
            heardReady = true
            onListening?.invoke()
        }

        override fun onBeginningOfSpeech() {}

        override fun onRmsChanged(rmsdB: Float) {}

        override fun onBufferReceived(buffer: ByteArray?) {}

        override fun onEndOfSpeech() {}

        override fun onError(error: Int) {
            Log.i(TAG, "error=$error active=${active.get()}")
            if (!active.get()) return
            when (error) {
                SpeechRecognizer.ERROR_NO_MATCH,
                SpeechRecognizer.ERROR_SPEECH_TIMEOUT,
                SpeechRecognizer.ERROR_RECOGNIZER_BUSY,
                SpeechRecognizer.ERROR_CLIENT,
                -> scheduleRestart()
                SpeechRecognizer.ERROR_NETWORK,
                SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
                SpeechRecognizer.ERROR_SERVER,
                SpeechRecognizer.ERROR_SERVER_DISCONNECTED,
                -> fallback("系统听写不可用")
                SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> fallback("没有麦克风权限")
                else -> scheduleRestart()
            }
        }

        override fun onResults(results: Bundle?) {
            note(best(results), isFinal = true)
            if (skipRestart) {
                skipRestart = false
                return
            }
            if (active.get()) scheduleRestart()
        }

        override fun onPartialResults(partialResults: Bundle?) {
            note(best(partialResults), isFinal = false)
        }

        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    private fun best(bundle: Bundle?): String =
        bundle?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()

    companion object {
        private const val TAG = "bmahs.wake"
        private const val LISTENING = "语音 › 唤醒 › 说 Bella Bella"
        private const val AWAKE = "语音 › 唤醒 › 已唤醒，请说"
    }
}
