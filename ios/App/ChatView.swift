import SwiftUI

struct ChatView: View {
    @EnvironmentObject private var model: ChatViewModel
    @Environment(\.colorScheme) private var colorScheme

    var body: some View {
        let palette = Theme.chatPalette(night: colorScheme != .light)
        NavigationStack {
            VStack(spacing: 0) {
                Text(model.status)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 4)
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 8) {
                            ForEach(model.entries) { entry in
                                ChatBubble(entry: entry, palette: palette) {
                                    model.toggleEntry(entry.id)
                                }
                                    .id(entry.id)
                            }
                        }
                        .padding(12)
                    }
                    .onChange(of: model.entries.last?.text) { _ in
                        if let last = model.entries.last {
                            withAnimation { proxy.scrollTo(last.id, anchor: .bottom) }
                        }
                    }
                }
                HStack(alignment: .bottom, spacing: 4) {
                    TextField("随便问，或点麦克风说话", text: $model.input, axis: .vertical)
                        .textFieldStyle(.roundedBorder)
                        .lineLimit(1...5)
                        .disabled(model.busy)
                    Button {
                        model.toggleVoice()
                    } label: {
                        Image(systemName: model.recording ? "mic.slash" : "mic")
                    }
                    .disabled(model.busy)
                    Button {
                        if model.busy {
                            model.stopChat()
                        } else {
                            model.send()
                        }
                    } label: {
                        Image(systemName: model.busy ? "stop.fill" : "paperplane")
                            .foregroundStyle(model.busy ? Color.red : Color.primary)
                    }
                    .disabled(!model.busy && model.input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
                .padding(8)
                if !model.voiceHint.isEmpty {
                    Text(model.voiceHint)
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 12)
                }
                HStack {
                    Button("新对话") { model.resetChat() }
                        .disabled(model.busy)
                    Spacer()
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 8)
            }
            .navigationTitle("BMAHS-Agent App")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    VStack(spacing: 0) {
                        Text("BMAHS-Agent App").font(.headline)
                        Text("\(model.modelLabel.isEmpty ? "未配置模型" : model.modelLabel)  ·  \(AppVersion.label)")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    Button { model.setUiMode("simple") } label: { Image(systemName: "mic.circle") }
                    Button { model.scan() } label: { Image(systemName: "arrow.clockwise") }
                    Button { model.toggleDevices() } label: { Image(systemName: "display") }
                    Button { model.openSettings() } label: { Image(systemName: "gearshape") }
                }
            }
            .sheet(isPresented: $model.showDevices) {
                DeviceSheet()
                    .environmentObject(model)
                    .presentationDetents([.medium, .large])
            }
            .alert("需要确认", isPresented: confirmPresented) {
                Button("允许") { model.answerConfirm(true) }
                Button("拒绝", role: .cancel) { model.answerConfirm(false) }
            } message: {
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

    private var confirmPresented: Binding<Bool> {
        Binding(
            get: { model.confirm != nil },
            set: { if !$0 { model.answerConfirm(false) } }
        )
    }
}

private struct ChatBubble: View {
    let entry: ChatEntry
    let palette: ChatPalette
    var onToggle: () -> Void = {}

    var body: some View {
        switch entry.kind {
        case "user":
            HStack {
                Spacer()
                VStack(alignment: .trailing, spacing: 4) {
                    Text("你").font(.caption2).foregroundStyle(palette.userLabel)
                    Text(entry.text)
                        .padding(10)
                        .foregroundStyle(palette.userFg)
                        .background(palette.userBg)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                }
                .frame(maxWidth: 320, alignment: .trailing)
            }
        case "assistant":
            HStack {
                VStack(alignment: .leading, spacing: 4) {
                    Text("智能体").font(.caption2).foregroundStyle(palette.assistantLabel)
                    Text(entry.text)
                        .padding(10)
                        .foregroundStyle(palette.assistantFg)
                        .background(palette.assistantBg)
                        .clipShape(RoundedRectangle(cornerRadius: 12))
                }
                .frame(maxWidth: 320, alignment: .leading)
                Spacer()
            }
        case "error":
            Text(entry.text).foregroundStyle(.red)
        default:
            ToolCallBlock(entry: entry, titleColor: palette.tool, detailColor: palette.tool, onToggle: onToggle)
        }
    }
}

struct ToolCallBlock: View {
    let entry: ChatEntry
    let titleColor: Color
    let detailColor: Color
    var onToggle: () -> Void = {}
    var compact: Bool = false

    private var hasDetail: Bool { !(entry.detail ?? "").isEmpty }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Button(action: onToggle) {
                HStack(spacing: 4) {
                    if hasDetail {
                        Image(systemName: entry.expanded ? "chevron.down" : "chevron.right")
                            .font(.system(size: compact ? 10 : 12))
                            .foregroundStyle(titleColor)
                    }
                    Text(entry.text)
                        .font(.system(size: compact ? 12 : 13, design: .monospaced))
                        .foregroundStyle(titleColor)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if hasDetail {
                        Text(entry.expanded ? "收起" : "展开")
                            .font(.system(size: 11))
                            .foregroundStyle(titleColor.opacity(0.65))
                    }
                }
            }
            .buttonStyle(.plain)
            .disabled(!hasDetail)
            if hasDetail && entry.expanded {
                Text(entry.detail ?? "")
                    .font(.system(size: compact ? 11 : 12, design: .monospaced))
                    .foregroundStyle(detailColor)
                    .textSelection(.enabled)
                    .padding(.leading, compact ? 18 : 22)
                    .padding(.bottom, 4)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct DeviceSheet: View {
    @EnvironmentObject private var model: ChatViewModel

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if model.devices.isEmpty {
                        Text("尚未发现设备。点扫描，并确认 iPhone 与硬件在同一局域网。")
                    } else {
                        ForEach(model.devices, id: \.rowKey) { device in
                            DeviceSheetRow(device: device)
                        }
                    }
                } header: {
                    Text("可操作设备 · \(model.devices.count)")
                } footer: {
                    Text("音箱按下出现音量条，松开消失，左右滑调节")
                }
            }
            .navigationTitle("设备")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { model.showDevices = false }
                }
            }
        }
    }
}

private struct DeviceSheetRow: View {
    let device: Device
    @EnvironmentObject private var model: ChatViewModel
    @State private var pressing = false
    @State private var level: Double = 50
    @State private var origin: Double = 50
    @State private var speaker = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if speaker {
                rowHeader.simultaneousGesture(volumeGesture)
            } else {
                rowHeader.onTapGesture { model.devicePrompt(device) }
            }
        }
        .overlay(alignment: .bottom) {
            if pressing {
                volumeBar.allowsHitTesting(false)
            }
        }
        .onAppear { if device.listSpeaker { speaker = true } }
        .onChange(of: device.listSpeaker) { on in
            if on { speaker = true }
        }
    }

    private var volumeBar: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Capsule().fill(Color.secondary.opacity(0.25))
                Capsule()
                    .fill(Color(red: 0.25, green: 0.95, blue: 0.63))
                    .frame(width: max(6, geo.size.width * level / 100))
            }
        }
        .frame(height: 6)
        .accessibilityLabel("音量 \(Int(level.rounded()))%")
    }

    private var rowHeader: some View {
        HStack(alignment: .top, spacing: 12) {
            ZStack(alignment: .bottomTrailing) {
                Image(systemName: device.listSymbolName)
                    .font(.title2)
                    .foregroundStyle(Color(red: 0.25, green: 0.95, blue: 0.63))
                    .frame(width: 28, height: 28)
                if device.speakerTransport == "ble" {
                    Image(systemName: "wave.3.right")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(.secondary)
                        .offset(x: 4, y: 2)
                } else if device.speakerTransport == "wifi" {
                    Image(systemName: "wifi")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(.secondary)
                        .offset(x: 4, y: 2)
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(device.displayName).font(.headline)
                Text("\(device.id)  ·  \(device.typeListLabel)  \(device.state)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                if !device.control.isEmpty {
                    Text(device.control).font(.caption2).foregroundStyle(.secondary)
                }
            }
            Spacer(minLength: 8)
            if pressing {
                Text("\(Int(level.rounded()))%")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
            }
        }
        .contentShape(Rectangle())
    }

    private var volumeGesture: some Gesture {
        DragGesture(minimumDistance: 0, coordinateSpace: .local)
            .onChanged { value in
                if !pressing { beginPress() }
                let dx = value.translation.width
                let dy = value.translation.height
                guard abs(dx) >= 8, abs(dx) > abs(dy) else { return }
                let next = min(100, max(0, origin + dx / 3))
                level = next
                model.pushSpeakerVolume(
                    deviceId: device.rowKey,
                    percent: Int(next.rounded()),
                    release: false
                )
            }
            .onEnded { value in
                let dx = value.translation.width
                let dy = value.translation.height
                if abs(dx) >= 8, abs(dx) > abs(dy) {
                    let next = min(100, max(0, origin + dx / 3))
                    level = next
                    model.pushSpeakerVolume(
                        deviceId: device.rowKey,
                        percent: Int(next.rounded()),
                        release: true
                    )
                } else if abs(dx) < 8, abs(dy) < 8 {
                    model.devicePrompt(device)
                }
                pressing = false
            }
    }

    private func beginPress() {
        guard !pressing else { return }
        pressing = true
        origin = Double(model.speakerVolumeBaseline(device.rowKey))
        level = origin
    }
}
