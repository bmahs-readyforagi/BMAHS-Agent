import Combine
import Foundation
import SwiftUI
import UIKit

struct ChatEntry: Identifiable, Equatable {
    let id: Int64
    var kind: String
    var text: String
    var detail: String? = nil
    var expanded: Bool = false
}

struct ConfirmRequest: Equatable {
    let deviceId: String
    let action: String
}

private let greetingText =
    "你好！我是设备管家智能体，发现并帮助你使用家里的电子设备，我们可以从音频设备开始。"

@MainActor
final class ChatViewModel: ObservableObject {
    @Published var settings = Settings()
    @Published var devices: [Device] = []
    @Published var entries: [ChatEntry] = []
    @Published var input = ""
    @Published var busy = false
    @Published var recording = false
    @Published var wakeListening = false
    @Published var status = "协议 \(PROTO)"
    @Published var modelLabel = ""
    @Published var confirm: ConfirmRequest?
    @Published var showSettings = false
    @Published var showDevices = false
    @Published var deviceRevision: Int64 = 0
    @Published var voiceHint = ""

    private let store = SettingsStore()
    private let tokens = TokenStore()
    private let catalog = DeviceCatalog()
    private var discovery: Discovery?
    private var pool = SessionPool(agentId: DEFAULT_AGENT_ID)
    private var runtime: AgentRuntime?
    private var nextId: Int64 = 1
    private var confirmContinuation: CheckedContinuation<Bool, Never>?
    private var chatTask: Task<Void, Never>?
    private var voiceAutoSend = false
    private var speakerVolumeLevels: [String: Int] = [:]
    private var volumeTarget: (id: String, percent: Int, release: Bool)?
    private var volumePump: Task<Void, Never>?
    private var volumeUnsupported: Set<String> = []
    let speech = SpeechRecognizer()
    private let wake = WakeListener()
    private var wakeArmTask: Task<Void, Never>?
    /// 按住说话松开后，等识别结果出来再恢复唤醒，避免抢走麦克风。
    private var deferWake = false
    /// 手指还按着。松手后若听写还没开始，不再接着听。
    private var holdDown = false

    var isSimpleMode: Bool { settings.app.uiMode != "full" }

    init() {
        let loaded = store.load()
        settings = loaded
        modelLabel = loaded.modelLabel()
        startSession(loaded)
        append(ChatEntry(id: nextId, kind: "assistant", text: greetingText))
        nextId += 1
        speech.onResult = { [weak self] text in
            guard let self else { return }
            let resumeWake = self.deferWake
            self.deferWake = false
            if self.voiceAutoSend {
                self.sendVoiceCommand(text)
            } else {
                self.appendVoice(text)
            }
            if resumeWake || self.isSimpleMode {
                self.armWake()
            }
        }
        speech.onState = { [weak self] recording, hint in
            guard let self else { return }
            let was = self.recording
            self.recording = recording
            self.voiceHint = hint
            if recording && !was && self.isSimpleMode {
                self.appendSimpleLog(kind: "tool", text: "语音 › 正在听…")
            }
            if recording && self.settings.app.simpleMic == "hold" && !self.holdDown {
                self.speech.cancel()
                return
            }
            if recording {
                self.disarmWake()
            } else if !self.deferWake {
                self.armWake()
            }
        }
    }

    private func startSession(_ settings: Settings) {
        discovery?.close()
        pool.releaseAll()
        pool = SessionPool(
            agentId: settings.agent.id,
            tokens: tokens,
            maxOccupyTtl: settings.agent.maxOccupyTtl
        )
        let disc = Discovery(
            agentId: settings.agent.id,
            want: settings.agent.want,
            catalog: catalog,
            enableBonjour: settings.agent.enableBonjour
        )
        disc.onChange = { [weak self] _ in
            Task { @MainActor in self?.emitDevices() }
        }
        disc.onRemove = { [weak self] id in
            Task { @MainActor in
                self?.pool.drop(id)
                self?.emitDevices()
            }
        }
        discovery = disc
        runtime = AgentRuntime(
            llm: FailoverLlmClient(configs: settings.llmChain()),
            catalog: catalog,
            discovery: disc,
            pool: pool,
            agentId: settings.agent.id,
            autoRelease: settings.agent.autoRelease
        )
        Task {
            await Task.detached {
                disc.start()
            }.value
            await pool.pingDevices(catalog.list())
            emitDevices()
        }
    }

    private func emitDevices(openList: Bool = false) {
        let live = catalog.list()
        for device in live where device.speakerTransport != nil {
            device.listSpeaker = true
        }
        let snapshot = live.map { $0.snapshot() }
        devices = snapshot
        deviceRevision += 1
        status = "协议 \(PROTO) · \(snapshot.count) 台设备"
        if openList { showDevices = true }
    }

    func setInput(_ text: String) { input = text }

    func appendVoice(_ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if input.isEmpty {
            input = trimmed
        } else {
            input += " " + trimmed
        }
    }

    /// 简洁模式底部日志追加一行。
    func appendSimpleLog(kind: String, text: String) {
        let line = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !line.isEmpty else { return }
        append(ChatEntry(id: nextId, kind: kind, text: line))
        nextId += 1
    }

    /// 简洁模式：识别结果写入日志并直接发给智能体。
    func sendVoiceCommand(_ text: String) {
        voiceAutoSend = false
        let spoken = text.trimmingCharacters(in: .whitespacesAndNewlines)
        entries.removeAll { $0.kind == "tool" && $0.text.hasPrefix("语音 › 唤醒") }
        if spoken.isEmpty {
            appendSimpleLog(kind: "tool", text: "语音 › 未识别到文字")
            return
        }
        append(ChatEntry(id: nextId, kind: "user", text: spoken))
        nextId += 1
        if busy {
            appendSimpleLog(kind: "tool", text: "上一轮仍在执行，本条未发送")
            return
        }
        // 听写刚释放音频会话，稍等再发模，降低静默取消概率
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 250_000_000)
            guard !self.busy else {
                self.appendSimpleLog(kind: "tool", text: "上一轮仍在执行，本条未发送")
                return
            }
            self.send(textOverride: spoken, userAlreadyLogged: true)
        }
    }

    func setUiMode(_ mode: String) {
        let normalized = mode == "full" ? "full" : "simple"
        guard settings.app.uiMode != normalized else { return }
        var next = settings
        next.app.uiMode = normalized
        store.save(next)
        settings = next
    }

    func setSimpleLogVisible(_ visible: Bool) {
        guard settings.app.simpleLogVisible != visible else { return }
        var next = settings
        next.app.simpleLogVisible = visible
        store.save(next)
        settings = next
    }

    func toggleDevices() { showDevices.toggle() }
    func openSettings() { showSettings = true }
    func closeSettings() { showSettings = false }

    func devicePrompt(_ device: Device) {
        // effectiveId = id for unique devices; twins carry @host:port so the
        // describe request routes to the exact row (desktop parity).
        input = "请描述设备 \(device.effectiveId)（\(device.displayName)）能做什么，并告诉我当前状态。"
        showDevices = false
        if isSimpleMode {
            setUiMode("full")
        }
    }

    func scan() {
        guard let discovery else { return }
        status = "扫描中…"
        Task {
            // 硬恢复：组播 DROP+ADD / 重建 socket + 重启 Bonjour + query。
            await discovery.hardRediscover(restartBonjour: true)
            try? await Task.sleep(nanoseconds: UInt64(QUERY_WAIT * 1_000_000_000))
            await pool.pingDevices(catalog.list())
            emitDevices(openList: !isSimpleMode)
            status = "扫描完成 · \(devices.count) 台设备"
        }
    }

    func resetChat() {
        runtime?.reset()
        entries = []
        append(ChatEntry(id: nextId, kind: "assistant", text: greetingText))
        nextId += 1
    }

    func toggleEntry(_ id: Int64) {
        if let idx = entries.firstIndex(where: { $0.id == id }) {
            entries[idx].expanded.toggle()
        }
    }

    func send(textOverride: String? = nil, userAlreadyLogged: Bool = false) {
        let text = (textOverride ?? input).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !busy, let runtime else { return }
        if !Self.isAppActive {
            if userAlreadyLogged {
                appendSimpleLog(kind: "tool", text: "请回到前台后再说一次")
            } else {
                append(ChatEntry(id: nextId, kind: "error", text: "请回到前台后再发送"))
                nextId += 1
            }
            return
        }
        input = ""
        busy = true
        if !userAlreadyLogged {
            append(ChatEntry(id: nextId, kind: "user", text: text))
            nextId += 1
        }
        chatTask = Task {
            var assistantId: Int64?
            for await event in runtime.run(userText: text, confirm: { [weak self] deviceId, action in
                await self?.waitConfirm(deviceId: deviceId, action: action) ?? false
            }) {
                guard !Task.isCancelled else { break }
                switch event.str("type") {
                case "text":
                    let piece = event.str("text") ?? ""
                    if let id = assistantId {
                        if let idx = entries.firstIndex(where: { $0.id == id }) {
                            entries[idx].text += piece
                        }
                    } else {
                        let id = nextId
                        assistantId = id
                        nextId += 1
                        append(ChatEntry(id: id, kind: "assistant", text: piece))
                    }
                case "tool":
                    let name = event.str("name") ?? ""
                    let args = event.str("arguments") ?? ""
                    append(
                        ChatEntry(
                            id: nextId,
                            kind: "tool",
                            text: "调用 \(toolLabel(name))",
                            detail: formatToolDetail(argsRaw: args, result: nil)
                        )
                    )
                    nextId += 1
                case "tool_result":
                    let name = event.str("name") ?? ""
                    let result = event["result"]
                    if let last = entries.last(where: { $0.kind == "tool" && $0.text.hasPrefix("调用 ") }),
                       let idx = entries.firstIndex(where: { $0.id == last.id })
                    {
                        entries[idx].text = "\(toolLabel(name)) → \(toolResultMark(result))"
                        entries[idx].detail = formatToolDetail(argsRaw: nil, result: result, existing: entries[idx].detail)
                    } else {
                        append(
                            ChatEntry(
                                id: nextId,
                                kind: "tool",
                                text: "\(toolLabel(name)) → \(toolResultMark(result))",
                                detail: formatToolDetail(argsRaw: nil, result: result)
                            )
                        )
                        nextId += 1
                    }
                case "failover":
                    append(ChatEntry(id: nextId, kind: "tool", text: event.str("message") ?? ""))
                    nextId += 1
                case "todo":
                    let status = event.str("status") ?? ""
                    let title: String
                    switch status {
                    case "continue": title = "任务未完成，继续执行清单"
                    case "incomplete": title = "任务清单仍有未完成步骤"
                    default: title = "已更新任务清单"
                    }
                    var detailParts: [String] = []
                    let boardText = formatTodoBoard(event["board"])
                    if !boardText.isEmpty { detailParts.append(boardText) }
                    if let nudge = event.str("text")?.trimmingCharacters(in: .whitespacesAndNewlines), !nudge.isEmpty {
                        detailParts.append(nudge)
                    }
                    let detail = detailParts.isEmpty ? nil : detailParts.joined(separator: "\n")
                    append(ChatEntry(id: nextId, kind: "tool", text: title, detail: detail))
                    nextId += 1
                case "error":
                    append(ChatEntry(id: nextId, kind: "error", text: event.str("message") ?? ""))
                    nextId += 1
                default:
                    break
                }
            }
            if Task.isCancelled {
                appendSimpleLog(kind: "tool", text: "已中止本轮对话")
            }
            busy = false
            chatTask = nil
            if confirm != nil {
                answerConfirm(false)
            }
        }
    }

    private static var isAppActive: Bool {
        UIApplication.shared.applicationState == .active
    }

    /// 中止当前正在进行的对话（模型请求、工具调用、确认等待）。
    func stopChat() {
        guard busy else { return }
        chatTask?.cancel()
        chatTask = nil
        if confirm != nil {
            answerConfirm(false)
        }
    }

    func answerConfirm(_ ok: Bool) {
        let wait = confirmContinuation
        confirmContinuation = nil
        confirm = nil
        wait?.resume(returning: ok)
    }

    func saveSettings(_ next: Settings) {
        store.save(next)
        settings = next
        modelLabel = next.modelLabel()
        showSettings = false
        Task.detached { [pool] in
            pool.releaseAll()
        }
        startSession(next)
    }

    func fetchModels(_ cfg: LlmConfig) async -> [String] {
        await FailoverLlmClient(configs: [cfg]).listModels()
    }

    func toggleVoice(autoSend: Bool = false) {
        if recording {
            deferWake = isSimpleMode
            speech.finish()
            return
        }
        if busy {
            stopChat()
            return
        }
        deferWake = false
        disarmWake()
        voiceAutoSend = autoSend
        speech.start(locale: settings.app.voiceLanguage)
    }

    /// 简洁模式常驻听「Bella Bella」。按住说话或智能体忙碌时先停掉，避免抢麦克风。
    func armWake() {
        guard isSimpleMode, !showSettings, !busy, !recording else { return }
        guard UIApplication.shared.applicationState == .active else { return }
        wakeListening = true
        wakeArmTask?.cancel()
        wakeArmTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 80_000_000)
            guard !Task.isCancelled else { return }
            guard self.isSimpleMode, !self.showSettings, !self.busy, !self.recording else { return }
            guard UIApplication.shared.applicationState == .active else { return }
            let locale = self.settings.app.voiceLanguage
            self.wake.start(locale: locale) { [weak self] on in
                self?.wakeListening = on
            } onStatus: { [weak self] line in
                self?.setWakeHint(line)
            } onCommand: { [weak self] text in
                self?.sendVoiceCommand(text)
            }
        }
    }

    func disarmWake() {
        wakeArmTask?.cancel()
        wakeArmTask = nil
        wakeListening = false
        wake.stop()
    }

    private func setWakeHint(_ text: String) {
        let line = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !line.isEmpty else { return }
        if let idx = entries.lastIndex(where: { $0.kind == "tool" && $0.text.hasPrefix("语音 › 唤醒") }) {
            entries[idx].text = line
        } else {
            appendSimpleLog(kind: "tool", text: line)
        }
    }

    /// 简洁模式按住说话：按下开始。忙碌时只中止对话，不开始录音。
    func beginHoldVoice() {
        if busy {
            stopChat()
            return
        }
        guard !recording else { return }
        holdDown = true
        deferWake = false
        disarmWake()
        voiceAutoSend = true
        speech.start(locale: settings.app.voiceLanguage)
    }

    /// 简洁模式按住说话：松开结束并识别。识别完成前不恢复唤醒。
    func endHoldVoice() {
        holdDown = false
        guard recording else {
            speech.cancel()
            return
        }
        deferWake = true
        speech.finish()
    }

    /// 简洁模式按住说话：上滑取消，不识别、不发送。
    func cancelHoldVoice() {
        holdDown = false
        deferWake = false
        guard recording else {
            speech.cancel()
            return
        }
        voiceAutoSend = false
        speech.cancel()
        appendSimpleLog(kind: "tool", text: "语音 › 已取消")
    }

    private func waitConfirm(deviceId: String, action: String) async -> Bool {
        await withCheckedContinuation { continuation in
            Task { @MainActor in
                self.confirmContinuation = continuation
                self.confirm = ConfirmRequest(deviceId: deviceId, action: action)
            }
        }
    }

    private func append(_ entry: ChatEntry) {
        entries.append(entry)
    }

    /// 0…100，未知时从一半开始，之后记住上次滑到的位置。
    func speakerVolumeBaseline(_ deviceId: String) -> Int {
        speakerVolumeLevels[deviceId] ?? 50
    }

    /// 滑动过程中反复调用；同一时刻只发一路，松手时 `release` 为 true。
    func pushSpeakerVolume(deviceId: String, percent: Int, release: Bool) {
        let level = min(100, max(0, percent))
        speakerVolumeLevels[deviceId] = level
        volumeTarget = (deviceId, level, release)
        guard volumePump == nil else { return }
        volumePump = Task { [weak self] in
            await self?.drainSpeakerVolume()
        }
    }

    private struct SpeakerVolumeOp {
        var action: String
        var arg: String
        var min: Double
        var max: Double
        var integer: Bool
    }

    private func drainSpeakerVolume() async {
        var releaseAfter = false
        while let target = volumeTarget {
            volumeTarget = nil
            releaseAfter = target.release
            await applySpeakerVolume(deviceId: target.id, percent: target.percent)
        }
        if releaseAfter, volumeTarget == nil {
            runtime?.tools.releaseTurn()
        }
        volumePump = nil
        if volumeTarget != nil {
            volumePump = Task { [weak self] in
                await self?.drainSpeakerVolume()
            }
        }
    }

    private func applySpeakerVolume(deviceId: String, percent: Int) async {
        guard let tools = runtime?.tools else { return }
        if busy {
            status = "对话进行中，请稍后再调音量"
            return
        }
        if volumeUnsupported.contains(deviceId) {
            status = "该音箱未声明音量操作"
            return
        }
        guard var device = catalog.get(deviceId) else {
            status = "未发现设备 \(deviceId)"
            return
        }
        var spec = speakerVolumeOp(device)
        if spec == nil, device.ops.isEmpty {
            _ = await tools.execute(name: "bmahs_describe", arguments: .object(["device_id": .string(deviceId)]))
            if let fresh = catalog.get(deviceId) {
                device = fresh
            }
            spec = speakerVolumeOp(device)
        }
        guard let spec else {
            volumeUnsupported.insert(deviceId)
            status = "该音箱未声明音量操作"
            return
        }
        let result = await tools.execute(
            name: "bmahs_call",
            arguments: .object([
                "device_id": .string(deviceId),
                "action": .string(spec.action),
                "args": .object([spec.arg: mappedVolume(percent, spec: spec)]),
            ])
        )
        if !result.okFlag() {
            let err = result.str("error") ?? result.str("code") ?? "调音量失败"
            status = err
        }
    }

    private func speakerVolumeOp(_ device: Device) -> SpeakerVolumeOp? {
        let exact: Set<String> = ["volume", "set_volume", "setvolume", "vol"]
        let op = device.ops.first { exact.contains($0.name) }
            ?? device.ops.first { $0.name.contains("volume") && !$0.name.contains("get") }
        guard let op else { return nil }
        let preferred = ["level", "volume", "value", "vol", "percent"]
        let numeric: Set<String> = ["int", "integer", "number", "float"]
        let arg = op.args.first { preferred.contains($0.name) }
            ?? op.args.first { numeric.contains($0.type.lowercased()) }
        let lo = arg?.min ?? 0
        var hi = arg?.max ?? 100
        if hi <= lo { hi = lo + 100 }
        let kind = (arg?.type ?? "int").lowercased()
        let integer = arg == nil || kind == "int" || kind == "integer"
        return SpeakerVolumeOp(action: op.name, arg: arg?.name ?? "level", min: lo, max: hi, integer: integer)
    }

    private func mappedVolume(_ percent: Int, spec: SpeakerVolumeOp) -> JSONValue {
        let pct = min(100, max(0, percent))
        let value = spec.min + (spec.max - spec.min) * (Double(pct) / 100.0)
        if spec.integer {
            return .number(Double(Int(value.rounded())))
        }
        return .number((value * 1000).rounded() / 1000)
    }
}

private func toolLabel(_ name: String) -> String {
    if let parsed = parseOpToolName(name) {
        return "\(parsed.0).\(parsed.1)"
    }
    return name.isEmpty ? "工具" : name
}

private func toolResultMark(_ result: JSONValue?) -> String {
    guard let result else { return "完成" }
    guard let ok = result["ok"]?.bool else { return "完成" }
    if ok { return "成功" }
    let bits = [result.str("code"), result.str("error")].compactMap { $0 }.filter { !$0.isEmpty }
    return bits.isEmpty ? "失败" : bits.joined(separator: " ")
}

private func formatToolDetail(argsRaw: String?, result: JSONValue?, existing: String? = nil) -> String {
    var parts: [String] = []
    let kept = existing?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    if !kept.isEmpty { parts.append(kept) }
    if let argsRaw, !argsRaw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        let pretty = prettyJSON(argsRaw)
        if !pretty.isEmpty, pretty != "{}", !parts.contains(where: { $0.hasPrefix("参数") }) {
            parts.append("参数\n\(pretty)")
        }
    }
    if let result {
        parts.removeAll { $0.hasPrefix("结果") }
        parts.append("结果\n\(prettyJSON(result))")
    }
    return parts.joined(separator: "\n\n")
}

private func formatTodoBoard(_ board: JSONValue?) -> String {
    guard let board else { return "" }
    let goal = (board.str("goal") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    var lines = ["goal=\(goal.isEmpty ? "（未写）" : goal)"]
    guard let steps = board["steps"]?.array, !steps.isEmpty else {
        lines.append("（无步骤）")
        return lines.joined(separator: "\n")
    }
    for step in steps {
        let status = (step.str("status") ?? "pending").trimmingCharacters(in: .whitespacesAndNewlines)
        let mark: String
        switch status {
        case "done": mark = "[x]"
        case "blocked": mark = "[!]"
        case "running": mark = "[~]"
        default: mark = "[ ]"
        }
        let sid = (step.str("id") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let sidShown = sid.isEmpty ? "?" : sid
        let titleRaw = (step.str("title") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let title = titleRaw.isEmpty ? sidShown : titleRaw
        let note = (step.str("note") ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let extra = note.isEmpty ? "" : " — \(note)"
        lines.append("\(mark) \(sidShown): \(title) (\(status))\(extra)")
    }
    return lines.joined(separator: "\n")
}
