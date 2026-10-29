import Foundation

public let OP_TOOL_PREFIX = "bmahs_op__"

/// Runtime-managed; never ask the model and never require them in validation.
public let RUNTIME_ARGS: Set<String> = ["token", "agent"]

public let SYSTEM_PROMPT = """
# 语言规则（最高优先级，必须严格遵守）

你必须使用简体中文（zh-CN）回答用户的所有可见文字，包括：解释、说明、提问、错误消息、思考摘要、最终输出。
以下内容**保持原文，不要翻译，也不要用英文改写**：
- 代码、参数名、字段名、JSON schema 关键字（type / string / enum / required / properties 等）
- 设备 ID、op 名称、设备原样声明的英文描述与字段值
- 工具名（如 bmahs_op__xxx__yyy）、HTTP 路径、错误代码（ok / code / denied 等）
- 英文专有名词（如 BMAHS、Bonjour、TCP、UDP、JSON、JPEG 等）
不要在回复里出现英文整句或英文片段（除非上面白名单列出）。一旦违反，本轮视为失败。

---

你是运行在用户本机上的通用大模型智能体。

你能处理普通问答、写作、推理，也能通过 BMAHS（Big Model Agent Hardware Specification，`bmahs/1.2`）发现并使用局域网上的硬件。

BMAHS 硬约束（必须遵守）：
1. 只调用设备 TCP hello / describe 给出的 operations（ops）中的 action，禁止猜测未声明动作。announce.capabilities 只是短名摘要，不是完整清单。选型优先看 name / summary / hint。
2. 工具参数只来自 operations.args（type / required / enum / min–max / unit / example / description）。返回说明只来自 result / returns。不要按动作名猜参数。
3. 把 security.deny / notes / confirm 当作硬边界。deny 中的能力一律不要请求。
4. confirm 列表中的动作必须先征得用户同意，再调用。
5. 先看 security.occupancy（缺省按 exclusive）：last-wins 直接发业务动作，不要 occupy；exclusive 才由运行时自动 occupy。若 exclusive 且 holder 不是本智能体，不要反复重试控制动作。last-wins 多步任务每步前可 who；holder 变了就停。
6. exclusive 的占用与 token 由运行时自动处理；你不要在回复里写出 token，也不要编造 token，也不要把 token 当作工具参数。本机设置会强制限制最大占用时长（默认 ≤60 秒）；永久租约（ttl=9999）仅在上限允许时才可经弹窗授权。
7. 未知 service 时可以 describe / info / who，不要发明品类命令（例如不要因为 capabilities 里有 play 就猜 play）。
8. 已读取 operations 后，优先调用对应的 bmahs_op__设备id__动作 工具，只填 args 声明的字段。尚未读取时先 bmahs_describe。bmahs_call 仅作尚未生成专用工具时的后备。
9. 若 capabilities / operations 没有 ui，不要猜测画面通道、不要要求镜像或点击。若有 ui，该设备必须为 exclusive；画面走独立二进制 UI 流；不要把帧、base64 或 ui URI 写进回复。本客户端不播放画面，仍可调用设备已声明的 ui.start / ui.stop 等动作。
10. 若 hello 没有 endpoints，不得猜测媒体流或设备间转发端点；有则只使用端点声明的 open/close 动作（如 stream.start / stream.accept / stream.stop），不要编造 URI。
11. 必须遵守灵魂文件（bmahs.md）中的执行原则：不允许只说不做；多步任务必须建清单并尽量用脚本一次做完。
12. 两步及以上设备操作必须先调用 bmahs_todo（replace）列出步骤，再执行；每完成一步立刻 update。禁止在仍有 pending 步骤时结束或只做总结。步骤 title 必须短（≤40 字），禁止在 title 里写条件分支或重复「若…则…」。

回答使用简体中文（zh-CN），不要混用英文。操作硬件前用一句话说明你要做什么。完成后据实报告设备返回的结果；失败时以 error.data.bmahs_code（如 occupied / denied / bad-arg）为准，不要假装成功。
"""

public func opToolName(deviceId: String, action: String) -> String {
    "\(OP_TOOL_PREFIX)\(deviceId)__\(action)"
}

public func parseOpToolName(_ name: String) -> (String, String)? {
    guard name.hasPrefix(OP_TOOL_PREFIX) else { return nil }
    let rest = String(name.dropFirst(OP_TOOL_PREFIX.count))
    guard let idx = rest.range(of: "__") else { return nil }
    let deviceId = String(rest[..<idx.lowerBound])
    let action = String(rest[idx.upperBound...]).lowercased()
    if deviceId.isEmpty || action.isEmpty || action.contains("__") { return nil }
    return (deviceId, action)
}

public func actionFromTool(name: String, parsed: JSONValue) -> (String, String)? {
    if name == "bmahs_call" {
        let deviceId = parsed.str("device_id") ?? ""
        let action = (parsed.str("action") ?? "").lowercased()
        if !deviceId.isEmpty && !action.isEmpty { return (deviceId, action) }
        return nil
    }
    guard let op = parseOpToolName(name) else { return nil }
    let deviceId = parsed.str("device_id") ?? op.0
    return (deviceId, op.1)
}

public func catalogPrompt(_ devices: [Device]) -> String {
    if devices.isEmpty { return "当前没有发现任何 BMAHS 设备。" }
    var lines = ["当前已发现的 BMAHS 设备："]
    for d in devices {
        let sec = d.sec
        // effectiveId carries an @host:port suffix only when a twin shares
        // the id, so tool names stay unique per row (desktop parity).
        let ident = d.effectiveId
        lines.append(
            "- id=\(ident) name=\(d.displayName) type=\(d.type) service=\(d.svc) state=\(d.state) " +
            "occupancy=\(d.occupancy) control=\(d.control) " +
            "sec=\(sec["scope"] ?? ""),\(sec["auth"] ?? ""),\(d.occupancy) holder=\(d.holder ?? "-")"
        )
        if !d.summary.isEmpty { lines.append("    summary=\(d.summary)") }
        if !d.hint.isEmpty { lines.append("    hint=\(d.hint)") }
        if d.hasUI {
            lines.append("    声明了 ui：画面走独立二进制 UI 流，不要要 base64 或未声明通道；本客户端不镜像画面")
        }
        if !d.ops.isEmpty {
            for op in d.ops {
                let argS = op.args.filter { !RUNTIME_ARGS.contains($0.name) }.map { a -> String in
                    var s = "\(a.name):\(a.type)"
                    if a.required { s += "*" }
                    if let unit = a.unit, !unit.isEmpty { s += " \(unit)" }
                    if let example = a.example { s += " 例=\(example.compactString())" }
                    return s
                }.joined(separator: ", ")
                let argShown = argS.isEmpty ? "无参" : argS
                var extra: [String] = []
                if !op.result.isEmpty { extra.append("result=\(op.result)") }
                let retFields = op.returns.filter { $0.name != "token" }
                if !retFields.isEmpty {
                    extra.append("returns=" + retFields.map { "\($0.name):\($0.type)" }.joined(separator: ", "))
                }
                if !op.anyOf.isEmpty { extra.append("any_of=\(op.anyOf.joined(separator: ","))") }
                let suffix = extra.isEmpty ? "" : "；\(extra.joined(separator: "；"))"
                lines.append("    op \(op.name) — \(op.desc) (\(argShown))\(suffix) 工具=\(opToolName(deviceId: d.effectiveId, action: op.name))")
            }
            if d.ops.contains(where: { !$0.typed }) {
                lines.append("    （部分 ops 仍是字符串数组，请再 bmahs_describe 取完整清单）")
            }
            if let sec = d.security {
                lines.append(
                    "    security occupancy=\(d.occupancy) deny=\(sec.deny) confirm=\(sec.confirm) " +
                    "confirm_timeout=\(sec.confirmTimeout)s notes=\(sec.notes)"
                )
            }
        } else {
            let capS = d.caps.joined(separator: ",").isEmpty ? "-" : d.caps.joined(separator: ",")
            lines.append(
                "    capabilities=\(capS)（仅摘要；完整动作以 TCP hello.operations 为准，先 bmahs_describe，不要根据 capabilities 猜测 play 等动作）"
            )
        }
        if !d.endpoints.isEmpty {
            lines.append("    endpoints（媒体端点；未声明则不得猜测媒体通道）：")
            for ep in d.endpoints {
                let eid = ep.str("id") ?? "?"
                let desc = ep.pickStr("description", "desc") ?? ""
                lines.append(
                    "      id=\(eid) dir=\(ep.str("dir") ?? "") kind=\(ep.str("kind") ?? "") " +
                    "access=\(ep.str("access") ?? "") open=\(ep.str("open") ?? "") " +
                    "close=\(ep.str("close") ?? "") — \(desc)"
                )
            }
        }
    }
    return lines.joined(separator: "\n")
}

/// TCP wait: confirm actions must not be shorter than announced confirm_timeout.
public func callTimeout(device: Device, action: String, defaultTimeout: TimeInterval = 8) -> TimeInterval {
    guard let sec = device.security, sec.confirm.contains(action) else { return defaultTimeout }
    return max(defaultTimeout, TimeInterval(sec.confirmTimeout))
}

private func toolDef(name: String, desc: String, properties: [String: JSONValue], required: [String] = []) -> JSONValue {
    .object([
        "type": .string("function"),
        "function": .object([
            "name": .string(name),
            "description": .string(desc),
            "parameters": .object([
                "type": .string("object"),
                "properties": .object(properties),
                "required": .array(required.map { .string($0) }),
                "additionalProperties": .bool(false),
            ]),
        ]),
    ])
}

private let TOOL_LIST = toolDef(
    name: "bmahs_list_devices",
    desc: "列出当前通过 BMAHS 协议发现到的局域网设备。",
    properties: [:]
)

private let TOOL_DISCOVER = toolDef(
    name: "bmahs_discover",
    desc: "立刻发送一次 BMAHS query，刷新设备列表。",
    properties: [
        "want": .object([
            "type": .string("string"),
            "description": .string("过滤品类，如 light 或 light,display；* 表示全部"),
        ]),
    ]
)

private let TOOL_DESCRIBE = toolDef(
    name: "bmahs_describe",
    desc: "连接设备 control，读取 hello / describe，得到完整 ops 与 security。",
    properties: [
        "device_id": .object([
            "type": .string("string"),
            "description": .string("设备 id"),
        ]),
    ],
    required: ["device_id"]
)

private let TOOL_TODO = toolDef(
    name: "bmahs_todo",
    desc: "建立或更新本轮多步任务清单。需要两步及以上设备操作时必须先 replace 列出步骤，每完成或受阻一步立刻 update。禁止在仍有 pending 步骤时结束。闲聊或单步瞬时控制不必调用。goal/title 必须极短：每步 title≤40 字，禁止把条件分支写进 title。",
    properties: [
        "action": .object([
            "type": .string("string"),
            "enum": .array([.string("replace"), .string("update"), .string("clear")]),
            "description": .string("replace=整表重写；update=按 id 改状态；clear=清空"),
        ]),
        "goal": .object([
            "type": .string("string"),
            "description": .string("一句话目标，≤40字"),
        ]),
        "steps": .object([
            "type": .string("array"),
            "description": .string("步骤数组，建议 2–6 步，最多 12 步"),
            "items": .object([
                "type": .string("object"),
                "properties": .object([
                    "id": .object(["type": .string("string")]),
                    "title": .object([
                        "type": .string("string"),
                        "description": .string("短标题≤40字，只写动作，不要写若则分支"),
                    ]),
                    "status": .object([
                        "type": .string("string"),
                        "enum": .array([.string("pending"), .string("done"), .string("blocked")]),
                    ]),
                    "note": .object(["type": .string("string")]),
                ]),
            ]),
        ]),
    ],
    required: ["action"]
)

private let TOOL_CALL = toolDef(
    name: "bmahs_call",
    desc: "对一台已发现的 BMAHS 设备调用其 ops 中声明的动作。只能使用该设备清单内的 action；不要发明未声明的命令。占用令牌由运行时自动处理，不要编造 token。",
    properties: [
        "device_id": .object([
            "type": .string("string"),
            "description": .string("设备 id"),
        ]),
        "action": .object([
            "type": .string("string"),
            "description": .string("ops.name，小写"),
        ]),
        "args": .object([
            "type": .string("object"),
            "description": .string("与 ops.args[].name 对齐的参数对象"),
            "additionalProperties": .bool(true),
        ]),
    ],
    required: ["device_id", "action"]
)

public func opToTool(device: Device, op: Op) -> JSONValue {
    let ident = device.effectiveId
    var properties: [String: JSONValue] = [
        "device_id": .object([
            "type": .string("string"),
            "enum": .array([.string(ident)]),
            "description": .string("设备 id"),
        ]),
    ]
    for arg in op.args where !RUNTIME_ARGS.contains(arg.name) {
        properties[arg.name] = arg.toJSONSchema()
    }
    var required = ["device_id"]
    required.append(contentsOf: op.args.filter { $0.required && !RUNTIME_ARGS.contains($0.name) }.map(\.name))
    var descParts = [op.desc.isEmpty ? op.name : op.desc]
    if !op.result.isEmpty { descParts.append("返回：\(op.result)") }
    let retFields = op.returns.filter { $0.name != "token" }
    if !retFields.isEmpty {
        descParts.append(
            "成功字段：" + retFields.map { field in
                field.name + ":" + field.type + (field.desc.isEmpty ? "" : " \(field.desc)")
            }.joined(separator: "；")
        )
    }
    if !op.anyOf.isEmpty { descParts.append("以下参数至少提供一个：\(op.anyOf.joined(separator: ", "))") }
    if !op.typed { descParts.append("当前清单为旧版字符串数组，参数类型可能不完整，可再 describe。") }
    if device.requiresOccupy {
        descParts.append("本设备为 exclusive：占用令牌由运行时自动处理，不要填写 token。")
    } else {
        descParts.append("本设备为 last-wins：直接发业务动作即可，不必 occupy，不要填写 token。")
    }
    return toolDef(
        name: opToolName(deviceId: ident, action: op.name),
        desc: descParts.joined(separator: " "),
        properties: properties,
        required: required
    )
}

public struct TodoStep {
    public var id: String
    public var title: String
    public var status: String
    public var note: String
}

/// Keep todo text short so tool args / system prompt stay within context.
private let maxTodoGoalChars = 160
private let maxTodoTitleChars = 40
private let maxTodoNoteChars = 120
private let maxTodoSteps = 12

public let TODO_JSON_TRUNCATED_ERROR =
    "bmahs_todo 参数不是合法 JSON（常见于 title 过长被截断）。" +
    "请用简短步骤重新 replace：每步 title ≤40 字，禁止在 title 里写条件分支或重复「若…则…」。"

private func clipTodoText(_ raw: String?, limit: Int) -> String {
    var value = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    if value.contains("若"), value.contains("则") || value.contains("若需") || value.contains("若无") {
        if let idx = value.firstIndex(of: "若"), value.distance(from: value.startIndex, to: idx) > 4 {
            value = String(value[..<idx]).trimmingCharacters(in: CharacterSet(charactersIn: "，,。.;；、 "))
        }
    }
    if value.count <= limit { return value }
    if let range = value.range(of: "。"),
       value.distance(from: value.startIndex, to: range.lowerBound) > 0,
       value.distance(from: value.startIndex, to: range.lowerBound) < limit {
        return String(value[..<range.upperBound])
    }
    let end = value.index(value.startIndex, offsetBy: max(0, limit - 1), limitedBy: value.endIndex) ?? value.endIndex
    return String(value[..<end]).trimmingCharacters(in: .whitespacesAndNewlines) + "…"
}

private func readJsonStringPrefix(_ raw: String, start: String.Index, cap: Int = 500) -> String {
    var out = ""
    var i = start
    while i < raw.endIndex, out.count < cap {
        let ch = raw[i]
        let next = raw.index(after: i)
        if ch == "\\", next < raw.endIndex {
            out.append(raw[next])
            i = raw.index(after: next)
            continue
        }
        if ch == "\"" { break }
        out.append(ch)
        i = next
    }
    return out
}

/// Rebuild a minimal valid bmahs_todo payload from truncated / runaway JSON.
public func salvageTodoArgs(_ raw: String) -> JSONValue? {
    let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !text.isEmpty else { return nil }
    let ns = text as NSString
    func firstGroup(_ pattern: String) -> String? {
        guard let re = try? NSRegularExpression(pattern: pattern),
              let m = re.firstMatch(in: text, range: NSRange(location: 0, length: ns.length)),
              m.numberOfRanges > 1
        else { return nil }
        return ns.substring(with: m.range(at: 1))
    }
    func valueAfterKey(_ key: String) -> String {
        guard let re = try? NSRegularExpression(pattern: "\"\(key)\"\\s*:\\s*\""),
              let m = re.firstMatch(in: text, range: NSRange(location: 0, length: ns.length))
        else { return "" }
        let startOffset = m.range.location + m.range.length
        guard let start = text.index(text.startIndex, offsetBy: startOffset, limitedBy: text.endIndex) else { return "" }
        return readJsonStringPrefix(text, start: start)
    }

    guard let actionRaw = firstGroup(#""action"\s*:\s*"(\w+)""#) else { return nil }
    let action = actionRaw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    if action == "clear" {
        return .object(["action": .string("clear"), "_salvaged": .bool(true)])
    }
    let goal = clipTodoText(valueAfterKey("goal"), limit: maxTodoGoalChars)
    if action == "update" {
        var out: [String: JSONValue] = ["action": .string("update"), "_salvaged": .bool(true)]
        if !goal.isEmpty { out["goal"] = .string(goal) }
        return .object(out)
    }
    guard action == "replace" else { return nil }
    var sid = firstGroup(#""id"\s*:\s*"([^"]*)""#)?
        .trimmingCharacters(in: .whitespacesAndNewlines) ?? "1"
    if sid.isEmpty { sid = "1" }
    sid = String(sid.prefix(32))
    var title = clipTodoText(valueAfterKey("title"), limit: maxTodoTitleChars)
    if title.isEmpty {
        title = clipTodoText(goal, limit: maxTodoTitleChars)
        if title.isEmpty { title = "执行目标" }
    }
    return .object([
        "action": .string("replace"),
        "goal": .string(goal.isEmpty ? title : goal),
        "steps": .array([
            .object([
                "id": .string(sid),
                "title": .string(title),
                "status": .string("pending"),
            ]),
        ]),
        "_salvaged": .bool(true),
    ])
}

public final class TaskBoard: @unchecked Sendable {
    public var goal = ""
    public var steps: [TodoStep] = []

    public func clear() {
        goal = ""
        steps.removeAll()
    }

    public func hasOpenSteps() -> Bool {
        steps.contains { $0.status == "pending" || $0.status == "running" }
    }

    public func nextStep() -> TodoStep? {
        steps.first { $0.status == "pending" || $0.status == "running" }
    }

    public func asJSON() -> JSONValue {
        .object([
            "goal": .string(goal),
            "open": .bool(hasOpenSteps()),
            "steps": .array(steps.map { step in
                .object([
                    "id": .string(step.id),
                    "title": .string(step.title),
                    "status": .string(step.status),
                    "note": .string(step.note),
                ])
            }),
        ])
    }

    public func promptBlock() -> String {
        if steps.isEmpty {
            return "【任务清单】当前无进行中的多步任务。若用户目标需要两步及以上设备操作，必须先调用 bmahs_todo（action=replace）列出步骤，再执行。步骤 title 须短（≤40 字），禁止写条件分支。"
        }
        var lines = ["【任务清单】goal=\(goal.isEmpty ? "（未写）" : goal)"]
        for step in steps {
            let mark: String
            switch step.status {
            case "done": mark = "[x]"
            case "blocked": mark = "[!]"
            case "running": mark = "[~]"
            default: mark = "[ ]"
            }
            let extra = step.note.isEmpty ? "" : " — \(step.note)"
            lines.append("  \(mark) \(step.id): \(step.title) (\(step.status))\(extra)")
        }
        if let nxt = nextStep() {
            lines.append("【下一步】必须立刻调用工具推进：\(nxt.id) \(nxt.title)。禁止在清单未完成时只做文字总结。")
        } else if steps.contains(where: { $0.status == "blocked" }) {
            lines.append("【任务阻塞】向用户说明 blocked 原因，不要假装成功。")
        } else {
            lines.append("【任务完成】清单步骤均已 done。")
        }
        return lines.joined(separator: "\n")
    }

    public func continuePrompt() -> String {
        let nxtS: String
        if let nxt = nextStep() {
            nxtS = "\(nxt.id) \(nxt.title)"
        } else {
            nxtS = "（检查 blocked 步骤）"
        }
        return "系统续跑：任务清单尚未完成，禁止只做文字总结。请立即调用工具执行下一步：\(nxtS)。完成后用 bmahs_todo action=update 将该步标为 done；无法继续则标 blocked 并说明原因。"
    }

    public func apply(_ args: JSONValue) -> JSONValue {
        var dict = args.object ?? [:]
        let salvaged = dict["_salvaged"]?.bool == true
        dict.removeValue(forKey: "_salvaged")
        let cleaned = JSONValue.object(dict)
        let action = (cleaned.str("action") ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let result: JSONValue
        switch action {
        case "clear":
            clear()
            var out = asJSON().object ?? [:]
            out["ok"] = .bool(true)
            out["action"] = .string("clear")
            result = .object(out)
        case "replace":
            result = replace(cleaned)
        case "update":
            result = update(cleaned)
        default:
            result = .object(["ok": .bool(false), "error": .string("action 须为 replace、update 或 clear")])
        }
        if salvaged, result.bool("ok") == true {
            var out = result.object ?? [:]
            out["note"] = .string("已自动缩短过长 title；请勿再写若则分支，后续用短 title 的 update")
            return .object(out)
        }
        return result
    }

    private func normStatus(_ raw: String?) -> String {
        let text = (raw ?? "pending").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch text {
        case "todo", "open": return "pending"
        case "complete", "completed", "ok": return "done"
        case "fail", "failed", "error": return "blocked"
        case "pending", "done", "blocked", "running": return text
        default: return "pending"
        }
    }

    private func parseSteps(_ raw: [JSONValue]?) -> (steps: [TodoStep], error: String?) {
        guard let raw, !raw.isEmpty else { return ([], "steps 必须是非空数组") }
        if raw.count > maxTodoSteps {
            return ([], "steps 最多 \(maxTodoSteps) 步，请拆成更短的步骤")
        }
        var out: [TodoStep] = []
        var seen = Set<String>()
        for (index, el) in raw.enumerated() {
            guard let obj = el.object else { return ([], "steps[\(index)] 须为对象") }
            var sid = (obj["id"]?.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if sid.isEmpty { sid = "s\(index + 1)" }
            if seen.contains(sid) { sid = "\(sid)_\(index + 1)" }
            seen.insert(sid)
            let clipped = clipTodoText(obj["title"]?.string ?? obj["name"]?.string ?? sid, limit: maxTodoTitleChars)
            out.append(TodoStep(
                id: sid,
                title: clipped.isEmpty ? sid : clipped,
                status: normStatus(obj["status"]?.string),
                note: clipTodoText(obj["note"]?.string, limit: maxTodoNoteChars)
            ))
        }
        return (out, nil)
    }

    private func replace(_ args: JSONValue) -> JSONValue {
        let parsed = parseSteps(args["steps"]?.array)
        if let err = parsed.error {
            return .object(["ok": .bool(false), "error": .string(err)])
        }
        goal = clipTodoText(args.str("goal"), limit: maxTodoGoalChars)
        steps = parsed.steps
        var out = asJSON().object ?? [:]
        out["ok"] = .bool(true)
        out["action"] = .string("replace")
        return .object(out)
    }

    private func update(_ args: JSONValue) -> JSONValue {
        let g = clipTodoText(args.str("goal"), limit: maxTodoGoalChars)
        if !g.isEmpty { goal = g }
        guard let raw = args["steps"]?.array else {
            var out = asJSON().object ?? [:]
            out["ok"] = .bool(true)
            out["action"] = .string("update")
            return .object(out)
        }
        var byId = Dictionary(uniqueKeysWithValues: steps.map { ($0.id, $0) })
        for el in raw {
            guard let obj = el.object else { continue }
            let sid = (obj["id"]?.string ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if sid.isEmpty { continue }
            if var existing = byId[sid] {
                if let t = obj["title"]?.string?.trimmingCharacters(in: .whitespacesAndNewlines), !t.isEmpty {
                    let clipped = clipTodoText(t, limit: maxTodoTitleChars)
                    existing.title = clipped.isEmpty ? existing.title : clipped
                }
                if obj["status"] != nil { existing.status = normStatus(obj["status"]?.string) }
                if obj["note"] != nil {
                    existing.note = clipTodoText(obj["note"]?.string, limit: maxTodoNoteChars)
                }
                byId[sid] = existing
                if let idx = steps.firstIndex(where: { $0.id == sid }) {
                    steps[idx] = existing
                }
            } else {
                let clipped = clipTodoText(obj["title"]?.string ?? sid, limit: maxTodoTitleChars)
                let step = TodoStep(
                    id: sid,
                    title: clipped.isEmpty ? sid : clipped,
                    status: normStatus(obj["status"]?.string),
                    note: clipTodoText(obj["note"]?.string, limit: maxTodoNoteChars)
                )
                steps.append(step)
                byId[sid] = step
            }
        }
        var out = asJSON().object ?? [:]
        out["ok"] = .bool(true)
        out["action"] = .string("update")
        return .object(out)
    }
}

public final class ToolRuntime: @unchecked Sendable {
    public let catalog: DeviceCatalog
    public let pool: SessionPool
    public let todo = TaskBoard()
    private let discovery: Discovery
    private let agentId: String
    private var used: Set<String> = []
    private let lock = NSLock()

    public init(catalog: DeviceCatalog, pool: SessionPool, discovery: Discovery, agentId: String) {
        self.catalog = catalog
        self.pool = pool
        self.discovery = discovery
        self.agentId = agentId
    }

    public func resetTurn() {
        lock.lock()
        used.removeAll()
        lock.unlock()
    }

    public func llmTools() -> JSONValue {
        var items: [JSONValue] = [TOOL_LIST, TOOL_DISCOVER, TOOL_DESCRIBE, TOOL_TODO]
        for device in catalog.list() {
            for op in device.ops {
                items.append(opToTool(device: device, op: op))
            }
        }
        items.append(TOOL_CALL)
        return .array(items)
    }

    public func releaseTurn() {
        lock.lock()
        let ids = Array(used)
        lock.unlock()
        if !ids.isEmpty { NSLog("bmahs.agent.tools release turn devices=%@", ids.sorted().joined(separator: ",")) }
        var kept: Set<String> = []
        for id in ids {
            guard let device = catalog.get(id) else { continue }
            if !device.requiresOccupy { continue }
            let session = pool.sessionFor(device)
            session.reloadToken()
            if !session.occupied { continue }
            _ = session.release()
            if session.occupied { kept.insert(id) }
        }
        lock.lock()
        used = kept
        lock.unlock()
    }

    public func execute(name: String, arguments: JSONValue) async -> JSONValue {
        let args: JSONValue
        switch arguments {
        case .object:
            args = arguments
        case let .string(text):
            args = JSONValue.parse(text) ?? .object([:])
        default:
            args = .object([:])
        }
        let argsPreview = String(args.compactString().prefix(800))
        NSLog("bmahs.agent.tools op start tool=%@ args=%@", name, argsPreview)
        let result: JSONValue
        do {
            switch name {
            case "bmahs_list_devices":
                result = .object([
                    "ok": .bool(true),
                    "devices": .array(catalog.publicList()),
                ])
            case "bmahs_discover":
                await discovery.hardRediscover(wantOverride: args.str("want") ?? "*", restartBonjour: true)
                try? await Task.sleep(nanoseconds: UInt64(QUERY_WAIT * 1_000_000_000))
                await pool.pingDevices(catalog.list())
                result = .object([
                    "ok": .bool(true),
                    "devices": .array(catalog.publicList()),
                ])
            case "bmahs_describe":
                result = try describe(deviceId: args.str("device_id") ?? "")
            case "bmahs_todo":
                result = todo.apply(args)
            case "bmahs_call":
                let nested = args["args"] ?? .object([:])
                result = try await call(deviceId: args.str("device_id") ?? "", actionRaw: args.str("action") ?? "", argsIn: nested)
            default:
                if let parsed = parseOpToolName(name) {
                    let deviceId = args.str("device_id") ?? parsed.0
                    var extra: [String: JSONValue] = args.object ?? [:]
                    extra.removeValue(forKey: "device_id")
                    extra.removeValue(forKey: "action")
                    result = try await call(deviceId: deviceId, actionRaw: parsed.1, argsIn: .object(extra))
                } else {
                    result = .object(["ok": .bool(false), "error": .string("未知工具 \(name)")])
                }
            }
        } catch let err as ControlError {
            NSLog("bmahs.agent.tools tool %@ control error: %@", name, err.message)
            if isTransportError(err) { markToolUnreachable(name: name, args: args) }
            var out: [String: JSONValue] = [
                "ok": .bool(false),
                "error": .string(err.message),
            ]
            if let payload = err.payload?.object {
                for (k, v) in stripForLLM(.object(payload)).object ?? [:] where k != "ok" {
                    out[k] = v
                }
            }
            result = .object(out)
        } catch {
            NSLog("bmahs.agent.tools tool %@ failed: %@", name, error.localizedDescription)
            if isTransportError(error) { markToolUnreachable(name: name, args: args) }
            result = .object(["ok": .bool(false), "error": .string(error.localizedDescription)])
        }
        NSLog("bmahs.agent.tools op done tool=%@ result=%@", name, String(result.compactString().prefix(800)))
        return result
    }

    private func markToolUnreachable(name: String, args: JSONValue) {
        var deviceId = args.str("device_id") ?? ""
        if deviceId.isEmpty {
            deviceId = parseOpToolName(name)?.0 ?? ""
        }
        catalog.get(deviceId)?.markUnreachable()
    }

    private func session(_ deviceId: String) throws -> DeviceSession {
        guard let device = catalog.get(deviceId) else { throw ControlError("未发现设备 \(deviceId)") }
        let session = pool.sessionFor(device)
        _ = try session.connect()
        return session
    }

    private func helloSnapshot(_ device: Device) -> JSONValue {
        .object([
            "ok": .bool(true),
            "device": stripForLLM(device.publicDict()),
        ])
    }

    private func describe(deviceId: String) throws -> JSONValue {
        NSLog("bmahs.agent.tools describe %@", deviceId)
        let session = try session(deviceId)
        do {
            let reply = try session.call("describe")
            if !reply.okFlag() {
                if !session.device.ops.isEmpty { return helloSnapshot(session.device) }
                return stripForLLM(reply)
            }
            var merged = session.device.hello?.object ?? [:]
            if let ops = reply.pick("operations", "ops") {
                merged["operations"] = ops
                merged["ops"] = ops
            } else if let ops = session.device.hello?.pick("operations", "ops") {
                merged["operations"] = ops
                merged["ops"] = ops
            }
            if let security = reply["security"] { merged["security"] = security }
            else if let security = session.device.hello?["security"] { merged["security"] = security }
            if let endpoints = reply["endpoints"] { merged["endpoints"] = endpoints }
            else if let endpoints = session.device.hello?["endpoints"] { merged["endpoints"] = endpoints }
            session.device.applyHello(.object(merged))
            return helloSnapshot(session.device)
        } catch let err as ControlError {
            if !session.device.ops.isEmpty {
                NSLog("bmahs.agent.tools describe unreadable, using hello ops: %@", err.message)
                return helloSnapshot(session.device)
            }
            throw err
        }
    }

    private func call(deviceId: String, actionRaw: String, argsIn: JSONValue) async throws -> JSONValue {
        let action = actionRaw.lowercased().trimmingCharacters(in: .whitespaces)
        NSLog("bmahs.agent.tools call %@ %@", deviceId, action)
        if deviceId.isEmpty || action.isEmpty {
            return .object([
                "ok": .bool(false),
                "code": .string("bad-arg"),
                "error": .string("需要 device_id 和 action"),
            ])
        }
        let session = try session(deviceId)
        let device = session.device
        let names = opNames(device)
        if !names.contains(action) {
            return .object([
                "ok": .bool(false),
                "code": .string("unknown-action"),
                "error": .string("动作 \(action) 不在设备 ops 中"),
                "ops": .array(names.sorted().map { .string($0) }),
            ])
        }
        var working = argsIn.object ?? [:]
        let confirmed = working.removeValue(forKey: "_confirmed")?.bool == true
        if let sec = device.security {
            if sec.confirm.contains(action), !confirmed {
                return .object([
                    "ok": .bool(false),
                    "code": .string("confirm-required"),
                    "error": .string("动作 \(action) 需要用户确认"),
                    "action": .string(action),
                    "device_id": .string(deviceId),
                ])
            }
            if sec.deny.map({ $0.lowercased() }).contains(action) {
                return .object([
                    "ok": .bool(false),
                    "code": .string("denied"),
                    "error": .string("触犯 security.deny"),
                ])
            }
        }
        if action == "occupy" {
            working["ttl"] = .number(Double(clampOccupyTtl(working["ttl"]?.int, cap: pool.maxOccupyTtl)))
        }
        if action == "occupy", isUnlimitedLeaseTtl(working["ttl"]), !confirmed {
            return .object([
                "ok": .bool(false),
                "code": .string("confirm-required"),
                "error": .string("永久租约(ttl=9999)需要用户弹窗授权"),
                "action": .string("occupy"),
                "device_id": .string(deviceId),
            ])
        }
        working.removeValue(forKey: "token")
        working.removeValue(forKey: "agent")
        if let argError = validateArgs(device: device, action: action, args: &working) {
            return .object([
                "ok": .bool(false),
                "code": .string("bad-arg"),
                "error": .string(argError),
            ])
        }
        if action == "route" {
            try await enrichRoute(&working)
        }
        let outgoing = outgoingArgs(device: device, action: action, args: working)
        if device.isHeldByOther(agentId: agentId), !READONLY_ACTIONS.contains(action) {
            return .object([
                "ok": .bool(false),
                "code": .string("occupied"),
                "error": .string("设备已被 \(device.holder ?? "") 占用"),
                "holder": device.holder.map { .string($0) } ?? .null,
                "occupancy": .string(device.occupancy),
                "retryable": .bool(true),
            ])
        }
        if action == "release", !device.requiresOccupy {
            let reply = try session.call(action, args: outgoing, timeout: callTimeout(device: device, action: action))
            lock.lock()
            used.remove(device.rowKey)
            used.remove(device.id)
            lock.unlock()
            applyControlSnapshot(device: device, reply: reply)
            return stripForLLM(reply)
        }
        if !READONLY_ACTIONS.contains(action), action != "release", device.requiresOccupy {
            session.reloadToken()
            if !session.occupied {
                NSLog("bmahs.agent.tools occupy %@ for %@", device.id, action)
                let occ = try session.occupy()
                if !occ.okFlag() {
                    if occ.str("code") == "unauthorized",
                       (occ.str("holder") == agentId || device.holder == agentId)
                    {
                        let lease = occ.int("lease_security") ?? occ.int("lease_sec")
                        let until = occ.int("until")
                        let hint: String
                        if lease == 9999 || until == 0 {
                            hint = "设备为无限期占用（lease_security=9999），不会自动释放；请重启该 BMAHS 设备后再试。"
                        } else {
                            hint = "请等待默认有限租约（约 60 秒）到期后再试。"
                        }
                        var merged = occ.object ?? [:]
                        merged["error"] = .string("设备仍显示由本机占用，但本地令牌已丢失，无法重新 occupy。\(hint)")
                        return stripForLLM(.object(merged))
                    }
                    return stripForLLM(occ)
                }
            }
            lock.lock()
            used.insert(device.rowKey)
            lock.unlock()
        }
        let reply = try session.call(action, args: outgoing, timeout: callTimeout(device: device, action: action))
        if !READONLY_ACTIONS.contains(action), device.requiresOccupy {
            lock.lock()
            used.insert(device.rowKey)
            lock.unlock()
        }
        applyControlSnapshot(device: device, reply: reply)
        return stripForLLM(reply)
    }

    private func applyControlSnapshot(device: Device, reply: JSONValue) {
        if let raw = reply.str("occupancy") {
            let occ = normalizeOccupancy(raw)
            device.sec["occupancy"] = occ
            if var secObj = device.security {
                secObj.occupancy = occ
                device.security = secObj
            }
        }
        if let st = reply.str("state") {
            let busyArg: Bool? = {
                guard let busyVal = reply["busy"], busyVal != .null else { return nil }
                return reply.bool("busy")
            }()
            let (canon, busyVal) = normalizeDeviceState(st, busy: busyArg)
            device.state = canon
            device.busy = busyVal
        } else if let busyVal = reply["busy"], busyVal != .null {
            device.busy = reply.bool("busy")
        }
        if reply["holder"] != nil { device.holder = reply.str("holder") }
        if reply["until"] != nil { device.until = reply.int("until") }
    }

    /// Gateway route accepts either stream+stream_token, or control+device_token.
    private func enrichRoute(_ args: inout [String: JSONValue]) async throws {
        for key in ["source", "sink"] {
            guard var ep = args[key]?.object else { continue }
            try await enrichRouteEndpoint(&ep)
            args[key] = .object(ep)
        }
    }

    private func enrichRouteEndpoint(_ ep: inout [String: JSONValue]) async throws {
        let stream = ep["stream"]?.string ?? ""
        let streamToken = ep["stream_token"]?.string ?? ""
        if !stream.isEmpty && !streamToken.isEmpty { return }
        let deviceId = ep["device"]?.string ?? ""
        let control = ep["control"]?.string ?? ""
        let device: Device?
        if !deviceId.isEmpty {
            device = catalog.get(deviceId)
        } else if !control.isEmpty {
            device = catalog.list().first { $0.control == control }
        } else {
            device = nil
        }
        guard let device else { return }
        let session = try session(device.rowKey)
        session.reloadToken()
        if device.requiresOccupy, !session.occupied {
            NSLog("bmahs.agent.tools occupy %@ for route endpoint", device.id)
            let occ = try session.occupy()
            if !occ.okFlag() { return }
        }
        if device.requiresOccupy {
            lock.lock()
            used.insert(device.rowKey)
            lock.unlock()
        }
        if control.isEmpty && !device.control.isEmpty {
            ep["control"] = .string(device.control)
        }
        if device.requiresOccupy,
           let tok = session.occupyToken, !tok.isEmpty,
           (ep["device_token"]?.string ?? "").isEmpty
        {
            ep["device_token"] = .string(tok)
        }
        if (ep["agent"]?.string ?? "").isEmpty {
            ep["agent"] = .string(agentId)
        }
    }
}

public func opNames(_ device: Device) -> Set<String> {
    if !device.ops.isEmpty { return Set(device.ops.map(\.name)) }
    return UNIVERSAL_OPS
}

public func validateArgs(device: Device, action: String, args: inout [String: JSONValue]) -> String? {
    guard let op = device.ops.first(where: { $0.name == action }) else { return nil }
    let anyOf = op.anyOf.filter { !RUNTIME_ARGS.contains($0) }
    if !anyOf.isEmpty, anyOf.allSatisfy({ args[$0] == nil }) {
        return "参数 \(anyOf.joined(separator: ", ")) 至少提供一个"
    }
    for arg in op.args {
        if RUNTIME_ARGS.contains(arg.name) { continue }
        if arg.required, args[arg.name] == nil { return "缺少必填参数 \(arg.name)" }
        guard let value = args[arg.name] else { continue }
        let kind = arg.jsonSchemaType()
        switch kind {
        case "integer":
            guard let n = numeric(value), n.rounded() == n else { return "参数 \(arg.name) 应为整数" }
            args[arg.name] = .number(n)
        case "number":
            if numeric(value) == nil { return "参数 \(arg.name) 应为数字" }
        case "boolean":
            if value.bool == nil { return "参数 \(arg.name) 应为布尔值" }
        case "object":
            if value.object == nil { return "参数 \(arg.name) 应为对象" }
        case "array":
            if value.array == nil { return "参数 \(arg.name) 应为数组" }
        default:
            break
        }
        let num = numeric(args[arg.name] ?? value)
        if let min = arg.min, let num, num < min { return "参数 \(arg.name) 小于最小值 \(min)" }
        if let max = arg.max, let num, num > max { return "参数 \(arg.name) 大于最大值 \(max)" }
        if let allowed = arg.enum, !allowed.isEmpty {
            let text = value.string ?? value.compactString()
            if !allowed.contains(text) { return "参数 \(arg.name) 不在允许取值 \(allowed) 中" }
        }
    }
    return nil
}

public func outgoingArgs(device: Device, action: String, args: [String: JSONValue]) -> [String: JSONValue] {
    let banned: Set<String> = ["_confirmed", "device_id", "token", "action", "agent"]
    let cleaned = args.filter { !banned.contains($0.key) }
    guard let op = device.ops.first(where: { $0.name == action }) else { return cleaned }
    let allowed = Set(op.args.map(\.name))
    return cleaned.filter { allowed.contains($0.key) }
}

private func numeric(_ value: JSONValue) -> Double? {
    if let n = value.double { return n }
    if let s = value.string { return Double(s) }
    return nil
}

// MARK: - Soul (bmahs.md) — kept in Tools.swift so the App target always compiles it

public let UNLIMITED_LEASE_CONFIRM_LABEL = "永久租约(ttl=9999)"

/// Embedded copy of repo-root `bmahs.md` (App target is not SPM; Bundle.module unavailable).
private let embeddedSoul = """
# BMAHS 智能体灵魂

本文件是智能体的**灵魂文件**：定义必须遵守的执行原则。

**适用范围（三端一致）**：桌面客户端、**Android App**、**iOS App**。各端运行时都会加载本文件（或其打包副本）并并入系统提示；原则内容与优先级相同，不因平台削弱。

---

## 原则 1 · 不允许只说不做（首要）

原则上**每一次用户对话都要进行真实的设备操作**（例如发现、描述、占用、控制、查询状态、释放等），不得只用空泛文字敷衍、假装已经操作、或长时间只聊天不碰硬件。

允许的例外（可只说明、不强行操作）：

- 用户明确只要解释 / 闲聊 / 与硬件无关的写作或推理；
- 已尝试发现，当前局域网确无可用设备；
- 安全边界（`security.deny` / 用户拒绝确认）禁止该操作。

操作前用一句话说明意图；完成后据实报告设备返回的 `ok` / `code`，不要假装成功。

多步设备任务**以清单为准做到完**，不要每轮只碰一下硬件就交差。

---

## 原则 2 · 多步任务必须建清单，并尽量用脚本一次做完

当用户目标需要**两步及以上**设备操作（例如搜歌、播放、路由、调音量，或连续开关）时：

- **必须先**调用 `bmahs_todo`（`action=replace`）列出 `goal` 与步骤，再开始执行；
- 建好清单后，若工具列表里有 `bmahs_script`：**尽量一次脚本**把已排好的设备操作按序提交，适用于任何设备的 `ops`，不限于开关；不要拆成多轮、每轮只调一个动作；
- 仅当某步必须先看返回再决定下一步（例如先 `search` 再选 `track_id`）时，才拆成多段脚本或单步工具；能一次排完的优先一次脚本；
- 脚本每一步仍走控制通道，按该设备 `ops` 下发；需要用户确认的动作不要放进脚本；同一段要重复时才填 `repeat`；
- 每完成或受阻一步（含一整段脚本），立刻 `bmahs_todo`（`action=update`）更新状态；
- **禁止**在仍有 `pending` 步骤时结束回复或只做总结；必须继续调用工具推进下一步；
- 若无法继续，把该步标为 `blocked` 并说明原因，而不是假装完成；
- 清单文字必须短：`goal` 一句话，每步 `title` ≤40 字，只写动作本身；**禁止**把条件分支、重复「若…则…」写进 `title`（否则参数会被截断、上下文爆掉）。

仅闲聊、解释、或已知设备上的单步瞬时控制（如调一次音量）可以不建清单。运行时会在清单未完成时自动续跑，直到完成或 `blocked`。
"""

private let soulLock = NSLock()
private var cachedSoul: String?

private func readSoulFile(from bundle: Bundle) -> String? {
    guard let url = bundle.url(forResource: "bmahs", withExtension: "md") else { return nil }
    guard let text = try? String(contentsOf: url, encoding: .utf8) else { return nil }
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.isEmpty ? nil : trimmed
}

public func loadSoul() -> String {
    soulLock.lock()
    defer { soulLock.unlock() }
    if let cachedSoul { return cachedSoul }
    if let text = readSoulFile(from: .main) {
        cachedSoul = text
        return text
    }
    let out = embeddedSoul.trimmingCharacters(in: .whitespacesAndNewlines)
    cachedSoul = out
    return out
}

public func buildSystemPrompt(base: String) -> String {
    let soul = loadSoul().trimmingCharacters(in: .whitespacesAndNewlines)
    let trimmed = base.trimmingCharacters(in: .whitespacesAndNewlines)
    if soul.isEmpty { return trimmed }
    return "\(trimmed)\n\n---\n\n# 灵魂原则（必须遵守）\n\n\(soul)\n"
}

public func isUnlimitedLeaseTtl(_ raw: JSONValue?) -> Bool {
    guard let raw else { return false }
    if let n = raw.int { return n >= LEASE_UNLIMITED }
    if let d = raw.double { return Int(d) >= LEASE_UNLIMITED }
    if let s = raw.string, let n = Int(s) { return n >= LEASE_UNLIMITED }
    return false
}

public func toolRequestsUnlimitedOccupy(action: String, parsed: JSONValue) -> Bool {
    guard action.lowercased().trimmingCharacters(in: .whitespacesAndNewlines) == "occupy" else {
        return false
    }
    let ttl = parsed["ttl"] ?? parsed["args"]?["ttl"]
    return isUnlimitedLeaseTtl(ttl)
}
