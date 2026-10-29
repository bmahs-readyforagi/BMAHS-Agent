package com.bmahs.agent.data

import android.content.Context
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.intPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.bmahs.agent.protocol.DEFAULT_AGENT_ID
import com.bmahs.agent.protocol.DEFAULT_LEASE_SEC
import com.bmahs.agent.protocol.JSON
import com.bmahs.agent.protocol.LEASE_TTL_MAX
import com.bmahs.agent.protocol.LEASE_TTL_MIN
import kotlinx.coroutines.flow.first
import kotlinx.serialization.Serializable
import kotlinx.serialization.encodeToString

private val Context.dataStore by preferencesDataStore("bmahs_settings")
private val KEY = stringPreferencesKey("json")
private val LLM_DEFAULTS_VERSION = intPreferencesKey("llm_defaults_version")
/** 4 = 再次补回被删掉的局域网 DeepSeek 备用配置 */
private const val CURRENT_LLM_DEFAULTS_VERSION = 4

@Serializable
data class LlmConfig(
    var name: String = "GLM5.3",
    var baseUrl: String = "https://open.bigmodel.cn/api/coding/paas/v4",
    var apiKey: String = "",  // 密钥不入库：运行时从配置/环境变量读取
    var model: String = "GLM5.3",
    var temperature: Double = 0.4,
    var maxTokens: Int = 2048,
    var enabled: Boolean = true,
) {
    fun label(): String = (name.ifBlank { model }.ifBlank { baseUrl }.ifBlank { "未命名" }).trim()

    /** 旧版出厂默认（本机 Ollama），用于一次性迁到 GLM。 */
    val isLegacyStockDefault: Boolean
        get() {
            val url = baseUrl.lowercase()
            val key = apiKey.trim().lowercase()
            return url.contains(":11434") && (key.isEmpty() || key == "ollama")
        }

    /** 出厂 DeepSeek 局域网配置（用于去重 / 迁移）。 */
    val isStockDeepseek: Boolean
        get() {
            val url = baseUrl.trim().lowercase().trimEnd('/')
            return url == STOCK_DEEPSEEK_BASE_URL.trimEnd('/') ||
                (name.equals("deepseek", ignoreCase = true) &&
                    model == STOCK_DEEPSEEK_MODEL)
        }

    companion object {
        const val STOCK_DEEPSEEK_BASE_URL = "http://192.168.1.176:8100/v1"
        const val STOCK_DEEPSEEK_MODEL = "DeepSeek-V4-Flash-0731-UD-IQ1_S"

        fun stockDeepseek(): LlmConfig = LlmConfig(
            name = "deepseek",
            baseUrl = STOCK_DEEPSEEK_BASE_URL,
            apiKey = "",
            model = STOCK_DEEPSEEK_MODEL,
        )

        fun stockDefaults(): List<LlmConfig> = listOf(LlmConfig(), stockDeepseek())
    }
}

@Serializable
data class AgentConfig(
    var id: String = DEFAULT_AGENT_ID,
    var want: String = "*",
    var enableBonjour: Boolean = true,
    var autoRelease: Boolean = true,
    /** Hard ceiling for every occupy lease (seconds). Default 60. */
    var maxOccupyTtl: Int = DEFAULT_LEASE_SEC,
) {
    fun normalizedMaxOccupyTtl(): Int =
        maxOccupyTtl.coerceIn(LEASE_TTL_MIN, LEASE_TTL_MAX)
}

@Serializable
data class AppConfig(
    var theme: String = "night",
    var voiceLanguage: String = "zh-CN",
    /** full = 完整聊天；simple = 对讲机简洁模式 */
    var uiMode: String = "simple",
    /** toggle = 点按开始/再点结束；hold = 按下录音、松开结束 */
    var simpleMic: String = "toggle",
    /** 简洁模式底部日志窗口是否显示 */
    var simpleLogVisible: Boolean = true,
    /**
     * vosk = 离线（默认）；online = 云端 ASR；system = 系统听写。
     * 语音输入只是辅助，不是产品重点。
     */
    var voiceEngine: String = "vosk",
)

@Serializable
data class Settings(
    var llms: List<LlmConfig> = LlmConfig.stockDefaults(),
    var agent: AgentConfig = AgentConfig(),
    var app: AppConfig = AppConfig(),
) {
    fun llmChain(): List<LlmConfig> = llms.filter { it.enabled }.ifEmpty { llms.take(1) }

    fun modelLabel(): String = llmChain().map { it.model.ifBlank { it.name } }.filter { it.isNotBlank() }.joinToString(" → ")
}

class SettingsStore(private val context: Context) {
    suspend fun load(): Settings {
        val prefs = context.dataStore.data.first()
        val raw = prefs[KEY]
        val settings = if (raw.isNullOrBlank()) {
            Settings()
        } else {
            try {
                JSON.decodeFromString(Settings.serializer(), raw).also {
                    if (it.llms.isEmpty()) it.llms = LlmConfig.stockDefaults()
                }
            } catch (_: Exception) {
                Settings()
            }
        }
        var dirty = false
        // Old default collided with the desktop client (both bmahs-ctl).
        if (settings.agent.id == "bmahs-ctl") {
            settings.agent.id = DEFAULT_AGENT_ID
            dirty = true
        }
        val storedVersion = prefs[LLM_DEFAULTS_VERSION] ?: 0
        if (storedVersion < CURRENT_LLM_DEFAULTS_VERSION) {
            if (settings.llms.isEmpty() || settings.llms.all { it.isLegacyStockDefault }) {
                settings.llms = LlmConfig.stockDefaults()
            } else {
                settings.llms = settings.llms.map { if (it.isLegacyStockDefault) LlmConfig() else it }
                if (settings.llms.none { it.isStockDeepseek }) {
                    settings.llms = settings.llms + LlmConfig.stockDeepseek()
                }
            }
            dirty = true
            context.dataStore.edit { it[LLM_DEFAULTS_VERSION] = CURRENT_LLM_DEFAULTS_VERSION }
        }
        if (dirty) save(settings)
        return settings
    }

    suspend fun save(settings: Settings) {
        context.dataStore.edit { prefs ->
            prefs[KEY] = JSON.encodeToString(Settings.serializer(), settings)
        }
    }
}
