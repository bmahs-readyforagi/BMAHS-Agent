import Foundation

public struct LlmError: Error, LocalizedError {
    public let message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }
}

public func jsonErr(_ message: String) -> JSONValue {
    .object(["type": .string("error"), "message": .string(message)])
}

public func explainError(_ error: Error) -> String {
    if let url = error as? URLError {
        switch url.code {
        case .cannotFindHost, .dnsLookupFailed: return "无法解析主机，请检查接口地址"
        case .cannotConnectToHost, .networkConnectionLost: return "连接被拒绝，请确认服务已启动且地址可访问"
        case .timedOut: return "连接超时"
        case .secureConnectionFailed, .serverCertificateUntrusted: return "TLS 握手失败"
        default: break
        }
    }
    let text = error.localizedDescription.trimmingCharacters(in: .whitespacesAndNewlines)
    return text.isEmpty ? "未知错误" : text
}

public final class LlmClient: @unchecked Sendable {
    public var config: LlmConfig
    private let session: URLSession

    public init(config: LlmConfig, session: URLSession = LlmClient.defaultSession()) {
        self.config = config
        self.session = session
    }

    public static func defaultSession() -> URLSession {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 120
        cfg.timeoutIntervalForResource = 180
        return URLSession(configuration: cfg)
    }

    private func url(_ path: String) -> URL? {
        let base = config.baseUrl.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        return URL(string: base + path)
    }

    private func applyAuth(_ request: inout URLRequest) {
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if !config.apiKey.isEmpty {
            request.setValue("Bearer \(config.apiKey)", forHTTPHeaderField: "Authorization")
        }
    }

    public func listModels() async -> [String] {
        var names: [String] = []
        var origin = config.baseUrl.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if origin.hasSuffix("/v1") { origin = String(origin.dropLast(3)) }
        if let tagsURL = URL(string: origin + "/api/tags") {
            var req = URLRequest(url: tagsURL)
            req.httpMethod = "GET"
            if let (data, resp) = try? await session.data(for: req),
               let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode),
               let obj = JSONValue.parse(String(data: data, encoding: .utf8) ?? ""),
               let models = obj["models"]?.array
            {
                for item in models {
                    if let name = item.str("name"), !name.isEmpty { names.append(name) }
                }
            }
        }
        if let modelsURL = url("/models") {
            var req = URLRequest(url: modelsURL)
            req.httpMethod = "GET"
            applyAuth(&req)
            if let (data, resp) = try? await session.data(for: req),
               let http = resp as? HTTPURLResponse, (200..<300).contains(http.statusCode),
               let obj = JSONValue.parse(String(data: data, encoding: .utf8) ?? ""),
               let list = obj["data"]?.array
            {
                for item in list {
                    if let id = item.str("id"), !id.isEmpty, !names.contains(id) { names.append(id) }
                }
            }
        }
        return names
    }

    public func chatStream(messages: [JSONValue], tools: JSONValue?) -> AsyncStream<JSONValue> {
        AsyncStream { continuation in
            let task = Task {
                await self.stream(messages: messages, tools: tools, continuation: continuation)
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private func stream(messages: [JSONValue], tools: JSONValue?, continuation: AsyncStream<JSONValue>.Continuation) async {
        if config.model.trimmingCharacters(in: .whitespaces).isEmpty {
            continuation.yield(jsonErr("未配置模型。请在设置中填写模型名。"))
            return
        }
        guard let endpoint = url("/chat/completions") else {
            continuation.yield(jsonErr("接口地址无效"))
            return
        }
        var body: [String: JSONValue] = [
            "model": .string(config.model),
            "messages": .array(messages),
            "temperature": .number(config.temperature),
            "max_tokens": .number(Double(config.maxTokens)),
            "stream": .bool(true),
        ]
        if let tools {
            body["tools"] = tools
            // 省略 tool_choice：部分兼容网关（如未开 --enable-auto-tool-choice 的 vLLM）
            // 对 tool_choice=auto 会 HTTP 400；有 tools 时服务端默认即为 auto。
        }
        NSLog("bmahs.agent chat_stream model=%@ messages=%d", config.model, messages.count)
        var request = URLRequest(url: endpoint)
        request.httpMethod = "POST"
        applyAuth(&request)
        request.httpBody = JSONValue.object(body).dumps()
        do {
            let (bytes, response) = try await session.bytes(for: request)
            if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                var snippet = ""
                do {
                    var collected = Data()
                    for try await line in bytes.lines {
                        if let chunk = (line + "\n").data(using: .utf8) {
                            collected.append(chunk)
                        }
                        if collected.count >= 400 { break }
                    }
                    snippet = String(data: collected.prefix(400), encoding: .utf8)?
                        .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                } catch {
                    snippet = ""
                }
                if snippet.isEmpty {
                    continuation.yield(jsonErr("模型接口错误 \(http.statusCode)"))
                } else {
                    continuation.yield(jsonErr("模型接口错误 \(http.statusCode): \(snippet)"))
                }
                return
            }
            var toolAcc: [Int: [String: String]] = [:]
            var produced = false
            for try await line in bytes.lines {
                if Task.isCancelled { return }
                if line.isEmpty || line.hasPrefix(":") { continue }
                guard line.hasPrefix("data:") else { continue }
                let payload = line.dropFirst(5).trimmingCharacters(in: .whitespaces)
                if payload == "[DONE]" { break }
                guard let chunk = JSONValue.parse(payload),
                      let choice = chunk["choices"]?.array?.first
                else { continue }
                let delta = choice["delta"] ?? .object([:])
                if let text = delta.str("content"), !text.isEmpty {
                    produced = true
                    continuation.yield(.object(["type": .string("text"), "text": .string(text)]))
                }
                if let calls = delta["tool_calls"]?.array {
                    for tc in calls {
                        let idx = tc.int("index") ?? 0
                        var slot = toolAcc[idx] ?? ["id": "", "name": "", "arguments": ""]
                        if let id = tc.str("id") { slot["id"] = id }
                        if let name = tc["function"]?.str("name") { slot["name", default: ""] += name }
                        if let arguments = tc["function"]?.str("arguments") {
                            let cur = slot["arguments"] ?? ""
                            let toolName = slot["name"] ?? ""
                            if toolName == "bmahs_todo", cur.count >= 1200 {
                                // drop further runaway title tokens
                            } else if toolName == "bmahs_todo", cur.count + arguments.count > 1200 {
                                let remain = max(0, 1200 - cur.count)
                                slot["arguments"] = cur + String(arguments.prefix(remain))
                            } else {
                                slot["arguments", default: ""] += arguments
                            }
                        }
                        toolAcc[idx] = slot
                    }
                }
            }
            if !toolAcc.isEmpty {
                produced = true
                let calls = toolAcc.keys.sorted().compactMap { idx -> JSONValue? in
                    guard let slot = toolAcc[idx] else { return nil }
                    return .object([
                        "id": .string(slot["id"] ?? ""),
                        "type": .string("function"),
                        "function": .object([
                            "name": .string(slot["name"] ?? ""),
                            "arguments": .string(slot["arguments"] ?? "{}"),
                        ]),
                    ])
                }
                continuation.yield(.object([
                    "type": .string("tool_calls"),
                    "tool_calls": .array(calls),
                ]))
            }
            if !produced && !Task.isCancelled {
                continuation.yield(jsonErr("\(config.label()) 没有返回内容"))
            }
        } catch is CancellationError {
            // 用户主动停止时不报错；系统静默取消则给出可理解提示
            if !Task.isCancelled {
                continuation.yield(jsonErr("请求被中断，请重试"))
            }
            return
        } catch let url as URLError where url.code == .cancelled {
            if !Task.isCancelled {
                continuation.yield(jsonErr("请求被中断，请重试"))
            }
            return
        } catch {
            NSLog("bmahs.agent chat_stream connect failed model=%@ url=%@ err=%@", config.model, config.baseUrl, error.localizedDescription)
            continuation.yield(jsonErr("无法连接 \(config.label())（\(config.baseUrl)）：\(explainError(error))"))
        }
    }
}

public final class FailoverLlmClient: @unchecked Sendable {
    private let clients: [LlmClient]
    public private(set) var config: LlmConfig

    public init(configs: [LlmConfig]) {
        let list = configs.map { LlmClient(config: $0) }
        clients = list.isEmpty ? [LlmClient(config: LlmConfig())] : list
        config = clients[0].config
    }

    public func listModels() async -> [String] {
        await clients[0].listModels()
    }

    public func chatStream(messages: [JSONValue], tools: JSONValue?) -> AsyncStream<JSONValue> {
        AsyncStream { continuation in
            let task = Task {
                let started = Date()
                let outcome = await self.runClients(
                    messages: messages,
                    tools: tools,
                    continuation: continuation
                )
                if Task.isCancelled {
                    continuation.finish()
                    return
                }
                if outcome.succeeded {
                    let ms = Int(Date().timeIntervalSince(started) * 1000)
                    NSLog("bmahs.agent llm_round result=ok ms=%d", ms)
                } else {
                    let err = outcome.lastError ?? Self.exhaustedFallback(clients: self.clients)
                    continuation.yield(err)
                    let ms = Int(Date().timeIntervalSince(started) * 1000)
                    NSLog(
                        "bmahs.agent llm_round result=fail reason=%@ ms=%d",
                        Self.errorReason(err),
                        ms
                    )
                }
                continuation.finish()
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private struct RoundOutcome {
        var succeeded: Bool
        var lastError: JSONValue?
    }

    /// 按列表顺序调用。当前模型连得上时不改用下一项，避免不可达的备用模型把错误盖掉。
    /// 同一模型先重试一次，再决定是否切换。
    private func runClients(
        messages: [JSONValue],
        tools: JSONValue?,
        continuation: AsyncStream<JSONValue>.Continuation
    ) async -> RoundOutcome {
        var lastError: JSONValue?
        for (index, client) in clients.enumerated() {
            if Task.isCancelled { break }
            NSLog(
                "bmahs.agent llm try index=%d model=%@ url=%@",
                index,
                client.config.model,
                client.config.baseUrl
            )
            var switched = false
            for tryNo in 1...2 {
                if Task.isCancelled { break }
                let pass = await consume(
                    client,
                    messages: messages,
                    tools: tools,
                    index: index,
                    continuation: continuation
                )
                if pass.succeeded {
                    return RoundOutcome(succeeded: true, lastError: nil)
                }
                lastError = pass.error ?? lastError
                let reason = Self.errorReason(lastError)
                NSLog(
                    "bmahs.agent llm fail index=%d try=%d model=%@ reason=%@",
                    index,
                    tryNo,
                    client.config.model,
                    reason
                )
                let retrySame = tryNo == 1 && (Self.shouldFailOver(reason) || reason == "empty" || reason == "cancel")
                if retrySame {
                    if Self.isNetworkHint(reason) {
                        continuation.yield(.object([
                            "type": .string("failover"),
                            "message": .string("\(client.config.label()) 连接不稳，正在重试…"),
                        ]))
                    }
                    try? await Task.sleep(nanoseconds: 300_000_000)
                    continue
                }
                if !Self.shouldFailOver(reason) {
                    return RoundOutcome(succeeded: false, lastError: lastError)
                }
                switched = index + 1 < clients.count
            }
            if switched, index + 1 < clients.count {
                let next = clients[index + 1]
                let why = Self.shortWhy(lastError)
                let hint = why.isEmpty
                    ? "改用 \(next.config.label())"
                    : "\(client.config.label()) 连不上（\(why)），改用 \(next.config.label())"
                continuation.yield(.object([
                    "type": .string("failover"),
                    "model": .string(next.config.model),
                    "message": .string(hint),
                ]))
            }
        }
        return RoundOutcome(succeeded: false, lastError: lastError)
    }

    private func consume(
        _ client: LlmClient,
        messages: [JSONValue],
        tools: JSONValue?,
        index: Int,
        continuation: AsyncStream<JSONValue>.Continuation
    ) async -> (succeeded: Bool, error: JSONValue?) {
        var produced = false
        var error: JSONValue?
        for await event in client.chatStream(messages: messages, tools: tools) {
            if Task.isCancelled { break }
            if event.str("type") == "error", !produced {
                error = event
                break
            }
            produced = true
            config = client.config
            continuation.yield(event)
        }
        if produced { return (true, nil) }
        _ = index
        return (false, error)
    }

    /// 有模型配置时不要误报「未配置」；仅在确实没有可用模型名时才提示去设置添加。
    private static func exhaustedFallback(clients: [LlmClient]) -> JSONValue {
        let hasModel = clients.contains {
            !$0.config.model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
        if hasModel {
            return jsonErr("模型调用失败，请稍后重试")
        }
        return jsonErr("未配置模型。请在设置中添加模型。")
    }

    /// 只有当前模型连不上或 5xx 时才改用下一项。空响应、中断、4xx 留在当前模型，避免备用地址的连接失败盖掉可用的第一项。
    static func shouldFailOver(_ reason: String) -> Bool {
        reason == "connect" || reason == "timeout" || reason.hasPrefix("http_5")
    }

    static func isRecoverable(_ error: JSONValue?) -> Bool {
        let msg = error?.str("message") ?? ""
        // 没有留下错误时不要重试，否则界面会反复出现「网络不稳」。
        if msg.isEmpty { return false }
        if msg.contains("未配置模型") || msg.contains("填写模型名") { return false }
        if msg.contains("接口地址无效") { return false }
        // 4xx 多为鉴权/参数问题，不重试
        if msg.range(of: #"模型接口错误 4\d{2}"#, options: .regularExpression) != nil {
            return false
        }
        if msg.contains("请求被中断") { return true }
        if msg.contains("没有返回内容") { return true }
        if msg.contains("无法连接模型服务") { return true }
        if msg.contains("连接超时") || msg.contains("连接被拒绝") || msg.contains("无法解析主机") { return true }
        if msg.range(of: #"模型接口错误 5\d{2}"#, options: .regularExpression) != nil {
            return true
        }
        return false
    }

    /// 仅这些原因才向用户显示「网络不稳」。
    static func isNetworkHint(_ reason: String) -> Bool {
        reason == "cancel" || reason == "connect" || reason == "timeout" || reason.hasPrefix("http_5")
    }

    static func shortWhy(_ error: JSONValue?) -> String {
        let reason = errorReason(error)
        switch reason {
        case "cancel": return "请求中断"
        case "empty": return "没有返回"
        case "connect": return "连不上"
        case "timeout": return "超时"
        case "unknown": return ""
        default:
            if reason.hasPrefix("http_") { return "接口 \(reason.dropFirst(5))" }
            return ""
        }
    }

    static func errorReason(_ error: JSONValue?) -> String {
        let msg = error?.str("message") ?? "unknown"
        if msg.contains("请求被中断") { return "cancel" }
        if msg.contains("没有返回内容") { return "empty" }
        if let r = msg.range(of: #"模型接口错误 (\d{3})"#, options: .regularExpression) {
            return "http_" + String(msg[r]).filter(\.isNumber)
        }
        if msg.contains("无法连接") || msg.contains("连接被拒绝") || msg.contains("无法解析主机") { return "connect" }
        if msg.contains("连接超时") || msg.contains("超时") { return "timeout" }
        return String(msg.prefix(40))
    }
}
