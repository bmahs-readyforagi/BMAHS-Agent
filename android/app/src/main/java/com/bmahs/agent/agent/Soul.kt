package com.bmahs.agent.agent

import android.content.Context
import com.bmahs.agent.protocol.LEASE_UNLIMITED
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

const val UNLIMITED_LEASE_CONFIRM_LABEL = "永久租约(ttl=9999)"

private const val SOUL_ASSET = "bmahs.md"

private val FALLBACK_SOUL = """
# BMAHS 智能体灵魂

## 原则 1 · 不允许只说不做（首要）
原则上每一次用户对话都要进行真实的设备操作，不得只说不做。多步任务以清单为准做到完。

## 原则 2 · 多步任务必须建清单，并尽量用脚本一次做完
两步及以上必须先 bmahs_todo replace。若有 bmahs_script，尽量一次脚本按序执行已排好的 ops，不要每轮只调一个动作；须看中间结果时再拆段。pending 未清完禁止结束。goal/title 须短（title≤40字），禁止把条件分支写进 title。
""".trimIndent()

@Volatile
private var cachedSoul: String? = null

fun loadSoul(context: Context? = null): String {
    cachedSoul?.let { return it }
    val fromAssets = context?.let { ctx ->
        runCatching {
            ctx.assets.open(SOUL_ASSET).bufferedReader(Charsets.UTF_8).use { it.readText().trim() }
        }.getOrNull()?.takeIf { it.isNotEmpty() }
    }
    val text = fromAssets ?: FALLBACK_SOUL
    cachedSoul = text
    return text
}

fun buildSystemPrompt(base: String, context: Context? = null): String {
    val soul = loadSoul(context).trim()
    val trimmed = base.trimEnd()
    if (soul.isEmpty()) return trimmed
    return "$trimmed\n\n---\n\n# 灵魂原则（必须遵守）\n\n$soul\n"
}

fun isUnlimitedLeaseTtl(raw: Any?): Boolean {
    val n = when (raw) {
        null -> return false
        is Number -> raw.toInt()
        is JsonPrimitive -> raw.intOrNull ?: raw.doubleOrNull?.toInt()
            ?: raw.contentOrNull?.toIntOrNull()
        is String -> raw.toIntOrNull()
        else -> null
    } ?: return false
    return n >= LEASE_UNLIMITED
}

fun toolRequestsUnlimitedOccupy(action: String, parsed: JsonObject): Boolean {
    if (action.lowercase().trim() != "occupy") return false
    var ttl: Any? = parsed["ttl"]
    if (ttl == null) {
        ttl = parsed["args"]?.jsonObject?.get("ttl")
    }
    val value = when (ttl) {
        is JsonPrimitive -> ttl
        else -> ttl
    }
    return isUnlimitedLeaseTtl(value)
}
