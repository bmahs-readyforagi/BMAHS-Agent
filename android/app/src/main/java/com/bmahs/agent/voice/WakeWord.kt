package com.bmahs.agent.voice

/**
 * 唤醒词「Bella, Bella」。中文听写常写成「贝拉贝拉」，字之间也可能有空格。
 * iOS 侧 SpeechRecognizer 里的 WakeWord 规则要与这里保持一致。
 *
 * 返回 null：没听到唤醒词。
 * 返回空串：只听到唤醒词，后面还没说命令。
 * 返回非空：同一句里唤醒词后面的命令。
 */
object WakeWord {
    private val token = Regex(
        """(?i)(?:bella|贝\s*拉|被\s*拉|贝\s*啦|呗\s*啦|备\s*拉|拜\s*拉)""",
    )
    private val leadTrim = Regex("""^[\s,，、。.:：;；!！?？]+""")

    fun commandAfter(raw: String): String? {
        val original = raw.trim()
        if (original.isEmpty() || original.equals("[unk]", ignoreCase = true)) return null
        val hits = token.findAll(original).toList()
        for (i in 0 until hits.size - 1) {
            val gap = hits[i + 1].range.first - hits[i].range.last - 1
            if (gap <= 8) {
                return original.substring(hits[i + 1].range.last + 1).replace(leadTrim, "").trim()
            }
        }
        return null
    }
}
