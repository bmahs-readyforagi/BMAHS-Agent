package com.bmahs.agent.protocol

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class ProtocolTest {
    @Test
    fun protoIs12() {
        assertEquals("bmahs/1.2", PROTO)
        assertTrue(protoOk("bmahs/1"))
        assertTrue(protoOk("bmahs/1.0"))
        assertTrue(protoOk("bmahs/1.1"))
        assertTrue(protoOk("bmahs/1.2"))
        assertFalse(protoOk("other/1"))
    }

    @Test
    fun occupancyHelpers() {
        assertEquals(OCCUPANCY_LAST_WINS, normalizeOccupancy("last-wins"))
        assertEquals(OCCUPANCY_EXCLUSIVE, normalizeOccupancy(null))
        assertEquals("online" to false, normalizeDeviceState("registered"))
        assertEquals("online" to true, normalizeDeviceState("managed"))
        assertEquals("online" to false, normalizeDeviceState("managed", busy = false))
    }

    @Test
    fun parseUdpAnnounce() {
        val msg = buildJsonObjectForTest()
        val parsed = parseUdp(dumps(msg))
        assertNotNull(parsed)
        assertEquals("acme-lamp-00a1", parsed!!.str("id"))
    }

    @Test
    fun parseUdpAcceptsCanonicalFields() {
        val msg = jsonOf(
            "version" to VERSION,
            "protocol" to PROTO,
            "kind" to "announce",
            "timestamp" to 1,
            "id" to "lamp-canonical",
            "type" to "light",
        )
        val parsed = parseUdp(dumps(msg))
        assertNotNull(parsed)
        assertEquals("lamp-canonical", parsed!!.str("id"))
    }

    @Test
    fun parseUdpDropsBadVersion() {
        val msg = jsonOf(
            "v" to 2,
            "proto" to PROTO,
            "kind" to "query",
            "ts" to 1,
            "id" to "x",
        )
        assertNull(parseUdp(dumps(msg)))
    }

    @Test
    fun staleAfterSecClamps() {
        assertEquals(60.0, staleAfterSec(null), 0.01)
        assertEquals(60.0, staleAfterSec(1.0), 0.01)
        assertEquals(120.0, staleAfterSec(10.0), 0.01)
        assertEquals(1800.0, staleAfterSec(1000.0), 0.01)
    }

    @Test
    fun argsCompatStringArray() {
        val (args, typed) = normalizeFields(
            kotlinx.serialization.json.buildJsonArray {
                add(kotlinx.serialization.json.JsonPrimitive("level"))
                add(kotlinx.serialization.json.JsonPrimitive("speed"))
            },
            asArgs = true,
        )
        assertEquals(listOf("level", "speed"), args.map { it.name })
        assertFalse(typed)
        assertEquals("string", args[0].type)
        assertFalse(args[0].required)
    }

    @Test
    fun opObjectReturnsAndDescriptionAlias() {
        val op = Op.from(
            jsonOf(
                "name" to "on",
                "description" to "开灯",
                "args" to kotlinx.serialization.json.buildJsonArray {
                    add(jsonOf("name" to "level", "type" to "int", "description" to "亮度", "required" to true))
                },
                "result" to "成功时灯亮",
                "returns" to kotlinx.serialization.json.buildJsonArray {
                    add(jsonOf("name" to "state", "type" to "string", "desc" to "灯是否亮着", "example" to "on"))
                },
            ),
        )
        assertNotNull(op)
        assertTrue(op!!.typed)
        assertEquals("开灯", op.desc)
        assertEquals("亮度", op.args[0].desc)
        assertEquals("state", op.returns[0].name)
        assertFalse(op.toPublic()["returns"]!!.jsonArrayContainsRequired())
    }

    @Test
    fun securityConfirmTimeout() {
        val sec = Security.from(
            jsonOf(
                "confirm" to kotlinx.serialization.json.buildJsonArray {
                    add(kotlinx.serialization.json.JsonPrimitive("wipe"))
                },
                "confirm_timeout" to 90,
            ),
        )
        assertEquals(listOf("wipe"), sec.confirm)
        assertEquals(90, sec.confirmTimeout)
        assertEquals(OCCUPANCY_EXCLUSIVE, sec.occupancy)
    }

    @Test
    fun stripSecretDropsToken() {
        val cleaned = stripSecret(
            jsonOf(
                "ok" to true,
                "token" to "secret",
                "nested" to jsonOf("token" to "x", "state" to "managed"),
            ),
        ) as kotlinx.serialization.json.JsonObject
        assertNull(cleaned["token"])
        val nested = cleaned.obj("nested")!!
        assertNull(nested["token"])
        assertEquals("managed", nested.str("state"))
        assertNotNull(cleaned["nested"])
    }

    @Test
    fun stripForLlmDropsUiAndOccupyTokenKeepsStream() {
        val cleaned = stripForLlm(
            jsonOf(
                "ok" to true,
                "token" to "secret",
                "ui" to "tcp://10.0.0.8:9531",
                "stream" to "tcp://10.0.0.8:9551",
                "stream_token" to "pcm-token",
                "width" to 720,
            ),
        ) as JsonObject
        assertNull(cleaned["token"])
        assertNull(cleaned["ui"])
        assertEquals("tcp://10.0.0.8:9551", cleaned.str("stream"))
        assertEquals("pcm-token", cleaned.str("stream_token"))
        assertEquals(720, cleaned.int("width"))
        assertTrue(cleaned.bool("ok"))
    }

    @Test
    fun deviceHelloCanonicalAliasesAndEndpoints() {
        val device = Device(id = "bridge-1")
        device.applyHello(
            jsonOf(
                "type" to "bridge",
                "service" to "bridge/1",
                "name" to "网关",
                "summary" to "音频路由桥",
                "hint" to "可转发 PCM",
                "capabilities" to kotlinx.serialization.json.buildJsonArray {
                    add(kotlinx.serialization.json.JsonPrimitive("route"))
                },
                "operations" to kotlinx.serialization.json.buildJsonArray {
                    add(jsonOf("name" to "route", "description" to "建立路由"))
                },
                "endpoints" to kotlinx.serialization.json.buildJsonArray {
                    add(
                        jsonOf(
                            "id" to "audio_out",
                            "dir" to "out",
                            "kind" to "audio",
                            "description" to "PCM 输出",
                            "open" to "stream.start",
                            "close" to "stream.stop",
                        ),
                    )
                },
                "security" to jsonOf("confirm" to kotlinx.serialization.json.buildJsonArray {
                    add(kotlinx.serialization.json.JsonPrimitive("route"))
                }, "confirm_timeout" to 45),
            ),
        )
        assertEquals("bridge/1", device.svc)
        assertEquals("音频路由桥", device.summary)
        assertEquals("可转发 PCM", device.hint)
        assertEquals(listOf("route"), device.caps)
        assertEquals(1, device.ops.size)
        assertEquals("建立路由", device.ops[0].desc)
        assertEquals(1, device.endpoints.size)
        assertEquals("audio_out", device.endpoints[0].str("id"))
        assertEquals(45, device.security?.confirmTimeout)
        assertTrue(device.publicDict().str("summary") == "音频路由桥")
    }

    @Test
    fun pruneStaleUsesHbAndBonjourTimeout() {
        val catalog = DeviceCatalog()
        val udp = catalog.upsertAnnounce(
            jsonOf(
                "id" to "udp-1",
                "type" to "light",
                "hb" to 5,
            ),
            "udp",
        )
        udp.lastSeen = System.currentTimeMillis() - 61_000
        val bonjour = catalog.upsertAnnounce(
            jsonOf("id" to "bj-1", "type" to "light"),
            "bonjour",
        )
        bonjour.lastSeen = System.currentTimeMillis() - 61_000
        val dropped = catalog.pruneStale()
        assertEquals(listOf("udp-1"), dropped.map { it.id })
        assertNotNull(catalog.get("bj-1"))
    }

    @Test
    fun deviceHasUiAndMarkUnreachable() {
        val device = Device(id = "panel-1")
        assertFalse(device.hasUI)
        device.caps = listOf("ui", "ui.start")
        assertTrue(device.hasUI)
        assertTrue(device.publicDict()["has_ui"]!!.jsonPrimitive.booleanOrNull == true)

        val opsOnly = Device(id = "panel-2")
        opsOnly.ops = listOf(Op.from(jsonOf("name" to "ui.start", "desc" to "start"))!!)
        assertTrue(opsOnly.hasUI)

        device.state = "managed"
        device.holder = "other"
        device.busy = true
        device.markUnreachable()
        assertEquals("offline", device.state)
        assertTrue(device.controlUnreachable)
        assertNull(device.holder)
        assertFalse(device.busy)
    }

    @Test
    fun wantMatchesStar() {
        assertTrue(wantMatches("*", "light"))
        assertTrue(wantMatches("bmahs", "lock"))
        assertTrue(wantMatches("light,display", "LIGHT"))
        assertFalse(wantMatches("lock", "light"))
    }

    @Test
    fun rowKeyHelpers() {
        assertEquals("192.168.1.5:9560", endpointOf("tcp://192.168.1.5:9560"))
        assertEquals("[fe80::1]:9560", endpointOf("tcp://[fe80::1]:9560"))
        assertEquals("", endpointOf(""))
        val key = rowKey("lamp-1", "tcp://192.168.1.5:9560")
        assertEquals("lamp-1@192.168.1.5:9560", key)
        assertEquals("lamp-1" to "tcp://192.168.1.5:9560", splitRowKey(key))
        // 纯设备 id 不被误拆
        assertEquals("airplay-192-168-88-7-7000-macbook" to "", splitRowKey("airplay-192-168-88-7-7000-macbook"))
        // 无 control 时行键退化为 id
        assertEquals("lamp-1", rowKey("lamp-1", ""))
    }

    @Test
    fun sameIdTwoControlsTwoRows() {
        val catalog = DeviceCatalog()
        val lan = catalog.upsertAnnounce(
            jsonOf("id" to "bmahs-qqmusic-01", "type" to "qqmusic", "ip" to "192.168.88.102", "port" to 9560),
        )
        val lo = catalog.upsertAnnounce(
            jsonOf("id" to "bmahs-qqmusic-01", "type" to "qqmusic", "control" to "tcp://127.0.0.1:9560"),
        )
        assertTrue(lan !== lo)
        val rows = catalog.list()
        assertEquals(2, rows.size)
        assertTrue(rows.all { it.twin })
        assertEquals(
            setOf("bmahs-qqmusic-01@192.168.88.102:9560", "bmahs-qqmusic-01@127.0.0.1:9560"),
            rows.map { it.rowKey }.toSet(),
        )
        // effectiveId 仅孪生时带端点后缀
        assertEquals("bmahs-qqmusic-01@192.168.88.102:9560", lan.effectiveId)
        // 行键精确解析
        assertSame(lo, catalog.get("bmahs-qqmusic-01@127.0.0.1:9560"))
        assertSame(lan, catalog.get("bmahs-qqmusic-01@192.168.88.102:9560"))
        // 纯 id 在孪生时返回确定的一行（回环排在后面）
        assertSame(lan, catalog.get("bmahs-qqmusic-01"))
        // 按行键删除只删一行，孪生离开后恢复普通 id
        assertSame(lo, catalog.remove("bmahs-qqmusic-01@127.0.0.1:9560"))
        val left = catalog.list()
        assertEquals(1, left.size)
        assertSame(lan, left[0])
        assertFalse(left[0].twin)
        assertEquals("bmahs-qqmusic-01", lan.effectiveId)
        // 纯 id 删除清掉全部孪生
        catalog.upsertAnnounce(jsonOf("id" to "bmahs-qqmusic-01", "control" to "tcp://127.0.0.1:9560"))
        catalog.remove("bmahs-qqmusic-01")
        assertTrue(catalog.list().isEmpty())
    }

    @Test
    fun announceWithoutControlMigratesToAddressedRow() {
        val catalog = DeviceCatalog()
        val bare = catalog.upsertAnnounce(jsonOf("id" to "lamp-2", "type" to "light"))
        assertEquals("lamp-2", bare.rowKey)
        val moved = catalog.upsertAnnounce(
            jsonOf("id" to "lamp-2", "type" to "light", "ip" to "10.0.0.3", "port" to 9500),
        )
        assertSame(bare, moved)
        assertEquals(1, catalog.list().size)
        assertEquals("lamp-2@10.0.0.3:9500", bare.rowKey)
    }

    private fun buildJsonObjectForTest() = jsonOf(
        "v" to VERSION,
        "proto" to PROTO,
        "kind" to "announce",
        "ts" to 1,
        "id" to "acme-lamp-00a1",
        "type" to "light",
    )
}

private fun kotlinx.serialization.json.JsonElement.jsonArrayContainsRequired(): Boolean {
    val arr = this as? kotlinx.serialization.json.JsonArray ?: return false
    return arr.any { (it as? kotlinx.serialization.json.JsonObject)?.containsKey("required") == true }
}
