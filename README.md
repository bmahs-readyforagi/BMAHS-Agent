# 基于大模型的硬件控制智能体

本机 **桌面客户端**（Qt 窗口，不是浏览器）。通用大模型助手，按 BMAHS `bmahs/1.2`（[规范](BMAHS-1.2-Specification_v1.1.md)）发现并使用局域网硬件。声明了 `ui` 的带屏设备可在窗口内镜像画面；一个会话同时只镜像一台设备。画面走独立的二进制 UI 流，不进控制 JSON，也不进模型上下文。

发现走 UDP 组播 `239.255.42.42:5354` / `ff02::4242:5354`，并浏览 Bonjour `_bmahs._tcp`。控制走 TCP **JSON-RPC 2.0**（一行一个消息，`\n` 结束）：连上后设备先发 `hello` 通知（无 `id`），随后 `occupy` → 按 `ops` 调用 → 任务结束 `release`。错误以 `error.code` + `error.data.bmahs_code` 返回。占用 `token` 只留在本机进程内存。

兼容：`bmahs/1.1` / `bmahs/1.0` 设备仍可发现；控制通道按对端 `hello` 的实际形态自动识别（1.2 为 JSON-RPC 通知，1.1/1.0 为 `{action, ok}` 报文），占用视为 `exclusive`（见规范 §19）。

对话上下文如何拼进模型、何时截断、什么不进模型，见 [docs/context.md](docs/context.md)。

## 运行

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]"   # uv 创建的 venv 不带 pip，须用 uv pip 安装
python3 -m bmahs app
```

会打开名为 **基于大模型的硬件控制智能体** 的桌面窗口。

macOS 也可双击 `macos/BMAHS Agent.app`（开发用启动器，依赖本仓库 `.venv`）。

### macOS 安装包（.app / .dmg）

在已配置好的虚拟环境中执行：

```bash
chmod +x packaging/macos/build.sh
./packaging/macos/build.sh
```

产物在 `dist/macos/`：

- `BMAHS-Agent.app` — 可直接拖到「应用程序」
- `BMAHS-Agent-<版本>-macos.dmg` — 磁盘映像安装包

说明：开发构建默认**未签名 / 未公证**；首次打开可能需在「隐私与安全性」中允许。打包版已包含本机 `mlx-whisper`（Apple Silicon）；首次听写会加载/下载模型。

Android 客户端 **BMAHS-Agent App** 在 [`android/`](android/README.md)：Kotlin + Compose，协议 `bmahs/1.2`（JSON-RPC 2.0 控制通道，兼容 `bmahs/1.1` / `bmahs/1.0`）。`./gradlew :app:assembleDebug` 生成 APK。真机上对照桌面端踩过的问题见 [docs/android-known-issues.md](docs/android-known-issues.md)。

Android 发布版 APK（release 签名，Git LFS 存储）在 [`android/dist/`](android/dist/)：

- [`BMAHS-Agent-App-0.1.14-release.apk`](https://github.com/bmahs-readyforagi/BMAHS-Agent/raw/main/android/dist/BMAHS-Agent-App-0.1.14-release.apk) — 直接下载

iOS 客户端同样名为 **BMAHS-Agent App**（**1.7**），在 [`ios/`](ios/README.md)：SwiftUI，协议 `bmahs/1.2`（JSON-RPC 2.0 控制通道，兼容 `bmahs/1.1` / `bmahs/1.0`），行为对齐 Android 1.13（含简洁模式点按/按住麦克风、日志可隐藏）。用 Xcode 打开 `ios/BMAHS-Agent.xcodeproj` 运行；`cd ios && swift test` 可测核心协议库。移动端暂不做画面镜像，但仍解析 `endpoints` 与 `ui` 相关 ops。

在「设置」里可添加多份模型配置，并用上移/下移调整调用顺序；连接失败时按顺序尝试下一份。白天/黑夜外观也在设置中。默认模型为智谱 GLM：

- 接口：`https://open.bigmodel.cn/api/coding/paas/v4`
- 模型：`GLM5.3`

也可改成本机 Ollama，例如 `http://127.0.0.1:11434/v1`。

没有真硬件时，另开终端：

```bash
python3 -m bmahs sim
python3 -m bmahs sim --type display --name 演示屏
```

灯可用于「把客厅灯调到 40%」。带屏设备出现在列表后右键「开始显示镜像」。

快捷键：`⌘N` 新对话，`⌘R` 扫描设备，`⌘,` 设置，`⌃⇧空格` 语音输入。Enter 发送，Shift+Enter 换行。点「语音」开始录音，再点一次结束；识别在本机用 Whisper（首次会下载模型），结果进入输入框后再发送。

## 命令行

```bash
python3 -m bmahs discover
python3 -m bmahs ctl describe --id 你的设备id
python3 -m bmahs ctl occupy --id 你的设备id --agent alice
python3 -m bmahs ctl release --id 你的设备id --agent alice --token <token>
```

配置写在 `~/.bmahs-agent/config.yaml`。可参考 `config.example.yaml`。环境变量：`BMAHS_BASE_URL`、`BMAHS_API_KEY`、`BMAHS_MODEL`。

运行日志写在 `~/.bmahs-agent/logs/`，按类别分文件（DEBUG 写入文件，终端默认 INFO）：

- `all.log` — 全部
- `app.log` — 桌面窗口、会话、Qt
- `discover.log` — UDP / Bonjour 发现
- `control.log` — TCP 控制通道
- `agent.log` — 大模型与工具调用
- `voice.log` — 录音与本地听写
- `sim.log` — 模拟设备

占用 `token` 不会写入日志。
