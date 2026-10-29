# 上下文如何管理

本文说明客户端把什么交给大模型、什么留在本机、以及一轮对话里上下文如何增长和丢掉。

与「慢 / 做不完 / 只说不做 / 简单操作过度勘察」相关的**问题梳理**见 [应答与上下文问题.md](应答与上下文问题.md)；**优化项（O0–O5）**见 [应答与上下文优化.md](应答与上下文优化.md)。

实现主要在：

| 端 | 运行时 / 工具 | 会话落盘 |
| --- | --- | --- |
| 桌面 | `bmahs/agent/runtime.py`、`tools.py`、`soul.py`；`desktop/session.py` | `bmahs/conversation_store.py` → `~/.bmahs-agent/conversations/` |
| Android | `agent/Runtime.kt`、`Tools.kt`、`Soul.kt` | 当前以进程内 `history` 为主（与桌面会话文件不对齐） |
| iOS | `Runtime.swift`、`Tools.swift`、`Soul.swift` | 同 Android |

这里的「上下文」指每次调用模型时的 `messages` + `tools`，不是窗口里看到的气泡。窗口记录和模型记忆是两套东西（桌面会话文件会同时保存两者，见 §4）。

---

## 1. 总览

| 状态 | 存放 | 是否发给模型 | 是否落盘 |
| --- | --- | --- | --- |
| 本轮 `messages` | `AgentRuntime.run()` 局部变量 | 是 | 否 |
| 跨轮 `history` | `AgentRuntime.history` | 是（夹在 system 与当前用户句之间） | **桌面是**（写入会话的 `llm_history`） |
| 设备目录 `DeviceCatalog` | 发现线程与运行时共享 | 每轮并入 **唯一** 一条 system | 否 |
| 灵魂原则 `bmahs.md` | 加载进 system（**桌面 / Android / iOS 三端相同**） | 是 | 仓库根目录为权威；各端打包副本；仅桌面支持 `~/.bmahs-agent/bmahs.md` 覆盖 |
| 占用 `token` | `DeviceSession` + TokenStore | 否（`strip_secret` 剥掉） | 是（见 [token-lifecycle.md](token-lifecycle.md)） |
| 已知设备 control（桌面） | `sighting_store` → `known-devices.json` | 否（只影响本机回填） | 是（见 [known-devices.md](known-devices.md)） |
| UI 流画面帧 | 桌面镜像面板 | 否 | 否 |
| 窗口气泡 | `ChatView` / 移动端列表 | 否 | **桌面是**（会话的 `ui_entries`） |
| 配置 / 日志 | `~/.bmahs-agent/` 等 | 否 | 是 |

无向量库、无按 token 数的滑动窗口裁剪。桌面支持多会话切换；「新对话」会新建会话并清空本机 `history`。

```
用户点发送
    │
    ▼
┌────────────────────────────────────────────────────────────┐
│ messages =                                                 │
│   [system = 语言规则 + BMAHS 硬约束 + 灵魂原则 + 设备目录 + 任务清单]   │
│   [...history 最近用户/助手文本]                             │
│   [user 本句]                                              │
│ tools = 发现工具 + 当前 catalog 里每条 ops 对应的            │
│         bmahs_op__… 工具 + bmahs_call 后备                   │
└────────────────────────────────────────────────────────────┘
    │  最多 8 轮工具循环
    │  助手文本 + tool_calls + tool 结果追加进本轮 messages
    ▼
history 只追加：本句用户原文 + 本轮拼接后的助手纯文本
history 超过 40 条则只留最后 40 条
桌面：回合结束 / 切会话时把 history + 窗口条目写入 conversations/
```

---

## 2. 每一轮发给模型的内容

入口：`AgentRuntime._messages(user_text)`（移动端同等逻辑）。

### 2.1 唯一一条 system（合并后的指令 + 目录）

**不再使用两条 system。** 部分推理后端（如 vLLM 上的部分 Qwen 部署）要求 `system` 必须且只能出现在 `messages` 第一条；出现第二条会报错。

拼接顺序（`build_system_prompt(SYSTEM_PROMPT) + "\n\n" + catalog_prompt(...)`）：

1. **语言规则 + BMAHS 硬约束** — `SYSTEM_PROMPT`（`bmahs/agent/tools.py` 及移动端同源字符串）  
   要点：只调 `ops` 声明的动作、`caps` 只是摘要、不猜未声明命令、不写 `token`、默认租约约 60 秒、永久租约由运行时弹窗约束等。
2. **灵魂原则** — 仓库根目录 [`bmahs.md`](../bmahs.md)；**桌面、Android、iOS 共用同一套原则**（经 `bmahs/agent/soul.py` / Android `assets/bmahs.md` / iOS Bundle `bmahs.md` 加载）  
   - 原则 1：不允许只说不做；原则上每轮要做真实设备操作（有明确例外）；多步任务以清单为准做到完。  
   - 原则 2：两步及以上须 `bmahs_todo` 建清单；有 `bmahs_script` 时尽量一次脚本做完。  
   - 后续新原则直接改灵魂文件并同步各端副本。  
   - 仅桌面可用 `~/.bmahs-agent/bmahs.md` 覆盖包内副本。
3. **设备目录快照** — `catalog_prompt(catalog.list())`，在**本轮用户消息发出时**生成一次；目录本身本轮内不再刷新。  
4. **任务清单** — `TaskBoard.prompt_block()`（由 `bmahs_todo` 维护）。每一趟 LLM 请求会刷新 system 中的清单块；下一句用户消息开始时清空。

目录快照规则：

- 已拿到 `ops`：列出每条 `op` 的 name/desc/args/result/returns/any_of、工具名，以及 `security.deny/confirm/notes`。
- 只发现到、尚未 hello：只写 `caps` 摘要，并写明应先 `bmahs_describe`。
- 目录为空：一句「当前没有发现任何 BMAHS 设备。」

同一轮里若工具 `describe` 成功，完整 `ops` 会出现在 **tool 结果** 里，但本轮 system 里的目录仍是发话时的旧快照。下一句用户消息才会带上更新后的目录。

### 2.2 `history`：跨轮短记忆

结构只有两种角色：

```python
{"role": "user", "content": "<用户原文>"}
{"role": "assistant", "content": "<本轮助手纯文本拼接>"}
```

写入时机：本轮工具循环结束之后。

- 用户原文整句写入。
- 助手侧只保留流式/`chat` 产出的文本；**工具调用、工具 JSON、确认框结果都不进 history**。
- 本轮若助手完全没说话，则只记用户句。
- `len(history) > 40` 时切成 `history[-40:]`（约 20 轮问答）。按条数裁，不按字符、不按 token。
- **桌面**：随会话落盘为 `llm_history`；打开会话时回灌到 `runtime.history`。
- **移动端**：当前主要在进程内存；杀进程后跨轮记忆不保证保留。

### 2.3 当前用户句

`history` 之后追加本轮 `user_text`。语音识别文字进入输入框后发送，与打字相同，没有单独的「语音上下文」。

### 2.4 工具 schema（不在 messages 里）

`tools = self.tools.llm_tools()`，每轮 LLM 请求按当前目录重建：

- `bmahs_list_devices` / `bmahs_discover` / `bmahs_describe` / `bmahs_todo`
- 每台已读 `hello.ops` 的设备，为每个 action 生成 `bmahs_op__{device_id}__{action}`（参数 schema 只来自 `ops.args`；`result` / `returns` / `any_of` 写进工具说明）
- `bmahs_call` 作为尚未生成专用工具时的后备

同一轮里 `describe` 成功后，**下一趟** LLM 请求就会带上新的 per-op 工具。模型不能增删工具，也不能把 `occupy` 的 token 当成工具参数。

单次补全的 `max_tokens` 默认 2048（设置里可改），约束的是**这一次生成长度**，不是上下文窗口。

工具如何生成与执行，见 [device-tools.md](device-tools.md)。

---

## 3. 一轮之内：工具循环

`run(..., max_rounds=8)`：同一句用户消息里，模型可以多次调工具，最多 8 次 LLM 往返。若清单仍有 `pending`/`running` 步骤，运行时最多再自动续跑 2 次（注入「系统续跑」用户句并再开一轮最多 8 次往返）。

每一轮往返：

1. 用当前 `messages` + `llm_tools()` 流式请求模型。
2. 若有 `tool_calls`，把助手消息（含 `tool_calls`）追加进**本轮** `messages`。
3. 需要确认时先弹窗，再执行或否决：
   - 设备 `security.confirm` 列表中的动作；
   - **永久租约**（运行时约束，非灵魂条款）：`occupy` 且 `ttl≥9999`，标签形如 `永久租约(ttl=9999)`。
4. 用户拒绝 → 工具结果写 `denied`，不真调设备。
5. 用户同意 → 注入 `_confirmed=true` 后执行。
6. 结果 `json.dumps` 后以 `role=tool` 追加。
7. 没有 `tool_calls` 则结束循环。

这些 `assistant` / `tool` 消息只活在这一次 `run()` 里。循环结束后丢掉，**不会**进入 `history`。因此下一句用户消息里，模型看不到上一句的 describe JSON，只能看到：

- 新的设备目录（已并入新的唯一 system），以及
- 上一句助手说过的纯文本。

达到 8 轮仍在调工具：停止循环，把已有助手文本写入 history。

本轮结束若开启 `auto_release`，会 `release` 本轮占用过的设备（与 history 无关）。桌面镜像可用 `keep_occupied` 跳过释放；详见 [token-lifecycle.md](token-lifecycle.md)、[known-issues.md](known-issues.md)。

---

## 4. 窗口显示 ≠ 模型记忆（桌面会话）

窗口自己存气泡条目（user / assistant / tool / error），用来重绘 UI。

| | 发给模型的 `history` | 窗口气泡 |
| --- | --- | --- |
| 是否含工具行 | 否 | 是（可折叠详情） |
| 是否含错误气泡 | 否 | 是 |
| 桌面落盘字段 | `llm_history` | `ui_entries` |

桌面会话文件在 `~/.bmahs-agent/conversations/`（索引 + 分文件夹 + 正文）。切换会话会回灌 `llm_history` 到 `runtime.history`，并重绘 `ui_entries`。

- 「新对话」：新建会话、`runtime.reset()`、清空窗口。
- 删除当前对话：切到剩余列表中最近更新的一条；没有剩余则新建空白会话。

移动端目前不对齐这套会话文件模型。

---

## 5. 什么故意不进上下文

协议要求占用令牌不得离开本机、不得进模型。生命周期与落盘见 **[token-lifecycle.md](token-lifecycle.md)**。

- TCP `occupy` 的 `token` 写在 `DeviceSession` 内存，并经 TokenStore 持久化（进程死后仍可尝试 `release`）。
- 写入日志、工具结果、history 前走 `strip_secret` / `stripForLlm`，键名 `token` 会被删掉。
- 系统提示禁止模型编造或复述 token。
- 工具参数校验不接受模型传入的 token / agent；由运行时注入。
- UI 流 URI、JPEG 帧不进模型；`stream` / `stream_token` 可留给 route（移动端还会注入 `device_token`）。

此外不进模型的还有：API Key、麦克风 PCM、Whisper 临时 wav、Qt/系统日志、UDP 原始报文。

---

## 6. 何时整段记忆被丢掉或切换

| 动作 | `history` | 窗口 | 设备目录 | TCP / token |
| --- | --- | --- | --- | --- |
| 新对话 | 清空（新会话） | 清空 | 保留 | 本轮结束仍可能 `release` |
| 打开已有会话（桌面） | 从 `llm_history` 回灌 | 从 `ui_entries` 重绘 | 保留 | 不自动占/放设备 |
| 保存设置（`rebuild_runtime`） | 当前 runtime 重建后按活动会话再回灌；未保存的进程内改动可能丢 | 通常保留 | 保留 | 新建 `SessionPool`，旧连接丢掉；TokenStore 仍在 |
| 扫描设备 | 保留 | 保留 | 按应答更新 | 消失的设备 `drop`（桌面可 wipe token） |
| 退出应用 | 桌面应已写入会话文件 | 同左 | 丢（进程内） | `release_all`；未释放成功则 token 可能仍在 Store |
| 模型 failover 换配置 | 本轮 messages 继续用 | 保留 | 保留 | 保留 |

---

## 7. 设备信息怎样进入上下文

发现（UDP / Bonjour）只更新 `DeviceCatalog`：id、type、caps 摘要、control 地址等。完整 `ops` / `security` 来自 TCP `hello`（以及随后的 `describe`）。

桌面另有本机 **known-devices 记忆库**：组播静默时用上次 `control` 后台探测；**仅 TCP 连通才进清单**，连不上不显示。清除规则见 [known-devices.md](known-devices.md)。

路径：

1. 发话时 catalog 快照 → 并入唯一 system。
2. 模型调 `bmahs_describe` / `bmahs_list_devices` / `bmahs_op__…` / `bmahs_call` → 结果进入**本轮** tool 消息。
3. hello/describe 回写 catalog，供下一句用户消息的 system 快照使用；同一轮下一趟 LLM 请求也会带上新生成的 per-op 工具。

运行时允许的 `action` 以 `device.ops` 为准；没有 ops 时只允许通用动作（`describe` / `info` / `who` 等），不会把 `caps` 当成可调用清单。

---

## 8. 和常见 Chat 产品的差别

- **无**服务端会话中心、**无**按 token 的滑动窗口、**无**自动摘要压缩。
- 工具轨迹不跨轮。长任务若依赖上一轮 describe 的原始 JSON，需要模型写进回复，或再 describe 一次。
- 桌面有本地多会话文件；移动端跨进程记忆弱于桌面。
- 上下文上限实际上是：1 条（可能很大的）system + 最多 40 条 history + 本句 + 本轮最多 8 次工具往返的中间消息。中间消息可能很大（整份 speaker `ops`），由模型网关上下文窗口兜底，客户端不再裁。
- 行为受灵魂文件约束（先动手操作设备、多步尽量脚本），不只是「能调工具的聊天机器人」。

---

## 9. 相关代码与文档

| 路径 | 职责 |
| --- | --- |
| `bmahs/agent/runtime.py` | 拼 messages、工具循环、history 截断、确认门控 |
| `bmahs/agent/tools.py` | `SYSTEM_PROMPT`、`catalog_prompt`、工具执行、剥 token |
| `bmahs/agent/soul.py` + `bmahs.md` | 灵魂文件；三端共用（Android `Soul.kt` + assets；iOS 内嵌于 `Tools.swift` + Bundle `bmahs.md`） |
| `bmahs/agent/llm.py` | 发往兼容 `/v1/chat/completions` 的服务 |
| `bmahs/conversation_store.py` | 桌面会话 / 文件夹落盘 |
| `bmahs/desktop/session.py` | 运行时生命周期、会话打开/保存、known-devices TCP 回填 |
| `bmahs/sighting_store.py` | 桌面已知设备 control 记忆库 |
| `bmahs/desktop/window.py` | 窗口气泡；确认弹窗文案 |
| `bmahs/control.py` / TokenStore | TCP 会话与 occupy token |
| [token-lifecycle.md](token-lifecycle.md) | token 生命周期与持久化设计 |
| [known-devices.md](known-devices.md) | 桌面已知设备 control 记忆库与回填规则 |
| [device-tools.md](device-tools.md) | 工具如何生成与执行 |
| [应答与上下文问题.md](应答与上下文问题.md) | 应答慢、任务中断、只说不做、过度分析等问题梳理 |
| [known-issues.md](known-issues.md) | 已知问题（含 auto_release 等） |
