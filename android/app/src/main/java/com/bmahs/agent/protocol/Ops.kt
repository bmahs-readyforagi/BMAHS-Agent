package com.bmahs.agent.protocol

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.jsonPrimitive

data class OpArg(
    val name: String,
    val type: String = "string",
    val required: Boolean = false,
    val desc: String = "",
    val min: Double? = null,
    val max: Double? = null,
    val enum: List<String>? = null,
    val unit: String? = null,
    val example: JsonElement? = null,
    val default: JsonElement? = null,
) {
    fun jsonSchemaType(): String = when (type) {
        "int", "integer" -> "integer"
        "number", "float" -> "number"
        "bool", "boolean" -> "boolean"
        "object" -> "object"
        "array" -> "array"
        else -> "string"
    }

    fun toJsonSchema(): JsonObject = buildJsonObject {
        put("type", JsonPrimitive(jsonSchemaType()))
        val parts = buildList {
            if (desc.isNotBlank()) add(desc)
            if (!unit.isNullOrBlank()) add("单位 $unit")
            if (example != null) add("示例 ${example.asString() ?: example}")
            if (default != null) add("缺省 ${default.asString() ?: default}")
        }
        if (parts.isNotEmpty()) put("description", JsonPrimitive(parts.joinToString("；")))
        if (min != null) put("minimum", JsonPrimitive(min))
        if (max != null) put("maximum", JsonPrimitive(max))
        if (!enum.isNullOrEmpty()) {
            put("enum", buildJsonArray { enum.forEach { add(JsonPrimitive(it)) } })
        }
    }

    fun toPublic(includeRequired: Boolean = true): JsonObject = buildJsonObject {
        put("name", JsonPrimitive(name))
        put("type", JsonPrimitive(type))
        put("desc", JsonPrimitive(desc))
        put("description", JsonPrimitive(desc))
        if (includeRequired) put("required", JsonPrimitive(required))
        if (min != null) put("min", JsonPrimitive(min))
        if (max != null) put("max", JsonPrimitive(max))
        if (!enum.isNullOrEmpty()) {
            put("enum", buildJsonArray { enum.forEach { add(JsonPrimitive(it)) } })
        }
        if (!unit.isNullOrBlank()) put("unit", JsonPrimitive(unit))
        if (example != null) put("example", example)
        if (default != null) put("default", default)
    }
}

data class Op(
    val name: String,
    val desc: String,
    val args: List<OpArg> = emptyList(),
    val result: String = "",
    val returns: List<OpArg> = emptyList(),
    val anyOf: List<String> = emptyList(),
    val typed: Boolean = true,
) {
    fun toPublic(): JsonObject = buildJsonObject {
        put("name", JsonPrimitive(name))
        put("desc", JsonPrimitive(desc))
        put("description", JsonPrimitive(desc))
        put("args", buildJsonArray { args.forEach { add(it.toPublic()) } })
        put("result", JsonPrimitive(result))
        put("returns", buildJsonArray { returns.forEach { add(it.toPublic(includeRequired = false)) } })
        if (anyOf.isNotEmpty()) {
            put("any_of", buildJsonArray { anyOf.forEach { add(JsonPrimitive(it)) } })
        }
    }

    companion object {
        fun from(data: JsonObject): Op? {
            val name = data.str("name")?.lowercase() ?: return null
            if (name.isBlank()) return null
            val desc = data.pickStr("description", "desc") ?: name
            val (args, argsTyped) = normalizeFields(data["args"], asArgs = true)
            val (returns, retTyped) = normalizeFields(data["returns"], asArgs = false)
            val anyOf = (data.arr("any_of") ?: JsonArray(emptyList())).mapNotNull {
                it.jsonPrimitive.contentOrNull
            }
            val result = data.str("result") ?: ""
            return Op(name, desc, args, result, returns, anyOf, argsTyped && retTyped)
        }
    }
}

data class Security(
    val scope: String = "lan",
    val auth: String = "none",
    val occupancy: String = OCCUPANCY_EXCLUSIVE,
    val allow: List<String> = emptyList(),
    val deny: List<String> = emptyList(),
    val confirm: List<String> = emptyList(),
    val confirmTimeout: Int = 30,
    val notes: String = "",
) {
    fun toPublic(): JsonObject = buildJsonObject {
        put("scope", JsonPrimitive(scope))
        put("auth", JsonPrimitive(auth))
        put("occupancy", JsonPrimitive(occupancy))
        put("allow", buildJsonArray { allow.forEach { add(JsonPrimitive(it)) } })
        put("deny", buildJsonArray { deny.forEach { add(JsonPrimitive(it)) } })
        put("confirm", buildJsonArray { confirm.forEach { add(JsonPrimitive(it)) } })
        put("confirm_timeout", JsonPrimitive(confirmTimeout))
        put("notes", JsonPrimitive(notes))
    }

    companion object {
        fun from(data: JsonElement?): Security {
            val obj = data as? JsonObject ?: return Security()
            fun names(key: String) =
                (obj.arr(key) ?: JsonArray(emptyList())).mapNotNull { it.jsonPrimitive.contentOrNull }
            val rawCt = obj.int("confirm_timeout") ?: obj.double("confirm_timeout")?.toInt()
            val confirmTimeout = when {
                rawCt == null -> 30
                else -> rawCt.coerceIn(5, 300)
            }
            return Security(
                scope = obj.str("scope") ?: "lan",
                auth = obj.str("auth") ?: "none",
                occupancy = normalizeOccupancy(obj.str("occupancy")),
                allow = names("allow"),
                deny = names("deny"),
                confirm = names("confirm").map { it.lowercase() },
                confirmTimeout = confirmTimeout,
                notes = obj.str("notes") ?: "",
            )
        }
    }
}

fun normalizeFields(raw: JsonElement?, asArgs: Boolean): Pair<List<OpArg>, Boolean> {
    val list = raw as? JsonArray ?: return emptyList<OpArg>() to true
    if (list.isEmpty()) return emptyList<OpArg>() to true
    val out = mutableListOf<OpArg>()
    var typed = true
    for (item in list) {
        when (item) {
            is JsonPrimitive -> {
                typed = false
                val name = item.contentOrNull ?: continue
                out += OpArg(name = name, type = "string", required = false, desc = "")
            }
            is JsonObject -> {
                val name = item.str("name") ?: continue
                val enumVals = (item.arr("enum"))?.mapNotNull { it.jsonPrimitive.contentOrNull }
                out += OpArg(
                    name = name,
                    type = item.str("type") ?: "string",
                    required = if (asArgs) item.bool("required") else false,
                    desc = item.pickStr("description", "desc") ?: "",
                    min = item["min"]?.jsonPrimitive?.doubleOrNull,
                    max = item["max"]?.jsonPrimitive?.doubleOrNull,
                    enum = enumVals,
                    unit = item.str("unit"),
                    example = item["example"],
                    default = item["default"],
                )
            }
            else -> typed = false
        }
    }
    return out to typed
}

fun parseOps(raw: JsonElement?): List<Op> {
    val list = raw as? JsonArray ?: return emptyList()
    return list.mapNotNull { (it as? JsonObject)?.let(Op::from) }
}
