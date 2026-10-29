package com.bmahs.agent.agent

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

data class TodoStep(
    var id: String,
    var title: String,
    var status: String = "pending",
    var note: String = "",
)

/** Keep todo text short so tool args / system prompt stay within context. */
private const val MAX_GOAL_CHARS = 160
private const val MAX_TITLE_CHARS = 40
private const val MAX_NOTE_CHARS = 120
private const val MAX_STEPS = 12

const val TODO_JSON_TRUNCATED_ERROR =
    "bmahs_todo 参数不是合法 JSON（常见于 title 过长被截断）。" +
        "请用简短步骤重新 replace：每步 title ≤40 字，禁止在 title 里写条件分支或重复「若…则…」。"

private fun clipTodoText(raw: String?, limit: Int): String {
    var value = raw?.trim().orEmpty()
    if (value.contains('若') && (value.contains('则') || value.contains("若需") || value.contains("若无"))) {
        val idx = value.indexOf('若')
        if (idx > 4) {
            value = value.substring(0, idx).trimEnd('，', ',', '。', '.', ';', '；', '、', ' ')
        }
    }
    if (value.length <= limit) return value
    val cut = value.indexOf('。')
    if (cut in 1 until limit) return value.substring(0, cut + 1)
    return value.take((limit - 1).coerceAtLeast(0)).trimEnd() + "…"
}

private fun readJsonStringPrefix(raw: String, start: Int, cap: Int = 500): String {
    if (start < 0 || start >= raw.length) return ""
    val out = StringBuilder()
    var i = start
    while (i < raw.length && out.length < cap) {
        val ch = raw[i]
        if (ch == '\\' && i + 1 < raw.length) {
            out.append(raw[i + 1])
            i += 2
            continue
        }
        if (ch == '"') break
        out.append(ch)
        i++
    }
    return out.toString()
}

/**
 * Rebuild a minimal valid bmahs_todo payload from truncated / runaway JSON.
 * Returns null if action cannot be recovered.
 */
fun salvageTodoArgs(raw: String): JsonObject? {
    val text = raw.trim()
    if (text.isEmpty()) return null
    val actionM = Regex(""""action"\s*:\s*"(\w+)"""").find(text) ?: return null
    val action = actionM.groupValues[1].trim().lowercase()
    if (action == "clear") {
        return buildJsonObject {
            put("action", JsonPrimitive("clear"))
            put("_salvaged", JsonPrimitive(true))
        }
    }
    var goal = ""
    Regex(""""goal"\s*:\s*"""").find(text)?.let { m ->
        goal = clipTodoText(readJsonStringPrefix(text, m.range.last + 1), MAX_GOAL_CHARS)
    }
    if (action == "update") {
        return buildJsonObject {
            put("action", JsonPrimitive("update"))
            if (goal.isNotEmpty()) put("goal", JsonPrimitive(goal))
            put("_salvaged", JsonPrimitive(true))
        }
    }
    if (action != "replace") return null
    var sid = "1"
    Regex(""""id"\s*:\s*"([^"]*)"""").find(text)?.groupValues?.getOrNull(1)?.trim()?.takeIf { it.isNotEmpty() }?.let {
        sid = it.take(32)
    }
    var title = ""
    Regex(""""title"\s*:\s*"""").find(text)?.let { m ->
        title = clipTodoText(readJsonStringPrefix(text, m.range.last + 1), MAX_TITLE_CHARS)
    }
    if (title.isEmpty()) title = clipTodoText(goal, MAX_TITLE_CHARS).ifBlank { "执行目标" }
    return buildJsonObject {
        put("action", JsonPrimitive("replace"))
        put("goal", JsonPrimitive(goal.ifBlank { title }))
        put(
            "steps",
            buildJsonArray {
                add(
                    buildJsonObject {
                        put("id", JsonPrimitive(sid))
                        put("title", JsonPrimitive(title))
                        put("status", JsonPrimitive("pending"))
                    },
                )
            },
        )
        put("_salvaged", JsonPrimitive(true))
    }
}

class TaskBoard {
    var goal: String = ""
    val steps = mutableListOf<TodoStep>()

    fun clear() {
        goal = ""
        steps.clear()
    }

    fun hasOpenSteps(): Boolean = steps.any { it.status == "pending" || it.status == "running" }

    fun nextStep(): TodoStep? = steps.firstOrNull { it.status == "pending" || it.status == "running" }

    fun asJson(): JsonObject = buildJsonObject {
        put("goal", JsonPrimitive(goal))
        put("open", JsonPrimitive(hasOpenSteps()))
        put(
            "steps",
            buildJsonArray {
                steps.forEach { step ->
                    add(
                        buildJsonObject {
                            put("id", JsonPrimitive(step.id))
                            put("title", JsonPrimitive(step.title))
                            put("status", JsonPrimitive(step.status))
                            put("note", JsonPrimitive(step.note))
                        },
                    )
                }
            },
        )
    }

    fun promptBlock(): String {
        if (steps.isEmpty()) {
            return "【任务清单】当前无进行中的多步任务。若用户目标需要两步及以上设备操作，必须先调用 bmahs_todo（action=replace）列出步骤，再执行。步骤 title 须短（≤40 字），禁止写条件分支。"
        }
        val lines = mutableListOf("【任务清单】goal=${goal.ifBlank { "（未写）" }}")
        for (step in steps) {
            val mark = when (step.status) {
                "done" -> "[x]"
                "blocked" -> "[!]"
                "running" -> "[~]"
                else -> "[ ]"
            }
            val extra = if (step.note.isNotBlank()) " — ${step.note}" else ""
            lines += "  $mark ${step.id}: ${step.title} (${step.status})$extra"
        }
        val nxt = nextStep()
        lines += if (nxt != null) {
            "【下一步】必须立刻调用工具推进：${nxt.id} ${nxt.title}。禁止在清单未完成时只做文字总结。"
        } else if (steps.any { it.status == "blocked" }) {
            "【任务阻塞】向用户说明 blocked 原因，不要假装成功。"
        } else {
            "【任务完成】清单步骤均已 done。"
        }
        return lines.joinToString("\n")
    }

    fun continuePrompt(): String {
        val nxt = nextStep()
        val nxtS = if (nxt != null) "${nxt.id} ${nxt.title}" else "（检查 blocked 步骤）"
        return "系统续跑：任务清单尚未完成，禁止只做文字总结。请立即调用工具执行下一步：$nxtS。完成后用 bmahs_todo action=update 将该步标为 done；无法继续则标 blocked 并说明原因。"
    }

    fun apply(args: JsonObject): JsonObject {
        val salvaged = args["_salvaged"]?.jsonPrimitive?.booleanOrNull == true
        val clean = if (args.containsKey("_salvaged")) {
            JsonObject(args.filterKeys { it != "_salvaged" })
        } else {
            args
        }
        val action = clean["action"]?.jsonPrimitive?.contentOrNull?.trim()?.lowercase().orEmpty()
        val result = when (action) {
            "clear" -> {
                clear()
                buildJsonObject {
                    put("ok", JsonPrimitive(true))
                    put("action", JsonPrimitive("clear"))
                    asJson().forEach { put(it.key, it.value) }
                }
            }
            "replace" -> replace(clean)
            "update" -> update(clean)
            else -> buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("error", JsonPrimitive("action 须为 replace、update 或 clear"))
            }
        }
        if (salvaged && result["ok"]?.jsonPrimitive?.booleanOrNull == true) {
            return buildJsonObject {
                result.forEach { put(it.key, it.value) }
                put("note", JsonPrimitive("已自动缩短过长 title；请勿再写若则分支，后续用短 title 的 update"))
            }
        }
        return result
    }

    private fun normStatus(raw: String?): String {
        val text = (raw ?: "pending").trim().lowercase()
        return when (text) {
            "todo", "open" -> "pending"
            "complete", "completed", "ok" -> "done"
            "fail", "failed", "error" -> "blocked"
            "pending", "done", "blocked", "running" -> text
            else -> "pending"
        }
    }

    private fun parseSteps(raw: JsonArray?): Pair<List<TodoStep>, String?> {
        if (raw == null || raw.isEmpty()) return emptyList<TodoStep>() to "steps 必须是非空数组"
        if (raw.size > MAX_STEPS) return emptyList<TodoStep>() to "steps 最多 $MAX_STEPS 步，请拆成更短的步骤"
        val out = mutableListOf<TodoStep>()
        val seen = mutableSetOf<String>()
        raw.forEachIndexed { index, el ->
            val obj = el as? JsonObject ?: return emptyList<TodoStep>() to "steps[$index] 须为对象"
            var sid = obj["id"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty().ifBlank { "s${index + 1}" }
            if (sid in seen) sid = "${sid}_${index + 1}"
            seen += sid
            val title = clipTodoText(
                obj["title"]?.jsonPrimitive?.contentOrNull
                    ?: obj["name"]?.jsonPrimitive?.contentOrNull
                    ?: sid,
                MAX_TITLE_CHARS,
            ).ifBlank { sid }
            out += TodoStep(
                id = sid,
                title = title,
                status = normStatus(obj["status"]?.jsonPrimitive?.contentOrNull),
                note = clipTodoText(obj["note"]?.jsonPrimitive?.contentOrNull, MAX_NOTE_CHARS),
            )
        }
        return out to null
    }

    private fun replace(args: JsonObject): JsonObject {
        val (parsed, err) = parseSteps(args["steps"] as? JsonArray)
        if (err != null) {
            return buildJsonObject {
                put("ok", JsonPrimitive(false))
                put("error", JsonPrimitive(err))
            }
        }
        goal = clipTodoText(args["goal"]?.jsonPrimitive?.contentOrNull, MAX_GOAL_CHARS)
        steps.clear()
        steps += parsed
        return buildJsonObject {
            put("ok", JsonPrimitive(true))
            put("action", JsonPrimitive("replace"))
            asJson().forEach { put(it.key, it.value) }
        }
    }

    private fun update(args: JsonObject): JsonObject {
        args["goal"]?.jsonPrimitive?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }?.let {
            goal = clipTodoText(it, MAX_GOAL_CHARS)
        }
        val raw = args["steps"] as? JsonArray ?: return buildJsonObject {
            put("ok", JsonPrimitive(true))
            put("action", JsonPrimitive("update"))
            asJson().forEach { put(it.key, it.value) }
        }
        val byId = steps.associateBy { it.id }.toMutableMap()
        for (el in raw) {
            val obj = el as? JsonObject ?: continue
            val sid = obj["id"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
            if (sid.isEmpty()) continue
            val existing = byId[sid]
            if (existing == null) {
                val step = TodoStep(
                    id = sid,
                    title = clipTodoText(
                        obj["title"]?.jsonPrimitive?.contentOrNull ?: sid,
                        MAX_TITLE_CHARS,
                    ).ifBlank { sid },
                    status = normStatus(obj["status"]?.jsonPrimitive?.contentOrNull),
                    note = clipTodoText(obj["note"]?.jsonPrimitive?.contentOrNull, MAX_NOTE_CHARS),
                )
                steps += step
                byId[sid] = step
                continue
            }
            obj["title"]?.jsonPrimitive?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() }?.let {
                existing.title = clipTodoText(it, MAX_TITLE_CHARS).ifBlank { existing.title }
            }
            if (obj.containsKey("status")) existing.status = normStatus(obj["status"]?.jsonPrimitive?.contentOrNull)
            if (obj.containsKey("note")) {
                existing.note = clipTodoText(obj["note"]?.jsonPrimitive?.contentOrNull, MAX_NOTE_CHARS)
            }
        }
        return buildJsonObject {
            put("ok", JsonPrimitive(true))
            put("action", JsonPrimitive("update"))
            asJson().forEach { put(it.key, it.value) }
        }
    }
}
