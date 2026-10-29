package com.bmahs.agent.protocol

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import java.net.URI

val JSON = Json {
    ignoreUnknownKeys = true
    isLenient = true
    encodeDefaults = true
}

val JSON_PRETTY = Json(JSON) {
    prettyPrint = true
}

fun prettyJson(el: JsonElement): String =
    JSON_PRETTY.encodeToString(JsonElement.serializer(), el)

fun prettyJson(text: String): String {
    val trimmed = text.trim()
    if (trimmed.isEmpty()) return ""
    return try {
        prettyJson(JSON.parseToJsonElement(trimmed))
    } catch (_: Exception) {
        trimmed
    }
}

fun parseJsonObject(text: String): JsonObject? {
    val trimmed = text.trim()
    if (trimmed.isEmpty()) return null
    return try {
        val el = JSON.parseToJsonElement(trimmed)
        el as? JsonObject
    } catch (_: Exception) {
        null
    }
}

fun jsonStatus(text: String): String {
    val stripped = text.trim()
    if (stripped.isEmpty()) return "empty"
    if (!stripped.startsWith("{")) return "invalid"
    return try {
        val el = JSON.parseToJsonElement(stripped)
        if (el is JsonObject) "ok" else "invalid"
    } catch (_: Exception) {
        "incomplete"
    }
}

/** Return the first present non-null value among [keys]. */
fun JsonObject.pick(vararg keys: String): JsonElement? {
    for (key in keys) {
        val v = this[key]
        if (v != null && v !is JsonNull) return v
    }
    return null
}

fun JsonObject.pickStr(vararg keys: String): String? {
    for (key in keys) {
        val v = str(key)
        if (v != null) return v
    }
    return null
}

fun parseUdp(raw: ByteArray): JsonObject? {
    if (raw.size > MAX_UDP_BYTES) return null
    val text = raw.toString(Charsets.UTF_8)
    val data = parseJsonObject(text) ?: return null
    val version = data.pick("version", "v")?.jsonPrimitive?.intOrNull
    if (version != VERSION) return null
    if (!protoOk(data.pickStr("protocol", "proto"))) return null
    if (data.str("kind") !in UDP_KINDS) return null
    if (data.str("id").isNullOrEmpty()) return null
    if (data.pick("timestamp", "ts") == null) return null
    return data
}

fun buildQuery(agentId: String, want: String = "*"): JsonObject {
    val ts = nowTs()
    return buildJsonObject {
        put("version", JsonPrimitive(VERSION))
        put("v", JsonPrimitive(VERSION))
        put("protocol", JsonPrimitive(PROTO))
        put("proto", JsonPrimitive(PROTO))
        put("kind", JsonPrimitive("query"))
        put("timestamp", JsonPrimitive(ts))
        put("ts", JsonPrimitive(ts))
        put("id", JsonPrimitive(agentId))
        put("want", JsonPrimitive(want.ifBlank { "*" }))
    }
}

fun dumps(obj: JsonObject): ByteArray =
    JSON.encodeToString(JsonObject.serializer(), obj).toByteArray(Charsets.UTF_8)

fun parseControlUri(control: String): Pair<String, Int> {
    if (control.isBlank()) throw IllegalArgumentException("empty control uri")
    val parsed = URI(control)
    val scheme = (parsed.scheme ?: "tcp").lowercase()
    if (scheme != "tcp") throw IllegalArgumentException("unsupported control scheme: $scheme")
    val host = parsed.host ?: throw IllegalArgumentException("invalid control uri: $control")
    val port = parsed.port
    if (port <= 0) throw IllegalArgumentException("invalid control uri: $control")
    return host to port
}

fun stripSecret(el: JsonElement): JsonElement = stripKeys(el, setOf("token"))

/** Occupy token and UI channel stay out of model context. Keep stream / stream_token for route. */
fun stripForLlm(el: JsonElement): JsonElement = stripKeys(el, setOf("token", "ui"))

private fun stripKeys(el: JsonElement, banned: Set<String>): JsonElement = when (el) {
    is JsonObject -> JsonObject(
        el.filterKeys { it !in banned }.mapValues { stripKeys(it.value, banned) },
    )
    is JsonArray -> JsonArray(el.map { stripKeys(it, banned) })
    else -> el
}

fun JsonObject.str(key: String): String? = this[key]?.jsonPrimitive?.contentOrNull

fun JsonObject.int(key: String): Int? = this[key]?.jsonPrimitive?.intOrNull

fun JsonObject.long(key: String): Long? = this[key]?.jsonPrimitive?.longOrNull

fun JsonObject.double(key: String): Double? = this[key]?.jsonPrimitive?.doubleOrNull

fun JsonObject.bool(key: String, default: Boolean = false): Boolean {
    val p = this[key] as? JsonPrimitive ?: return default
    p.booleanOrNull?.let { return it }
    return p.contentOrNull?.lowercase() in setOf("1", "true")
}

fun JsonObject.obj(key: String): JsonObject? = this[key] as? JsonObject

fun JsonObject.arr(key: String): JsonArray? = this[key] as? JsonArray

fun JsonElement?.asString(): String? = (this as? JsonPrimitive)?.contentOrNull

fun JsonElement?.asDouble(): Double? = (this as? JsonPrimitive)?.doubleOrNull

fun JsonObject.toMap(): Map<String, JsonElement> = this

fun jsonOf(vararg pairs: Pair<String, Any?>): JsonObject = buildJsonObject {
    for ((k, v) in pairs) {
        when (v) {
            null -> put(k, JsonNull)
            is JsonElement -> put(k, v)
            is String -> put(k, JsonPrimitive(v))
            is Number -> put(k, JsonPrimitive(v))
            is Boolean -> put(k, JsonPrimitive(v))
        }
    }
}
