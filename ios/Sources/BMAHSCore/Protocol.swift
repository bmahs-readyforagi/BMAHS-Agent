import Foundation

/// BMAHS wire constants. Client speaks `bmahs/1.2` (JSON-RPC 2.0 control
/// channel) while remaining compatible with 1.1 / 1.0 devices, whose control
/// channel keeps the legacy `{action, ok}` envelope (see `protoUsesJsonRpc`).
public let PROTO = "bmahs/1.2"
public let PROTO_V11 = "bmahs/1.1"
public let PROTO_V10 = "bmahs/1.0"
public let PROTO_PREFIX = "bmahs"
public let VERSION = 1

/// JSON-RPC 2.0 control channel (§8).
public let JSONRPC = "2.0"
public let JSONRPC_MIN_MAJOR = 1
public let JSONRPC_MIN_MINOR = 2

/// BMAHS string code → JSON-RPC integer code + retryable (§9.1).
public struct BmahsError: Sendable {
    public let code: Int
    public let retryable: Bool
    public init(code: Int, retryable: Bool) {
        self.code = code
        self.retryable = retryable
    }
}

public let BM_ERRORS: [String: BmahsError] = [
    "parse-error": BmahsError(code: -32700, retryable: false),
    "invalid-request": BmahsError(code: -32600, retryable: false),
    "unknown-action": BmahsError(code: -32601, retryable: false),
    "bad-arg": BmahsError(code: -32602, retryable: false),
    "internal-error": BmahsError(code: -32603, retryable: false),
    "occupied": BmahsError(code: -32001, retryable: true),
    "offline": BmahsError(code: -32002, retryable: true),
    "busy": BmahsError(code: -32003, retryable: true),
    "unauthorized": BmahsError(code: -32004, retryable: false),
    "denied": BmahsError(code: -32005, retryable: false),
    "bad-state": BmahsError(code: -32006, retryable: false),
]

public let JSONRPC_CODE_TO_BMAHS: [Int: String] = {
    var map: [Int: String] = [:]
    for (name, err) in BM_ERRORS { map[err.code] = name }
    return map
}()

public func bmahsErrorCode(_ code: String) -> Int { BM_ERRORS[code]?.code ?? -32603 }
public func bmahsErrorRetryable(_ code: String) -> Bool { BM_ERRORS[code]?.retryable ?? false }
public func bmahsCodeForJsonRpc(_ code: Int) -> String? { JSONRPC_CODE_TO_BMAHS[code] }
public let MULTICAST_V4 = "239.255.42.42"
public let MULTICAST_V6 = "ff02::4242"
public let UDP_PORT: UInt16 = 5354
public let MULTICAST_TTL: UInt32 = 2
public let MAX_UDP_BYTES = 1400
public let MAX_TCP_BYTES = 1024 * 1024
public let BONJOUR_TYPE = "_bmahs._tcp."
public let DEFAULT_AGENT_ID = "bmahs-ios"
public let DEFAULT_LEASE_SEC = 60
public let LEASE_UNLIMITED = 9999
public let LEASE_TTL_MIN = 10
public let LEASE_TTL_MAX = 9999

public let OCCUPANCY_LAST_WINS = "last-wins"
public let OCCUPANCY_EXCLUSIVE = "exclusive"
public let DEFAULT_OCCUPANCY = OCCUPANCY_EXCLUSIVE

/// Force occupy lease into `[LEASE_TTL_MIN, min(cap, LEASE_TTL_MAX)]`.
public func clampOccupyTtl(_ ttl: Int?, cap: Int = DEFAULT_LEASE_SEC) -> Int {
    let limit = max(LEASE_TTL_MIN, min(cap, LEASE_TTL_MAX))
    let lease = ttl ?? DEFAULT_LEASE_SEC
    return min(max(lease, LEASE_TTL_MIN), limit)
}

public let HB_DEFAULT_SEC: TimeInterval = 5
public let STALE_HB_MULT: TimeInterval = 12
public let STALE_MIN_SEC: TimeInterval = 60
public let STALE_MAX_SEC: TimeInterval = 1800
/// Default prune window when a device never announced hb (§4.8).
public let STALE_AFTER: TimeInterval = STALE_MIN_SEC
/// Bonjour-only fallback when mDNS Removed lags after hard power-off.
public let BONJOUR_STALE_AFTER: TimeInterval = 900
public let QUERY_WAIT: TimeInterval = 3
public let QUERY_RETRY_AFTER: TimeInterval = 0.2
public let REDISCOVER_PERIOD: TimeInterval = 30

/// Always-valid control actions even when ops are empty (1.1 baseline).
public let UNIVERSAL_OPS: Set<String> = ["describe", "info", "who"]
/// Extra universals kept for empty-ops exclusive / 1.0 devices.
public let UNIVERSAL_OPS_EXCLUSIVE: Set<String> = UNIVERSAL_OPS.union(["register", "occupy", "release"])
public let READONLY_ACTIONS: Set<String> = ["describe", "info", "status", "who", "register", "hello"]
public let UDP_KINDS: Set<String> = ["announce", "query", "goodbye"]

/// Map device occupancy; missing → exclusive (1.0-compatible default).
public func normalizeOccupancy(_ raw: String?) -> String {
    let text = (raw ?? "")
        .trimmingCharacters(in: .whitespacesAndNewlines)
        .lowercased()
        .replacingOccurrences(of: "_", with: "-")
    switch text {
    case "last-wins", "lastwins", "last-win":
        return OCCUPANCY_LAST_WINS
    case "exclusive", "occupy", "managed", "token":
        return OCCUPANCY_EXCLUSIVE
    default:
        return DEFAULT_OCCUPANCY
    }
}

/// Return `(canonical_state, busy)` with 1.0 → 1.1 mapping (§9).
///
/// Pass `busy=nil` when the wire message omitted the field (use state defaults).
public func normalizeDeviceState(_ state: String?, busy: Bool? = nil) -> (String, Bool) {
    let trimmed = state?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
    let raw = trimmed.isEmpty ? "online" : trimmed
    let busyGiven = busy != nil
    let busyVal = busy ?? false
    switch raw {
    case "registered":
        return ("online", busyGiven ? busyVal : false)
    case "managed", "ui":
        return ("online", busyGiven ? busyVal : true)
    case "offline":
        return ("offline", false)
    case "online":
        return ("online", busyVal)
    default:
        return ("online", busyVal)
    }
}

public func protoOk(_ value: String?) -> Bool {
    guard let value else { return false }
    return value.hasPrefix(PROTO_PREFIX)
}

/// Parse `bmahs/<major>.<minor>` (or `bmahs/1`) into a version tuple.
public func protoVersion(_ value: String?) -> (Int, Int)? {
    guard let raw = value?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased(),
          raw.hasPrefix(PROTO_PREFIX) else { return nil }
    let suffix = raw.dropFirst(PROTO_PREFIX.count)
        .trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
    guard !suffix.isEmpty else { return nil }
    let parts = suffix.split(separator: ".", maxSplits: 1, omittingEmptySubsequences: false)
    guard let major = Int(parts[0]) else { return nil }
    let minor = parts.count > 1 ? Int(parts[1]) : 0
    guard let minor else { return nil }
    return (major, minor)
}

/// True when the peer control channel is JSON-RPC 2.0 (bmahs/1.2+).
public func protoUsesJsonRpc(_ value: String?) -> Bool {
    guard let (major, minor) = protoVersion(value) else { return false }
    return major > JSONRPC_MIN_MAJOR || (major == JSONRPC_MIN_MAJOR && minor >= JSONRPC_MIN_MINOR)
}

public func idOk(_ value: String?) -> Bool {
    guard let value, !value.isEmpty else { return false }
    return value.allSatisfy { $0.isLetter || $0.isNumber || $0 == "-" }
}

public func nowTs() -> Int { Int(Date().timeIntervalSince1970) }

/// No-heartbeat delete timeout: clamp(12 × hb, 60, 1800); missing hb → 60.
public func staleAfterSec(_ hb: Double?) -> TimeInterval {
    var interval = hb ?? HB_DEFAULT_SEC
    if interval <= 0 { interval = HB_DEFAULT_SEC }
    return max(STALE_MIN_SEC, min(STALE_MAX_SEC, STALE_HB_MULT * interval))
}

public func wantMatches(_ want: String?, deviceType: String) -> Bool {
    let parts = (want ?? "*").split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces).lowercased() }.filter { !$0.isEmpty }
    if parts.isEmpty || parts.contains("*") || parts.contains("bmahs") { return true }
    return parts.contains(deviceType.lowercased())
}

public func parseUdp(_ raw: Data) -> JSONValue? {
    if raw.count > MAX_UDP_BYTES { return nil }
    guard let text = String(data: raw, encoding: .utf8), let data = JSONValue.parse(text) else { return nil }
    let version = data.pickInt("version", "v")
    guard version == VERSION else { return nil }
    guard protoOk(data.pickStr("protocol", "proto")) else { return nil }
    guard let kind = data.str("kind"), UDP_KINDS.contains(kind) else { return nil }
    guard let id = data.str("id"), !id.isEmpty else { return nil }
    guard data.pick("timestamp", "ts") != nil else { return nil }
    return data
}

public func buildQuery(agentId: String, want: String = "*") -> JSONValue {
    let ts = Double(nowTs())
    return .object([
        "version": .number(Double(VERSION)),
        "v": .number(Double(VERSION)),
        "protocol": .string(PROTO),
        "proto": .string(PROTO),
        "kind": .string("query"),
        "timestamp": .number(ts),
        "ts": .number(ts),
        "id": .string(agentId),
        "want": .string(want.isEmpty ? "*" : want),
    ])
}

public struct BMAHSError: Error, LocalizedError {
    public let message: String
    public init(_ message: String) { self.message = message }
    public var errorDescription: String? { message }
}

public func parseControlURI(_ control: String) throws -> (String, Int) {
    let trimmed = control.trimmingCharacters(in: .whitespaces)
    guard !trimmed.isEmpty else { throw BMAHSError("empty control uri") }
    guard let url = URL(string: trimmed), (url.scheme ?? "tcp").lowercased() == "tcp" else {
        throw BMAHSError("unsupported control scheme")
    }
    guard let host = url.host, !host.isEmpty, let port = url.port, port > 0 else {
        throw BMAHSError("invalid control uri: \(control)")
    }
    return (host, port)
}
