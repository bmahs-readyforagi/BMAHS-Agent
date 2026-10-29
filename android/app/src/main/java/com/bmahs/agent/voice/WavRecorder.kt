package com.bmahs.agent.voice

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.util.Log
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.concurrent.thread

/**
 * 16-bit PCM mono 16 kHz → WAV，供 Vosk 等离线识别使用。
 */
class WavRecorder {
    private var record: AudioRecord? = null
    private var worker: Thread? = null
    @Volatile private var running = false
    private var outFile: File? = null
    private var payloadBytes = 0

    val isRecording: Boolean get() = running

    fun start(target: File) {
        stopInternal(cancel = true)
        target.parentFile?.mkdirs()
        if (target.exists()) target.delete()
        val min = AudioRecord.getMinBufferSize(SAMPLE_RATE, CHANNEL, ENCODING)
        require(min > 0) { "无法初始化麦克风" }
        val bufferSize = min.coerceAtLeast(SAMPLE_RATE / 2)
        val sources = intArrayOf(
            MediaRecorder.AudioSource.MIC,
            MediaRecorder.AudioSource.VOICE_RECOGNITION,
            MediaRecorder.AudioSource.DEFAULT,
        )
        var recorder: AudioRecord? = null
        var lastError: Exception? = null
        for (source in sources) {
            try {
                val candidate = AudioRecord(source, SAMPLE_RATE, CHANNEL, ENCODING, bufferSize)
                if (candidate.state == AudioRecord.STATE_INITIALIZED) {
                    recorder = candidate
                    break
                }
                candidate.release()
            } catch (exc: Exception) {
                lastError = exc
            }
        }
        if (recorder == null) {
            throw lastError ?: IllegalStateException("麦克风初始化失败")
        }
        outFile = target
        payloadBytes = 0
        running = true
        record = recorder
        recorder.startRecording()
        // WAV header placeholder; rewrite on stop.
        RandomAccessFile(target, "rw").use { raf ->
            writeHeader(raf, 0)
        }
        worker = thread(name = "bmahs-wav-rec", isDaemon = true) {
            val buf = ByteArray(bufferSize)
            try {
                RandomAccessFile(target, "rw").use { raf ->
                    raf.seek(44)
                    while (running) {
                        val n = recorder.read(buf, 0, buf.size)
                        if (n > 0) {
                            raf.write(buf, 0, n)
                            payloadBytes += n
                        }
                    }
                }
            } catch (exc: Exception) {
                Log.w(TAG, "record loop: $exc")
            }
        }
    }

    /** @return wav 文件；无有效采样时返回 null */
    fun stop(): File? {
        val file = outFile
        stopInternal(cancel = false)
        if (file == null || !file.exists() || payloadBytes < SAMPLE_RATE / 5) {
            // <0.2s 视为无效
            file?.delete()
            return null
        }
        RandomAccessFile(file, "rw").use { raf ->
            writeHeader(raf, payloadBytes)
        }
        return file
    }

    fun cancel() {
        val file = outFile
        stopInternal(cancel = true)
        file?.delete()
    }

    private fun stopInternal(cancel: Boolean) {
        running = false
        try {
            worker?.join(800)
        } catch (_: Exception) {
        }
        worker = null
        try {
            record?.stop()
        } catch (_: Exception) {
        }
        try {
            record?.release()
        } catch (_: Exception) {
        }
        record = null
        if (cancel) {
            outFile?.delete()
            outFile = null
            payloadBytes = 0
        }
    }

    private fun writeHeader(raf: RandomAccessFile, dataBytes: Int) {
        val total = 36 + dataBytes
        val hdr = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        hdr.put("RIFF".toByteArray())
        hdr.putInt(total)
        hdr.put("WAVE".toByteArray())
        hdr.put("fmt ".toByteArray())
        hdr.putInt(16)
        hdr.putShort(1) // PCM
        hdr.putShort(1) // mono
        hdr.putInt(SAMPLE_RATE)
        hdr.putInt(SAMPLE_RATE * 2)
        hdr.putShort(2) // block align
        hdr.putShort(16) // bits
        hdr.put("data".toByteArray())
        hdr.putInt(dataBytes)
        raf.seek(0)
        raf.write(hdr.array())
    }

    companion object {
        private const val TAG = "bmahs.voice"
        const val SAMPLE_RATE = 16_000
        private const val CHANNEL = AudioFormat.CHANNEL_IN_MONO
        private const val ENCODING = AudioFormat.ENCODING_PCM_16BIT

        /** 把按住期间采到的 PCM 写成 WAV，供离线识别。 */
        fun pcmToWav(target: File, pcm: ByteArray) {
            target.parentFile?.mkdirs()
            if (target.exists()) target.delete()
            RandomAccessFile(target, "rw").use { raf ->
                val total = 36 + pcm.size
                val hdr = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
                hdr.put("RIFF".toByteArray())
                hdr.putInt(total)
                hdr.put("WAVE".toByteArray())
                hdr.put("fmt ".toByteArray())
                hdr.putInt(16)
                hdr.putShort(1)
                hdr.putShort(1)
                hdr.putInt(SAMPLE_RATE)
                hdr.putInt(SAMPLE_RATE * 2)
                hdr.putShort(2)
                hdr.putShort(16)
                hdr.put("data".toByteArray())
                hdr.putInt(pcm.size)
                raf.write(hdr.array())
                raf.write(pcm)
            }
        }
    }
}
