# BMAHS-Agent App

Kotlin + Jetpack Compose 实现的 Android 客户端，**App 版本 0.1.6**，协议 `bmahs/1.2`（JSON-RPC 2.0 控制通道；兼容 `bmahs/1.1` / `bmahs/1.0` 的旧 `{action, ok}` 报文，缺省 occupancy=exclusive）。桌面端可镜像带屏设备的二进制 UI 流；本客户端不播放画面，仍可调用设备已声明的 `ui.start` / `ui.stop`。

- 发现：UDP 组播 `239.255.42.42:5354`，并浏览 Bonjour `_bmahs._tcp`；按 announce `hb` 过期（§4.8：`clamp(12×hb, 60, 1800)`），Bonjour 兜底约 900s；每 30s 自动 rediscover
- 控制：TCP JSON-RPC 2.0（一行一个消息），连上先收 `hello` 通知（无 `id`），随后 `occupy` → 按 `operations`/`ops` 调用 → `release`；失败按 `error.data.bmahs_code` 判类；`confirm` 动作尊重 `confirm_timeout`
- 解析 canonical 字段与短别名（`service`/`svc`、`operations`/`ops`、`capabilities`/`caps`、`description`/`desc` 等），并保留 `summary` / `hint` / `endpoints`
- TCP 连不上时本地把该设备标为 `offline`，不再沿用上次 occupy 的「受管」显示
- 占用 token 持久化到 SharedPreferences，断线后仍可 release（细节见 [docs/token-lifecycle.md](../docs/token-lifecycle.md)）
- 灵魂文件 [`bmahs.md`](../bmahs.md) 与桌面 / iOS **同一套原则**（打包在 `assets/bmahs.md`，并入系统提示；永久租约须弹窗授权）
- 已读取 `hello.operations` 后，为每个动作生成 `bmahs_op__{设备id}__{动作}` 工具
- 模型：默认智谱 GLM；旧版本机 Ollama 库存配置一次性迁到 GLM；请求不发 `tool_choice`；有配置时不误报「未配置模型」；听写后短延迟再发模、可恢复失败自动重试 1 次、后台不发模
- 语音：设置可选离线 Vosk（默认）/ 云端 ASR / 系统听写；系统听写失败可回退离线；不使用桌面端 Whisper

真机上相对桌面端出现过的问题（发布音箱、`route` 无 token、发现变空等）见仓库 [docs/android-known-issues.md](../docs/android-known-issues.md)。

## 构建

需要 JDK 17+ 与 [Android SDK](https://developer.android.com/studio)（本仓库 `local.properties` 指向本机 SDK）。

```bash
cd android
chmod +x gradlew
./gradlew :app:assembleDebug
```

APK 在 `android/app/build/outputs/apk/debug/BMAHS-Agent-App-<versionName>-debug.apk`（文件名含 `versionName`）。

用 Android Studio 打开 `android/` 目录也可直接 Run。

单测：

```bash
./gradlew :app:testDebugUnitTest
```

## 使用

1. 手机与 BMAHS 设备、大模型网关在同一局域网（或模拟器访问宿主机用 `http://10.0.2.2:11434/v1`）。
2. 打开 App → 设置，填写 Chat Completions 接口、Key、模型名（默认已填智谱 GLM）。
3. 点扫描；对智能体说「把客厅灯调到 40%」。

真机上的 Ollama 不能写 `127.0.0.1`（那是手机自己），应写成电脑的局域网 IP。
