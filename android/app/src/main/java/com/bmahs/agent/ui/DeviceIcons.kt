package com.bmahs.agent.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.bmahs.agent.protocol.Device

/** Classify speaker transport for list icons: ble / wifi / null. */
fun speakerTransport(device: Device): String? {
    val type = device.type.trim().lowercase()
    val id = device.id.trim().lowercase()
    val svc = device.svc.trim().lowercase()
    val caps = device.caps.joinToString(" ") { it.lowercase() }
    val blob = listOf(
        type,
        id,
        svc,
        device.model.lowercase(),
        device.summary.lowercase(),
        device.hint.lowercase(),
        caps,
    ).joinToString(" ")
    val bleType = type in setOf(
        "btspeaker", "bt_speaker", "bt-speaker", "ble-speaker", "blespeaker", "a2dp", "bluetooth-speaker",
    )
    val wifiType = type in setOf(
        "wifispeaker", "wifi_speaker", "wifi-speaker", "wlan-speaker",
    )
    val speakerish = bleType || wifiType ||
        type in setOf("speaker", "headset", "headphones", "earphone") ||
        "speaker" in type ||
        id.startsWith("bt-spk") ||
        id.startsWith("bt-")
    if (!speakerish) return null
    val bleMarks = listOf(
        "bt-spk", "bluetooth", "ble", "a2dp", "bt_speaker", "btspeaker", "ble-speaker", "bt-speaker",
    )
    if (bleType || bleMarks.any { it in blob } || id.startsWith("bt-")) return "ble"
    return "wifi"
}

fun deviceIconKind(device: Device): String {
    when (speakerTransport(device)) {
        "ble" -> return "speaker-ble"
        "wifi" -> return "speaker-wifi"
    }
    val type = device.type.trim().lowercase()
    return when (type) {
        "musicstream", "filestream", "stream" -> "qqmusicstream"
        "headset", "headphones", "earphone" -> "speaker"
        "computer", "desktop", "mac", "laptop" -> "pc"
        "display", "monitor" -> "screen"
        "lamp", "bulb" -> "light"
        "btspeaker", "bt_speaker", "bt-speaker", "ble-speaker", "blespeaker", "a2dp", "bluetooth-speaker" -> "speaker-ble"
        "wifispeaker", "wifi_speaker", "wifi-speaker", "wlan-speaker" -> "speaker-wifi"
        else -> type.ifBlank { "device" }
    }
}

@Composable
fun DeviceTypeIcon(device: Device, size: Dp = 28.dp, modifier: Modifier = Modifier) {
    val kind = deviceIconKind(device)
    val accent = Color(0xFF41F2A0)
    val ink = Color(0xFFC8E6D4)
    val plate = Color(0xFF12201A)
    val muted = Color(0xFF5A7A68)
    val dark = Color(0xFF070B09)
    Canvas(modifier = modifier.size(size)) {
        val s = this.size.minDimension
        val m = s / 28f
        fun ox(x: Float) = x * m
        fun oy(y: Float) = y * m
        fun ow(w: Float) = w * m
        fun oh(h: Float) = h * m
        drawRoundRect(
            color = plate,
            cornerRadius = CornerRadius(3f * m, 3f * m),
            size = Size(s, s),
        )
        when (kind) {
            "speaker-ble", "speaker-wifi", "speaker" -> {
                drawRoundRect(
                    color = accent,
                    topLeft = Offset(ox(4f), oy(6f)),
                    size = Size(ow(9f), oh(16f)),
                    cornerRadius = CornerRadius(2f * m, 2f * m),
                )
                drawCircle(ink, radius = ow(2.5f), center = Offset(ox(8f), oy(10.5f)))
                drawCircle(ink, radius = ow(1.8f), center = Offset(ox(8f), oy(17f)))
                val stroke = Stroke(width = 2f * m, cap = StrokeCap.Round)
                if (kind == "speaker-ble") {
                    val cx = ox(18f)
                    val cy = oy(14f)
                    drawLine(accent, Offset(cx, cy - oh(7f)), Offset(cx, cy + oh(7f)), strokeWidth = stroke.width, cap = StrokeCap.Round)
                    drawLine(accent, Offset(cx, cy - oh(7f)), Offset(cx + ow(5f), cy - oh(2f)), strokeWidth = stroke.width, cap = StrokeCap.Round)
                    drawLine(accent, Offset(cx + ow(5f), cy - oh(2f)), Offset(cx, cy), strokeWidth = stroke.width, cap = StrokeCap.Round)
                    drawLine(accent, Offset(cx, cy), Offset(cx + ow(5f), cy + oh(2f)), strokeWidth = stroke.width, cap = StrokeCap.Round)
                    drawLine(accent, Offset(cx + ow(5f), cy + oh(2f)), Offset(cx, cy + oh(7f)), strokeWidth = stroke.width, cap = StrokeCap.Round)
                    drawLine(accent, Offset(cx - ow(4f), cy - oh(4f)), Offset(cx + ow(4f), cy + oh(4f)), strokeWidth = stroke.width, cap = StrokeCap.Round)
                    drawLine(accent, Offset(cx - ow(4f), cy + oh(4f)), Offset(cx + ow(4f), cy - oh(4f)), strokeWidth = stroke.width, cap = StrokeCap.Round)
                } else if (kind == "speaker-wifi") {
                    drawArc(
                        color = accent,
                        startAngle = -50f,
                        sweepAngle = 100f,
                        useCenter = false,
                        topLeft = Offset(ox(12f), oy(8f)),
                        size = Size(ow(12f), oh(12f)),
                        style = stroke,
                    )
                    drawArc(
                        color = accent,
                        startAngle = -45f,
                        sweepAngle = 90f,
                        useCenter = false,
                        topLeft = Offset(ox(14f), oy(10f)),
                        size = Size(ow(10f), oh(10f)),
                        style = stroke,
                    )
                    drawCircle(accent, radius = ow(1.5f), center = Offset(ox(20f), oy(17.5f)))
                } else {
                    drawArc(
                        color = accent,
                        startAngle = -60f,
                        sweepAngle = 120f,
                        useCenter = false,
                        topLeft = Offset(ox(14f), oy(8f)),
                        size = Size(ow(10f), oh(12f)),
                        style = stroke,
                    )
                }
            }
            "bridge" -> {
                drawCircle(accent, radius = ow(4f), center = Offset(ox(14f), oy(9f)))
                drawCircle(accent, radius = ow(4f), center = Offset(ox(8f), oy(20f)))
                drawCircle(accent, radius = ow(4f), center = Offset(ox(20f), oy(20f)))
            }
            "qqmusicstream", "stream" -> {
                drawCircle(accent, radius = ow(4f), center = Offset(ox(9f), oy(18f)))
                drawCircle(accent, radius = ow(4f), center = Offset(ox(19f), oy(16f)))
            }
            "phone" -> {
                drawRoundRect(
                    color = accent,
                    topLeft = Offset(ox(8f), oy(3f)),
                    size = Size(ow(12f), oh(22f)),
                    cornerRadius = CornerRadius(3f * m, 3f * m),
                )
            }
            "light" -> drawCircle(accent, radius = ow(7f), center = Offset(ox(14f), oy(11f)))
            "pc" -> {
                drawRoundRect(
                    color = accent,
                    topLeft = Offset(ox(4f), oy(5f)),
                    size = Size(ow(20f), oh(13f)),
                    cornerRadius = CornerRadius(2f * m, 2f * m),
                )
                drawRect(dark, topLeft = Offset(ox(6f), oy(7f)), size = Size(ow(16f), oh(9f)))
                drawRect(muted, topLeft = Offset(ox(11f), oy(18f)), size = Size(ow(6f), oh(2f)))
                drawRect(muted, topLeft = Offset(ox(8f), oy(20f)), size = Size(ow(12f), oh(2f)))
            }
            "screen" -> {
                drawRoundRect(
                    color = accent,
                    topLeft = Offset(ox(3f), oy(5f)),
                    size = Size(ow(22f), oh(14f)),
                    cornerRadius = CornerRadius(2f * m, 2f * m),
                )
                drawRect(dark, topLeft = Offset(ox(5f), oy(7f)), size = Size(ow(18f), oh(10f)))
                drawRect(muted, topLeft = Offset(ox(12f), oy(19f)), size = Size(ow(4f), oh(2f)))
                drawRect(muted, topLeft = Offset(ox(8f), oy(21f)), size = Size(ow(12f), oh(2f)))
            }
            "mouse" -> {
                drawRoundRect(
                    color = accent,
                    topLeft = Offset(ox(8f), oy(3f)),
                    size = Size(ow(12f), oh(22f)),
                    cornerRadius = CornerRadius(5f * m, 5f * m),
                )
                drawRect(dark, topLeft = Offset(ox(13f), oy(5f)), size = Size(ow(2f), oh(6f)))
            }
            else -> drawCircle(accent, radius = ow(8f), center = Offset(ox(14f), oy(14f)))
        }
    }
}

fun deviceTransportLabel(device: Device): String {
    val type = device.type.ifBlank { "device" }
    return when (speakerTransport(device)) {
        "ble" -> "$type · BLE"
        "wifi" -> "$type · Wi‑Fi"
        else -> type
    }
}
