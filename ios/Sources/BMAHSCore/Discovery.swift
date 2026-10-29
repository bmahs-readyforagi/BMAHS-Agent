import Foundation
#if canImport(Darwin)
import Darwin
#endif

public final class Discovery: NSObject, @unchecked Sendable {
    public var agentId: String
    public var want: String
    public let catalog: DeviceCatalog
    public var enableBonjour: Bool
    public var onChange: ((String) -> Void)?
    public var onRemove: ((String) -> Void)?

    private var sock: Int32 = -1
    private var recvThread: Thread?
    private var pruneTimer: Timer?
    private var rediscoverTimer: Timer?
    private var browser: NetServiceBrowser?
    private var resolving: [NetService] = []
    private var bonjourIds: [String: String] = [:]
    private let lock = NSLock()
    private var running = false

    public init(agentId: String, want: String, catalog: DeviceCatalog, enableBonjour: Bool = true) {
        self.agentId = agentId
        self.want = want
        self.catalog = catalog
        self.enableBonjour = enableBonjour
        super.init()
    }

    public func start() {
        lock.lock()
        if running {
            lock.unlock()
            return
        }
        running = true
        lock.unlock()
        openSocket()
        recvThread = Thread { [weak self] in self?.recvLoop() }
        recvThread?.name = "bmahs-udp"
        recvThread?.start()
        DispatchQueue.main.async { [weak self] in
            self?.pruneTimer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
                self?.catalog.pruneStale().forEach { device in
                    NSLog("bmahs.discover stale drop %@", device.rowKey)
                    self?.onRemove?(device.rowKey)
                }
            }
            self?.rediscoverTimer = Timer.scheduledTimer(withTimeInterval: REDISCOVER_PERIOD, repeats: true) { [weak self] _ in
                guard let self else { return }
                NSLog("bmahs.discover periodic rediscover")
                Task { await self.hardRediscover(restartBonjour: false) }
            }
            if self?.enableBonjour == true {
                self?.startBonjour()
            }
        }
        NSLog("bmahs.discover started agent=%@ want=%@", agentId, want)
        Task { await query() }
    }

    public func close() {
        lock.lock()
        running = false
        lock.unlock()
        DispatchQueue.main.async { [weak self] in
            self?.pruneTimer?.invalidate()
            self?.pruneTimer = nil
            self?.rediscoverTimer?.invalidate()
            self?.rediscoverTimer = nil
            self?.stopBonjour()
        }
        if sock >= 0 {
            Darwin.close(sock)
            sock = -1
        }
    }

    public func query(wantOverride: String? = nil) async {
        let target = wantOverride ?? want
        NSLog("bmahs.discover query want=%@", target)
        let payload = buildQuery(agentId: agentId, want: target).dumps()
        sendRaw(payload)
        try? await Task.sleep(nanoseconds: UInt64(QUERY_RETRY_AFTER * 1_000_000_000))
        sendRaw(payload)
    }

    /// 硬恢复：组播 DROP+ADD（失败则重建 socket）、可选重启 Bonjour，再发 query。
    /// 手动扫描与 bmahs_discover 必须走这里；纯 query 无法恢复已掉队的 IGMP / 僵死的 mDNS。
    public func hardRediscover(wantOverride: String? = nil, restartBonjour: Bool = true) async {
        let target = wantOverride ?? want
        NSLog("bmahs.discover hard rediscover want=%@ restartBonjour=%d", target, restartBonjour ? 1 : 0)
        let ok = rejoinMulticast()
        if !ok {
            NSLog("bmahs.discover rejoin failed; rebuilding socket")
            rebuildSocket()
        }
        if restartBonjour && enableBonjour {
            await MainActor.run {
                self.stopBonjour()
                self.startBonjour()
            }
            NSLog("bmahs.discover bonjour restarted")
        }
        await query(wantOverride: target)
    }

    private func openSocket() {
        sock = Darwin.socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP)
        guard sock >= 0 else { return }
        var reuse: Int32 = 1
        setsockopt(sock, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout.size(ofValue: reuse)))
        #if os(iOS) || os(macOS)
        setsockopt(sock, SOL_SOCKET, SO_REUSEPORT, &reuse, socklen_t(MemoryLayout.size(ofValue: reuse)))
        #endif
        var ttl = MULTICAST_TTL
        setsockopt(sock, IPPROTO_IP, IP_MULTICAST_TTL, &ttl, socklen_t(MemoryLayout.size(ofValue: ttl)))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = UDP_PORT.bigEndian
        addr.sin_addr = in_addr(s_addr: INADDR_ANY)
        withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { ptr in
                _ = Darwin.bind(sock, ptr, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        _ = addMulticastMembership(sock)
        var timeout = timeval(tv_sec: 1, tv_usec: 0)
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout.size(ofValue: timeout)))
    }

    /// DROP then ADD membership. Returns false if socket missing / add failed.
    @discardableResult
    private func rejoinMulticast() -> Bool {
        lock.lock()
        let fd = sock
        lock.unlock()
        guard fd >= 0 else { return false }
        dropMulticastMembership(fd)
        let added = addMulticastMembership(fd)
        NSLog("bmahs.discover rejoin multicast ok=%d", added ? 1 : 0)
        return added
    }

    private func rebuildSocket() {
        lock.lock()
        let old = sock
        sock = -1
        lock.unlock()
        if old >= 0 {
            dropMulticastMembership(old)
            Darwin.close(old)
        }
        openSocket()
    }

    private func dropMulticastMembership(_ fd: Int32) {
        var mreq = ip_mreq()
        mreq.imr_multiaddr.s_addr = inet_addr(MULTICAST_V4)
        mreq.imr_interface.s_addr = INADDR_ANY
        setsockopt(fd, IPPROTO_IP, IP_DROP_MEMBERSHIP, &mreq, socklen_t(MemoryLayout<ip_mreq>.size))
        enumerateIPv4Interfaces { addr in
            var iface = ip_mreq()
            iface.imr_multiaddr.s_addr = inet_addr(MULTICAST_V4)
            iface.imr_interface = addr
            setsockopt(fd, IPPROTO_IP, IP_DROP_MEMBERSHIP, &iface, socklen_t(MemoryLayout<ip_mreq>.size))
        }
    }

    private func addMulticastMembership(_ fd: Int32) -> Bool {
        var ok = false
        var mreq = ip_mreq()
        mreq.imr_multiaddr.s_addr = inet_addr(MULTICAST_V4)
        mreq.imr_interface.s_addr = INADDR_ANY
        if setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &mreq, socklen_t(MemoryLayout<ip_mreq>.size)) == 0 {
            ok = true
        }
        enumerateIPv4Interfaces { addr in
            var iface = ip_mreq()
            iface.imr_multiaddr.s_addr = inet_addr(MULTICAST_V4)
            iface.imr_interface = addr
            if setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &iface, socklen_t(MemoryLayout<ip_mreq>.size)) == 0 {
                ok = true
            }
        }
        return ok
    }

    private func enumerateIPv4Interfaces(_ body: (in_addr) -> Void) {
        var ifaddrPtr: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&ifaddrPtr) == 0, let first = ifaddrPtr else { return }
        defer { freeifaddrs(ifaddrPtr) }
        var ptr: UnsafeMutablePointer<ifaddrs>? = first
        while let ifa = ptr {
            defer { ptr = ifa.pointee.ifa_next }
            let flags = Int32(ifa.pointee.ifa_flags)
            if (flags & IFF_UP) == 0 || (flags & IFF_LOOPBACK) != 0 { continue }
            if (flags & IFF_MULTICAST) == 0 { continue }
            guard let addr = ifa.pointee.ifa_addr, addr.pointee.sa_family == sa_family_t(AF_INET) else { continue }
            addr.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { sin in
                body(sin.pointee.sin_addr)
            }
        }
    }

    private func sendRaw(_ payload: Data) {
        guard sock >= 0 else { return }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = UDP_PORT.bigEndian
        addr.sin_addr.s_addr = inet_addr(MULTICAST_V4)
        payload.withUnsafeBytes { buf in
            guard let base = buf.baseAddress else { return }
            withUnsafePointer(to: &addr) {
                $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { ptr in
                    _ = sendto(sock, base, payload.count, 0, ptr, socklen_t(MemoryLayout<sockaddr_in>.size))
                }
            }
        }
    }

    private func recvLoop() {
        var buffer = [UInt8](repeating: 0, count: 2048)
        while true {
            lock.lock()
            let live = running && sock >= 0
            let fd = sock
            lock.unlock()
            if !live { break }
            let n = recv(fd, &buffer, buffer.count, 0)
            if n <= 0 { continue }
            handleDatagram(Data(buffer.prefix(Int(n))))
        }
    }

    private func handleDatagram(_ data: Data) {
        guard let msg = parseUdp(data), let kind = msg.str("kind") else { return }
        switch kind {
        case "query":
            return
        case "goodbye":
            guard let id = msg.str("id") else { return }
            if let removed = catalog.remove(id) { onRemove?(removed.rowKey) }
        case "announce":
            guard let id = msg.str("id"), id != agentId else { return }
            let device = catalog.upsertAnnounce(msg, source: "udp")
            NSLog("bmahs.discover announce %@ type=%@ state=%@", device.id, device.type, device.state)
            onChange?(device.rowKey)
        default:
            break
        }
    }

    private func startBonjour() {
        let b = NetServiceBrowser()
        b.delegate = self
        browser = b
        b.searchForServices(ofType: BONJOUR_TYPE, inDomain: "local.")
    }

    private func stopBonjour() {
        browser?.stop()
        browser = nil
        resolving.forEach { $0.stop() }
        resolving.removeAll()
        bonjourIds.removeAll()
    }
}

extension Discovery: NetServiceBrowserDelegate, NetServiceDelegate {
    public func netServiceBrowser(_ browser: NetServiceBrowser, didFind service: NetService, moreComing: Bool) {
        service.delegate = self
        resolving.append(service)
        service.resolve(withTimeout: 4)
    }

    public func netServiceDidResolveAddress(_ sender: NetService) {
        guard let msg = txtToAnnounce(sender), msg.str("id") != agentId else { return }
        let device = catalog.upsertAnnounce(msg, source: "bonjour")
        bonjourIds[sender.name] = device.rowKey
        NSLog("bmahs.discover announce %@ source=bonjour", device.id)
        onChange?(device.rowKey)
    }

    public func netServiceBrowser(_ browser: NetServiceBrowser, didRemove service: NetService, moreComing: Bool) {
        // The stored mapping is a row key (id@host:port); remove callbacks use it.
        guard let key = bonjourIds.removeValue(forKey: service.name) else { return }
        guard let removed = catalog.bonjourGone(key) else { return }
        NSLog("bmahs.discover bonjour drop %@", removed.rowKey)
        onRemove?(key)
    }

    private func txtToAnnounce(_ service: NetService) -> JSONValue? {
        var txt: [String: String] = [:]
        if let data = service.txtRecordData() {
            let dict = NetService.dictionary(fromTXTRecord: data)
            for (k, v) in dict {
                txt[k] = String(data: v, encoding: .utf8) ?? ""
            }
        }
        let id = txt["id"] ?? ""
        if id.isEmpty { return nil }
        // Prefer Bonjour-resolved numeric host over possibly stale TXT ip.
        let resolvedIP = resolvedIPv4(service)
        let resolvedV6 = resolvedIPv6(service)
        let ip = (resolvedIP?.isEmpty == false) ? resolvedIP : txt["ip"]
        let ipv6 = (resolvedV6?.isEmpty == false) ? resolvedV6 : txt["ipv6"]
        let port = service.port > 0 ? service.port : Int(txt["port"] ?? "")
        var control = ""
        if let ip, !ip.isEmpty, let port { control = "tcp://\(ip):\(port)" }
        else if let ipv6, !ipv6.isEmpty, let port { control = "tcp://[\(ipv6)]:\(port)" }
        else { control = txt["control"] ?? "" }
        let capsRaw = txt["capabilities"] ?? txt["caps"] ?? ""
        let caps = capsRaw.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        let secRaw = txt["security"] ?? txt["sec"] ?? ""
        var scope = "lan"
        var auth = "none"
        var occupancy = OCCUPANCY_EXCLUSIVE
        if !secRaw.isEmpty {
            let parts = secRaw.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
            if parts.count >= 3 {
                scope = parts[0].isEmpty ? "lan" : parts[0]
                auth = parts[1].isEmpty ? "none" : parts[1]
                occupancy = normalizeOccupancy(parts[2])
            } else if parts.count == 2 {
                scope = parts[0].isEmpty ? "lan" : parts[0]
                auth = parts[1].isEmpty ? "none" : parts[1]
                occupancy = OCCUPANCY_EXCLUSIVE
            }
        }
        let proto = txt["protocol"] ?? txt["proto"] ?? PROTO
        let svc = txt["service"] ?? txt["svc"] ?? ""
        var obj: [String: JSONValue] = [
            "version": .number(1),
            "v": .number(1),
            "protocol": .string(proto),
            "proto": .string(proto),
            "kind": .string("announce"),
            "timestamp": .number(0),
            "ts": .number(0),
            "id": .string(id),
            "type": .string(txt["type"] ?? ""),
            "service": .string(svc),
            "svc": .string(svc),
            "name": .string(txt["name"] ?? service.name),
            "model": .string(txt["model"] ?? ""),
            "control": .string(control),
            "capabilities": .array(caps.map { .string($0) }),
            "caps": .array(caps.map { .string($0) }),
            "sec": .object([
                "scope": .string(scope),
                "auth": .string(auth),
                "occupancy": .string(occupancy),
            ]),
            "state": .string(txt["state"] ?? "online"),
            "event": .string(txt["event"] ?? ""),
            "busy": .bool(["1", "true", "True"].contains(txt["busy"] ?? "")),
        ]
        if let summary = txt["summary"], !summary.isEmpty { obj["summary"] = .string(summary) }
        if let hint = txt["hint"], !hint.isEmpty { obj["hint"] = .string(hint) }
        if let ip, !ip.isEmpty { obj["ip"] = .string(ip) }
        if let ipv6, !ipv6.isEmpty { obj["ipv6"] = .string(ipv6) }
        if let port { obj["port"] = .number(Double(port)) }
        if let holder = txt["holder"], !holder.isEmpty { obj["holder"] = .string(holder) }
        if let hb = Double(txt["hb"] ?? ""), hb > 0 { obj["hb"] = .number(hb) }
        return .object(obj)
    }

    private func resolvedIPv4(_ service: NetService) -> String? {
        numericHosts(service).first { !$0.contains(":") }
    }

    private func resolvedIPv6(_ service: NetService) -> String? {
        numericHosts(service).first { $0.contains(":") }?.components(separatedBy: "%").first
    }

    private func numericHosts(_ service: NetService) -> [String] {
        guard let addrs = service.addresses else { return [] }
        var out: [String] = []
        for data in addrs {
            var hostBuffer = [CChar](repeating: 0, count: Int(NI_MAXHOST))
            data.withUnsafeBytes { raw in
                guard let base = raw.baseAddress else { return }
                let addr = base.assumingMemoryBound(to: sockaddr.self)
                getnameinfo(
                    addr,
                    socklen_t(data.count),
                    &hostBuffer,
                    socklen_t(hostBuffer.count),
                    nil,
                    0,
                    NI_NUMERICHOST
                )
            }
            let host = String(cString: hostBuffer)
            if !host.isEmpty { out.append(host) }
        }
        return out
    }
}
