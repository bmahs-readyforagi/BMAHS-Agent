import SwiftUI

/// 设置页可编辑模型条目：稳定 id，避免 ForEach 用 offset 时「添加」不刷新。
private struct EditableLlm: Identifiable, Equatable {
    let id: UUID
    var config: LlmConfig

    init(id: UUID = UUID(), config: LlmConfig) {
        self.id = id
        self.config = config
    }
}

struct SettingsView: View {
    @EnvironmentObject private var model: ChatViewModel
    @State private var profiles: [EditableLlm] = []
    @State private var row = 0
    @State private var agentId = DEFAULT_AGENT_ID
    @State private var maxOccupyTtl = DEFAULT_LEASE_SEC
    @State private var theme = "night"
    @State private var voiceLang = "zh-CN"
    @State private var uiMode = "simple"
    @State private var simpleMic = "toggle"
    @State private var modelsHint = ""
    @State private var fetchedModels: [String] = []
    @State private var loadingModels = false

    var body: some View {
        let safeRow = min(max(row, 0), max(profiles.count - 1, 0))
        let current = profiles.indices.contains(safeRow) ? profiles[safeRow].config : LlmConfig()
        NavigationStack {
            Form {
                Section {
                    Text("可添加多份配置。列表从上到下为调用顺序，上一份连不上时自动改用下一份。默认含智谱 GLM 与局域网 DeepSeek；也可改成本机 Ollama，模拟器用 http://127.0.0.1:11434/v1 ，真机写电脑局域网地址。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    ForEach(Array(profiles.enumerated()), id: \.element.id) { i, item in
                        Button {
                            row = i
                            fetchedModels = []
                            modelsHint = ""
                        } label: {
                            HStack {
                                Text("\(i + 1). \(item.config.label())\(item.config.enabled ? "" : " · 停用")")
                                    .foregroundStyle(i == safeRow ? Theme.gold : .primary)
                                Spacer()
                            }
                        }
                        .buttonStyle(.plain)
                    }
                    HStack(spacing: 16) {
                        Button("上移") { move(-1) }
                            .disabled(safeRow == 0 || profiles.count < 2)
                        Button("下移") { move(1) }
                            .disabled(safeRow >= profiles.count - 1 || profiles.count < 2)
                        Button("添加") { addProfile() }
                        Button("删除", role: .destructive) { removeProfile(at: safeRow) }
                            .disabled(profiles.count <= 1)
                    }
                    .buttonStyle(.borderless)
                    .font(.subheadline)
                    TextField("名称", text: binding(\.name, safeRow))
                    TextField("接口地址", text: binding(\.baseUrl, safeRow))
                        .textInputAutocapitalization(.never)
                        .keyboardType(.URL)
                    SecureField("API Key", text: binding(\.apiKey, safeRow))
                    TextField("模型", text: binding(\.model, safeRow))
                        .textInputAutocapitalization(.never)
                    if !fetchedModels.isEmpty {
                        let options = fetchedModels.contains(current.model) || current.model.isEmpty
                            ? fetchedModels
                            : [current.model] + fetchedModels
                        Picker("从列表选择", selection: binding(\.model, safeRow)) {
                            ForEach(options, id: \.self) { name in
                                Text(name).tag(name)
                            }
                        }
                    }
                    Toggle("启用（失败时按列表顺序尝试下一份）", isOn: boolBinding(\.enabled, safeRow))
                    Button(loadingModels ? "读取中…" : "读取模型列表") {
                        Task { await loadModels(current) }
                    }
                    .disabled(loadingModels)
                    if !modelsHint.isEmpty {
                        Text(modelsHint).font(.caption).foregroundStyle(.secondary)
                    }
                } header: {
                    Text("模型")
                }

                Section {
                    TextField("智能体 id", text: $agentId)
                        .textInputAutocapitalization(.never)
                    Stepper(value: $maxOccupyTtl, in: LEASE_TTL_MIN...LEASE_TTL_MAX, step: 10) {
                        Text("最大占用时长：\(maxOccupyTtl) 秒")
                    }
                    Text("所有设备占用租约硬上限；本智能体签发的 occupy 不会超过该值。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Picker("界面模式", selection: $uiMode) {
                        Text("简洁 · 对讲机").tag("simple")
                        Text("完整 · 聊天").tag("full")
                    }
                    Picker("简洁模式麦克风", selection: $simpleMic) {
                        Text("点一下开始，再点结束").tag("toggle")
                        Text("按下录音，松开结束（上滑取消）").tag("hold")
                    }
                    Text(
                        simpleMic == "hold"
                            ? "简洁模式：按住大麦克风说话，松开后识别并自动发给智能体；上滑可取消；底部滚动显示执行过程。"
                            : "简洁模式：点按大麦克风开始说话，再点结束；识别后命令自动发给智能体；底部滚动显示执行过程。"
                    )
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Picker("外观", selection: $theme) {
                        Text("黑夜").tag("night")
                        Text("白天").tag("day")
                    }
                    Picker("听写语言", selection: $voiceLang) {
                        Text("中文").tag("zh-CN")
                        Text("英文").tag("en-US")
                    }
                    Text("语音使用系统听写（优先本机识别）。占用 token 只留在本机内存，不会写入设置。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } header: {
                    Text("智能体")
                }

                Section {
                    Button {
                        var next = model.settings
                        let configs = profiles.map(\.config)
                        next.llms = configs.isEmpty ? LlmConfig.stockDefaults() : configs
                        next.agent.id = agentId.isEmpty ? DEFAULT_AGENT_ID : agentId
                        next.agent.maxOccupyTtl = max(LEASE_TTL_MIN, min(maxOccupyTtl, LEASE_TTL_MAX))
                        next.app.theme = theme
                        next.app.voiceLanguage = voiceLang
                        next.app.uiMode = uiMode == "full" ? "full" : "simple"
                        next.app.simpleMic = simpleMic == "hold" ? "hold" : "toggle"
                        model.saveSettings(next)
                    } label: {
                        Text("保存")
                            .frame(maxWidth: .infinity)
                    }
                }

                Section {
                    Text(AppVersion.aboutLine)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } header: {
                    Text("关于")
                }
            }
            .navigationTitle("设置")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("返回") { model.closeSettings() }
                }
            }
            .onAppear {
                let initial = model.settings
                let source = initial.llms.isEmpty ? LlmConfig.stockDefaults() : initial.llms
                profiles = source.map { EditableLlm(config: $0) }
                row = min(row, max(profiles.count - 1, 0))
                agentId = initial.agent.id
                maxOccupyTtl = initial.agent.maxOccupyTtl
                theme = initial.app.theme == "day" ? "day" : "night"
                voiceLang = initial.app.voiceLanguage.isEmpty ? "zh-CN" : initial.app.voiceLanguage
                uiMode = initial.app.uiMode == "full" ? "full" : "simple"
                simpleMic = initial.app.simpleMic == "hold" ? "hold" : "toggle"
            }
        }
    }

    private func addProfile() {
        profiles = profiles + [
            EditableLlm(
                config: LlmConfig(
                    name: "备用",
                    baseUrl: "",
                    apiKey: "",
                    model: "",
                    enabled: true
                )
            ),
        ]
        row = profiles.count - 1
        fetchedModels = []
        modelsHint = ""
    }

    private func removeProfile(at index: Int) {
        guard profiles.count > 1, profiles.indices.contains(index) else { return }
        profiles.remove(at: index)
        row = min(index, profiles.count - 1)
        fetchedModels = []
        modelsHint = ""
    }

    private func move(_ delta: Int) {
        let from = min(max(row, 0), max(profiles.count - 1, 0))
        let to = from + delta
        guard profiles.indices.contains(to) else { return }
        profiles.swapAt(from, to)
        row = to
    }

    private func binding(_ keyPath: WritableKeyPath<LlmConfig, String>, _ index: Int) -> Binding<String> {
        Binding(
            get: {
                guard profiles.indices.contains(index) else { return "" }
                return profiles[index].config[keyPath: keyPath]
            },
            set: { value in
                guard profiles.indices.contains(index) else { return }
                profiles[index].config[keyPath: keyPath] = value
            }
        )
    }

    private func boolBinding(_ keyPath: WritableKeyPath<LlmConfig, Bool>, _ index: Int) -> Binding<Bool> {
        Binding(
            get: {
                guard profiles.indices.contains(index) else { return true }
                return profiles[index].config[keyPath: keyPath]
            },
            set: { value in
                guard profiles.indices.contains(index) else { return }
                profiles[index].config[keyPath: keyPath] = value
            }
        )
    }

    private func loadModels(_ current: LlmConfig) async {
        loadingModels = true
        modelsHint = "读取中…"
        let names = await model.fetchModels(current)
        fetchedModels = names
        loadingModels = false
        if names.isEmpty {
            modelsHint = "没有读到模型。检查接口地址、Key 与网络。"
        } else {
            if current.model.isEmpty, let first = names.first, profiles.indices.contains(row) {
                profiles[row].config.model = first
            }
            modelsHint = "共 \(names.count) 个模型，可在列表中点选。"
        }
    }
}
