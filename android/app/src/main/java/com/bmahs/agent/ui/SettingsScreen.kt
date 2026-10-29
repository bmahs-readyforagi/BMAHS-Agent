package com.bmahs.agent.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.outlined.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.bmahs.agent.BuildConfig
import com.bmahs.agent.agent.explain
import com.bmahs.agent.data.LlmConfig
import com.bmahs.agent.data.Settings
import com.bmahs.agent.protocol.DEFAULT_AGENT_ID
import com.bmahs.agent.protocol.DEFAULT_LEASE_SEC
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    initial: Settings,
    onSave: (Settings) -> Unit,
    onCancel: () -> Unit,
    fetchModels: suspend (LlmConfig) -> List<String>,
) {
    var profiles by remember { mutableStateOf(initial.llms.ifEmpty { listOf(LlmConfig()) }) }
    var row by remember { mutableIntStateOf(0) }
    var agentId by remember { mutableStateOf(initial.agent.id) }
    var maxOccupyTtl by remember {
        mutableStateOf(initial.agent.normalizedMaxOccupyTtl().toString())
    }
    var theme by remember { mutableStateOf(if (initial.app.theme == "day") "day" else "night") }
    var voiceLang by remember { mutableStateOf(initial.app.voiceLanguage.ifBlank { "zh-CN" }) }
    var uiMode by remember {
        mutableStateOf(if (initial.app.uiMode == "full") "full" else "simple")
    }
    var simpleMic by remember {
        mutableStateOf(if (initial.app.simpleMic == "hold") "hold" else "toggle")
    }
    var voiceEngine by remember {
        mutableStateOf(
            when (initial.app.voiceEngine) {
                "system" -> "system"
                "online" -> "online"
                else -> "vosk"
            },
        )
    }
    var modelsHint by remember { mutableStateOf("") }
    var fetchedModels by remember { mutableStateOf<List<String>>(emptyList()) }
    var modelMenuOpen by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val safeRow = row.coerceIn(0, (profiles.size - 1).coerceAtLeast(0))
    val current = profiles.getOrNull(safeRow) ?: LlmConfig()

    fun update(block: LlmConfig.() -> LlmConfig) {
        profiles = profiles.toMutableList().also { list ->
            if (list.isEmpty()) list += LlmConfig()
            list[safeRow] = list[safeRow].block()
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("设置") },
                navigationIcon = {
                    IconButton(onClick = onCancel) {
                        Icon(Icons.AutoMirrored.Outlined.ArrowBack, "返回")
                    }
                },
            )
        },
    ) { padding ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(rememberScrollState())
                .padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text("模型", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            Text(
                "可添加多份配置。列表从上到下为调用顺序，上一份连不上时自动改用下一份。默认含智谱 GLM 与局域网 DeepSeek；也可改成本机 Ollama，真机写电脑局域网地址例如 http://192.168.1.10:11434/v1 ，模拟器可用 10.0.2.2。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            profiles.forEachIndexed { i, cfg ->
                val flag = if (cfg.enabled) "" else " · 停用"
                Text(
                    "${i + 1}. ${cfg.label()}$flag",
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable {
                            row = i
                            fetchedModels = emptyList()
                            modelMenuOpen = false
                            modelsHint = ""
                        },
                    color = if (i == safeRow) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.onSurface,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { if (safeRow > 0) {
                    profiles = profiles.toMutableList().also {
                        val a = it[safeRow]; it[safeRow] = it[safeRow - 1]; it[safeRow - 1] = a
                    }
                    row = safeRow - 1
                } }) { Text("上移") }
                OutlinedButton(onClick = { if (safeRow < profiles.lastIndex) {
                    profiles = profiles.toMutableList().also {
                        val a = it[safeRow]; it[safeRow] = it[safeRow + 1]; it[safeRow + 1] = a
                    }
                    row = safeRow + 1
                } }) { Text("下移") }
                OutlinedButton(onClick = {
                    profiles = profiles + LlmConfig(name = "备用")
                    row = profiles.lastIndex
                }) { Text("添加") }
                OutlinedButton(onClick = {
                    if (profiles.size > 1) {
                        profiles = profiles.toMutableList().also { it.removeAt(safeRow) }
                        row = safeRow.coerceAtMost(profiles.lastIndex)
                    }
                }) { Text("删除") }
            }
            OutlinedTextField(current.name, { update { copy(name = it) } }, label = { Text("名称") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(current.baseUrl, { update { copy(baseUrl = it) } }, label = { Text("接口地址") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(
                current.apiKey,
                { update { copy(apiKey = it) } },
                label = { Text("API Key") },
                visualTransformation = PasswordVisualTransformation(),
                modifier = Modifier.fillMaxWidth(),
            )
            ExposedDropdownMenuBox(
                expanded = modelMenuOpen && fetchedModels.isNotEmpty(),
                onExpandedChange = { open ->
                    if (fetchedModels.isNotEmpty()) modelMenuOpen = open
                },
            ) {
                OutlinedTextField(
                    current.model,
                    { update { copy(model = it) } },
                    label = { Text("模型") },
                    placeholder = { Text("读取列表后点选，或直接输入") },
                    trailingIcon = {
                        if (fetchedModels.isNotEmpty()) {
                            ExposedDropdownMenuDefaults.TrailingIcon(expanded = modelMenuOpen)
                        }
                    },
                    modifier = Modifier
                        .menuAnchor(MenuAnchorType.PrimaryEditable, enabled = true)
                        .fillMaxWidth(),
                )
                ExposedDropdownMenu(
                    expanded = modelMenuOpen && fetchedModels.isNotEmpty(),
                    onDismissRequest = { modelMenuOpen = false },
                ) {
                    fetchedModels.forEach { name ->
                        DropdownMenuItem(
                            text = { Text(name) },
                            onClick = {
                                update { copy(model = name) }
                                modelMenuOpen = false
                                modelsHint = "已选择 $name"
                            },
                        )
                    }
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(current.enabled, { checked -> update { copy(enabled = checked) } })
                Text("启用（失败时按列表顺序尝试下一份）")
            }
            OutlinedButton(onClick = {
                scope.launch {
                    modelsHint = "读取中…"
                    modelMenuOpen = false
                    val result = runCatching { fetchModels(current) }
                    val names = result.getOrDefault(emptyList())
                    fetchedModels = names
                    when {
                        result.isFailure -> {
                            modelsHint = "读取失败：${result.exceptionOrNull()?.explain()}"
                        }
                        names.isEmpty() -> {
                            modelsHint = "没有读到模型。检查接口地址、Key 与网络。"
                        }
                        else -> {
                            if (current.model.isBlank()) {
                                update { copy(model = names.first()) }
                            }
                            modelMenuOpen = true
                            modelsHint = "共 ${names.size} 个模型，点选即可填入「模型」。"
                        }
                    }
                }
            }) { Text("读取模型列表") }
            if (modelsHint.isNotBlank()) Text(modelsHint, style = MaterialTheme.typography.bodySmall)

            Text("界面", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            DropdownField(
                "主页模式",
                uiMode,
                listOf("simple" to "简洁 · 对讲机", "full" to "完整 · 聊天"),
            ) { uiMode = it }
            DropdownField(
                "简洁模式麦克风",
                simpleMic,
                listOf(
                    "toggle" to "点一下开始，再点结束",
                    "hold" to "按下录音，松开结束（上滑取消）",
                ),
            ) { simpleMic = it }
            Text(
                if (simpleMic == "hold") {
                    "简洁模式：按住大麦克风说话，松开后识别并自动发给智能体；上滑可取消；底部滚动显示执行过程。"
                } else {
                    "简洁模式：点按大麦克风开始说话，再点结束；识别后命令自动发给智能体；底部滚动显示执行过程。"
                },
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text("智能体", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            OutlinedTextField(agentId, { agentId = it }, label = { Text("智能体 id") }, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(
                maxOccupyTtl,
                { maxOccupyTtl = it.filter { ch -> ch.isDigit() }.take(4) },
                label = { Text("最大占用时长（秒）") },
                supportingText = { Text("所有设备占用租约硬上限，默认 60；范围 10–9999") },
                modifier = Modifier.fillMaxWidth(),
            )
            DropdownField("外观", theme, listOf("night" to "黑夜", "day" to "白天")) { theme = it }
            DropdownField("听写语言", voiceLang, listOf("zh-CN" to "中文", "en-US" to "英文")) { voiceLang = it }
            DropdownField(
                "听写引擎",
                voiceEngine,
                listOf(
                    "vosk" to "离线 Vosk",
                    "online" to "在线 GLM-ASR",
                    "system" to "系统听写",
                ),
            ) { voiceEngine = it }
            Text(
                "语音只是辅助输入。默认离线 Vosk（首次约 42MB）；在线/系统按需再选。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Button(
                onClick = {
                    onSave(
                        initial.copy(
                            llms = profiles,
                            agent = initial.agent.copy(
                                id = agentId.ifBlank { DEFAULT_AGENT_ID },
                                maxOccupyTtl = (maxOccupyTtl.toIntOrNull() ?: DEFAULT_LEASE_SEC)
                                    .coerceIn(10, 9999),
                            ),
                            app = initial.app.copy(
                                theme = theme,
                                voiceLanguage = voiceLang,
                                uiMode = if (uiMode == "full") "full" else "simple",
                                simpleMic = if (simpleMic == "hold") "hold" else "toggle",
                                voiceEngine = when (voiceEngine) {
                                    "system" -> "system"
                                    "online" -> "online"
                                    else -> "vosk"
                                },
                            ),
                        ),
                    )
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("保存") }
            Text("关于", style = MaterialTheme.typography.titleMedium, color = MaterialTheme.colorScheme.primary)
            Text(
                "BMAHS-Agent App  ${BuildConfig.VERSION_NAME}  (${BuildConfig.VERSION_CODE})",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DropdownField(
    label: String,
    value: String,
    options: List<Pair<String, String>>,
    onChange: (String) -> Unit,
) {
    var expanded by remember { mutableStateOf(false) }
    val shown = options.firstOrNull { it.first == value }?.second ?: value
    ExposedDropdownMenuBox(expanded = expanded, onExpandedChange = { expanded = it }) {
        OutlinedTextField(
            shown,
            {},
            readOnly = true,
            label = { Text(label) },
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded) },
            modifier = Modifier
                .menuAnchor(MenuAnchorType.PrimaryNotEditable, enabled = true)
                .fillMaxWidth(),
        )
        ExposedDropdownMenu(expanded = expanded, onDismissRequest = { expanded = false }) {
            options.forEach { (id, title) ->
                DropdownMenuItem(text = { Text(title) }, onClick = {
                    onChange(id)
                    expanded = false
                })
            }
        }
    }
}
