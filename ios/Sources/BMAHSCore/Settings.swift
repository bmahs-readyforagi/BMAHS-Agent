import Foundation

public struct LlmConfig: Codable, Equatable, Sendable {
    public var name: String
    public var baseUrl: String
    public var apiKey: String
    public var model: String
    public var temperature: Double
    public var maxTokens: Int
    public var enabled: Bool

    public init(
        name: String = "GLM5.3",
        baseUrl: String = "https://open.bigmodel.cn/api/coding/paas/v4",
        apiKey: String = "",  // 密钥不入库：运行时从配置/环境变量读取
        model: String = "GLM5.3",
        temperature: Double = 0.4,
        maxTokens: Int = 2048,
        enabled: Bool = true
    ) {
        self.name = name
        self.baseUrl = baseUrl
        self.apiKey = apiKey
        self.model = model
        self.temperature = temperature
        self.maxTokens = maxTokens
        self.enabled = enabled
    }

    public func label() -> String {
        let text = [name, model, baseUrl].first { !$0.trimmingCharacters(in: .whitespaces).isEmpty } ?? "未命名"
        return text.trimmingCharacters(in: .whitespaces)
    }

    /// 旧版出厂默认（本机 Ollama），用于一次性迁到 GLM。
    public var isLegacyStockDefault: Bool {
        let url = baseUrl.lowercased()
        let key = apiKey.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let ollamaURL = url.contains(":11434")
        let ollamaKey = key.isEmpty || key == "ollama"
        return ollamaURL && ollamaKey
    }

    /// 出厂 DeepSeek 局域网配置（用于去重 / 迁移）。
    public var isStockDeepseek: Bool {
        let url = baseUrl.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let stock = Self.stockDeepseekBaseURL
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
            .lowercased()
        if url == stock { return true }
        return name.lowercased() == "deepseek" && model == Self.stockDeepseekModel
    }

    public static let stockDeepseekBaseURL = "http://192.168.1.176:8100/v1"
    public static let stockDeepseekModel = "DeepSeek-V4-Flash-0731-UD-IQ1_S"

    public static func stockDeepseek() -> LlmConfig {
        LlmConfig(
            name: "deepseek",
            baseUrl: stockDeepseekBaseURL,
            apiKey: "",
            model: stockDeepseekModel
        )
    }

    public static func stockDefaults() -> [LlmConfig] {
        [LlmConfig(), stockDeepseek()]
    }
}

public struct AgentConfig: Codable, Equatable, Sendable {
    public var id: String
    public var want: String
    public var enableBonjour: Bool
    public var autoRelease: Bool
    /// Hard ceiling for every occupy lease (seconds). Default 60.
    public var maxOccupyTtl: Int

    public init(
        id: String = DEFAULT_AGENT_ID,
        want: String = "*",
        enableBonjour: Bool = true,
        autoRelease: Bool = true,
        maxOccupyTtl: Int = DEFAULT_LEASE_SEC
    ) {
        self.id = id
        self.want = want
        self.enableBonjour = enableBonjour
        self.autoRelease = autoRelease
        self.maxOccupyTtl = max(LEASE_TTL_MIN, min(maxOccupyTtl, LEASE_TTL_MAX))
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? DEFAULT_AGENT_ID
        want = try c.decodeIfPresent(String.self, forKey: .want) ?? "*"
        enableBonjour = try c.decodeIfPresent(Bool.self, forKey: .enableBonjour) ?? true
        autoRelease = try c.decodeIfPresent(Bool.self, forKey: .autoRelease) ?? true
        let ttl = try c.decodeIfPresent(Int.self, forKey: .maxOccupyTtl) ?? DEFAULT_LEASE_SEC
        maxOccupyTtl = max(LEASE_TTL_MIN, min(ttl, LEASE_TTL_MAX))
    }
}

public struct AppConfig: Codable, Equatable, Sendable {
    public var theme: String
    public var voiceLanguage: String
    /// full = 完整聊天；simple = 对讲机简洁模式
    public var uiMode: String
    /// toggle = 点一下开始、再点结束；hold = 按下录音、松开结束
    public var simpleMic: String
    /// 简洁模式底部日志窗口是否显示
    public var simpleLogVisible: Bool

    public init(
        theme: String = "night",
        voiceLanguage: String = "zh-CN",
        uiMode: String = "simple",
        simpleMic: String = "toggle",
        simpleLogVisible: Bool = true
    ) {
        self.theme = theme
        self.voiceLanguage = voiceLanguage
        self.uiMode = uiMode == "full" ? "full" : "simple"
        self.simpleMic = simpleMic == "hold" ? "hold" : "toggle"
        self.simpleLogVisible = simpleLogVisible
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        theme = try c.decodeIfPresent(String.self, forKey: .theme) ?? "night"
        voiceLanguage = try c.decodeIfPresent(String.self, forKey: .voiceLanguage) ?? "zh-CN"
        let mode = try c.decodeIfPresent(String.self, forKey: .uiMode) ?? "simple"
        uiMode = mode == "full" ? "full" : "simple"
        let mic = try c.decodeIfPresent(String.self, forKey: .simpleMic) ?? "toggle"
        simpleMic = mic == "hold" ? "hold" : "toggle"
        simpleLogVisible = try c.decodeIfPresent(Bool.self, forKey: .simpleLogVisible) ?? true
    }
}

public struct Settings: Codable, Equatable, Sendable {
    public var llms: [LlmConfig]
    public var agent: AgentConfig
    public var app: AppConfig

    public init(
        llms: [LlmConfig] = LlmConfig.stockDefaults(),
        agent: AgentConfig = AgentConfig(),
        app: AppConfig = AppConfig()
    ) {
        self.llms = llms
        self.agent = agent
        self.app = app
    }

    public func llmChain() -> [LlmConfig] {
        let enabled = llms.filter(\.enabled)
        return enabled.isEmpty ? Array(llms.prefix(1)) : enabled
    }

    public func modelLabel() -> String {
        llmChain()
            .map { $0.model.isEmpty ? $0.name : $0.model }
            .filter { !$0.isEmpty }
            .joined(separator: " → ")
    }
}

public final class SettingsStore: @unchecked Sendable {
    private let defaults: UserDefaults
    private let key = "bmahs.settings"
    private let llmDefaultsVersionKey = "bmahs.settings.llmDefaultsVersion"
    /// 4 = 再次补回被删掉的局域网 DeepSeek 备用配置
    private let currentLlmDefaultsVersion = 4

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load() -> Settings {
        guard let data = defaults.data(forKey: key) else {
            var fresh = Settings()
            migrateLlmDefaultsIfNeeded(&fresh)
            migrateAgentIdIfNeeded(&fresh)
            return fresh
        }
        do {
            var settings = try JSONDecoder().decode(Settings.self, from: data)
            if settings.llms.isEmpty { settings.llms = LlmConfig.stockDefaults() }
            migrateLlmDefaultsIfNeeded(&settings)
            migrateAgentIdIfNeeded(&settings)
            return settings
        } catch {
            var fresh = Settings()
            migrateLlmDefaultsIfNeeded(&fresh)
            migrateAgentIdIfNeeded(&fresh)
            return fresh
        }
    }

    public func save(_ settings: Settings) {
        if let data = try? JSONEncoder().encode(settings) {
            defaults.set(data, forKey: key)
        }
    }

    private func migrateAgentIdIfNeeded(_ settings: inout Settings) {
        // Old default collided with the desktop client (both bmahs-ctl).
        guard settings.agent.id == "bmahs-ctl" else { return }
        settings.agent.id = DEFAULT_AGENT_ID
        save(settings)
    }

    private func migrateLlmDefaultsIfNeeded(_ settings: inout Settings) {
        let stored = defaults.integer(forKey: llmDefaultsVersionKey)
        guard stored < currentLlmDefaultsVersion else { return }
        if settings.llms.isEmpty || settings.llms.allSatisfy(\.isLegacyStockDefault) {
            settings.llms = LlmConfig.stockDefaults()
        } else {
            settings.llms = settings.llms.map { $0.isLegacyStockDefault ? LlmConfig() : $0 }
            if !settings.llms.contains(where: \.isStockDeepseek) {
                settings.llms.append(LlmConfig.stockDeepseek())
            }
        }
        defaults.set(currentLlmDefaultsVersion, forKey: llmDefaultsVersionKey)
        save(settings)
    }
}
