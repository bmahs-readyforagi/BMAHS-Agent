import XCTest
@testable import BMAHSCore

final class ProtocolTests: XCTestCase {
    func testProtoIs12() {
        XCTAssertEqual(PROTO, "bmahs/1.2")
        XCTAssertTrue(protoOk("bmahs/1"))
        XCTAssertTrue(protoOk("bmahs/1.0"))
        XCTAssertTrue(protoOk("bmahs/1.1"))
        XCTAssertTrue(protoOk("bmahs/1.2"))
        XCTAssertFalse(protoOk("other/1"))
    }

    func testProtoVersionParsing() {
        XCTAssertEqual(protoVersion("bmahs/1.2")?.0, 1)
        XCTAssertEqual(protoVersion("bmahs/1.2")?.1, 2)
        XCTAssertEqual(protoVersion("bmahs/1.1")?.1, 1)
        XCTAssertEqual(protoVersion("bmahs/1")?.1, 0)
        XCTAssertNil(protoVersion("other/1"))
        XCTAssertNil(protoVersion(nil))
    }

    func testJsonRpcDetection() {
        XCTAssertTrue(protoUsesJsonRpc("bmahs/1.2"))
        XCTAssertFalse(protoUsesJsonRpc("bmahs/1.1"))
        XCTAssertFalse(protoUsesJsonRpc("bmahs/1.0"))
        XCTAssertFalse(protoUsesJsonRpc(nil))
    }

    func testErrorCodeTable() {
        XCTAssertEqual(bmahsErrorCode("unknown-action"), -32601)
        XCTAssertEqual(bmahsErrorCode("bad-arg"), -32602)
        XCTAssertEqual(bmahsErrorCode("occupied"), -32001)
        XCTAssertFalse(bmahsErrorRetryable("bad-arg"))
        XCTAssertTrue(bmahsErrorRetryable("occupied"))
        XCTAssertTrue(bmahsErrorRetryable("offline"))
        XCTAssertEqual(bmahsCodeForJsonRpc(-32003), "busy")
        XCTAssertEqual(bmahsCodeForJsonRpc(-32601), "unknown-action")
        XCTAssertNil(bmahsCodeForJsonRpc(12345))
        XCTAssertEqual(bmahsErrorCode("made-up"), -32603)
        XCTAssertFalse(bmahsErrorRetryable("made-up"))
    }

    func testDeviceUsesJsonRpcFromProtocol() {
        let device = Device(id: "x")
        device.proto = PROTO
        XCTAssertTrue(device.usesJsonRpc)
        device.proto = PROTO_V11
        XCTAssertFalse(device.usesJsonRpc)
    }

    func testJsonBooleanParsingNotNumbers() {
        let parsed = JSONValue.parse("{\"ok\":false,\"busy\":true,\"n\":1}")
        XCTAssertEqual(parsed?["ok"], .bool(false))
        XCTAssertEqual(parsed?["busy"], .bool(true))
        XCTAssertEqual(parsed?["n"], .number(1))
        XCTAssertFalse(parsed?.okFlag() ?? true)
    }

    func testApplyEventUpdatesBusyAndHolder() {
        let device = Device(id: "sim")
        device.applyHello(.object(["state": .string("online"), "busy": .bool(false)]))
        XCTAssertFalse(device.busy)
        // Parse from raw JSON so the NSNumber → Bool path is exercised too.
        let event = JSONValue.parse("{\"state\":\"online\",\"busy\":true,\"holder\":\"other\"}") ?? .null
        device.applyEvent(event)
        XCTAssertTrue(device.busy)
        XCTAssertEqual(device.holder, "other")
        XCTAssertEqual(device.state, "online")
    }

    func testParseUdpAnnounce() {
        let raw = Data(#"{"v":1,"proto":"bmahs/1.0","kind":"announce","ts":1,"id":"lamp-1","type":"light","svc":"light","name":"客厅灯","control":"tcp://10.0.0.8:9320","caps":["set"],"state":"registered"}"#.utf8)
        let msg = parseUdp(raw)
        XCTAssertEqual(msg?.str("id"), "lamp-1")
        XCTAssertEqual(msg?.str("kind"), "announce")
    }

    func testParseUdpCanonicalFields() {
        let raw = Data(#"{"version":1,"protocol":"bmahs/1.0","kind":"announce","timestamp":1,"id":"lamp-c","type":"light"}"#.utf8)
        XCTAssertEqual(parseUdp(raw)?.str("id"), "lamp-c")
    }

    func testParseUdpRejectsBadKind() {
        let raw = Data(#"{"v":1,"proto":"bmahs/1.0","kind":"hello","ts":1,"id":"x"}"#.utf8)
        XCTAssertNil(parseUdp(raw))
    }

    func testBuildQuery() {
        let q = buildQuery(agentId: "bmahs-ctl")
        XCTAssertEqual(q.str("protocol"), "bmahs/1.2")
        XCTAssertEqual(q.str("proto"), "bmahs/1.2")
        XCTAssertEqual(q.str("kind"), "query")
        XCTAssertEqual(q.int("v"), 1)
        XCTAssertEqual(q.int("version"), 1)
    }

    func testNormalizeOccupancyAndState() {
        XCTAssertEqual(normalizeOccupancy(nil), OCCUPANCY_EXCLUSIVE)
        XCTAssertEqual(normalizeOccupancy("last_wins"), OCCUPANCY_LAST_WINS)
        XCTAssertEqual(normalizeOccupancy("last-wins"), OCCUPANCY_LAST_WINS)
        let registered = normalizeDeviceState("registered")
        XCTAssertEqual(registered.0, "online")
        XCTAssertFalse(registered.1)
        let managed = normalizeDeviceState("managed")
        XCTAssertEqual(managed.0, "online")
        XCTAssertTrue(managed.1)
        let managedIdle = normalizeDeviceState("managed", busy: false)
        XCTAssertEqual(managedIdle.0, "online")
        XCTAssertFalse(managedIdle.1)
    }

    func testStaleAfterSec() {
        XCTAssertEqual(staleAfterSec(nil), 60, accuracy: 0.01)
        XCTAssertEqual(staleAfterSec(10), 120, accuracy: 0.01)
        XCTAssertEqual(staleAfterSec(1000), 1800, accuracy: 0.01)
    }

    func testStripSecretRemovesToken() {
        let raw = JSONValue.object([
            "ok": .bool(true),
            "token": .string("secret-token"),
            "nested": .object(["token": .string("inner"), "state": .string("managed")]),
        ])
        let cleaned = stripSecret(raw)
        XCTAssertNil(cleaned["token"])
        XCTAssertNil(cleaned["nested"]?["token"])
        XCTAssertEqual(cleaned["nested"]?.str("state"), "managed")
        XCTAssertTrue(cleaned.compactString().contains("secret-token") == false)
    }

    func testStripForLLMRemovesUiURIKeepsStream() {
        let raw = JSONValue.object([
            "ok": .bool(true),
            "token": .string("secret"),
            "ui": .string("tcp://10.0.0.8:9531"),
            "stream": .string("tcp://10.0.0.8:9551"),
            "width": .number(720),
        ])
        let cleaned = stripForLLM(raw)
        XCTAssertNil(cleaned["token"])
        XCTAssertNil(cleaned["ui"])
        XCTAssertEqual(cleaned.str("stream"), "tcp://10.0.0.8:9551")
        XCTAssertEqual(cleaned.int("width"), 720)
    }

    func testParseControlURI() throws {
        let (host, port) = try parseControlURI("tcp://192.168.1.8:9320")
        XCTAssertEqual(host, "192.168.1.8")
        XCTAssertEqual(port, 9320)
    }

    func testDeviceHelloCanonicalAndEndpoints() {
        let device = Device(id: "bridge-1")
        device.applyHello(.object([
            "type": .string("bridge"),
            "service": .string("bridge/1"),
            "name": .string("网关"),
            "summary": .string("音频路由桥"),
            "hint": .string("可转发 PCM"),
            "capabilities": .array([.string("route")]),
            "operations": .array([
                .object(["name": .string("route"), "description": .string("建立路由")]),
            ]),
            "endpoints": .array([
                .object([
                    "id": .string("audio_out"),
                    "dir": .string("out"),
                    "kind": .string("audio"),
                    "description": .string("PCM 输出"),
                ]),
            ]),
            "security": .object([
                "confirm": .array([.string("route")]),
                "confirm_timeout": .number(45),
            ]),
        ]))
        XCTAssertEqual(device.svc, "bridge/1")
        XCTAssertEqual(device.summary, "音频路由桥")
        XCTAssertEqual(device.hint, "可转发 PCM")
        XCTAssertEqual(device.ops.first?.desc, "建立路由")
        XCTAssertEqual(device.endpoints.count, 1)
        XCTAssertEqual(device.security?.confirmTimeout, 45)
        XCTAssertEqual(device.security?.occupancy, OCCUPANCY_EXCLUSIVE)
        XCTAssertTrue(device.requiresOccupy)
    }

    func testPruneStaleUsesHb() {
        let catalog = DeviceCatalog()
        let udp = catalog.upsertAnnounce(.object([
            "id": .string("udp-1"),
            "type": .string("light"),
            "hb": .number(5),
        ]), source: "udp")
        udp.lastSeen = Date().addingTimeInterval(-61)
        let bj = catalog.upsertAnnounce(.object([
            "id": .string("bj-1"),
            "type": .string("light"),
        ]), source: "bonjour")
        bj.lastSeen = Date().addingTimeInterval(-61)
        let dropped = catalog.pruneStale()
        XCTAssertEqual(dropped.map(\.id), ["udp-1"])
        XCTAssertNotNil(catalog.get("bj-1"))
    }

    func testDeviceHasUI() {
        let device = Device(id: "panel-1")
        XCTAssertFalse(device.hasUI)
        device.caps = ["ui", "ui.start"]
        XCTAssertTrue(device.hasUI)
        let opsOnly = Device(id: "panel-2")
        opsOnly.ops = [Op(name: "ui.start", desc: "start")]
        XCTAssertTrue(opsOnly.hasUI)
    }

    func testAppConfigDecodesLegacyWithoutMicAndLogFlags() throws {
        let raw = Data(#"{"theme":"night","voiceLanguage":"zh-CN","uiMode":"simple"}"#.utf8)
        let cfg = try JSONDecoder().decode(AppConfig.self, from: raw)
        XCTAssertEqual(cfg.simpleMic, "toggle")
        XCTAssertTrue(cfg.simpleLogVisible)
        XCTAssertEqual(cfg.uiMode, "simple")
    }

    func testOpDescriptionAlias() {
        let op = Op.from(.object([
            "name": .string("on"),
            "description": .string("开灯"),
            "args": .array([
                .object(["name": .string("level"), "type": .string("int"), "description": .string("亮度")]),
            ]),
        ]))
        XCTAssertEqual(op?.desc, "开灯")
        XCTAssertEqual(op?.args.first?.desc, "亮度")
    }
}

final class DeviceRowKeyTests: XCTestCase {
    func testRowKeyHelpers() {
        XCTAssertEqual(endpointOf("tcp://192.168.1.5:9560"), "192.168.1.5:9560")
        XCTAssertEqual(endpointOf("tcp://[fe80::1]:9560"), "[fe80::1]:9560")
        XCTAssertEqual(endpointOf(""), "")
        XCTAssertEqual(rowKey("lamp-1", "tcp://192.168.1.5:9560"), "lamp-1@192.168.1.5:9560")
        let split = splitRowKey("lamp-1@192.168.1.5:9560")
        XCTAssertEqual(split.0, "lamp-1")
        XCTAssertEqual(split.1, "tcp://192.168.1.5:9560")
        // 普通设备 id 不被误拆
        let plain = splitRowKey("airplay-192-168-88-7-7000-macbook")
        XCTAssertEqual(plain.0, "airplay-192-168-88-7-7000-macbook")
        XCTAssertEqual(plain.1, "")
        // 无 control 时行键退化为 id
        XCTAssertEqual(rowKey("lamp-1", ""), "lamp-1")
    }

    func testAnnounceControlPriority() {
        XCTAssertEqual(
            announceControl(.object(["control": .string("tcp://10.0.0.1:9000")])),
            "tcp://10.0.0.1:9000"
        )
        XCTAssertEqual(
            announceControl(.object(["ip": .string("192.168.1.5"), "port": .number(9560)])),
            "tcp://192.168.1.5:9560"
        )
        // 127. 回环 ip 不生成 control（交给已有地址）
        XCTAssertEqual(announceControl(.object(["ip": .string("127.0.0.1"), "port": .number(9560)])), "")
        XCTAssertEqual(
            announceControl(.object(["ipv6": .string("fe80::1%en0"), "port": .number(9560)])),
            "tcp://[fe80::1]:9560"
        )
        XCTAssertEqual(announceControl(.object([:])), "")
    }

    func testSameIdTwoControlsTwoRows() {
        let catalog = DeviceCatalog()
        let lan = catalog.upsertAnnounce(.object([
            "id": .string("bmahs-qqmusic-01"), "type": .string("qqmusic"),
            "ip": .string("192.168.88.102"), "port": .number(9560),
        ]))
        let lo = catalog.upsertAnnounce(.object([
            "id": .string("bmahs-qqmusic-01"), "type": .string("qqmusic"),
            "control": .string("tcp://127.0.0.1:9560"),
        ]))
        XCTAssertNotIdentical(lan, lo, "同 id 不同 control 应是两个对象")
        let rows = catalog.list()
        XCTAssertEqual(rows.count, 2, "两台同 id 设备都应展示")
        XCTAssertTrue(rows.allSatisfy(\.twin))
        XCTAssertEqual(Set(rows.map(\.rowKey)), [
            "bmahs-qqmusic-01@192.168.88.102:9560",
            "bmahs-qqmusic-01@127.0.0.1:9560",
        ])
        // effectiveId 仅在孪生时带端点后缀
        XCTAssertEqual(lan.effectiveId, "bmahs-qqmusic-01@192.168.88.102:9560")
        // 行键精确解析
        XCTAssertIdentical(catalog.get("bmahs-qqmusic-01@127.0.0.1:9560"), lo)
        XCTAssertIdentical(catalog.get("bmahs-qqmusic-01@192.168.88.102:9560"), lan)
        // 纯 id 在孪生时返回确定的一行（回环排在后面）
        XCTAssertIdentical(catalog.get("bmahs-qqmusic-01"), lan)
        // 按行键删除只删一行
        XCTAssertIdentical(catalog.remove("bmahs-qqmusic-01@127.0.0.1:9560"), lo)
        let rest = catalog.list()
        XCTAssertEqual(rest.count, 1)
        XCTAssertFalse(rest[0].twin, "孪生离开后恢复普通 id")
        XCTAssertEqual(lan.effectiveId, "bmahs-qqmusic-01")
        // 纯 id 删除清掉全部孪生
        catalog.upsertAnnounce(.object([
            "id": .string("bmahs-qqmusic-01"), "control": .string("tcp://127.0.0.1:9560"),
        ]))
        catalog.remove("bmahs-qqmusic-01")
        XCTAssertTrue(catalog.list().isEmpty)
    }

    func testAnnounceWithoutControlMigratesToAddressedRow() {
        let catalog = DeviceCatalog()
        let bare = catalog.upsertAnnounce(.object(["id": .string("lamp-2"), "type": .string("light")]))
        XCTAssertEqual(bare.rowKey, "lamp-2")
        let moved = catalog.upsertAnnounce(.object([
            "id": .string("lamp-2"), "type": .string("light"),
            "ip": .string("10.0.0.3"), "port": .number(9500),
        ]))
        XCTAssertIdentical(moved, bare, "先裸 id 后带地址：同一对象原地迁移到行键")
        XCTAssertEqual(catalog.list().count, 1)
        XCTAssertEqual(bare.rowKey, "lamp-2@10.0.0.3:9500")
    }

    func testRemoveAlsoCleansRewrittenIdEntry() {
        // A previous bad rewrite still deletes every entry showing that id.
        let catalog = DeviceCatalog()
        let a = catalog.upsertAnnounce(.object([
            "id": .string("speaker-a"), "control": .string("tcp://10.0.0.1:9500"),
        ]))
        let b = catalog.upsertAnnounce(.object([
            "id": .string("speaker-b"), "control": .string("tcp://10.0.0.2:9500"),
        ]))
        a.id = "speaker-b"
        catalog.remove("speaker-b")
        XCTAssertNil(catalog.get("speaker-b"))
        _ = b
    }

    func testSessionPoolKeysByRowKey() {
        let pool = SessionPool(agentId: "alice", tokens: TokenStore(defaults: UserDefaults(suiteName: "test.pool") ?? .standard))
        let lan = Device(id: "twin-1")
        lan.control = "tcp://192.168.1.5:9560"
        let lo = Device(id: "twin-1")
        lo.control = "tcp://127.0.0.1:9560"
        let s1 = pool.sessionFor(lan)
        let s2 = pool.sessionFor(lo)
        XCTAssertNotIdentical(s1, s2, "孪生行各自持有会话")
        XCTAssertIdentical(pool.get("twin-1@192.168.1.5:9560"), s1)
        XCTAssertIdentical(pool.get("twin-1@127.0.0.1:9560"), s2)
        XCTAssertNil(pool.get("twin-1"), "纯 id 在孪生时有歧义")
        // 行键精确 + 纯 id 回退删全部
        pool.drop("twin-1@127.0.0.1:9560")
        XCTAssertNotNil(pool.get("twin-1@192.168.1.5:9560"))
        XCTAssertIdentical(pool.get("twin-1"), s1, "唯一行后纯 id 也可解析")
        pool.drop("twin-1")
        XCTAssertNil(pool.get("twin-1@192.168.1.5:9560"))
    }
}
