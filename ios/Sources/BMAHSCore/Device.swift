import Foundation

/// ``host:port`` (v6 keeps brackets) from a control URI; "" when absent.
public func endpointOf(_ control: String) -> String {
    let text = control.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !text.isEmpty else { return "" }
    let rest = text.contains("://") ? String(text.split(separator: "://", maxSplits: 1)[1]) : text
    return rest.trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
}

/// Stable per-row identity: `id@host:port` when a control URI exists, else the id.
public func rowKey(_ deviceId: String, _ control: String) -> String {
    let ident = deviceId.trimmingCharacters(in: .whitespacesAndNewlines)
    let endpoint = endpointOf(control)
    if !ident.isEmpty && !endpoint.isEmpty { return "\(ident)@\(endpoint)" }
    return ident
}

/// Inverse of ``rowKey`` → ``(device id, control URI or "")``.
///
/// Only the last `@`-separated tail containing `:` counts as an endpoint,
/// so plain device ids (`[A-Za-z0-9-]`) never split.
public func splitRowKey(_ key: String) -> (String, String) {
    let text = key.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let atIdx = text.lastIndex(of: "@") else { return (text, "") }
    let ident = String(text[..<atIdx])
    let tail = String(text[text.index(after: atIdx)...])
    guard !ident.isEmpty, tail.contains(":") else { return (text, "") }
    return (ident, "tcp://\(tail)")
}

/// Control URI an announce would set, without touching device state
/// (msg.control first, then non-loopback ip+port, then ipv6+port).
public func announceControl(_ msg: JSONValue) -> String {
    if let control = msg.str("control"), !control.isEmpty { return control }
    let port = msg.int("port")
    if let ip = msg.str("ip"), !ip.isEmpty, !ip.hasPrefix("127."), let port {
        return "tcp://\(ip):\(port)"
    }
    if let ipv6 = msg.str("ipv6"), !ipv6.isEmpty, let port {
        let bare = ipv6.split(separator: "%").first.map(String.init) ?? ipv6
        return "tcp://[\(bare)]:\(port)"
    }
    return ""
}

public final class Device: @unchecked Sendable {
    public var id: String
    public var type: String
    public var svc: String
    public var name: String
    public var summary: String
    public var hint: String
    public var model: String
    public var ip: String?
    public var ipv6: String?
    public var port: Int?
    public var control: String
    public var caps: [String]
    public var sec: [String: String]
    public var state: String
    public var event: String
    public var busy: Bool
    public var holder: String?
    public var until: Int?
    public var hb: Double?
    public var proto: String
    public var lastSeen: Date
    public var source: String
    public var bonjourAlive: Bool
    public var controlUnreachable: Bool
    public var ops: [Op]
    public var security: Security?
    public var endpoints: [JSONValue]
    public var hello: JSONValue?
    public var seenHello: Bool
    /// Set by DeviceCatalog.list(): another row in the catalog shares this id.
    public var twin: Bool
    /// Latched when the device list is generated. Stays true so a later
    /// heartbeat without speaker fields does not drop the volume row.
    public var listSpeaker: Bool

    public init(id: String) {
        self.id = id
        type = ""
        svc = ""
        name = ""
        summary = ""
        hint = ""
        model = ""
        control = ""
        caps = []
        sec = [:]
        state = "online"
        event = ""
        busy = false
        proto = ""
        lastSeen = Date()
        source = "udp"
        bonjourAlive = false
        controlUnreachable = false
        ops = []
        endpoints = []
        seenHello = false
        twin = false
        listSpeaker = false
    }

    public var displayName: String { name.isEmpty ? id : name }

    /// Unique row identity in the catalog: `id@host:port` or plain id.
    public var rowKey: String {
        let ident = id.trimmingCharacters(in: .whitespacesAndNewlines)
        let endpoint = endpointOf(control)
        return (!ident.isEmpty && !endpoint.isEmpty) ? "\(ident)@\(endpoint)" : ident
    }

    /// ``host:port`` part of the control URI; "" when absent.
    public var endpoint: String { endpointOf(control) }

    /// Model/UI facing id — endpoint-suffixed only when a twin shares the id.
    public var effectiveId: String { twin ? rowKey : id }

    public var occupancy: String {
        if let o = security?.occupancy {
            return normalizeOccupancy(o)
        }
        return normalizeOccupancy(sec["occupancy"])
    }

    public var requiresOccupy: Bool { occupancy != OCCUPANCY_LAST_WINS }

    /// True when this device's control channel is JSON-RPC 2.0 (§19).
    public var usesJsonRpc: Bool { protoUsesJsonRpc(proto) }

    public func isHeldByOther(agentId: String) -> Bool {
        guard requiresOccupy else { return false }
        guard let h = holder, !h.isEmpty else { return false }
        return h != agentId
    }

    /// Classify speaker transport for list icons: `"ble"` / `"wifi"`, or `nil`.
    public var speakerTransport: String? {
        let typeL = type.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let idL = id.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let svcL = svc.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let capsL = caps.map { $0.lowercased() }.joined(separator: " ")
        let blob = [typeL, idL, svcL, model.lowercased(), summary.lowercased(), hint.lowercased(), capsL]
            .joined(separator: " ")
        let bleTypes: Set<String> = [
            "btspeaker", "bt_speaker", "bt-speaker", "ble-speaker", "blespeaker", "a2dp", "bluetooth-speaker",
        ]
        let wifiTypes: Set<String> = [
            "wifispeaker", "wifi_speaker", "wifi-speaker", "wlan-speaker",
        ]
        let speakerish =
            bleTypes.contains(typeL)
            || wifiTypes.contains(typeL)
            || ["speaker", "headset", "headphones", "earphone"].contains(typeL)
            || typeL.contains("speaker")
            || idL.hasPrefix("bt-spk")
            || idL.hasPrefix("bt-")
        guard speakerish else { return nil }
        let bleMarks = ["bt-spk", "bluetooth", "ble", "a2dp", "bt_speaker", "btspeaker", "ble-speaker", "bt-speaker"]
        if bleTypes.contains(typeL) || bleMarks.contains(where: { blob.contains($0) }) || idL.hasPrefix("bt-") {
            return "ble"
        }
        return "wifi"
    }

    public var typeListLabel: String {
        let base = type.isEmpty ? "device" : type
        switch speakerTransport {
        case "ble": return "\(base) · BLE"
        case "wifi": return "\(base) · Wi‑Fi"
        default: return base
        }
    }

    public var listSymbolName: String {
        switch speakerTransport {
        case "ble", "wifi": return "hifispeaker.fill"
        default: break
        }
        switch type.lowercased() {
        case "bridge": return "point.3.connected.trianglepath.dotted"
        case "phone": return "iphone"
        case "light", "lamp", "bulb": return "lightbulb.fill"
        case "pc", "computer", "desktop", "mac", "laptop": return "desktopcomputer"
        case "screen", "display", "monitor": return "display"
        case "mouse": return "computermouse.fill"
        case "qqmusicstream", "musicstream", "filestream", "stream": return "music.note.list"
        case "btspeaker", "bt_speaker", "bt-speaker", "ble-speaker", "blespeaker", "a2dp", "bluetooth-speaker",
             "wifispeaker", "wifi_speaker", "wifi-speaker", "wlan-speaker",
             "headset", "headphones", "earphone", "speaker":
            return "hifispeaker.fill"
        default: return "cpu"
        }
    }

    public var hasUI: Bool {
        let capSet = Set(caps.map { $0.lowercased() })
        if capSet.contains("ui") || capSet.contains("ui.start") { return true }
        let names = Set(ops.map(\.name))
        return names.contains("ui") || names.contains("ui.start")
    }

    public func staleTimeout() -> TimeInterval { staleAfterSec(hb) }

    private func applyStateFields(_ msg: JSONValue) {
        if let stateVal = msg["state"], stateVal != .null {
            let busyArg: Bool? = {
                guard let busyVal = msg["busy"], busyVal != .null else { return nil }
                return msg.bool("busy")
            }()
            let (canon, busyVal) = normalizeDeviceState(msg.str("state"), busy: busyArg)
            state = canon
            busy = busyVal
        } else if let busyVal = msg["busy"], busyVal != .null {
            busy = msg.bool("busy")
        }
    }

    public func applyAnnounce(_ msg: JSONValue, source: String = "udp") {
        if let protoVal = msg.pickStr("protocol", "proto"), !protoVal.isEmpty { proto = protoVal }
        type = msg.str("type") ?? type
        if let svc = msg.pickStr("service", "svc"), !svc.isEmpty { self.svc = svc }
        name = msg.str("name") ?? name
        if let summary = msg.pickStr("summary")?.trimmingCharacters(in: .whitespaces), !summary.isEmpty {
            self.summary = summary
        }
        if let hint = msg.pickStr("hint")?.trimmingCharacters(in: .whitespaces), !hint.isEmpty {
            self.hint = hint
        }
        model = msg.str("model") ?? model
        if let ip = msg.str("ip"), !ip.isEmpty, !ip.hasPrefix("127.") { self.ip = ip }
        if let ipv6 = msg.str("ipv6"), !ipv6.isEmpty { self.ipv6 = ipv6.split(separator: "%").first.map(String.init) }
        if let port = msg.int("port") { self.port = port }
        if let control = msg.str("control"), !control.isEmpty { self.control = control }
        if control.isEmpty, let ip, let port { control = "tcp://\(ip):\(port)" }
        if control.isEmpty, let ipv6, let port { control = "tcp://[\(ipv6)]:\(port)" }
        let capsIn = capsOf(msg.pick("capabilities", "caps"))
        if !capsIn.isEmpty { caps = capsIn }
        if let secVal = msg.pick("security", "sec") { sec = secSummary(secVal) }
        if let hbVal = msg.double("hb") ?? msg.int("hb").map(Double.init), hbVal > 0 {
            hb = hbVal
        }
        lastSeen = Date()
        self.source = source
        if source == "bonjour" { bonjourAlive = true }
        // Fresh discovery clears sticky TCP-unreachable (mirror desktop client).
        if controlUnreachable { controlUnreachable = false }
        applyStateFields(msg)
        event = msg.str("event") ?? event
        if msg["holder"] != nil { holder = msg.str("holder") }
        if msg["until"] != nil { until = msg.int("until") }
    }

    public func markUnreachable() {
        controlUnreachable = true
        state = "offline"
        event = "offline"
        busy = false
        holder = nil
        until = nil
    }

    /// Apply a 1.2 `event` notification (§8.5) without touching the hello snapshot.
    public func applyEvent(_ msg: JSONValue) {
        applyStateFields(msg)
        if let eventVal = msg.str("event") { event = eventVal }
        if msg["holder"] != nil { holder = msg.str("holder") }
        if msg["until"] != nil { until = msg.int("until") }
        lastSeen = Date()
    }

    public func applyHello(_ hello: JSONValue) {
        if let protoVal = hello.pickStr("protocol", "proto"), !protoVal.isEmpty { proto = protoVal }
        controlUnreachable = false
        self.hello = hello
        seenHello = true
        type = hello.str("type") ?? type
        if let svc = hello.pickStr("service", "svc"), !svc.isEmpty { self.svc = svc }
        name = hello.str("name") ?? name
        if let summary = hello.pickStr("summary")?.trimmingCharacters(in: .whitespaces), !summary.isEmpty {
            self.summary = summary
        }
        if let hint = hello.pickStr("hint")?.trimmingCharacters(in: .whitespaces), !hint.isEmpty {
            self.hint = hint
        }
        let capsIn = capsOf(hello.pick("capabilities", "caps"))
        if !capsIn.isEmpty { caps = capsIn }
        let incoming = parseOps(hello.pick("operations", "ops"))
        if !incoming.isEmpty { ops = incoming }
        if hello["security"] != nil {
            security = Security.from(hello["security"])
            sec = [
                "scope": security?.scope ?? "lan",
                "auth": security?.auth ?? "none",
                "occupancy": security?.occupancy ?? OCCUPANCY_EXCLUSIVE,
            ]
        }
        if let raw = hello.str("occupancy") {
            let occ = normalizeOccupancy(raw)
            sec["occupancy"] = occ
            if var secObj = security {
                secObj.occupancy = occ
                security = secObj
            }
        }
        if let eps = hello["endpoints"]?.array {
            endpoints = eps.filter { $0.object != nil }
        }
        applyStateFields(hello)
        event = hello.str("event") ?? event
        if hello["holder"] != nil { holder = hello.str("holder") }
        if hello["until"] != nil { until = hello.int("until") }
        if let control = hello.str("control"), !control.isEmpty { self.control = control }
        if let newId = hello.str("id"), !newId.isEmpty { id = newId }
    }

    public func snapshot() -> Device {
        let copy = Device(id: id)
        copy.type = type
        copy.svc = svc
        copy.name = name
        copy.summary = summary
        copy.hint = hint
        copy.model = model
        copy.ip = ip
        copy.ipv6 = ipv6
        copy.port = port
        copy.control = control
        copy.caps = caps
        copy.sec = sec
        copy.state = state
        copy.event = event
        copy.busy = busy
        copy.holder = holder
        copy.until = until
        copy.hb = hb
        copy.proto = proto
        copy.lastSeen = lastSeen
        copy.source = source
        copy.bonjourAlive = bonjourAlive
        copy.controlUnreachable = controlUnreachable
        copy.ops = ops
        copy.security = security
        copy.endpoints = endpoints
        copy.hello = hello
        copy.seenHello = seenHello
        copy.twin = twin
        copy.listSpeaker = listSpeaker
        return copy
    }

    public func publicDict() -> JSONValue {
        var obj: [String: JSONValue] = [
            "id": .string(id),
            "key": .string(rowKey),
            "endpoint": .string(endpoint),
            "effective_id": .string(effectiveId),
            "twin": .bool(twin),
            "type": .string(type),
            "svc": .string(svc),
            "service": .string(svc),
            "name": .string(displayName),
            "summary": .string(summary),
            "hint": .string(hint),
            "model": .string(model),
            "control": .string(control),
            "caps": .array(caps.map { .string($0) }),
            "capabilities": .array(caps.map { .string($0) }),
            "sec": .object([
                "scope": .string(sec["scope"] ?? "lan"),
                "auth": .string(sec["auth"] ?? "none"),
                "occupancy": .string(occupancy),
            ]),
            "occupancy": .string(occupancy),
            "state": .string(state),
            "event": .string(event),
            "busy": .bool(busy),
            "protocol": .string(proto),
            "source": .string(source),
            "ops": .array(ops.map { $0.toPublic() }),
            "operations": .array(ops.map { $0.toPublic() }),
            "endpoints": .array(endpoints),
            "seen_hello": .bool(seenHello),
            "has_ui": .bool(hasUI),
            "requires_occupy": .bool(requiresOccupy),
            "uses_jsonrpc": .bool(usesJsonRpc),
        ]
        if let ip { obj["ip"] = .string(ip) }
        if let ipv6 { obj["ipv6"] = .string(ipv6) }
        if let port { obj["port"] = .number(Double(port)) }
        if let holder { obj["holder"] = .string(holder) }
        if let until { obj["until"] = .number(Double(until)) }
        if let hb { obj["hb"] = .number(hb) }
        if let security { obj["security"] = security.toPublic() }
        return .object(obj)
    }
}

public final class DeviceCatalog: @unchecked Sendable {
    /// Rows keyed by ``(id, control)`` (`id@host:port`); plain id when no address.
    /// Two devices sharing one id each get their own row (see desktop device.py).
    private let lock = NSLock()
    private var devices: [String: Device] = [:]

    public init() {}

    @discardableResult
    public func upsertAnnounce(_ msg: JSONValue, source: String = "udp") -> Device {
        lock.lock()
        defer { lock.unlock() }
        guard let id = msg.str("id"), !id.isEmpty else {
            return Device(id: "unknown")
        }
        let control = announceControl(msg)
        var key = rowKey(id, control)
        var device = devices[key]
        if device == nil {
            if !control.isEmpty {
                // Migrate a bare id-keyed row created before any address was known.
                device = devices.removeValue(forKey: id)
            } else {
                // Address-less announce reuses the single existing twin, if any.
                let twins = devices.values.filter { $0.id == id }
                if twins.count == 1 {
                    device = twins[0]
                    key = twins[0].rowKey.isEmpty ? id : twins[0].rowKey
                }
            }
        }
        if device == nil { device = Device(id: id) }
        device?.applyAnnounce(msg, source: source)
        devices[key] = device
        return device ?? Device(id: id)
    }

    /// Drop a row by row key, by (id, control), or every row with that id.
    /// Also removes rows whose displayed id was rewritten to this one
    /// (legacy pre-hello-guard catalog state), matching the desktop rule.
    @discardableResult
    public func remove(_ identifier: String) -> Device? {
        lock.lock()
        defer { lock.unlock() }
        let (id, control) = splitRowKey(identifier)
        var removed = devices.removeValue(forKey: identifier)
        for (key, device) in devices where device.id == id && (control.isEmpty || device.control == control) {
            if let dropped = devices.removeValue(forKey: key) {
                removed = removed ?? dropped
            }
        }
        return removed
    }

    /// Resolve a row by row key, plain id, or `id@host:port` string.
    /// With twins sharing an id the best row wins: prefer a reachable
    /// non-loopback endpoint, then online state, then the most recent sighting.
    public func get(_ identifier: String) -> Device? {
        lock.lock()
        defer { lock.unlock() }
        if let exact = devices[identifier] { return exact }
        let (id, control) = splitRowKey(identifier)
        if !control.isEmpty, let byControl = devices.values.first(where: { $0.id == id && $0.control == control }) {
            return byControl
        }
        let matches = devices.values.filter { $0.id == id }
        if matches.count == 1 { return matches[0] }
        guard !matches.isEmpty else { return nil }
        return matches.min { lhs, rhs in
            let a = rowRank(lhs)
            let b = rowRank(rhs)
            if a.0 != b.0 { return a.0 < b.0 }
            if a.1 != b.1 { return a.1 < b.1 }
            if a.2 != b.2 { return a.2 < b.2 }
            return lhs.lastSeen > rhs.lastSeen
        }
    }

    private func rowRank(_ d: Device) -> (Int, Int, Int, TimeInterval) {
        let loopback = d.control.contains("127.0.0.1") || d.control.hasPrefix("tcp://[::1]") ? 1 : 0
        let healthy = (d.seenHello && !d.controlUnreachable) ? 0 : 1
        let online = d.state == "online" ? 0 : 1
        return (loopback, healthy, online, -d.lastSeen.timeIntervalSince1970)
    }

    @discardableResult
    public func pruneStale(
        _ timeout: TimeInterval? = nil,
        bonjourTimeout: TimeInterval = BONJOUR_STALE_AFTER
    ) -> [Device] {
        lock.lock()
        defer { lock.unlock() }
        let now = Date()
        var dropped: [Device] = []
        for (key, device) in devices {
            let threshold: TimeInterval
            if device.source == "bonjour" {
                threshold = bonjourTimeout
            } else if let timeout {
                threshold = timeout
            } else {
                threshold = device.staleTimeout()
            }
            if now.timeIntervalSince(device.lastSeen) > threshold {
                devices.removeValue(forKey: key)
                dropped.append(device)
            }
        }
        return dropped
    }

    @discardableResult
    public func bonjourGone(_ identifier: String) -> Device? {
        lock.lock()
        defer { lock.unlock() }
        let (id, control) = splitRowKey(identifier)
        var targetKey: String?
        for (key, device) in devices
        where key == identifier || (device.id == id && !control.isEmpty && device.control == control) {
            targetKey = key
            break
        }
        if targetKey == nil {
            // Older callers pass a plain id; only act on bonjour-sourced rows.
            targetKey = devices.first { $0.value.id == identifier && $0.value.source == "bonjour" }?.key
        }
        guard let key = targetKey, let device = devices[key] else { return nil }
        device.bonjourAlive = false
        if device.source == "bonjour" || Date().timeIntervalSince(device.lastSeen) > device.staleTimeout() {
            return devices.removeValue(forKey: key)
        }
        return nil
    }

    public func list() -> [Device] {
        lock.lock()
        defer { lock.unlock() }
        let sorted = devices.values.sorted { lhs, rhs in
            if lhs.type != rhs.type { return lhs.type < rhs.type }
            if lhs.name != rhs.name { return lhs.name < rhs.name }
            if lhs.id != rhs.id { return lhs.id < rhs.id }
            return lhs.control < rhs.control
        }
        var counts: [String: Int] = [:]
        for device in sorted { counts[device.id, default: 0] += 1 }
        for device in sorted { device.twin = (counts[device.id] ?? 0) > 1 }
        return sorted
    }

    public func publicList() -> [JSONValue] {
        list().map { $0.publicDict() }
    }
}

private func capsOf(_ raw: JSONValue?) -> [String] {
    if let arr = raw?.array {
        return arr.compactMap { $0.string }.filter { !$0.isEmpty }
    }
    if let text = raw?.string {
        return text.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
    }
    return []
}

private func secSummary(_ raw: JSONValue) -> [String: String] {
    if let obj = raw.object {
        return [
            "scope": obj["scope"]?.string ?? "lan",
            "auth": obj["auth"]?.string ?? "none",
            "occupancy": normalizeOccupancy(obj["occupancy"]?.string),
        ]
    }
    if let text = raw.string {
        let parts = text.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
        if parts.count >= 3 {
            return [
                "scope": parts[0].isEmpty ? "lan" : parts[0],
                "auth": parts[1].isEmpty ? "none" : parts[1],
                "occupancy": normalizeOccupancy(parts[2]),
            ]
        }
        if parts.count == 2 {
            return [
                "scope": parts[0].isEmpty ? "lan" : parts[0],
                "auth": parts[1].isEmpty ? "none" : parts[1],
                "occupancy": OCCUPANCY_EXCLUSIVE,
            ]
        }
    }
    return [
        "scope": "lan",
        "auth": "none",
        "occupancy": OCCUPANCY_EXCLUSIVE,
    ]
}
