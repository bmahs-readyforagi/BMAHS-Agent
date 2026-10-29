import XCTest
@testable import BMAHSCore

final class ToolsTests: XCTestCase {
    func testParseOpToolName() {
        let parsed = parseOpToolName("bmahs_op__lamp-1__set")
        XCTAssertEqual(parsed?.0, "lamp-1")
        XCTAssertEqual(parsed?.1, "set")
        XCTAssertNil(parseOpToolName("bmahs_call"))
        XCTAssertNil(parseOpToolName("bmahs_op__bad"))
        XCTAssertNil(parseOpToolName("bmahs_op__id__set__extra"))
    }

    func testOpToToolHasNoTokenParameter() {
        let device = Device(id: "lamp-1")
        let op = Op(
            name: "set",
            desc: "设亮度",
            args: [OpArg(name: "level", type: "int", required: true, desc: "亮度", min: 0, max: 100)],
            result: "ok",
            returns: [OpArg(name: "token", type: "string", desc: "occupy token")]
        )
        let tool = opToTool(device: device, op: op)
        XCTAssertEqual(tool["function"]?.str("name"), "bmahs_op__lamp-1__set")
        let properties = tool["function"]?["parameters"]?["properties"]
        XCTAssertNotNil(properties?["level"])
        XCTAssertNotNil(properties?["device_id"])
        XCTAssertNil(properties?["token"])
        let required = tool["function"]?["parameters"]?["required"]?.array?.compactMap { $0.string } ?? []
        XCTAssertTrue(required.contains("device_id"))
        XCTAssertTrue(required.contains("level"))
        XCTAssertFalse(required.contains("token"))
        XCTAssertFalse(containsKey(tool, "token"))
        let desc = tool["function"]?.str("description") ?? ""
        XCTAssertTrue(desc.contains("不要填写 token"))
    }

    func testCatalogPromptMentionsUI() {
        let device = Device(id: "panel-1")
        device.name = "演示屏"
        device.caps = ["ui"]
        let text = catalogPrompt([device])
        XCTAssertTrue(text.contains("panel-1"))
        XCTAssertTrue(text.contains("声明了 ui"))
    }

    func testValidateArgs() {
        let device = Device(id: "lamp-1")
        device.ops = [
            Op(
                name: "set",
                desc: "设亮度",
                args: [OpArg(name: "level", type: "int", required: true, min: 0, max: 100)]
            ),
        ]
        var missing: [String: JSONValue] = [:]
        XCTAssertEqual(validateArgs(device: device, action: "set", args: &missing), "缺少必填参数 level")
        var ok: [String: JSONValue] = ["level": .number(40)]
        XCTAssertNil(validateArgs(device: device, action: "set", args: &ok))
        var high: [String: JSONValue] = ["level": .number(140)]
        XCTAssertEqual(validateArgs(device: device, action: "set", args: &high), "参数 level 大于最大值 \(100.0)")
    }
}

private func containsKey(_ value: JSONValue, _ key: String) -> Bool {
    switch value {
    case let .object(obj):
        if obj[key] != nil { return true }
        return obj.values.contains { containsKey($0, key) }
    case let .array(arr):
        return arr.contains { containsKey($0, key) }
    default:
        return false
    }
}
