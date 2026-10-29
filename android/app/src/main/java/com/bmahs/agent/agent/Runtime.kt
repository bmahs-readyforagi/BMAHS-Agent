package com.bmahs.agent.agent

import android.util.Log
import com.bmahs.agent.net.Discovery
import com.bmahs.agent.net.SessionPool
import com.bmahs.agent.protocol.DeviceCatalog
import com.bmahs.agent.protocol.JSON
import com.bmahs.agent.protocol.LEASE_UNLIMITED
import com.bmahs.agent.protocol.parseJsonObject
import com.bmahs.agent.protocol.str
import com.bmahs.agent.protocol.stripForLlm
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonPrimitive

class AgentRuntime(
    private val llm: FailoverLlmClient,
    private val catalog: DeviceCatalog,
    discovery: Discovery,
    pool: SessionPool,
    agentId: String,
    private val autoRelease: Boolean = true,
    private val appContext: android.content.Context? = null,
) {
    val tools = ToolRuntime(catalog, pool, discovery, agentId)
    val history = mutableListOf<JsonObject>()

    fun reset() {
        history.clear()
        tools.todo.clear()
    }

    private fun systemContent(): String =
        buildSystemPrompt(SYSTEM_PROMPT, appContext) + "\n\n" + catalogPrompt(catalog.list()) + "\n\n" + tools.todo.promptBlock()

    private fun messages(userText: String): MutableList<JsonObject> {
        val out = mutableListOf(
            buildJsonObject {
                put("role", JsonPrimitive("system"))
                put("content", JsonPrimitive(systemContent()))
            },
        )
        out += history
        out += buildJsonObject {
            put("role", JsonPrimitive("user"))
            put("content", JsonPrimitive(userText))
        }
        return out
    }

    private fun refreshSystem(messages: MutableList<JsonObject>) {
        messages[0] = buildJsonObject {
            put("role", JsonPrimitive("system"))
            put("content", JsonPrimitive(systemContent()))
        }
    }

    fun run(
        userText: String,
        confirm: suspend (String, String) -> Boolean,
        maxRounds: Int = 8,
    ): Flow<JsonObject> = flow {
        tools.todo.clear()
        val messages = messages(userText)
        tools.resetTurn()
        val assistantText = mutableListOf<String>()
        Log.i(TAG, "chat start chars=${userText.length}")
        try {
            var roundNo = 0
            var llmFailed = false
            var continues = 0
            outer@ while (true) {
                loop@ for (round in 1..maxRounds) {
                    currentCoroutineContext().ensureActive()
                    roundNo += 1
                    refreshSystem(messages)
                    val llmTools = tools.llmTools()
                    val textParts = mutableListOf<String>()
                    var toolCalls: JsonArray? = null
                    llm.chatStream(messages, llmTools).collect { event ->
                        currentCoroutineContext().ensureActive()
                        when (event.str("type")) {
                            "text" -> {
                                val t = event.str("text").orEmpty()
                                textParts += t
                                emit(event)
                            }
                            "tool_calls" -> toolCalls = event["tool_calls"] as? JsonArray
                            "failover" -> emit(event)
                            "error" -> {
                                emit(event)
                                llmFailed = true
                            }
                        }
                    }
                    if (llmFailed) break@loop
                    val content = textParts.joinToString("")
                    if (content.isNotEmpty()) assistantText += content
                    val calls = toolCalls
                    if (calls == null || calls.isEmpty()) break@loop
                    messages += buildJsonObject {
                        put("role", JsonPrimitive("assistant"))
                        put("content", if (content.isEmpty()) JsonPrimitive("") else JsonPrimitive(content))
                        put("tool_calls", calls)
                    }
                    for (callEl in calls) {
                        currentCoroutineContext().ensureActive()
                        val call = callEl as? JsonObject ?: continue
                        val fn = call["function"] as? JsonObject ?: JsonObject(emptyMap())
                        val name = fn.str("name").orEmpty()
                        val rawArgs = fn["arguments"] ?: JsonPrimitive("{}")
                        val rawText = rawArgs.jsonPrimitive.contentOrNull ?: "{}"
                        Log.i(TAG, "tool call $name ${rawText.take(400)}")
                        emit(
                            buildJsonObject {
                                put("type", JsonPrimitive("tool"))
                                put("name", JsonPrimitive(name))
                                put("arguments", JsonPrimitive(rawText))
                                put("status", JsonPrimitive("running"))
                            },
                        )
                        val parsedOrNull = parseJsonObject(rawText)
                        val parsed = when {
                            parsedOrNull != null -> parsedOrNull
                            name == "bmahs_todo" -> {
                                val salvaged = salvageTodoArgs(rawText)
                                if (salvaged == null) {
                                    val bad = buildJsonObject {
                                        put("ok", JsonPrimitive(false))
                                        put("error", JsonPrimitive(TODO_JSON_TRUNCATED_ERROR))
                                    }
                                    emit(
                                        buildJsonObject {
                                            put("type", JsonPrimitive("tool_result"))
                                            put("name", JsonPrimitive(name))
                                            put("result", bad)
                                        },
                                    )
                                    messages += buildJsonObject {
                                        put("role", JsonPrimitive("tool"))
                                        put("tool_call_id", JsonPrimitive(call.str("id") ?: name))
                                        put("content", JsonPrimitive(JSON.encodeToString(JsonObject.serializer(), bad)))
                                    }
                                    continue
                                }
                                salvaged
                            }
                            else -> JsonObject(emptyMap())
                        }
                        val target = actionFromTool(name, parsed)
                        var argsForExec: kotlinx.serialization.json.JsonElement = parsed
                        if (target != null) {
                            val (deviceId, action) = target
                            val device = catalog.get(deviceId)
                            var needConfirm = device?.security != null && action in device.security!!.confirm
                            var confirmLabel = action
                            if (toolRequestsUnlimitedOccupy(action, parsed) && tools.pool.maxOccupyTtl >= LEASE_UNLIMITED) {
                                needConfirm = true
                                confirmLabel = UNLIMITED_LEASE_CONFIRM_LABEL
                            }
                            if (needConfirm) {
                                val ok = confirm(deviceId, confirmLabel)
                                currentCoroutineContext().ensureActive()
                                if (!ok) {
                                    val denied = buildJsonObject {
                                        put("ok", JsonPrimitive(false))
                                        put("code", JsonPrimitive("denied"))
                                        put("error", JsonPrimitive("用户拒绝确认"))
                                    }
                                    emit(
                                        buildJsonObject {
                                            put("type", JsonPrimitive("tool_result"))
                                            put("name", JsonPrimitive(name))
                                            put("result", denied)
                                        },
                                    )
                                    messages += buildJsonObject {
                                        put("role", JsonPrimitive("tool"))
                                        put("tool_call_id", JsonPrimitive(call.str("id") ?: name))
                                        put("content", JsonPrimitive(JSON.encodeToString(JsonObject.serializer(), denied)))
                                    }
                                    continue
                                }
                                val patched = parsed.toMutableMap()
                                if (name == "bmahs_call") {
                                    val nested = (parsed["args"] as? JsonObject)?.toMutableMap() ?: mutableMapOf()
                                    nested["_confirmed"] = JsonPrimitive(true)
                                    patched["args"] = JsonObject(nested)
                                } else {
                                    patched["_confirmed"] = JsonPrimitive(true)
                                }
                                argsForExec = JsonObject(patched)
                            }
                        }
                        val result = stripForLlm(tools.execute(name, argsForExec)) as JsonObject
                        currentCoroutineContext().ensureActive()
                        val preview = JSON.encodeToString(JsonObject.serializer(), result).take(400)
                        Log.i(TAG, "tool result $name $preview")
                        emit(
                            buildJsonObject {
                                put("type", JsonPrimitive("tool_result"))
                                put("name", JsonPrimitive(name))
                                put("result", result)
                            },
                        )
                        if (name == "bmahs_todo" && result["ok"]?.jsonPrimitive?.booleanOrNull == true) {
                            emit(
                                buildJsonObject {
                                    put("type", JsonPrimitive("todo"))
                                    put("status", JsonPrimitive("updated"))
                                    put("board", tools.todo.asJson())
                                },
                            )
                        }
                        messages += buildJsonObject {
                            put("role", JsonPrimitive("tool"))
                            put("tool_call_id", JsonPrimitive(call.str("id") ?: name))
                            put("content", JsonPrimitive(JSON.encodeToString(JsonObject.serializer(), result)))
                        }
                    }
                }
                if (llmFailed) break@outer
                if (tools.todo.hasOpenSteps() && continues < MAX_TODO_CONTINUES) {
                    continues += 1
                    val nudge = tools.todo.continuePrompt()
                    Log.i(TAG, "todo continue $continues/$MAX_TODO_CONTINUES")
                    emit(
                        buildJsonObject {
                            put("type", JsonPrimitive("todo"))
                            put("status", JsonPrimitive("continue"))
                            put("text", JsonPrimitive(nudge))
                            put("board", tools.todo.asJson())
                        },
                    )
                    messages += buildJsonObject {
                        put("role", JsonPrimitive("user"))
                        put("content", JsonPrimitive(nudge))
                    }
                    continue@outer
                }
                if (tools.todo.hasOpenSteps()) {
                    emit(
                        buildJsonObject {
                            put("type", JsonPrimitive("todo"))
                            put("status", JsonPrimitive("incomplete"))
                            put("board", tools.todo.asJson())
                        },
                    )
                }
                break@outer
            }
            currentCoroutineContext().ensureActive()
            if (!llmFailed) {
                val final = assistantText.joinToString("").trim()
                history += buildJsonObject {
                    put("role", JsonPrimitive("user"))
                    put("content", JsonPrimitive(userText))
                }
                if (final.isNotEmpty()) {
                    history += buildJsonObject {
                        put("role", JsonPrimitive("assistant"))
                        put("content", JsonPrimitive(final))
                    }
                }
                if (history.size > 40) {
                    val keep = history.takeLast(40)
                    history.clear()
                    history += keep
                }
                Log.i(TAG, "chat done chars=${final.length} rounds=$roundNo continues=$continues")
            }
            emit(buildJsonObject { put("type", JsonPrimitive("done")) })
        } finally {
            if (autoRelease) tools.releaseTurn()
        }
    }.flowOn(Dispatchers.IO)

    companion object {
        private const val TAG = "bmahs.agent.runtime"
        private const val MAX_TODO_CONTINUES = 2
    }
}
