package com.bmahs.agent.ui

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.outlined.AddComment
import androidx.compose.material.icons.outlined.Chat
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material.icons.outlined.Visibility
import androidx.compose.material.icons.outlined.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlin.math.abs
import kotlin.math.min

/**
 * 简洁模式：对讲机 / MIC 主界面。
 * 中下部大按钮：点按切换，或按住说话（设置里选）。识别后自动发给智能体；底部滚动日志可从顶部隐藏。
 */
@Composable
fun SimpleModeScreen(
    vm: MainViewModel,
    holdToTalk: Boolean,
    onPttClick: () -> Unit,
    onPttDown: () -> Unit = {},
    onPttUp: () -> Unit = {},
    onPttCancel: () -> Unit = {},
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val night = state.settings.app.theme != "day"
    val palette = simplePalette(night)
    val listState = rememberLazyListState()
    val logVisible = state.settings.app.simpleLogVisible
    val logEntries = state.entries.takeLast(80)
    var followBottom by remember { mutableStateOf(true) }
    LaunchedEffect(listState) {
        snapshotFlow { listState.isScrollInProgress to listState.canScrollForward }
            .collect { (inProgress, canForward) ->
                if (inProgress) followBottom = !canForward
            }
    }
    LaunchedEffect(
        followBottom,
        logVisible,
        logEntries.size,
        logEntries.lastOrNull()?.id,
        logEntries.lastOrNull()?.expanded,
    ) {
        if (!followBottom || !logVisible || logEntries.isEmpty()) return@LaunchedEffect
        if (listState.isScrollInProgress) return@LaunchedEffect
        val idx = logEntries.lastIndex
        listState.scrollToItem(idx)
        val info = listState.layoutInfo
        val last = info.visibleItemsInfo.lastOrNull() ?: return@LaunchedEffect
        val extra = last.offset + last.size - info.viewportEndOffset
        if (extra > 0) {
            listState.scrollToItem(idx, (last.size - info.viewportSize.height).coerceAtLeast(0))
        }
    }

    Box(
        Modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(palette.bgTop, palette.bgMid, palette.bgBottom),
                ),
            )
            .statusBarsPadding()
            .navigationBarsPadding(),
    ) {
        Column(Modifier.fillMaxSize()) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 8.dp, vertical = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f).padding(start = 8.dp)) {
                    Text(
                        "BMAHS",
                        color = palette.brand,
                        fontWeight = FontWeight.Bold,
                        fontSize = 18.sp,
                        letterSpacing = 2.sp,
                    )
                    Text(
                        state.status,
                        color = palette.muted,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                Row(
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = vm::resetChat, enabled = !state.busy) {
                        Icon(Icons.Outlined.AddComment, "新会话", tint = palette.muted)
                    }
                    IconButton(onClick = { vm.setSimpleLogVisible(!logVisible) }) {
                        Icon(
                            if (logVisible) Icons.Outlined.VisibilityOff else Icons.Outlined.Visibility,
                            if (logVisible) "隐藏日志" else "显示日志",
                            tint = if (logVisible) palette.brand else palette.muted,
                        )
                    }
                    IconButton(onClick = { vm.setUiMode("full") }) {
                        Icon(Icons.Outlined.Chat, "完整模式", tint = palette.muted)
                    }
                    IconButton(onClick = vm::openSettings) {
                        Icon(Icons.Outlined.Settings, "设置", tint = palette.muted)
                    }
                }
            }

            Box(
                Modifier
                    .fillMaxWidth()
                    .weight(1f),
                contentAlignment = Alignment.Center,
            ) {
                WalkieBody(
                    palette = palette,
                    recording = state.recording,
                    listening = state.wakeListening,
                    busy = state.busy,
                    holdToTalk = holdToTalk,
                    enabled = true,
                    onPttClick = onPttClick,
                    onPttDown = onPttDown,
                    onPttUp = onPttUp,
                    onPttCancel = onPttCancel,
                )
            }

            if (logVisible) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .weight(0.95f)
                        .padding(horizontal = 16.dp, vertical = 10.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(palette.logBg),
                ) {
                    LazyColumn(
                        state = listState,
                        modifier = Modifier.fillMaxSize(),
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                        userScrollEnabled = true,
                    ) {
                        if (logEntries.isEmpty()) {
                            item(key = "empty") {
                                Text(
                                    "你好！我是设备管家智能体，发现并帮助你使用家里的电子设备，我们可以从音频设备开始。",
                                    color = palette.muted,
                                    fontSize = 12.sp,
                                )
                            }
                        } else {
                            items(logEntries, key = { it.id }) { entry ->
                                LogLine(entry, palette, onToggle = { vm.toggleEntry(entry.id) })
                            }
                        }
                    }
                }
            }
        }
    }

    state.confirm?.let { req ->
        AlertDialog(
            onDismissRequest = { vm.answerConfirm(false) },
            title = { Text("需要确认") },
            text = {
                val msg = if (req.action.contains("永久租约") || req.action.contains("9999")) {
                    "设备 ${req.deviceId} 请求无限期占用（ttl=9999）。同意后不会因超时自动释放；丢失令牌时可能须重启设备。是否授权？"
                } else {
                    "对设备 ${req.deviceId} 执行 ${req.action}？"
                }
                Text(msg)
            },
            confirmButton = { TextButton(onClick = { vm.answerConfirm(true) }) { Text("允许") } },
            dismissButton = { TextButton(onClick = { vm.answerConfirm(false) }) { Text("拒绝") } },
        )
    }
}

@Composable
private fun WalkieBody(
    palette: SimplePalette,
    recording: Boolean,
    listening: Boolean,
    busy: Boolean,
    holdToTalk: Boolean,
    enabled: Boolean,
    onPttClick: () -> Unit,
    onPttDown: () -> Unit,
    onPttUp: () -> Unit,
    onPttCancel: () -> Unit,
) {
    val pulse = rememberInfiniteTransition(label = "ptt")
    val ringAlpha by pulse.animateFloat(
        initialValue = 0.35f,
        targetValue = if (recording) 1f else 0.35f,
        animationSpec = infiniteRepeatable(
            animation = tween(700, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse,
        ),
        label = "pttRing",
    )
    val grillePhase by pulse.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(1100, easing = LinearEasing),
            repeatMode = RepeatMode.Restart,
        ),
        label = "grilleScroll",
    )
    val onClick = rememberUpdatedState(onPttClick)
    val onDown = rememberUpdatedState(onPttDown)
    val onUp = rememberUpdatedState(onPttUp)
    val onCancel = rememberUpdatedState(onPttCancel)
    var cancelArmed by remember { mutableStateOf(false) }
    var holding by remember { mutableStateOf(false) }
    val cancelColor = MaterialTheme.colorScheme.error

    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Canvas(Modifier.size(width = 120.dp, height = 160.dp)) {
            val lines = 10
            val gap = size.height / (lines + 1)
            val left = size.width * 0.12f
            val right = size.width * 0.88f
            val span = lines + 1f
            val micLive = recording || listening
            val head = if (micLive) grillePhase * span else -1f
            for (i in 1..lines) {
                val y = gap * i
                val glow = if (micLive) {
                    val d = min(abs(i - head), min(abs(i - head + span), abs(i - head - span)))
                    (1f - (d / 2.2f).coerceIn(0f, 1f)).let { it * it }
                } else {
                    0f
                }
                val color = if (glow > 0.01f) {
                    lerp(palette.grille, palette.brand, 0.35f + 0.65f * glow)
                } else {
                    palette.grille
                }
                drawLine(
                    color = color,
                    start = Offset(left, y),
                    end = Offset(right, y),
                    strokeWidth = 7f + 2f * glow,
                )
                if (glow > 0.15f) {
                    // Soft traveling highlight along the lit bar.
                    val mid = left + (right - left) * ((grillePhase + i * 0.07f) % 1f)
                    val half = (right - left) * (0.08f + 0.1f * glow)
                    drawLine(
                        color = Color.White.copy(alpha = 0.15f + 0.55f * glow),
                        start = Offset((mid - half).coerceAtLeast(left), y),
                        end = Offset((mid + half).coerceAtMost(right), y),
                        strokeWidth = 7f + 2.5f * glow,
                    )
                }
            }
        }

        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .height(42.dp)
                .padding(vertical = 8.dp),
        ) {
            if (holdToTalk && holding) {
                Text(
                    if (cancelArmed) "松开取消" else "上滑取消",
                    color = if (cancelArmed) cancelColor else palette.muted,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                )
            }
        }

        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .size(200.dp)
                .clip(CircleShape)
                .background(
                    Brush.radialGradient(
                        colors = when {
                            cancelArmed && recording -> listOf(Color(0xFF8B2E2E), Color(0xFF4A1818))
                            recording -> listOf(palette.pttActive, palette.pttActiveRing)
                            busy -> listOf(palette.pttBusy, palette.pttIdle)
                            else -> listOf(palette.pttFace, palette.pttIdle)
                        },
                    ),
                )
                .then(
                    if (!enabled) {
                        Modifier
                    } else if (holdToTalk) {
                        Modifier.pointerInput(holdToTalk) {
                            val cancelPx = 72.dp.toPx()
                            awaitEachGesture {
                                val down = awaitFirstDown()
                                cancelArmed = false
                                holding = true
                                onDown.value()
                                var shouldCancel = false
                                while (true) {
                                    val event = awaitPointerEvent()
                                    val change = event.changes.firstOrNull() ?: break
                                    val dy = change.position.y - down.position.y
                                    val armed = dy <= -cancelPx
                                    if (armed != cancelArmed) cancelArmed = armed
                                    if (!change.pressed) {
                                        shouldCancel = armed
                                        change.consume()
                                        break
                                    }
                                }
                                holding = false
                                cancelArmed = false
                                if (shouldCancel) onCancel.value() else onUp.value()
                            }
                        }
                    } else {
                        Modifier.clickable { onClick.value() }
                    },
                ),
        ) {
            Canvas(Modifier.fillMaxSize()) {
                drawCircle(
                    color = (when {
                        cancelArmed && recording -> cancelColor
                        recording -> palette.brand
                        else -> palette.ring
                    }).copy(alpha = if (recording) ringAlpha else 1f),
                    style = Stroke(width = 6.dp.toPx()),
                )
            }
            Icon(
                if (busy) Icons.Filled.Stop else Icons.Outlined.Mic,
                contentDescription = when {
                    busy -> "停止"
                    holdToTalk -> "按住说话"
                    else -> "对讲"
                },
                tint = when {
                    busy -> Color(0xFFE8C4C0)
                    cancelArmed && recording -> Color.White
                    recording -> Color.White
                    else -> palette.micIcon
                },
                modifier = Modifier.size(72.dp),
            )
        }

        Spacer(Modifier.height(18.dp))
        Text(
            when {
                busy && holdToTalk -> "按下停止"
                busy -> "点按停止"
                cancelArmed && recording -> "松开取消"
                recording && holdToTalk -> "松开结束"
                recording -> "再点一次结束"
                holdToTalk -> "按住说话"
                else -> "点击说话"
            },
            color = when {
                cancelArmed && recording -> cancelColor
                recording -> palette.brand
                else -> palette.muted
            },
            fontSize = 15.sp,
            fontWeight = FontWeight.Medium,
        )
        if (!busy && !recording) {
            Spacer(Modifier.height(6.dp))
            Text(
                "说 Bella Bella 唤醒",
                color = palette.muted,
                fontSize = 13.sp,
            )
        }
    }
}

@Composable
private fun LogLine(entry: ChatEntry, palette: SimplePalette, onToggle: () -> Unit) {
    when (entry.kind) {
        "user" -> Text(
            entry.text,
            color = palette.brand,
            fontSize = 13.sp,
            fontWeight = FontWeight.SemiBold,
            maxLines = if (entry.expanded) Int.MAX_VALUE else 8,
            overflow = TextOverflow.Ellipsis,
            lineHeight = 18.sp,
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onToggle),
        )
        "assistant" -> Text(
            entry.text,
            color = palette.logFg,
            fontSize = 12.sp,
            maxLines = if (entry.expanded) Int.MAX_VALUE else 8,
            overflow = TextOverflow.Ellipsis,
            lineHeight = 16.sp,
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onToggle),
        )
        "error" -> Text(
            entry.text,
            color = MaterialTheme.colorScheme.error,
            fontSize = 12.sp,
            lineHeight = 16.sp,
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onToggle),
        )
        else -> ToolCallBlock(
            entry = entry,
            titleColor = palette.muted,
            detailColor = palette.logFg,
            onToggle = onToggle,
            compact = true,
        )
    }
}

private data class SimplePalette(
    val bgTop: Color,
    val bgMid: Color,
    val bgBottom: Color,
    val brand: Color,
    val muted: Color,
    val grille: Color,
    val ring: Color,
    val pttFace: Color,
    val pttIdle: Color,
    val pttActive: Color,
    val pttActiveRing: Color,
    val pttBusy: Color,
    val micIcon: Color,
    val logBg: Color,
    val logFg: Color,
)

private fun simplePalette(night: Boolean) = if (night) {
    SimplePalette(
        bgTop = Color(0xFF0A100E),
        bgMid = Color(0xFF121A16),
        bgBottom = Color(0xFF070B09),
        brand = Color(0xFF41F2A0),
        muted = Color(0xFF5A7A68),
        grille = Color(0xFF1E3328),
        ring = Color(0xFF2A4034),
        pttFace = Color(0xFF1A2E24),
        pttIdle = Color(0xFF0C1210),
        pttActive = Color(0xFF0C8258),
        pttActiveRing = Color(0xFF064028),
        pttBusy = Color(0xFF243028),
        micIcon = Color(0xFFC8E6D4),
        logBg = Color(0xCC050806),
        logFg = Color(0xFFC8E6D4),
    )
} else {
    SimplePalette(
        bgTop = Color(0xFFE6ECEA),
        bgMid = Color(0xFFD8E2DE),
        bgBottom = Color(0xFFEEF4F1),
        brand = Color(0xFF0A6B4A),
        muted = Color(0xFF5A6E66),
        grille = Color(0xFFA8BCB4),
        ring = Color(0xFF8AA498),
        pttFace = Color(0xFFC4D8CE),
        pttIdle = Color(0xFFB0C8BC),
        pttActive = Color(0xFF0C8258),
        pttActiveRing = Color(0xFF0A6B4A),
        pttBusy = Color(0xFF9AB0A4),
        micIcon = Color(0xFF0E1A14),
        logBg = Color(0xEEF7FAF8),
        logFg = Color(0xFF0E1A14),
    )
}
