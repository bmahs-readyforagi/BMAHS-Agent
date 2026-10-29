import Foundation

public final class AgentRuntime: @unchecked Sendable {
    private let llm: FailoverLlmClient
    private let catalog: DeviceCatalog
    public let tools: ToolRuntime
    public var history: [JSONValue] = []
    private let autoRelease: Bool
    private let lock = NSLock()

    public init(
        llm: FailoverLlmClient,
        catalog: DeviceCatalog,
        discovery: Discovery,
        pool: SessionPool,
        agentId: String,
        autoRelease: Bool = true
    ) {
        self.llm = llm
        self.catalog = catalog
        self.autoRelease = autoRelease
        tools = ToolRuntime(catalog: catalog, pool: pool, discovery: discovery, agentId: agentId)
    }

    public func reset() {
        replaceHistory([])
        tools.todo.clear()
    }

    private func systemContent() -> String {
        buildSystemPrompt(base: SYSTEM_PROMPT) + "\n\n" + catalogPrompt(catalog.list()) + "\n\n" + tools.todo.promptBlock()
    }

    private func messages(userText: String) -> [JSONValue] {
        var out: [JSONValue] = [
            .object(["role": .string("system"), "content": .string(systemContent())]),
        ]
        out.append(contentsOf: snapshotHistory())
        out.append(.object(["role": .string("user"), "content": .string(userText)]))
        return out
    }

    private func refreshSystem(_ messages: inout [JSONValue]) {
        messages[0] = .object(["role": .string("system"), "content": .string(systemContent())])
    }

    private func snapshotHistory() -> [JSONValue] {
        lock.lock()
        defer { lock.unlock() }
        return history
    }

    private func replaceHistory(_ next: [JSONValue]) {
        lock.lock()
        history = next
        lock.unlock()
    }

    public func run(userText: String, confirm: @escaping (String, String) async -> Bool, maxRounds: Int = 8) -> AsyncStream<JSONValue> {
        AsyncStream { continuation in
            let task = Task.detached { [weak self] in
                guard let self else {
                    continuation.finish()
                    return
                }
                await self.execute(userText: userText, confirm: confirm, maxRounds: maxRounds, continuation: continuation)
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private func execute(
        userText: String,
        confirm: @escaping (String, String) async -> Bool,
        maxRounds: Int,
        continuation: AsyncStream<JSONValue>.Continuation
    ) async {
        tools.todo.clear()
        var messages = messages(userText: userText)
        tools.resetTurn()
        var assistantText: [String] = []
        NSLog("bmahs.agent.runtime chat start chars=%d", userText.count)
        defer {
            if autoRelease { tools.releaseTurn() }
        }
        var llmFailed = false
        var roundNo = 0
        var continues = 0
        outer: while true {
        for _ in 1...maxRounds {
            if Task.isCancelled { return }
            roundNo += 1
            refreshSystem(&messages)
            let llmTools = tools.llmTools()
            var textParts: [String] = []
            var toolCalls: [JSONValue]?
            for await event in llm.chatStream(messages: messages, tools: llmTools) {
                switch event.str("type") {
                case "text":
                    let t = event.str("text") ?? ""
                    textParts.append(t)
                    continuation.yield(event)
                case "tool_calls":
                    toolCalls = event["tool_calls"]?.array
                case "failover":
                    continuation.yield(event)
                case "error":
                    continuation.yield(event)
                    llmFailed = true
                default:
                    break
                }
            }
            if llmFailed { break }
            let content = textParts.joined()
            if !content.isEmpty { assistantText.append(content) }
            guard let calls = toolCalls, !calls.isEmpty else { break }
            messages.append(.object([
                "role": .string("assistant"),
                "content": .string(content),
                "tool_calls": .array(calls),
            ]))
            for call in calls {
                if Task.isCancelled { return }
                let fn = call["function"] ?? .object([:])
                let name = fn.str("name") ?? ""
                let rawText = fn.str("arguments") ?? "{}"
                NSLog("bmahs.agent.runtime tool call %@ %@", name, String(rawText.prefix(400)))
                continuation.yield(.object([
                    "type": .string("tool"),
                    "name": .string(name),
                    "arguments": .string(rawText),
                    "status": .string("running"),
                ]))
                guard let parsed = JSONValue.parse(rawText) ?? (name == "bmahs_todo" ? salvageTodoArgs(rawText) : nil) else {
                    if name == "bmahs_todo" {
                        let bad = JSONValue.object([
                            "ok": .bool(false),
                            "error": .string(TODO_JSON_TRUNCATED_ERROR),
                        ])
                        continuation.yield(.object([
                            "type": .string("tool_result"),
                            "name": .string(name),
                            "result": bad,
                        ]))
                        messages.append(.object([
                            "role": .string("tool"),
                            "tool_call_id": .string(call.str("id") ?? name),
                            "content": .string(bad.compactString()),
                        ]))
                        continue
                    }
                    let empty = JSONValue.object([:])
                    let result = await tools.execute(name: name, arguments: empty)
                    if Task.isCancelled { return }
                    continuation.yield(.object([
                        "type": .string("tool_result"),
                        "name": .string(name),
                        "result": result,
                    ]))
                    messages.append(.object([
                        "role": .string("tool"),
                        "tool_call_id": .string(call.str("id") ?? name),
                        "content": .string(stripForLLM(result).compactString()),
                    ]))
                    continue
                }
                var argsForExec: JSONValue = parsed
                if let target = actionFromTool(name: name, parsed: parsed) {
                    let (deviceId, action) = target
                    var needConfirm = false
                    var confirmLabel = action
                    if let device = catalog.get(deviceId), let sec = device.security, sec.confirm.contains(action) {
                        needConfirm = true
                    }
                    if toolRequestsUnlimitedOccupy(action: action, parsed: parsed),
                       tools.pool.maxOccupyTtl >= LEASE_UNLIMITED {
                        needConfirm = true
                        confirmLabel = UNLIMITED_LEASE_CONFIRM_LABEL
                    }
                    if needConfirm {
                        let ok = await confirm(deviceId, confirmLabel)
                        if Task.isCancelled { return }
                        if !ok {
                            let denied = JSONValue.object([
                                "ok": .bool(false),
                                "code": .string("denied"),
                                "error": .string("用户拒绝确认"),
                            ])
                            continuation.yield(.object([
                                "type": .string("tool_result"),
                                "name": .string(name),
                                "result": denied,
                            ]))
                            messages.append(.object([
                                "role": .string("tool"),
                                "tool_call_id": .string(call.str("id") ?? name),
                                "content": .string(denied.compactString()),
                            ]))
                            continue
                        }
                        var patched = parsed.object ?? [:]
                        if name == "bmahs_call" {
                            var nested = parsed["args"]?.object ?? [:]
                            nested["_confirmed"] = .bool(true)
                            patched["args"] = .object(nested)
                        } else {
                            patched["_confirmed"] = .bool(true)
                        }
                        argsForExec = .object(patched)
                    }
                }
                let result = await tools.execute(name: name, arguments: argsForExec)
                if Task.isCancelled { return }
                let preview = stripForLLM(result).compactString()
                NSLog("bmahs.agent.runtime tool result %@ %@", name, String(preview.prefix(400)))
                continuation.yield(.object([
                    "type": .string("tool_result"),
                    "name": .string(name),
                    "result": result,
                ]))
                if name == "bmahs_todo", result.bool("ok") {
                    continuation.yield(.object([
                        "type": .string("todo"),
                        "status": .string("updated"),
                        "board": tools.todo.asJSON(),
                    ]))
                }
                messages.append(.object([
                    "role": .string("tool"),
                    "tool_call_id": .string(call.str("id") ?? name),
                    "content": .string(result.compactString()),
                ]))
            }
        }
        if llmFailed { break outer }
        if tools.todo.hasOpenSteps(), continues < 2 {
            continues += 1
            let nudge = tools.todo.continuePrompt()
            NSLog("bmahs.agent.runtime todo continue %d/2", continues)
            continuation.yield(.object([
                "type": .string("todo"),
                "status": .string("continue"),
                "text": .string(nudge),
                "board": tools.todo.asJSON(),
            ]))
            messages.append(.object([
                "role": .string("user"),
                "content": .string(nudge),
            ]))
            continue outer
        }
        if tools.todo.hasOpenSteps() {
            continuation.yield(.object([
                "type": .string("todo"),
                "status": .string("incomplete"),
                "board": tools.todo.asJSON(),
            ]))
        }
        break outer
        }
        if Task.isCancelled { return }
        if !llmFailed {
            let final = assistantText.joined().trimmingCharacters(in: .whitespacesAndNewlines)
            var next = snapshotHistory()
            next.append(.object(["role": .string("user"), "content": .string(userText)]))
            if !final.isEmpty {
                next.append(.object(["role": .string("assistant"), "content": .string(final)]))
            }
            if next.count > 40 {
                next = Array(next.suffix(40))
            }
            replaceHistory(next)
            NSLog("bmahs.agent.runtime chat done chars=%d rounds=%d continues=%d", final.count, roundNo, continues)
        }
        continuation.yield(.object(["type": .string("done")]))
    }
}
