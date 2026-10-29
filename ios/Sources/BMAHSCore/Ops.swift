import Foundation

public struct OpArg: Equatable, Sendable {
    public var name: String
    public var type: String
    public var required: Bool
    public var desc: String
    public var min: Double?
    public var max: Double?
    public var `enum`: [String]?
    public var unit: String?
    public var example: JSONValue?
    public var `default`: JSONValue?

    public init(
        name: String,
        type: String = "string",
        required: Bool = false,
        desc: String = "",
        min: Double? = nil,
        max: Double? = nil,
        enum: [String]? = nil,
        unit: String? = nil,
        example: JSONValue? = nil,
        default: JSONValue? = nil
    ) {
        self.name = name
        self.type = type
        self.required = required
        self.desc = desc
        self.min = min
        self.max = max
        self.enum = `enum`
        self.unit = unit
        self.example = example
        self.default = `default`
    }

    public func jsonSchemaType() -> String {
        switch type {
        case "int", "integer": return "integer"
        case "number", "float": return "number"
        case "bool", "boolean": return "boolean"
        case "object": return "object"
        case "array": return "array"
        default: return "string"
        }
    }

    public func toJSONSchema() -> JSONValue {
        var obj: [String: JSONValue] = ["type": .string(jsonSchemaType())]
        var parts: [String] = []
        if !desc.isEmpty { parts.append(desc) }
        if let unit, !unit.isEmpty { parts.append("单位 \(unit)") }
        if let example { parts.append("示例 \(example.compactString())") }
        if let `default` { parts.append("缺省 \(`default`.compactString())") }
        if !parts.isEmpty { obj["description"] = .string(parts.joined(separator: "；")) }
        if let min { obj["minimum"] = .number(min) }
        if let max { obj["maximum"] = .number(max) }
        if let `enum`, !`enum`.isEmpty { obj["enum"] = .array(`enum`.map { .string($0) }) }
        return .object(obj)
    }

    public func toPublic(includeRequired: Bool = true) -> JSONValue {
        var obj: [String: JSONValue] = [
            "name": .string(name),
            "type": .string(type),
            "desc": .string(desc),
            "description": .string(desc),
        ]
        if includeRequired { obj["required"] = .bool(required) }
        if let min { obj["min"] = .number(min) }
        if let max { obj["max"] = .number(max) }
        if let `enum`, !`enum`.isEmpty { obj["enum"] = .array(`enum`.map { .string($0) }) }
        if let unit, !unit.isEmpty { obj["unit"] = .string(unit) }
        if let example { obj["example"] = example }
        if let `default` { obj["default"] = `default` }
        return .object(obj)
    }
}

public struct Op: Equatable, Sendable {
    public var name: String
    public var desc: String
    public var args: [OpArg]
    public var result: String
    public var returns: [OpArg]
    public var anyOf: [String]
    public var typed: Bool

    public init(
        name: String,
        desc: String,
        args: [OpArg] = [],
        result: String = "",
        returns: [OpArg] = [],
        anyOf: [String] = [],
        typed: Bool = true
    ) {
        self.name = name
        self.desc = desc
        self.args = args
        self.result = result
        self.returns = returns
        self.anyOf = anyOf
        self.typed = typed
    }

    public func toPublic() -> JSONValue {
        var obj: [String: JSONValue] = [
            "name": .string(name),
            "desc": .string(desc),
            "description": .string(desc),
            "args": .array(args.map { $0.toPublic() }),
            "result": .string(result),
            "returns": .array(returns.map { $0.toPublic(includeRequired: false) }),
        ]
        if !anyOf.isEmpty { obj["any_of"] = .array(anyOf.map { .string($0) }) }
        return .object(obj)
    }

    public static func from(_ data: JSONValue) -> Op? {
        guard let name = data.str("name")?.lowercased(), !name.isEmpty else { return nil }
        let desc = data.pickStr("description", "desc") ?? name
        let (args, argsTyped) = normalizeFields(data["args"], asArgs: true)
        let (returns, retTyped) = normalizeFields(data["returns"], asArgs: false)
        let anyOf = data["any_of"]?.array?.compactMap { $0.string } ?? []
        return Op(name: name, desc: desc, args: args, result: data.str("result") ?? "", returns: returns, anyOf: anyOf, typed: argsTyped && retTyped)
    }
}

public struct Security: Equatable, Sendable {
    public var scope: String = "lan"
    public var auth: String = "none"
    public var occupancy: String = OCCUPANCY_EXCLUSIVE
    public var allow: [String] = []
    public var deny: [String] = []
    public var confirm: [String] = []
    public var confirmTimeout: Int = 30
    public var notes: String = ""

    public func toPublic() -> JSONValue {
        .object([
            "scope": .string(scope),
            "auth": .string(auth),
            "occupancy": .string(occupancy),
            "allow": .array(allow.map { .string($0) }),
            "deny": .array(deny.map { .string($0) }),
            "confirm": .array(confirm.map { .string($0) }),
            "confirm_timeout": .number(Double(confirmTimeout)),
            "notes": .string(notes),
        ])
    }

    public static func from(_ data: JSONValue?) -> Security {
        guard let obj = data?.object else { return Security() }
        func names(_ key: String) -> [String] {
            obj[key]?.array?.compactMap { $0.string } ?? []
        }
        let rawCt = data?.int("confirm_timeout") ?? data?.double("confirm_timeout").map { Int($0) }
        let confirmTimeout: Int
        if let rawCt {
            confirmTimeout = max(5, min(300, rawCt))
        } else {
            confirmTimeout = 30
        }
        return Security(
            scope: data?.str("scope") ?? "lan",
            auth: data?.str("auth") ?? "none",
            occupancy: normalizeOccupancy(data?.str("occupancy")),
            allow: names("allow"),
            deny: names("deny"),
            confirm: names("confirm").map { $0.lowercased() },
            confirmTimeout: confirmTimeout,
            notes: data?.str("notes") ?? ""
        )
    }
}

public func normalizeFields(_ raw: JSONValue?, asArgs: Bool) -> ([OpArg], Bool) {
    guard let list = raw?.array else { return ([], true) }
    if list.isEmpty { return ([], true) }
    var out: [OpArg] = []
    var typed = true
    for item in list {
        if let name = item.string {
            typed = false
            out.append(OpArg(name: name, type: "string", required: false, desc: ""))
        } else if item.object != nil, let name = item.str("name") {
            let enumVals = item["enum"]?.array?.compactMap { $0.string }
            out.append(
                OpArg(
                    name: name,
                    type: item.str("type") ?? "string",
                    required: asArgs ? item.bool("required") : false,
                    desc: item.pickStr("description", "desc") ?? "",
                    min: item["min"]?.double,
                    max: item["max"]?.double,
                    enum: enumVals,
                    unit: item.str("unit"),
                    example: item["example"],
                    default: item["default"]
                )
            )
        } else {
            typed = false
        }
    }
    return (out, typed)
}

public func parseOps(_ raw: JSONValue?) -> [Op] {
    raw?.array?.compactMap { Op.from($0) } ?? []
}
