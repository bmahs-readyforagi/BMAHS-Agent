package com.bmahs.agent.voice

import android.content.Context
import android.util.Log
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.TimeUnit
import java.util.zip.ZipInputStream
import kotlin.math.max

/** 首次使用时下载并解压 Vosk 小模型（中文 / 英文），支持断点续传。 */
object VoskModelStore {
    private val http = OkHttpClient.Builder()
        .connectTimeout(30, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.MINUTES)
        .writeTimeout(60, TimeUnit.SECONDS)
        .followRedirects(true)
        .followSslRedirects(true)
        .build()

    fun modelReady(context: Context, language: String): Boolean {
        val dir = modelDir(context, language)
        if (!dir.isDirectory) return false
        if (File(dir, ".ready").isFile) return true
        return File(dir, "am/final.mdl").isFile ||
            File(dir, "conf/model.conf").isFile ||
            File(dir, "ivector/final.ie").isFile
    }

    fun modelDir(context: Context, language: String): File {
        val key = langKey(language)
        return File(context.filesDir, "vosk-models/$key")
    }

    /** 预估压缩包大小（字节），用于 Content-Length 缺失时的展示。 */
    fun expectedZipBytes(language: String): Long =
        if (language.lowercase().startsWith("en")) 39L * 1024 * 1024 else 42L * 1024 * 1024

    suspend fun ensureModel(
        context: Context,
        language: String,
        onProgress: (String) -> Unit = {},
    ): File = withContext(Dispatchers.IO) {
        val dir = modelDir(context, language)
        if (modelReady(context, language)) return@withContext dir

        val (url, folderName) = modelSpec(language)
        val expected = expectedZipBytes(language)
        val dlDir = File(context.filesDir, "vosk-downloads").also { it.mkdirs() }
        val zip = File(dlDir, "$folderName.zip")
        val sizeMeta = File(dlDir, "$folderName.size")

        downloadResumable(url, zip, sizeMeta, expected, onProgress)

        onProgress("语音 › 解压模型…")
        val staging = File(dlDir, "unpack-$folderName")
        if (staging.exists()) staging.deleteRecursively()
        staging.mkdirs()
        try {
            unzip(zip, staging)
            val unpacked = staging.listFiles()
                ?.firstOrNull { it.isDirectory && it.name.startsWith("vosk-") }
                ?: staging
            if (dir.exists()) dir.deleteRecursively()
            dir.parentFile?.mkdirs()
            if (!unpacked.renameTo(dir)) {
                unpacked.copyRecursively(dir, overwrite = true)
                unpacked.deleteRecursively()
            }
            File(dir, ".ready").writeText("ok\n")
            // 解压成功后再删压缩包，失败则保留以便续传/重试
            zip.delete()
            sizeMeta.delete()
        } finally {
            staging.deleteRecursively()
        }
        if (!modelReady(context, language)) {
            error("语音模型不完整，请检查网络后重试")
        }
        onProgress("语音 › 离线模型就绪")
        dir
    }

    private fun downloadResumable(
        url: String,
        zip: File,
        sizeMeta: File,
        expected: Long,
        onProgress: (String) -> Unit,
    ) {
        var existing = if (zip.isFile) zip.length() else 0L
        var knownTotal = sizeMeta.takeIf { it.isFile }?.readText()?.trim()?.toLongOrNull()
            ?.takeIf { it > 0 } ?: expected

        if (existing > 0 && existing >= knownTotal && knownTotal > expected / 2) {
            onProgress("语音 › 已有完整压缩包 ${formatBytes(existing)}，跳过下载")
            return
        }
        // 损坏：本地比声明总长还大，重来
        if (knownTotal > 0 && existing > knownTotal) {
            zip.delete()
            existing = 0L
        }

        if (existing > 0) {
            onProgress(
                "语音 › 断点续传 ${formatBytes(existing)} / ${formatBytes(knownTotal)}…",
            )
        } else {
            onProgress("语音 › 准备下载离线模型（约 ${formatBytes(expected)}）…")
        }

        Log.i(TAG, "download $url offset=$existing")
        val reqBuilder = Request.Builder().url(url).get()
        if (existing > 0) {
            reqBuilder.header("Range", "bytes=$existing-")
        }
        http.newCall(reqBuilder.build()).execute().use { resp ->
            val code = resp.code
            // 200 = 全量；206 = 续传；416 = 范围无效（可能已下完）
            if (code == 416 && existing > 0) {
                onProgress("语音 › 本地文件已完整 ${formatBytes(existing)}")
                return
            }
            if (code != 200 && code != 206) {
                error("下载语音模型失败 HTTP $code")
            }
            val body = resp.body ?: error("下载语音模型失败：空响应")
            val contentLen = body.contentLength()
            val total = when {
                code == 206 && contentLen > 0 -> existing + contentLen
                code == 200 && contentLen > 0 -> contentLen
                knownTotal > 0 -> knownTotal
                else -> expected
            }
            knownTotal = total
            sizeMeta.writeText(total.toString())

            // 服务器忽略 Range 回了 200：从头覆盖
            val append = code == 206 && existing > 0
            if (code == 200 && existing > 0) {
                Log.w(TAG, "server ignored Range, restarting download")
                existing = 0L
            }

            var read = if (append) existing else 0L
            onProgress(
                "语音 › 下载模型 ${pct(read, total)}% · ${formatBytes(read)} / ${formatBytes(total)}",
            )
            body.byteStream().use { input ->
                FileOutputStream(zip, append).use { output ->
                    val buf = ByteArray(64 * 1024)
                    var lastReport = -1
                    var lastBytesReport = read
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        output.write(buf, 0, n)
                        read += n
                        val percent = pct(read, total)
                        val bytesStep = read - lastBytesReport >= 256 * 1024
                        if (percent != lastReport || bytesStep) {
                            lastReport = percent
                            lastBytesReport = read
                            onProgress(
                                "语音 › 下载模型 $percent% · ${formatBytes(read)} / ${formatBytes(total)}",
                            )
                        }
                    }
                    output.fd.sync()
                }
            }
            val finalSize = zip.length()
            onProgress(
                "语音 › 下载完成 ${formatBytes(max(finalSize, 1))} · ${pct(finalSize, total)}%",
            )
            if (total > 0 && finalSize + 1024 < total) {
                error(
                    "下载未完成（${formatBytes(finalSize)} / ${formatBytes(total)}），" +
                        "请再试一次以继续续传",
                )
            }
        }
    }

    private fun pct(read: Long, total: Long): Int =
        if (total > 0) ((read * 100) / total).toInt().coerceIn(0, 100) else 0

    fun formatBytes(bytes: Long): String {
        if (bytes < 1024) return "${bytes}B"
        val kb = bytes / 1024.0
        if (kb < 1024) return String.format("%.1fKB", kb)
        val mb = kb / 1024.0
        return String.format("%.1fMB", mb)
    }

    private fun langKey(language: String): String =
        if (language.lowercase().startsWith("en")) "en" else "zh"

    private fun modelSpec(language: String): Pair<String, String> {
        return if (language.lowercase().startsWith("en")) {
            "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip" to
                "vosk-model-small-en-us-0.15"
        } else {
            "https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip" to
                "vosk-model-small-cn-0.22"
        }
    }

    private fun unzip(zip: File, dest: File) {
        ZipInputStream(zip.inputStream().buffered()).use { zis ->
            while (true) {
                val entry = zis.nextEntry ?: break
                val out = File(dest, entry.name)
                if (entry.isDirectory) {
                    out.mkdirs()
                } else {
                    out.parentFile?.mkdirs()
                    FileOutputStream(out).use { fos -> zis.copyTo(fos) }
                }
                zis.closeEntry()
            }
        }
    }

    private const val TAG = "bmahs.vosk"
}
