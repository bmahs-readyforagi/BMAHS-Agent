package com.bmahs.agent.ui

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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.automirrored.outlined.Send
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.outlined.Devices
import androidx.compose.material.icons.outlined.Mic
import androidx.compose.material.icons.outlined.MicOff
import androidx.compose.material.icons.outlined.Refresh
import androidx.compose.material.icons.outlined.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.bmahs.agent.BuildConfig
import com.bmahs.agent.R
import com.bmahs.agent.protocol.Device
import kotlin.math.abs

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(
    vm: MainViewModel,
    onVoice: () -> Unit,
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val night = state.settings.app.theme != "day"
    val palette = chatPalette(night)
    val listState = rememberLazyListState()
    LaunchedEffect(state.entries.size, state.entries.lastOrNull()?.text) {
        if (state.entries.isNotEmpty()) listState.animateScrollToItem(state.entries.lastIndex)
    }

    Scaffold(
        modifier = Modifier.imePadding(),
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text(stringResource(R.string.app_name), fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                        Text(
                            "${state.modelLabel.ifBlank { "未配置模型" }}  ·  v${BuildConfig.VERSION_NAME}",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                actions = {
                    IconButton(onClick = { vm.setUiMode("simple") }) {
                        Icon(Icons.Outlined.Mic, "简洁模式")
                    }
                    IconButton(onClick = vm::scan) { Icon(Icons.Outlined.Refresh, "扫描") }
                    IconButton(onClick = vm::toggleDevices) { Icon(Icons.Outlined.Devices, "设备") }
                    IconButton(onClick = vm::openSettings) { Icon(Icons.Outlined.Settings, "设置") }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.surface),
            )
        },
    ) { padding ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(padding),
        ) {
            Text(
                state.status,
                modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            LazyColumn(
                state = listState,
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
                contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(state.entries, key = { it.id }) { entry ->
                    ChatBubble(entry, palette, onToggle = { vm.toggleEntry(entry.id) })
                }
            }
            Row(
                Modifier
                    .fillMaxWidth()
                    .padding(8.dp),
                verticalAlignment = Alignment.Bottom,
            ) {
                OutlinedTextField(
                    value = state.input,
                    onValueChange = vm::setInput,
                    modifier = Modifier.weight(1f),
                    placeholder = { Text("随便问，或点麦克风说话") },
                    maxLines = 5,
                    enabled = !state.busy,
                )
                IconButton(onClick = onVoice, enabled = !state.busy) {
                    Icon(
                        if (state.recording) Icons.Outlined.MicOff else Icons.Outlined.Mic,
                        contentDescription = "语音",
                    )
                }
                IconButton(
                    onClick = { if (state.busy) vm.stopChat() else vm.send() },
                    enabled = state.busy || state.input.isNotBlank(),
                ) {
                    if (state.busy) {
                        Icon(
                            Icons.Filled.Stop,
                            contentDescription = "停止",
                            tint = MaterialTheme.colorScheme.error,
                        )
                    } else {
                        Icon(Icons.AutoMirrored.Outlined.Send, contentDescription = "发送")
                    }
                }
            }
            Row(Modifier.padding(horizontal = 12.dp, vertical = 4.dp)) {
                TextButton(onClick = vm::resetChat, enabled = !state.busy) { Text("新对话") }
            }
        }
    }

    if (state.showDevices) {
        ModalBottomSheet(onDismissRequest = vm::toggleDevices) {
            Text(
                "可操作设备 · ${state.devices.size}",
                modifier = Modifier.padding(16.dp),
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                "音箱按下出现音量条，松开消失，左右滑调节",
                modifier = Modifier.padding(horizontal = 16.dp),
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (state.devices.isEmpty()) {
                Text("尚未发现设备。点扫描，并确认手机与硬件在同一局域网。", Modifier.padding(16.dp))
            }
            state.devices.forEach { device ->
                // 同 id 不同 control 的孪生设备各占一行，Compose key 用行键保证唯一
                key(device.rowKey) {
                    DeviceRow(
                        device,
                        onClick = { vm.devicePrompt(device) },
                        volumeBaseline = { vm.speakerVolumeBaseline(device.rowKey) },
                        onVolume = { level, release -> vm.pushSpeakerVolume(device.rowKey, level, release) },
                    )
                }
            }
            Spacer(Modifier.height(24.dp))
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
private fun ChatBubble(entry: ChatEntry, palette: ChatPalette, onToggle: () -> Unit) {
    when (entry.kind) {
        "user" -> Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            Column(horizontalAlignment = Alignment.End, modifier = Modifier.widthIn(max = 320.dp)) {
                Text("你", color = palette.userLabel, fontSize = 11.sp, modifier = Modifier.padding(end = 6.dp, bottom = 4.dp))
                Box(
                    Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .background(palette.userBg)
                        .padding(10.dp),
                ) {
                    Text(entry.text, color = palette.userFg)
                }
            }
        }
        "assistant" -> Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Start) {
            Column(modifier = Modifier.widthIn(max = 320.dp)) {
                Text("智能体", color = palette.assistantLabel, fontSize = 11.sp, modifier = Modifier.padding(start = 6.dp, bottom = 4.dp))
                Box(
                    Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .background(palette.assistantBg)
                        .padding(10.dp),
                ) {
                    Text(entry.text, color = palette.assistantFg)
                }
            }
        }
        "error" -> Text(entry.text, color = MaterialTheme.colorScheme.error)
        else -> ToolCallBlock(entry, palette.tool, palette.tool, onToggle)
    }
}

@Composable
fun ToolCallBlock(
    entry: ChatEntry,
    titleColor: androidx.compose.ui.graphics.Color,
    detailColor: androidx.compose.ui.graphics.Color,
    onToggle: () -> Unit,
    compact: Boolean = false,
) {
    val hasDetail = !entry.detail.isNullOrBlank()
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(6.dp))
                .then(if (hasDetail) Modifier.clickable(onClick = onToggle) else Modifier)
                .padding(vertical = if (compact) 8.dp else 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (hasDetail) {
                Icon(
                    if (entry.expanded) Icons.Filled.KeyboardArrowDown else Icons.AutoMirrored.Filled.KeyboardArrowRight,
                    contentDescription = if (entry.expanded) "收起" else "展开",
                    tint = titleColor,
                    modifier = Modifier
                        .padding(end = 2.dp)
                        .size(if (compact) 16.dp else 20.dp),
                )
            }
            Text(
                entry.text,
                color = titleColor,
                fontSize = if (compact) 12.sp else 13.sp,
                fontFamily = FontFamily.Monospace,
                modifier = Modifier.weight(1f),
            )
            if (hasDetail) {
                Text(
                    if (entry.expanded) "收起" else "展开",
                    color = titleColor.copy(alpha = 0.65f),
                    fontSize = 11.sp,
                    modifier = Modifier.padding(start = 6.dp),
                )
            }
        }
        if (hasDetail && entry.expanded) {
            SelectionContainer {
                Text(
                    entry.detail.orEmpty(),
                    color = detailColor,
                    fontSize = if (compact) 11.sp else 12.sp,
                    fontFamily = FontFamily.Monospace,
                    lineHeight = if (compact) 14.sp else 16.sp,
                    modifier = Modifier.padding(start = if (compact) 18.dp else 22.dp, bottom = 6.dp),
                )
            }
        }
    }
}

@Composable
private fun DeviceRow(
    device: Device,
    onClick: () -> Unit,
    volumeBaseline: () -> Int = { 50 },
    onVolume: (Int, Boolean) -> Unit = { _, _ -> },
) {
    val speaker = device.listSpeaker || speakerTransport(device) != null
    var latched by remember(device.rowKey) { mutableStateOf(speaker) }
    if (speaker && !latched) latched = true
    var pressing by remember(device.rowKey) { mutableStateOf(false) }
    var level by remember(device.rowKey) { mutableFloatStateOf(volumeBaseline().toFloat()) }
    Box(Modifier.fillMaxWidth()) {
        Column(Modifier.fillMaxWidth()) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .then(
                        if (latched) {
                            Modifier.pointerInput(device.rowKey) {
                                val slop = viewConfiguration.touchSlop
                                awaitEachGesture {
                                    val down = awaitFirstDown(requireUnconsumed = false)
                                    down.consume()
                                    val origin = volumeBaseline().toFloat()
                                    level = origin
                                    pressing = true
                                    var totalX = 0f
                                    var totalY = 0f
                                    var adjusting = false
                                    try {
                                        while (true) {
                                            val event = awaitPointerEvent()
                                            val change = event.changes.firstOrNull { it.id == down.id } ?: break
                                            change.consume()
                                            if (!change.pressed) break
                                            val delta = change.positionChange()
                                            totalX += delta.x
                                            totalY += delta.y
                                            if (!adjusting && abs(totalX) >= slop && abs(totalX) > abs(totalY)) {
                                                adjusting = true
                                            }
                                            if (adjusting) {
                                                level = (origin + totalX / 6f).coerceIn(0f, 100f)
                                                onVolume(level.toInt(), false)
                                            }
                                        }
                                    } finally {
                                        pressing = false
                                    }
                                    if (adjusting) onVolume(level.toInt(), true)
                                    else if (abs(totalX) < slop && abs(totalY) < slop) onClick()
                                }
                            }
                        } else {
                            Modifier.clickable(onClick = onClick)
                        },
                    )
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                verticalAlignment = Alignment.Top,
            ) {
                Box(Modifier.padding(end = 12.dp, top = 2.dp)) {
                    DeviceTypeIcon(device)
                }
                Column(Modifier.weight(1f)) {
                    Text(device.displayName, fontWeight = FontWeight.Medium)
                    val label = deviceTransportLabel(device)
                    Text(
                        "${device.id}  ·  $label  ${device.state}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (device.control.isNotBlank()) {
                        Text(
                            device.control,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                if (pressing) {
                    Text(
                        "${level.toInt()}%",
                        color = MaterialTheme.colorScheme.primary,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.padding(start = 8.dp),
                    )
                }
            }
            HorizontalDivider()
        }
        if (pressing) {
            Box(
                Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp)
                    .padding(bottom = 1.dp)
                    .height(6.dp)
                    .clip(RoundedCornerShape(3.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant),
            ) {
                Box(
                    Modifier
                        .fillMaxWidth((level.coerceIn(0f, 100f)) / 100f)
                        .height(6.dp)
                        .background(MaterialTheme.colorScheme.primary),
                )
            }
        }
    }
}
