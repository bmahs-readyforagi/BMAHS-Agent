import AVFoundation
import Foundation
import Speech

final class SpeechRecognizer: NSObject {
    var onResult: ((String) -> Void)?
    var onState: ((Bool, String) -> Void)?

    private let audioEngine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var recognizer: SFSpeechRecognizer?
    private var running = false
    private var latestText = ""
    private var delivered = false
    /// 取消录音时丢弃识别回调，避免空结果触发发送。
    private var discardResult = false

    func start(locale: String) {
        if running { return }
        discardResult = false
        latestText = ""
        delivered = false
        let code = locale.isEmpty ? "zh-CN" : locale
        recognizer = SFSpeechRecognizer(locale: Locale(identifier: code))
        SFSpeechRecognizer.requestAuthorization { [weak self] status in
            DispatchQueue.main.async {
                guard let self else { return }
                switch status {
                case .authorized:
                    self.requestMicAndListen()
                case .denied, .restricted:
                    self.onState?(false, "没有语音识别权限")
                default:
                    self.onState?(false, "需要语音识别权限才能听写")
                }
            }
        }
    }

    func stop() {
        running = false
        task?.cancel()
        task = nil
        request?.endAudio()
        request = nil
        if audioEngine.isRunning {
            audioEngine.stop()
            audioEngine.inputNode.removeTap(onBus: 0)
        }
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
        onState?(false, "")
    }

    /// 按住说话上滑取消：停止且不回调识别结果。
    func cancel() {
        discardResult = true
        stop()
    }

    func finish() {
        guard running else { return }
        discardResult = false
        running = false
        request?.endAudio()
        if audioEngine.isRunning {
            audioEngine.stop()
            audioEngine.inputNode.removeTap(onBus: 0)
        }
        onState?(false, "正在识别…")
    }

    private func requestMicAndListen() {
        AVAudioSession.sharedInstance().requestRecordPermission { [weak self] ok in
            DispatchQueue.main.async {
                guard let self else { return }
                if ok {
                    self.listen()
                } else {
                    self.onState?(false, "需要麦克风权限才能听写")
                }
            }
        }
    }

    private func listen() {
        guard let recognizer, recognizer.isAvailable else {
            onState?(false, "系统听写不可用")
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)
        } catch {
            onState?(false, "无法打开麦克风")
            return
        }
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        request = req
        let input = audioEngine.inputNode
        let format = input.outputFormat(forBus: 0)
        input.removeTap(onBus: 0)
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            req.append(buffer)
        }
        audioEngine.prepare()
        do {
            try audioEngine.start()
        } catch {
            onState?(false, "无法开始录音")
            return
        }
        running = true
        onState?(true, "正在听…再点一次结束")
        task = recognizer.recognitionTask(with: req) { [weak self] result, error in
            guard let self else { return }
            if let result {
                let text = result.bestTranscription.formattedString
                if !text.isEmpty { self.latestText = text }
                if result.isFinal {
                    let spoken = text.isEmpty ? self.latestText : text
                    DispatchQueue.main.async { self.deliver(spoken) }
                    return
                }
            }
            if error != nil {
                let spoken = self.latestText
                DispatchQueue.main.async {
                    if !self.running {
                        self.deliver(spoken)
                    } else {
                        self.stop()
                    }
                }
            }
        }
    }

    private func deliver(_ text: String) {
        if delivered { return }
        if discardResult {
            discardResult = false
            stop()
            return
        }
        delivered = true
        onResult?(text)
        stop()
    }
}

/// 唤醒词「Bella, Bella」。中文听写常写成「贝拉贝拉」，字之间也可能有空格。
/// 与 Android `WakeWord.commandAfter` 保持同一规则。
enum WakeWord {
    private static let token: NSRegularExpression? = try? NSRegularExpression(
        pattern: "(?i)(?:bella|贝\\s*拉|被\\s*拉|贝\\s*啦|呗\\s*啦|备\\s*拉|拜\\s*拉)"
    )
    private static let lead = CharacterSet(charactersIn: " \t\n,，、。.:：;；!！?？")

    /// nil：没听到唤醒词。空串：只有唤醒词。非空：同一句里唤醒词后面的命令。
    static func commandAfter(_ raw: String) -> String? {
        let original = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if original.isEmpty || original.compare("[unk]", options: .caseInsensitive) == .orderedSame {
            return nil
        }
        guard let token else { return nil }
        let ns = original as NSString
        let matches = token.matches(in: original, range: NSRange(location: 0, length: ns.length))
        guard matches.count >= 2 else { return nil }
        for i in 0..<(matches.count - 1) {
            let a = matches[i].range
            let b = matches[i + 1].range
            let gap = b.location - (a.location + a.length)
            if gap <= 8 {
                let end = b.location + b.length
                let rest = ns.substring(from: end).trimmingCharacters(in: lead)
                return rest
            }
        }
        return nil
    }
}

/// 简洁模式常驻听写。按住说话前必须 stop，避免和 SpeechRecognizer 抢音频引擎。
final class WakeListener: NSObject {
    private let engine = AVAudioEngine()
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var recognizer: SFSpeechRecognizer?
    private var running = false
    private var tapInstalled = false
    private var awaiting = false
    private var awaitUntil = Date.distantPast
    private var silenceItem: DispatchWorkItem?
    private var restartPending = false
    private var taskStarted = Date.distantPast
    private var localeCode = "zh-CN"
    private var onStatus: ((String) -> Void)?
    private var onCommand: ((String) -> Void)?
    private var onListening: ((Bool) -> Void)?
    private var lastSent = ""
    private var lastSentAt = Date.distantPast

    func start(
        locale: String,
        onListening: @escaping (Bool) -> Void,
        onStatus: @escaping (String) -> Void,
        onCommand: @escaping (String) -> Void
    ) {
        if running { return }
        localeCode = locale.isEmpty ? "zh-CN" : locale
        self.onListening = onListening
        self.onStatus = onStatus
        self.onCommand = onCommand
        running = true
        onListening(true)
        SFSpeechRecognizer.requestAuthorization { [weak self] status in
            DispatchQueue.main.async {
                guard let self, self.running else { return }
                guard status == .authorized else {
                    self.running = false
                    self.onListening?(false)
                    onStatus("语音 › 唤醒 › 需要语音识别权限")
                    return
                }
                AVAudioSession.sharedInstance().requestRecordPermission { ok in
                    DispatchQueue.main.async {
                        guard self.running else { return }
                        if ok {
                            self.beginTask()
                        } else {
                            self.running = false
                            self.onListening?(false)
                            onStatus("语音 › 唤醒 › 需要麦克风权限")
                        }
                    }
                }
            }
        }
    }

    func stop() {
        running = false
        awaiting = false
        restartPending = false
        silenceItem?.cancel()
        silenceItem = nil
        tearDownAudio()
        onListening?(false)
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func beginTask() {
        guard running, !restartPending else { return }
        recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeCode))
        guard let recognizer, recognizer.isAvailable else {
            onStatus?("语音 › 唤醒 › 系统听写不可用")
            running = false
            onListening?(false)
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            try session.setCategory(.record, mode: .measurement, options: .duckOthers)
            try session.setActive(true, options: .notifyOthersOnDeactivation)
        } catch {
            onStatus?("语音 › 唤醒 › 无法打开麦克风")
            running = false
            onListening?(false)
            return
        }
        let req = SFSpeechAudioBufferRecognitionRequest()
        req.shouldReportPartialResults = true
        request = req
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        if tapInstalled {
            input.removeTap(onBus: 0)
            tapInstalled = false
        }
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { buffer, _ in
            req.append(buffer)
        }
        tapInstalled = true
        engine.prepare()
        do {
            try engine.start()
        } catch {
            onStatus?("语音 › 唤醒 › 无法开始录音")
            running = false
            onListening?(false)
            tearDownAudio()
            return
        }
        taskStarted = Date()
        onListening?(true)
        onStatus?("语音 › 唤醒 › 说 Bella Bella")
        task = recognizer.recognitionTask(with: req) { [weak self] result, error in
            DispatchQueue.main.async {
                guard let self, self.running else { return }
                if let result {
                    self.consume(result.bestTranscription.formattedString, isFinal: result.isFinal)
                }
                if (error != nil || result?.isFinal == true) && !self.restartPending {
                    let fast = error != nil && Date().timeIntervalSince(self.taskStarted) < 1.2
                    self.scheduleRestart(failedFast: fast)
                }
            }
        }
    }

    private func consume(_ text: String, isFinal: Bool) {
        let spoken = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if spoken.isEmpty || spoken == "[unk]" { return }
        if awaiting && Date() > awaitUntil {
            awaiting = false
        }
        if let command = WakeWord.commandAfter(spoken) {
            if command.isEmpty {
                awaiting = true
                awaitUntil = Date().addingTimeInterval(8)
                onStatus?("语音 › 唤醒 › 已唤醒，请说")
                return
            }
            if isFinal {
                fire(command)
            } else {
                schedule(command)
            }
            return
        }
        guard awaiting, !spoken.isEmpty else { return }
        if isFinal {
            fire(spoken)
        } else {
            schedule(spoken)
        }
    }

    private func schedule(_ command: String) {
        silenceItem?.cancel()
        let item = DispatchWorkItem { [weak self] in
            self?.fire(command)
        }
        silenceItem = item
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.9, execute: item)
    }

    private func fire(_ command: String) {
        silenceItem?.cancel()
        silenceItem = nil
        let spoken = command.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !spoken.isEmpty else { return }
        if spoken == lastSent && Date().timeIntervalSince(lastSentAt) < 1.5 { return }
        lastSent = spoken
        lastSentAt = Date()
        awaiting = false
        onCommand?(spoken)
        onStatus?("语音 › 唤醒 › 说 Bella Bella")
        scheduleRestart(failedFast: false)
    }

    private func scheduleRestart(failedFast: Bool) {
        guard running, !restartPending else { return }
        restartPending = true
        tearDownAudio()
        let delay: TimeInterval = failedFast ? 3 : 0.35
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard let self, self.running else { return }
            self.restartPending = false
            self.beginTask()
        }
    }

    private func tearDownAudio() {
        task?.cancel()
        task = nil
        request?.endAudio()
        request = nil
        if engine.isRunning {
            engine.stop()
        }
        if tapInstalled {
            engine.inputNode.removeTap(onBus: 0)
            tapInstalled = false
        }
        engine.reset()
    }
}
