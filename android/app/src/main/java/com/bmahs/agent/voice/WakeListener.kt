package com.bmahs.agent.voice

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import org.vosk.Recognizer
import java.io.ByteArrayOutputStream
import java.io.File
import kotlin.concurrent.thread

/**
 * 简洁模式常驻听写：先等「Bella Bella」，再把后面那句话交给智能体。
 * 按住说话或系统听写开始前必须 [stop]，否则抢麦克风。
 */
class WakeListener {
    @Volatile private var running = false
    @Volatile private var alive = false
    private var worker: Thread? = null
    private var record: AudioRecord? = null
    private val main = Handler(Looper.getMainLooper())
    private val dictateLock = Any()
    @Volatile private var dictating = false
    private var dictatePcm: ByteArrayOutputStream? = null

    fun beginDictation() {
        synchronized(dictateLock) {
            dictatePcm = ByteArrayOutputStream()
            dictating = true
        }
    }

    /** 按住期间采到的 16 kHz 16-bit 单声道 PCM。 */
    fun takeDictationPcm(): ByteArray = synchronized(dictateLock) {
        dictating = false
        val pcm = dictatePcm?.toByteArray() ?: ByteArray(0)
        dictatePcm = null
        pcm
    }

    fun cancelDictation() {
        synchronized(dictateLock) {
            dictating = false
            dictatePcm = null
        }
    }

    val isRunning: Boolean get() = alive
    val isLooping: Boolean get() = alive && running

    /** 让出麦克风，立刻返回，不在调用线程上等待。 */
    fun requestStop() {
        running = false
        val rec = record
        try {
            rec?.stop()
        } catch (_: Exception) {
        }
    }

    /** 等到录音线程退出并释放麦克风。不要在主线程调用。 */
    fun awaitStopped() {
        requestStop()
        try {
            worker?.join(2000)
        } catch (_: Exception) {
        }
        worker = null
        releaseRecord()
        alive = false
    }

    fun stop() {
        awaitStopped()
    }

    fun start(
        modelDir: File,
        onListening: () -> Unit,
        onStatus: (String) -> Unit,
        onCommand: (String) -> Unit,
    ) {
        if (alive) return
        alive = true
        running = true
        worker = thread(name = "bmahs-wake", isDaemon = true) {
            var recognizer: Recognizer? = null
            try {
                val model = VoskTranscriber.loadModel(modelDir)
                recognizer = Recognizer(model, WavRecorder.SAMPLE_RATE.toFloat())
                val audio = openMic()
                record = audio
                audio.startRecording()
                if (audio.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                    throw IllegalStateException("麦克风没有开始录音")
                }
                main.post { onListening() }
                post(onStatus, LISTENING)
                loop(audio, recognizer, onStatus, onCommand)
            } catch (exc: Exception) {
                Log.w(TAG, "wake failed", exc)
                post(onStatus, "语音 › 唤醒 › 听写失败：${exc.message ?: exc.javaClass.simpleName}")
            } finally {
                try {
                    recognizer?.close()
                } catch (_: Exception) {
                }
                releaseRecord()
                running = false
                alive = false
            }
        }
    }

    private fun loop(
        audio: AudioRecord,
        recognizer: Recognizer,
        onStatus: (String) -> Unit,
        onCommand: (String) -> Unit,
    ) {
        val buf = ByteArray(4096)
        var lastPartialAt = 0L
        var awaiting = false
        var awaitUntil = 0L
        var announced = false
        var lastSent = ""
        var lastSentAt = 0L
        var lastPartialText = ""
        while (running) {
            val n = audio.read(buf, 0, buf.size)
            if (n < 0) break
            if (n == 0) continue
            val now = SystemClock.elapsedRealtime()
            if (awaiting && now > awaitUntil) {
                awaiting = false
                announced = false
                post(onStatus, LISTENING)
            }
            val ended = recognizer.acceptWaveForm(buf, n)
            if (dictating) {
                synchronized(dictateLock) {
                    dictatePcm?.write(buf, 0, n)
                }
                if (ended) recognizer.reset()
                continue
            }
            if (ended) {
                val text = VoskTranscriber.parseText(recognizer.result.orEmpty())
                if (text.isNotBlank()) Log.i(TAG, "final=$text")
                recognizer.reset()
                val command = WakeWord.commandAfter(text)
                when {
                    command != null && command.isNotBlank() -> {
                        if (send(command, now, lastSent, lastSentAt, onCommand)) {
                            lastSent = command
                            lastSentAt = now
                        }
                        awaiting = false
                        announced = false
                        post(onStatus, LISTENING)
                    }
                    command != null -> {
                        awaiting = true
                        awaitUntil = now + COMMAND_WAIT_MS
                        if (!announced) {
                            announced = true
                            post(onStatus, AWAKE)
                        }
                    }
                    awaiting && text.isNotBlank() && !text.equals("[unk]", ignoreCase = true) -> {
                        if (send(text, now, lastSent, lastSentAt, onCommand)) {
                            lastSent = text
                            lastSentAt = now
                        }
                        awaiting = false
                        announced = false
                        post(onStatus, LISTENING)
                    }
                }
            } else if (now - lastPartialAt >= 280) {
                lastPartialAt = now
                val partial = VoskTranscriber.parsePartial(recognizer.partialResult.orEmpty())
                if (partial.isNotBlank() && partial != lastPartialText) {
                    lastPartialText = partial
                    post(onStatus, "语音 › 唤醒 › $partial")
                }
                val command = WakeWord.commandAfter(partial) ?: continue
                if (!announced) {
                    announced = true
                    post(onStatus, if (command.isBlank()) AWAKE else "语音 › 唤醒 › 已唤醒")
                }
            }
        }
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

    private fun send(
        command: String,
        now: Long,
        lastSent: String,
        lastSentAt: Long,
        onCommand: (String) -> Unit,
    ): Boolean {
        val spoken = command.trim()
        if (spoken.length < 1) return false
        if (spoken == lastSent && now - lastSentAt < 1500) return false
        Log.i(TAG, "wake command chars=${spoken.length}")
        main.post { onCommand(spoken) }
        return true
    }

    private fun post(onStatus: (String) -> Unit, line: String) {
        main.post { onStatus(line) }
    }

    @Synchronized
    private fun releaseRecord() {
        val rec = record
        record = null
        try {
            rec?.stop()
        } catch (_: Exception) {
        }
        try {
            rec?.release()
        } catch (_: Exception) {
        }
    }

    private fun openMic(): AudioRecord {
        val min = AudioRecord.getMinBufferSize(
            WavRecorder.SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
        )
        require(min > 0) { "无法初始化麦克风" }
        val bufferSize = min.coerceAtLeast(WavRecorder.SAMPLE_RATE)
        val sources = intArrayOf(
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            MediaRecorder.AudioSource.MIC,
            MediaRecorder.AudioSource.DEFAULT,
        )
        var lastError: Exception? = null
        for (source in sources) {
            try {
                val candidate = AudioRecord(
                    source,
                    WavRecorder.SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufferSize,
                )
                if (candidate.state == AudioRecord.STATE_INITIALIZED) return candidate
                candidate.release()
            } catch (exc: Exception) {
                lastError = exc
            }
        }
        throw lastError ?: IllegalStateException("麦克风初始化失败")
    }

    companion object {
        private const val TAG = "bmahs.wake"
        private const val COMMAND_WAIT_MS = 8_000L
        private const val LISTENING = "语音 › 唤醒 › 说 Bella Bella"
        private const val AWAKE = "语音 › 唤醒 › 已唤醒，请说"
    }
}
