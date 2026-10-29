package com.bmahs.agent.protocol

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** bmahs/1.2 JSON-RPC 2.0 control-channel helpers (§8 / §9 / §19). */
class JsonRpcTest {
    @Test
    fun protoVersionParsing() {
        assertEquals(1 to 2, protoVersion("bmahs/1.2"))
        assertEquals(1 to 1, protoVersion("bmahs/1.1"))
        assertEquals(1 to 0, protoVersion("bmahs/1"))
        assertNull(protoVersion("other/1"))
        assertNull(protoVersion(null))
    }

    @Test
    fun jsonRpcDetection() {
        assertTrue(protoUsesJsonRpc("bmahs/1.2"))
        assertFalse(protoUsesJsonRpc("bmahs/1.1"))
        assertFalse(protoUsesJsonRpc("bmahs/1.0"))
        assertFalse(protoUsesJsonRpc(null))
    }

    @Test
    fun errorCodeTable() {
        assertEquals(-32601, bmahsErrorCode("unknown-action"))
        assertEquals(-32602, bmahsErrorCode("bad-arg"))
        assertEquals(-32001, bmahsErrorCode("occupied"))
        assertFalse(bmahsErrorRetryable("bad-arg"))
        assertTrue(bmahsErrorRetryable("occupied"))
        assertTrue(bmahsErrorRetryable("offline"))
        assertEquals("busy", bmahsCodeForJsonRpc(-32003))
        assertEquals("unknown-action", bmahsCodeForJsonRpc(-32601))
        assertNull(bmahsCodeForJsonRpc(12345))
    }

    @Test
    fun unknownCodeFallsBackToInternalError() {
        assertEquals(-32603, bmahsErrorCode("made-up"))
        assertFalse(bmahsErrorRetryable("made-up"))
    }

    @Test
    fun helloNotificationDetection() {
        val hello = jsonOf(
            "jsonrpc" to JSONRPC,
            "method" to "hello",
            "params" to jsonOf("protocol" to PROTO, "id" to "lamp-1", "state" to "online"),
        )
        assertEquals(JSONRPC, hello.str("jsonrpc"))
        assertEquals("hello", hello.str("method"))
        assertTrue("id" !in hello)
    }

    @Test
    fun deviceUsesJsonRpcFromProtocol() {
        val d = Device(id = "x", proto = PROTO)
        assertTrue(d.usesJsonRpc)
        d.proto = PROTO_V11
        assertFalse(d.usesJsonRpc)
    }
}
