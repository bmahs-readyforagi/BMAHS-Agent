import Foundation

public enum JSONValue: Equatable, Sendable {
    case object([String: JSONValue])
    case array([JSONValue])
    case string(String)
    case number(Double)
    case bool(Bool)
    case null

    public var object: [String: JSONValue]? {
        if case let .object(v) = self { return v }
        return nil
    }

    public var array: [JSONValue]? {
        if case let .array(v) = self { return v }
        return nil
    }

    public var string: String? {
        if case let .string(v) = self { return v }
        return nil
    }

    public var bool: Bool? {
        if case let .bool(v) = self { return v }
        return nil
    }

    public var double: Double? {
        if case let .number(v) = self { return v }
        return nil
    }

    public var int: Int? {
        guard let n = double, n.rounded() == n else { return nil }
        return Int(n)
    }

    public subscript(key: String) -> JSONValue? {
        object?[key]
    }

    public func str(_ key: String) -> String? { self[key]?.string }
    public func int(_ key: String) -> Int? { self[key]?.int }
    public func long(_ key: String) -> Int? { int(key) }
    public func double(_ key: String) -> Double? { self[key]?.double }
    public func bool(_ key: String, default def: Bool = false) -> Bool {
        if let b = self[key]?.bool { return b }
        if let s = self[key]?.string?.lowercased() { return s == "1" || s == "true" }
        return def
    }

    /// Return the first present non-null value among keys.
    public func pick(_ keys: String...) -> JSONValue? {
        for key in keys {
            if let v = self[key], v != .null { return v }
        }
        return nil
    }

    public func pickStr(_ keys: String...) -> String? {
        for key in keys {
            if let s = str(key) { return s }
        }
        return nil
    }

    public func pickInt(_ keys: String...) -> Int? {
        for key in keys {
            if let n = int(key) { return n }
            if let d = double(key), d.rounded() == d { return Int(d) }
        }
        return nil
    }

    public static func parse(_ text: String) -> JSONValue? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let data = trimmed.data(using: .utf8) else { return nil }
        guard let raw = try? JSONSerialization.jsonObject(with: data) else { return nil }
        return JSONValue(any: raw)
    }

    public init?(any: Any) {
        switch any {
        case is NSNull:
            self = .null
        case let v as String:
            self = .string(v)
        case let v as NSNumber:
            // NSNumber must run before Int/Double: a JSON boolean arrives as
            // NSNumber and would otherwise bridge to Int (true → 1).
            if CFGetTypeID(v) == CFBooleanGetTypeID() {
                self = .bool(v.boolValue)
            } else {
                self = .number(v.doubleValue)
            }
        case let v as Int:
            self = .number(Double(v))
        case let v as Int64:
            self = .number(Double(v))
        case let v as Double:
            self = .number(v)
        case let v as Bool:
            self = .bool(v)
        case let v as [String: Any]:
            var obj: [String: JSONValue] = [:]
            for (k, val) in v {
                guard let j = JSONValue(any: val) else { continue }
                obj[k] = j
            }
            self = .object(obj)
        case let v as [Any]:
            self = .array(v.compactMap { JSONValue(any: $0) })
        default:
            return nil
        }
    }

    public var any: Any {
        switch self {
        case let .object(o):
            return o.mapValues { $0.any }
        case let .array(a):
            return a.map { $0.any }
        case let .string(s): return s
        case let .number(n):
            if n.rounded() == n, n >= Double(Int.min), n <= Double(Int.max) {
                return Int(n)
            }
            return n
        case let .bool(b): return b
        case .null: return NSNull()
        }
    }

    public func dumps() -> Data {
        switch self {
        case .object, .array:
            return (try? JSONSerialization.data(withJSONObject: any, options: [.sortedKeys])) ?? Data("{}".utf8)
        default:
            let wrapped = [any]
            guard let data = try? JSONSerialization.data(withJSONObject: wrapped, options: [.sortedKeys]),
                  let text = String(data: data, encoding: .utf8), text.count >= 2
            else {
                return Data("null".utf8)
            }
            return Data(text.dropFirst().dropLast().utf8)
        }
    }

    public func compactString() -> String {
        String(data: dumps(), encoding: .utf8) ?? "{}"
    }

    /// Missing `ok` counts as success, matching Android `booleanOrNull != false`.
    public func okFlag() -> Bool {
        guard let v = self["ok"] else { return true }
        if let b = v.bool { return b }
        if let s = v.string?.lowercased() { return s == "1" || s == "true" }
        return true
    }

    public func merging(_ other: [String: JSONValue]) -> JSONValue {
        var base = object ?? [:]
        for (k, v) in other { base[k] = v }
        return .object(base)
    }
}

public func jsonStatus(_ text: String) -> String {
    let stripped = text.trimmingCharacters(in: .whitespacesAndNewlines)
    if stripped.isEmpty { return "empty" }
    if !stripped.hasPrefix("{") { return "invalid" }
    guard let data = stripped.data(using: .utf8) else { return "invalid" }
    do {
        let obj = try JSONSerialization.jsonObject(with: data)
        return obj is [String: Any] ? "ok" : "invalid"
    } catch {
        return "incomplete"
    }
}

public func stripSecret(_ value: JSONValue) -> JSONValue {
    stripKeys(value, ["token"])
}

/// Token stays in-process / TokenStore; UI URI must not enter model context.
/// Keep `stream` / `stream_token` so route/media tools can use declared URIs.
public func stripForLLM(_ value: JSONValue) -> JSONValue {
    stripKeys(value, ["token", "ui"])
}

public func prettyJSON(_ value: JSONValue) -> String {
    switch value {
    case .object, .array:
        guard let data = try? JSONSerialization.data(withJSONObject: value.any, options: [.prettyPrinted, .sortedKeys]),
              let text = String(data: data, encoding: .utf8)
        else { return value.compactString() }
        return text
    default:
        return value.compactString()
    }
}

public func prettyJSON(_ text: String) -> String {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.isEmpty { return "" }
    guard let parsed = JSONValue.parse(trimmed) else { return trimmed }
    return prettyJSON(parsed)
}

private func stripKeys(_ value: JSONValue, _ banned: Set<String>) -> JSONValue {
    switch value {
    case let .object(obj):
        var out: [String: JSONValue] = [:]
        for (k, v) in obj where !banned.contains(k) {
            out[k] = stripKeys(v, banned)
        }
        return .object(out)
    case let .array(arr):
        return .array(arr.map { stripKeys($0, banned) })
    default:
        return value
    }
}

public func jsonObject(_ pairs: [String: JSONValue]) -> JSONValue {
    .object(pairs)
}
