import Foundation

public final class ControlError: Error, LocalizedError {
    public let message: String
    public let payload: JSONValue?
    public init(_ message: String, payload: JSONValue? = nil) {
        self.message = message
        self.payload = payload
    }
    public var errorDescription: String? { message }
}

public func isTransportError(_ error: Error) -> Bool {
    if let err = error as? ControlError {
        let text = err.message.lowercased()
        return text.contains("connect failed")
            || text.contains("connection reset")
            || text.contains("timed out")
            || text.contains("timeout waiting")
            || text.contains("first line was not hello")
            || text.contains("not connected")
            || text.contains("read failed")
            || text.contains("write failed")
    }
    return (error as NSError).domain == NSPOSIXErrorDomain
}

public final class DeviceSession: @unchecked Sendable {
    public var device: Device
    public let agentId: String
    public var maxOccupyTtl: Int
    private let tokens: TokenStore
    private let lock = NSLock()
    private var input: InputStream?
    private var output: OutputStream?
    private var token: String?
    /// Envelope detected from the last successful hello: JSON-RPC 2.0 or legacy.
    private var jsonRpc: Bool?
    private var reqId = 0

    public init(
        device: Device,
        agentId: String,
        tokens: TokenStore,
        maxOccupyTtl: Int = DEFAULT_LEASE_SEC
    ) {
        self.device = device
        self.agentId = agentId
        self.tokens = tokens
        self.maxOccupyTtl = maxOccupyTtl
        // Token store keyed by row key; fall back to the legacy plain-id entry.
        self.token = tokens.load(agentId: agentId, deviceId: device.rowKey)
            ?? tokens.load(agentId: agentId, deviceId: device.id)
        self.jsonRpc = device.usesJsonRpc ? true : nil
    }

    public var occupied: Bool { token != nil }
    public var occupyToken: String? { token }

    /// True when this session's control channel speaks JSON-RPC 2.0 (§19).
    public var usesJsonRpc: Bool { jsonRpc ?? device.usesJsonRpc }

    private func nextId() -> Int {
        reqId += 1
        return reqId
    }

    @discardableResult
    public func reloadToken() -> String? {
        if let stored = tokens.load(agentId: agentId, deviceId: device.rowKey)
            ?? tokens.load(agentId: agentId, deviceId: device.id), !stored.isEmpty {
            token = stored
        }
        return token
    }

    private func rememberToken(_ value: String?) {
        token = value.flatMap { $0.isEmpty ? nil : $0 }
        tokens.save(agentId: agentId, deviceId: device.rowKey, token: token)
    }

    /// Forget must erase the local lease claim even if release failed;
    /// also clears a legacy plain-id entry from older versions (desktop parity).
    public func wipeTokens() {
        rememberToken(nil)
        tokens.save(agentId: agentId, deviceId: device.id, token: nil)
    }

    public func connect() throws -> JSONValue {
        lock.lock()
        defer { lock.unlock() }
        return try connectLocked()
    }

    private func connectLocked() throws -> JSONValue {
        if input != nil { return device.hello ?? .object([:]) }
        if device.control.isEmpty { throw ControlError("device has no control uri") }
        let (host, port) = try parseControlURI(device.control)
        do {
            try open(host: host, port: port)
        } catch {
            guard let alt = altControl() else {
                device.markUnreachable()
                throw ControlError("connect failed: \(error.localizedDescription)")
            }
            let (h2, p2) = try parseControlURI(alt)
            do {
                try open(host: h2, port: p2)
            } catch {
                device.markUnreachable()
                throw ControlError("connect failed: \(error.localizedDescription)")
            }
        }
        NSLog("bmahs.control connected %@ %@", device.id, device.control)
        let hello = try readObjLocked()
        guard let (cleaned, isRpc) = parseHello(hello) else {
            closeLocked()
            device.markUnreachable()
            throw ControlError("first line was not hello", payload: hello)
        }
        jsonRpc = isRpc
        device.applyHello(cleaned)
        return cleaned
    }

    /// Parse the first line into `(normalized hello, usesJsonRpc)`, or nil if not hello.
    ///
    /// A 1.2 device sends `{"jsonrpc":"2.0","method":"hello","params":{...}}`
    /// (no `id`); a 1.1/1.0 device sends `{"action":"hello", ...}` (§19).
    private func parseHello(_ first: JSONValue) -> (JSONValue, Bool)? {
        guard first.object != nil else { return nil }
        if first.str("jsonrpc") == JSONRPC {
            guard first.str("method") == "hello" else { return nil }
            let params = first["params"]?.object ?? [:]
            var body: [String: JSONValue] = ["ok": .bool(true), "action": .string("hello")]
            for (k, v) in params where k != "token" { body[k] = v }
            return (.object(body), true)
        }
        if first.str("action") == "hello" {
            var body = first.object ?? [:]
            body.removeValue(forKey: "token")
            return (.object(body), false)
        }
        return nil
    }

    private func altControl() -> String? {
        guard let ipv6 = device.ipv6, let port = device.port, device.ip != nil else { return nil }
        if !device.control.hasPrefix("tcp://[") {
            return "tcp://[\(ipv6)]:\(port)"
        }
        if let ip = device.ip { return "tcp://\(ip):\(port)" }
        return nil
    }

    private func open(host: String, port: Int) throws {
        var inp: InputStream?
        var out: OutputStream?
        Stream.getStreamsToHost(withName: host, port: port, inputStream: &inp, outputStream: &out)
        guard let inp, let out else {
            device.markUnreachable()
            throw ControlError("connect failed")
        }
        inp.open()
        out.open()
        let deadline = Date().addingTimeInterval(4)
        while inp.streamStatus == .opening && Date() < deadline {
            Thread.sleep(forTimeInterval: 0.02)
        }
        if inp.streamStatus == .error || out.streamStatus == .error {
            inp.close(); out.close()
            device.markUnreachable()
            throw ControlError("connect failed")
        }
        input = inp
        output = out
    }

    public func close() {
        lock.lock()
        defer { lock.unlock() }
        closeLocked()
    }

    private func closeLocked() {
        input?.close()
        output?.close()
        input = nil
        output = nil
        // Keep occupy token: reconnect / release still need it after a dropped TCP.
    }

    public func call(_ action: String, args: [String: JSONValue] = [:], timeout: TimeInterval = 8) throws -> JSONValue {
        lock.lock()
        defer { lock.unlock() }
        if input == nil { _ = try connectLocked() }
        let sentToken = token
        let sendToken = sentToken != nil && !READONLY_ACTIONS.contains(action) && device.requiresOccupy
        let reply: JSONValue
        if usesJsonRpc {
            reply = try callJsonRpcLocked(action, args: args, timeout: timeout)
        } else {
            reply = try callLegacyLocked(action, args: args, token: sendToken ? sentToken : nil, timeout: timeout)
        }
        NSLog("bmahs.control recv %@ action=%@ ok=%@ code=%@", device.id, action, reply["ok"]?.compactString() ?? "", reply.str("code") ?? "")
        if let newToken = reply.str("token"), !newToken.isEmpty, !READONLY_ACTIONS.contains(action) {
            rememberToken(newToken)
        }
        if action == "release", reply.okFlag() { rememberToken(nil) }
        // Only drop a local token when the device rejected the token we actually sent.
        if !reply.okFlag(), reply.str("code") == "unauthorized", sentToken != nil {
            rememberToken(nil)
        }
        return reply
    }

    private func callLegacyLocked(
        _ action: String,
        args: [String: JSONValue],
        token: String?,
        timeout: TimeInterval
    ) throws -> JSONValue {
        var payload: [String: JSONValue] = [
            "action": .string(action),
            "agent": .string(agentId),
        ]
        for (k, v) in args where !["action", "agent", "token"].contains(k) {
            payload[k] = v
        }
        if let token, !token.isEmpty { payload["token"] = .string(token) }
        try writeObjLocked(.object(payload))
        let reply = try readObjLocked(timeout: timeout)
        guard reply.object != nil else { throw ControlError("invalid reply") }
        return reply
    }

    private func callJsonRpcLocked(
        _ action: String,
        args: [String: JSONValue],
        timeout: TimeInterval
    ) throws -> JSONValue {
        var params: [String: JSONValue] = ["agent": .string(agentId)]
        for (k, v) in args where !["action", "agent", "token"].contains(k) {
            params[k] = v
        }
        if let sentToken = token, !READONLY_ACTIONS.contains(action), device.requiresOccupy {
            params["token"] = .string(sentToken)
        }
        let id = nextId()
        let payload: JSONValue = .object([
            "jsonrpc": .string(JSONRPC),
            "id": .number(Double(id)),
            "method": .string(action),
            "params": .object(params),
        ])
        try writeObjLocked(payload)
        let message = try readReplyLocked(id: id, timeout: timeout)
        if let error = message["error"], error != .null {
            return jsonRpcErrorBody(action: action, error: error)
        }
        return jsonRpcResultBody(action: action, result: message["result"])
    }

    /// Read until the response matching `id`; apply notifications in between (§8.5).
    private func readReplyLocked(id: Int, timeout: TimeInterval) throws -> JSONValue {
        let wait = max(1, timeout)
        let deadline = Date().addingTimeInterval(wait)
        while true {
            let remaining = deadline.timeIntervalSinceNow
            if remaining <= 0 { try failRead("timeout waiting for device reply") }
            let message = try readObjLocked(timeout: max(1, remaining))
            guard message.object != nil else { try failRead("device sent non-json") }
            if message.str("jsonrpc") == JSONRPC, message["id"] == nil, let method = message.str("method") {
                applyNotification(method: method, message: message)
                continue
            }
            if message.int("id") == id { return message }
            NSLog("bmahs.control ignore out-of-band message on %@: %@", device.id, message.compactString())
        }
    }

    private func applyNotification(method: String, message: JSONValue) {
        let params = message["params"]?.object ?? [:]
        switch method {
        case "hello":
            if let (body, isRpc) = parseHello(message) {
                jsonRpc = isRpc
                device.applyHello(body)
            }
        case "event":
            device.applyEvent(.object(params))
        default:
            NSLog("bmahs.control ignore unknown notification method=%@ from %@", method, device.id)
        }
    }

    private func jsonRpcResultBody(action: String, result: JSONValue?) -> JSONValue {
        guard let obj = result?.object else {
            return .object([
                "ok": .bool(false),
                "action": .string(action),
                "code": .string("internal-error"),
                "error": .string("result must be an object"),
                "retryable": .bool(false),
            ])
        }
        var body: [String: JSONValue] = ["ok": .bool(true), "action": .string(action)]
        for (k, v) in obj { body[k] = v }
        return .object(body)
    }

    private func jsonRpcErrorBody(action: String, error: JSONValue) -> JSONValue {
        guard let err = error.object else {
            return .object([
                "ok": .bool(false),
                "action": .string(action),
                "code": .string("internal-error"),
                "error": .string(error.compactString()),
                "retryable": .bool(false),
            ])
        }
        let data = err["data"]?.object ?? [:]
        let rawCode = err["code"]?.int
        let bmahsCode = data["bmahs_code"]?.string
            ?? rawCode.flatMap { bmahsCodeForJsonRpc($0) }
            ?? "internal-error"
        let retryable = data["retryable"]?.bool ?? bmahsErrorRetryable(bmahsCode)
        var body: [String: JSONValue] = [
            "ok": .bool(false),
            "action": .string(action),
            "code": .string(bmahsCode),
            "error": .string(err["message"]?.string ?? bmahsCode),
            "retryable": .bool(retryable),
        ]
        if let rawCode { body["jsonrpc_code"] = .number(Double(rawCode)) }
        for (k, v) in data where k != "bmahs_code" && k != "retryable" {
            body[k] = v
        }
        return .object(body)
    }

    public func occupy(ttl: Int = DEFAULT_LEASE_SEC, retries: Int = 2, timeout: TimeInterval = 30) throws -> JSONValue {
        let lease = clampOccupyTtl(ttl, cap: maxOccupyTtl)
        let args: [String: JSONValue] = ["ttl": .number(Double(lease))]
        var lastError: Error?
        for attempt in 0...retries {
            do {
                let reply = try call("occupy", args: args, timeout: timeout)
                if !reply.okFlag(),
                   reply.str("code") == "unauthorized",
                   (reply.str("holder") == agentId || device.holder == agentId),
                   attempt < retries
                {
                    NSLog("bmahs.control occupy unauthorized same-holder, retry %d/%d", attempt + 1, retries)
                    Thread.sleep(forTimeInterval: 0.3 * Double(attempt + 1))
                    continue
                }
                return reply
            } catch {
                lastError = error
                if !isTransportError(error) || attempt >= retries { throw error }
                NSLog("bmahs.control occupy retry %d/%d after: %@", attempt + 1, retries, error.localizedDescription)
                Thread.sleep(forTimeInterval: 0.3 * Double(attempt + 1))
            }
        }
        throw lastError ?? ControlError("occupy failed after retries")
    }

    @discardableResult
    public func release() -> JSONValue? {
        reloadToken()
        if token == nil { return nil }
        defer { rememberToken(nil) }
        do { return try call("release") } catch { return nil }
    }

    private func writeObjLocked(_ obj: JSONValue) throws {
        guard let output else { throw ControlError("not connected") }
        let line = obj.compactString() + "\n"
        var data = Data(line.utf8)
        let length = data.count
        let written = data.withUnsafeMutableBytes { ptr in
            output.write(ptr.bindMemory(to: UInt8.self).baseAddress!, maxLength: length)
        }
        if written < 0 { throw ControlError("write failed") }
    }

    private func readObjLocked(timeout: TimeInterval = 8) throws -> JSONValue {
        var chunks: [String] = []
        var total = 0
        let wait = max(1, timeout)
        let deadline = Date().addingTimeInterval(wait)
        while true {
            if Date() > deadline { try failRead("timeout waiting for device reply") }
            guard let raw = try readLineLocked() else {
                try failRead("device sent non-json", chunks.joined(separator: "\n"))
            }
            total += raw.count
            if total > MAX_TCP_BYTES { try failRead("device reply too large") }
            let piece = (String(data: raw, encoding: .utf8) ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "\r\n"))
            if !piece.trimmingCharacters(in: .whitespaces).isEmpty { chunks.append(piece) }
            let joined = chunks.joined(separator: "\n")
            switch jsonStatus(joined) {
            case "empty", "incomplete":
                continue
            case "ok":
                if let data = JSONValue.parse(joined) { return data }
                try failRead("device sent non-json", joined)
            default:
                try failRead("device sent non-json", joined)
            }
        }
    }

    private func readLineLocked() throws -> Data? {
        guard let input else { throw ControlError("not connected") }
        var buf = Data()
        var byte: UInt8 = 0
        while true {
            let n = input.read(&byte, maxLength: 1)
            if n < 0 {
                device.markUnreachable()
                throw ControlError("read failed")
            }
            if n == 0 { return buf.isEmpty ? nil : buf }
            buf.append(byte)
            if byte == 10 { return buf }
            if buf.count > MAX_TCP_BYTES { throw ControlError("device line too long") }
        }
    }

    private func failRead(_ message: String, _ preview: String = "") throws -> Never {
        if !preview.isEmpty {
            NSLog("bmahs.control non-json from %@: %@", device.id, String(preview.prefix(160)))
        }
        closeLocked()
        device.markUnreachable()
        throw ControlError(message)
    }
}

public final class SessionPool: @unchecked Sendable {
    public var agentId: String
    public var maxOccupyTtl: Int
    private let tokens: TokenStore
    private var sessions: [String: DeviceSession] = [:]
    private let lock = NSLock()

    public init(
        agentId: String,
        tokens: TokenStore = TokenStore(),
        maxOccupyTtl: Int = DEFAULT_LEASE_SEC
    ) {
        self.agentId = agentId
        self.tokens = tokens
        self.maxOccupyTtl = maxOccupyTtl
    }

    public func sessionFor(_ device: Device) -> DeviceSession {
        lock.lock()
        defer { lock.unlock() }
        // Sessions are keyed by row key (id@host:port) so twin rows on one id
        // each keep their own TCP session (desktop SessionPool parity).
        let key = device.rowKey
        if let existing = sessions[key] {
            existing.device = device
            existing.maxOccupyTtl = maxOccupyTtl
            return existing
        }
        let session = DeviceSession(
            device: device,
            agentId: agentId,
            tokens: tokens,
            maxOccupyTtl: maxOccupyTtl
        )
        sessions[key] = session
        return session
    }

    /// Resolve a session by row key, or by plain id when it is unambiguous.
    public func get(_ identifier: String) -> DeviceSession? {
        lock.lock()
        defer { lock.unlock() }
        if let exact = sessions[identifier] { return exact }
        let deviceId = splitRowKey(identifier).0
        let matches = sessions.filter { splitRowKey($0.key).0 == deviceId }
        return matches.count == 1 ? matches.first?.value : nil
    }

    /// Reconnect + read hello so catalog ops/state match the device (PC scan ping).
    public func pingDevices(_ devices: [Device], concurrency: Int = 8) async {
        let targets = devices.filter { !$0.control.isEmpty }
        guard !targets.isEmpty else { return }
        let limit = max(1, concurrency)
        var index = 0
        while index < targets.count {
            let end = min(index + limit, targets.count)
            await withTaskGroup(of: Void.self) { batch in
                for device in targets[index..<end] {
                    batch.addTask { [weak self] in
                        guard let self else { return }
                        let session = self.sessionFor(device)
                        do {
                            session.close()
                            _ = try session.connect()
                        } catch {
                            device.markUnreachable()
                            NSLog("bmahs.control ping unreachable %@: %@", device.id, error.localizedDescription)
                        }
                    }
                }
            }
            index = end
        }
    }

    public func releaseAll() {
        lock.lock()
        let all = Array(sessions.values)
        sessions.removeAll()
        lock.unlock()
        for session in all {
            session.release()
            session.close()
        }
    }

    /// Drop by row key; a plain id falls back to dropping every session of
    /// that id. `wipeToken` also erases the persisted occupy tokens (desktop
    /// drop(wipe_token=True) parity).
    public func drop(_ identifier: String, wipeToken: Bool = false) {
        lock.lock()
        var session = sessions.removeValue(forKey: identifier)
        if session == nil {
            let deviceId = splitRowKey(identifier).0
            for key in Array(sessions.keys) where splitRowKey(key).0 == deviceId {
                if let removed = sessions.removeValue(forKey: key) {
                    session = session ?? removed
                }
            }
        }
        lock.unlock()
        guard let session else {
            if wipeToken {
                tokens.save(agentId: agentId, deviceId: identifier, token: nil)
                tokens.save(agentId: agentId, deviceId: splitRowKey(identifier).0, token: nil)
            }
            return
        }
        session.release()
        session.close()
        if wipeToken {
            session.wipeTokens()
        }
    }
}
