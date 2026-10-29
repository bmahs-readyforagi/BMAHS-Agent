package com.bmahs.agent.agent

import com.bmahs.agent.protocol.Device
import com.bmahs.agent.protocol.Op
import com.bmahs.agent.protocol.jsonOf
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ToolsTest {
    @Test
    fun parseOpToolName() {
        assertEquals(
            "acme-lamp-00a1" to "brightness",
            parseOpToolName("bmahs_op__acme-lamp-00a1__brightness"),
        )
        assertNull(parseOpToolName("bmahs_call"))
        assertEquals("lamp-1" to "on", actionFromTool("bmahs_op__lamp-1__on", jsonOf()))
    }

    @Test
    fun opToToolSchemaFromArgsOnly() {
        val device = Device(id = "lamp-1")
        val op = Op.from(
            jsonOf(
                "name" to "brightness",
                "desc" to "设置灯的亮度",
                "args" to kotlinx.serialization.json.buildJsonArray {
                    add(
                        jsonOf(
                            "name" to "level",
                            "type" to "int",
                            "required" to true,
                            "min" to 0,
                            "max" to 100,
                            "unit" to "%",
                            "example" to 40,
                            "desc" to "亮度",
                        ),
                    )
                },
                "result" to "成功时回当前亮度",
                "returns" to kotlinx.serialization.json.buildJsonArray {
                    add(jsonOf("name" to "level", "type" to "int", "desc" to "当前亮度"))
                },
            ),
        )!!
        val tool = opToTool(device, op)
        val fn = tool.obj("function")!!
        assertEquals("bmahs_op__lamp-1__brightness", fn.str("name"))
        val props = fn.obj("parameters")!!.obj("properties")!!
        assertTrue(props.containsKey("device_id"))
        assertTrue(props.containsKey("level"))
        assertTrue(!props.containsKey("token"))
        assertTrue(fn.str("description")!!.contains("成功时回当前亮度"))
    }

    @Test
    fun validateAnyOf() {
        val device = Device(id = "x")
        device.ops = listOf(
            Op.from(
                jsonOf(
                    "name" to "scene",
                    "desc" to "场景",
                    "args" to kotlinx.serialization.json.buildJsonArray {
                        add(jsonOf("name" to "name", "type" to "string", "required" to false))
                        add(jsonOf("name" to "index", "type" to "int", "required" to false))
                    },
                    "any_of" to kotlinx.serialization.json.buildJsonArray {
                        add(JsonPrimitive("name"))
                        add(JsonPrimitive("index"))
                    },
                    "result" to "ok",
                    "returns" to kotlinx.serialization.json.buildJsonArray {},
                ),
            )!!,
        )
        assertTrue(validateArgs(device, "scene", mutableMapOf())!!.contains("至少"))
        assertNull(validateArgs(device, "scene", mutableMapOf("name" to JsonPrimitive("reading"))))
    }

    @Test
    fun validateArgsSkipsRuntimeToken() {
        val device = Device(id = "bmahs-bridge-01")
        device.ops = listOf(
            Op.from(
                jsonOf(
                    "name" to "route",
                    "desc" to "转发",
                    "args" to kotlinx.serialization.json.buildJsonArray {
                        add(jsonOf("name" to "token", "type" to "string", "required" to true))
                        add(jsonOf("name" to "agent", "type" to "string", "required" to true))
                        add(jsonOf("name" to "source", "type" to "object", "required" to true))
                        add(jsonOf("name" to "sink", "type" to "object", "required" to true))
                    },
                ),
            )!!,
        )
        val args = mutableMapOf<String, kotlinx.serialization.json.JsonElement>(
            "source" to jsonOf("control" to "tcp://127.0.0.1:9550"),
            "sink" to jsonOf("control" to "tcp://127.0.0.1:9529"),
        )
        assertNull(validateArgs(device, "route", args))
        val tool = opToTool(device, device.ops.first())
        val props = tool.obj("function")!!.obj("parameters")!!.obj("properties")!!
        assertTrue(!props.containsKey("token"))
        assertTrue(!props.containsKey("agent"))
        assertTrue(props.containsKey("source"))
    }

    @Test
    fun catalogPromptMentionsUi() {
        val device = Device(id = "panel-1", caps = listOf("ui", "ui.start"))
        val text = catalogPrompt(listOf(device))
        assertTrue(text.contains("声明了 ui"))
        assertTrue(SYSTEM_PROMPT.contains("本客户端不播放画面"))
    }
}

private fun kotlinx.serialization.json.JsonObject.obj(key: String) =
    this[key] as? kotlinx.serialization.json.JsonObject

private fun kotlinx.serialization.json.JsonObject.str(key: String) =
    (this[key] as? JsonPrimitive)?.content
