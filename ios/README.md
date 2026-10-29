# BMAHS-Agent App（iOS）

SwiftUI 实现的 iOS 客户端，**App 版本 0.1.6**，协议 `bmahs/1.2`（JSON-RPC 2.0 控制通道；兼容 `bmahs/1.1` / `bmahs/1.0` 的旧 `{action, ok}` 报文，缺省 occupancy=exclusive），行为对齐 Android 0.1.6：简洁对讲机 / 完整聊天、扫描、设备列表、设置、系统听写。尚未做带屏设备的画面镜像（ops 里若有 `ui` 仍会生成对应工具；`ui` URI 不进模型上下文，`stream` / `stream_token` 保留给 route）。

- **默认简洁模式**：大麦克风点按或按住说话（设置「简洁模式麦克风」）→ 识别后自动发给智能体；底部日志可从顶部眼睛图标隐藏（隐藏后麦克风居中）
- **完整模式**：传统聊天气泡 + 输入框；工具栏可切回简洁模式
- 发现：UDP 组播 `239.255.42.42:5354`，并浏览 Bonjour `_bmahs._tcp`；扫描走 hard rediscover + TCP hello ping
- 按 announce `hb` 过期（§4.8），Bonjour 兜底约 900s；每 30s 自动 rediscover
- 控制：TCP JSON-RPC 2.0（一行一个消息），连上先收 `hello` 通知（无 `id`），随后 `occupy` → 按 `operations`/`ops` 调用 → `release`；失败按 `error.data.bmahs_code` 判类；occupy 同 holder / 传输错误会重试；`confirm` 尊重 `confirm_timeout`
- `route` 自动注入 `device_token` / `control` / `agent`（对齐 Android 1.5）
- 默认智能体 id：`bmahs-ios`（旧 `bmahs-ctl` 自动迁移，避免与桌面端撞名）
- 占用 token 持久化到 UserDefaults，断线后仍可 release
- 灵魂文件 [`bmahs.md`](../bmahs.md) 与桌面 / Android **同一套原则**（内嵌于 `Tools.swift`，并可从 Bundle `bmahs.md` 加载；永久租约须弹窗授权）
- 解析 canonical 字段与短别名，并保留 `summary` / `hint` / `endpoints`
- 模型：默认智谱 GLM；旧版本机 Ollama 库存配置一次性迁到 GLM；请求不发 `tool_choice`（对齐桌面 / Android，兼容 vLLM）；有配置时不误报「未配置模型」；听写后短延迟再发模、可恢复失败自动重试 1 次、后台不发模
- 语音：系统听写（`SFSpeechRecognizer`），不使用桌面 Whisper / Android Vosk
- 显示名：**BMAHS-Agent App**，Bundle ID：`com.bmahs.agent`
- 真机 UDP：`App/BMAHS-Agent.entitlements` 已声明 Multicast Networking

## 打开与运行

需要 macOS 上的 Xcode 15+（iOS 16 部署目标）。

```bash
open ios/BMAHS-Agent.xcodeproj
```

选择 iPhone 模拟器，点 Run。首次会请求本地网络、麦克风、语音识别权限。

核心协议库也可单独测（不启动 App）：

```bash
cd ios
swift test
```

## 使用

1. 与 BMAHS 设备、大模型网关在同一局域网。
2. 打开 App → 设置，填写 Chat Completions 接口、Key、模型名；可切换「简洁 · 对讲机」/「完整 · 聊天」，并可选择点按或按住麦克风。
3. 简洁模式用大 MIC 说话；顶部眼睛可隐藏日志。完整模式可点扫描并对智能体说「把客厅灯调到 40%」。

接口地址：

- **默认**已填智谱 GLM；也可改成本机 Ollama
- **模拟器**可用 `http://127.0.0.1:11434/v1`
- **真机**不要写 `127.0.0.1`（那是手机自己），应写成电脑的局域网 IP，例如 `http://192.168.1.10:11434/v1`

局域网 HTTP 已在 Info.plist 放开 ATS。Bonjour 服务声明为 `_bmahs._tcp`。
