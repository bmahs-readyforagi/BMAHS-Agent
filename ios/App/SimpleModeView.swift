import SwiftUI

/// 简洁模式：对讲机 / MIC 主界面。
/// 大按钮点按或按住说话（设置里选）→ 识别后自动发给智能体；底部滚动日志可从顶部隐藏。
struct SimpleModeView: View {
    @EnvironmentObject private var model: ChatViewModel
    @Environment(\.colorScheme) private var colorScheme

    private var logVisible: Bool { model.settings.app.simpleLogVisible }
    private var holdToTalk: Bool { model.settings.app.simpleMic == "hold" }
    private var logEntries: [ChatEntry] { Array(model.entries.suffix(80)) }

    var body: some View {
        let night = colorScheme != .light
        let palette = Theme.simplePalette(night: night)
        ZStack {
            LinearGradient(
                colors: [palette.bgTop, palette.bgMid, palette.bgBottom],
                startPoint: .top,
                endPoint: .bottom
            )
            .ignoresSafeArea()

            VStack(spacing: 0) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("BMAHS")
                            .font(.system(size: 18, weight: .bold))
                            .foregroundStyle(palette.brand)
                            .tracking(2)
                        Text(model.status)
                            .font(.caption2)
                            .foregroundStyle(palette.muted)
                            .lineLimit(1)
                    }
                    Spacer()
                    HStack(spacing: 16) {
                        Button { model.resetChat() } label: {
                            Image(systemName: "square.and.pencil")
                                .foregroundStyle(palette.muted)
                        }
                        .disabled(model.busy)
                        .accessibilityLabel("新会话")
                        Button { model.setSimpleLogVisible(!logVisible) } label: {
                            Image(systemName: logVisible ? "eye.slash" : "eye")
                                .foregroundStyle(logVisible ? palette.brand : palette.muted)
                        }
                        .accessibilityLabel(logVisible ? "隐藏日志" : "显示日志")
                        Button { model.scan() } label: {
                            Image(systemName: "arrow.clockwise")
                                .foregroundStyle(palette.muted)
                        }
                        Button { model.setUiMode("full") } label: {
                            Image(systemName: "bubble.left.and.bubble.right")
                                .foregroundStyle(palette.muted)
                        }
                        Button { model.openSettings() } label: {
                            Image(systemName: "gearshape")
                                .foregroundStyle(palette.muted)
                        }
                    }
                }
                .padding(.horizontal, 16)
                .padding(.top, 8)

                WalkieBody(
                    palette: palette,
                    recording: model.recording,
                    micLive: model.recording || model.wakeListening,
                    busy: model.busy,
                    holdToTalk: holdToTalk,
                    enabled: true,
                    onPttClick: {
                        if model.busy {
                            model.stopChat()
                        } else {
                            model.toggleVoice(autoSend: true)
                        }
                    },
                    onPttDown: { model.beginHoldVoice() },
                    onPttUp: { model.endHoldVoice() },
                    onPttCancel: { model.cancelHoldVoice() }
                )
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                if logVisible {
                    ScrollViewReader { proxy in
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 6) {
                                if logEntries.isEmpty {
                                    Text(greetingPlaceholder)
                                        .font(.system(size: 12))
                                        .foregroundStyle(palette.muted)
                                }
                                ForEach(logEntries) { entry in
                                    SimpleLogLine(entry: entry, palette: palette) {
                                        model.toggleEntry(entry.id)
                                    }
                                    .id(entry.id)
                                }
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 10)
                        }
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(palette.logBg)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                        .padding(.horizontal, 16)
                        .padding(.bottom, 12)
                        .onChange(of: model.entries.last?.id) { _ in
                            if let last = logEntries.last {
                                withAnimation { proxy.scrollTo(last.id, anchor: .bottom) }
                            }
                        }
                    }
                }
            }
        }
        .onAppear { model.armWake() }
        .onDisappear { model.disarmWake() }
        .onChange(of: model.busy) { isBusy in
            if isBusy {
                model.disarmWake()
            } else {
                model.armWake()
            }
        }
        .alert("需要确认", isPresented: confirmPresented) {
            Button("允许") { model.answerConfirm(true) }
            Button("拒绝", role: .cancel) { model.answerConfirm(false) }
        } message: {
            if let req = model.confirm {
                if let req = model.confirm {
                    if req.action.contains("永久租约") || req.action.contains("9999") {
                        Text("设备 \(req.deviceId) 请求无限期占用（ttl=9999）。同意后不会因超时自动释放；丢失令牌时可能须重启设备。是否授权？")
                    } else {
                        Text("对设备 \(req.deviceId) 执行 \(req.action)？")
                    }
                }
            }
        }
    }

    private var greetingPlaceholder: String {
        "你好！我是设备管家智能体，发现并帮助你使用家里的电子设备，我们可以从音频设备开始。"
    }

    private var confirmPresented: Binding<Bool> {
        Binding(
            get: { model.confirm != nil },
            set: { if !$0 { model.answerConfirm(false) } }
        )
    }
}

private struct WalkieBody: View {
    let palette: SimplePalette
    let recording: Bool
    let micLive: Bool
    let busy: Bool
    let holdToTalk: Bool
    let enabled: Bool
    let onPttClick: () -> Void
    var onPttDown: () -> Void = {}
    var onPttUp: () -> Void = {}
    var onPttCancel: () -> Void = {}

    @State private var holding = false
    @State private var cancelArmed = false

    private let cancelThreshold: CGFloat = 72

    var body: some View {
        VStack(spacing: 0) {
            MicGrille(palette: palette, recording: micLive)
                .frame(width: 120, height: 160)

            ZStack {
                if holdToTalk && holding {
                    Text(cancelArmed ? "松开取消" : "上滑取消")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(cancelArmed ? Color.red : palette.muted)
                }
            }
            .frame(height: 42)

            micButton
                .disabled(!enabled)
                .opacity(enabled ? 1 : 0.55)

            Text(hintText)
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(hintColor)
                .padding(.top, 18)
            if !busy && !recording {
                Text("说 Bella Bella 唤醒")
                    .font(.system(size: 13))
                    .foregroundStyle(palette.muted)
                    .padding(.top, 6)
            }
        }
    }

    @ViewBuilder
    private var micButton: some View {
        if holdToTalk {
            micFace
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { value in
                            guard enabled else { return }
                            if !holding {
                                holding = true
                                cancelArmed = false
                                onPttDown()
                            }
                            let dy = value.translation.height
                            let armed = dy <= -cancelThreshold
                            if armed != cancelArmed { cancelArmed = armed }
                        }
                        .onEnded { _ in
                            let shouldCancel = cancelArmed
                            holding = false
                            cancelArmed = false
                            if shouldCancel {
                                onPttCancel()
                            } else {
                                onPttUp()
                            }
                        }
                )
        } else {
            Button(action: onPttClick) {
                micFace
            }
            .buttonStyle(.plain)
        }
    }

    private var micFace: some View {
        ZStack {
            Circle()
                .fill(
                    RadialGradient(
                        colors: buttonColors,
                        center: .center,
                        startRadius: 10,
                        endRadius: 100
                    )
                )
                .frame(width: 200, height: 200)
            Circle()
                .stroke(ringColor, lineWidth: 6)
                .frame(width: 200, height: 200)
            Image(systemName: busy ? "stop.fill" : "mic.fill")
                .font(.system(size: 64))
                .foregroundStyle(
                    busy
                        ? Color(red: 232 / 255, green: 196 / 255, blue: 192 / 255)
                        : (recording || cancelArmed ? Color.white : palette.micIcon)
                )
        }
        .contentShape(Circle())
    }

    private var buttonColors: [Color] {
        if cancelArmed && recording {
            return [
                Color(red: 139 / 255, green: 46 / 255, blue: 46 / 255),
                Color(red: 74 / 255, green: 24 / 255, blue: 24 / 255),
            ]
        }
        if recording { return [palette.pttActive, palette.pttActiveRing] }
        if busy { return [palette.pttBusy, palette.pttIdle] }
        return [palette.pttFace, palette.pttIdle]
    }

    private var ringColor: Color {
        if cancelArmed && recording { return .red }
        return recording ? palette.brand : palette.ring
    }

    private var hintText: String {
        if busy && holdToTalk { return "按下停止" }
        if busy { return "点按停止" }
        if cancelArmed && recording { return "松开取消" }
        if recording && holdToTalk { return "松开结束" }
        if recording { return "再点一次结束" }
        if holdToTalk { return "按住说话" }
        return "点击说话"
    }

    private var hintColor: Color {
        if cancelArmed && recording { return .red }
        return recording ? palette.brand : palette.muted
    }
}

/// MIC 上方格栅：条纹加长；录音时自上而下光纹滚动。
private struct MicGrille: View {
    let palette: SimplePalette
    let recording: Bool

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 30.0, paused: !recording)) { context in
            let phase: CGFloat = {
                guard recording else { return -1 }
                let t = context.date.timeIntervalSinceReferenceDate
                return CGFloat(t.truncatingRemainder(dividingBy: 1.1) / 1.1)
            }()
            Canvas { ctx, size in
                let lines = 10
                let gap = size.height / CGFloat(lines + 1)
                let left = size.width * 0.12
                let right = size.width * 0.88
                let span = CGFloat(lines + 1)
                let head = recording ? phase * span : -1
                for i in 1...lines {
                    let y = gap * CGFloat(i)
                    let glow: CGFloat = {
                        guard recording else { return 0 }
                        let fi = CGFloat(i)
                        let d = min(abs(fi - head), min(abs(fi - head + span), abs(fi - head - span)))
                        let raw = max(0, 1 - d / 2.2)
                        return raw * raw
                    }()
                    let barH = 7 + 2 * glow
                    let base = Path(CGRect(x: left, y: y - barH / 2, width: right - left, height: barH))
                    ctx.fill(base, with: .color(palette.grille))
                    if glow > 0.01 {
                        ctx.fill(base, with: .color(palette.brand.opacity(0.35 + 0.65 * Double(glow))))
                    }
                    if glow > 0.15 {
                        let mid = left + (right - left) * ((phase + CGFloat(i) * 0.07).truncatingRemainder(dividingBy: 1))
                        let half = (right - left) * (0.08 + 0.1 * glow)
                        let hx0 = max(left, mid - half)
                        let hx1 = min(right, mid + half)
                        let hiH = 7 + 2.5 * glow
                        let hi = Path(CGRect(x: hx0, y: y - hiH / 2, width: max(0, hx1 - hx0), height: hiH))
                        ctx.fill(hi, with: .color(Color.white.opacity(0.15 + 0.55 * Double(glow))))
                    }
                }
            }
        }
    }
}

private struct SimpleLogLine: View {
    let entry: ChatEntry
    let palette: SimplePalette
    var onToggle: () -> Void = {}

    var body: some View {
        if entry.kind == "tool" {
            ToolCallBlock(
                entry: entry,
                titleColor: palette.muted,
                detailColor: palette.logFg,
                onToggle: onToggle,
                compact: true
            )
        } else {
            let isUser = entry.kind == "user"
            Text(entry.text)
                .font(.system(size: isUser ? 13 : 12, weight: isUser ? .semibold : .regular))
                .foregroundStyle(color)
                .lineLimit(entry.expanded ? nil : (isUser ? 8 : 6))
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
                .onTapGesture(perform: onToggle)
        }
    }

    private var color: Color {
        switch entry.kind {
        case "user": return palette.brand
        case "assistant": return palette.logFg
        case "error": return .red
        default: return palette.muted
        }
    }
}
