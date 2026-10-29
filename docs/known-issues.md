# Agent 已知问题

汇总智能体（桌面 / Android / iOS）在使用与联调中形成的问题。  
**按会话要求追加的流水账**见 [问题记录.md](问题记录.md)。  
Android 真机专项见 [android-known-issues.md](android-known-issues.md)；单项深挖见文末链接。

状态约定：

- **仍存在**：写本文时仍需规避，或只修了一部分
- **已修复**：标明范围；旧安装包/旧进程仍可能复现
- **环境/产品边界**：不是纯代码 bug，但常被当成 Agent 故障

---

## 仍存在

### 1. 桌面语音冷启动仍偏慢（已有后台预热）

**现象**：点「语音」后识别失败、卡住，或**刚启动**后第一次识别要等很久；打包版可能根本不能听写。

**原因**：

- 识别依赖 `mlx-whisper`，主要服务 **Apple Silicon 开发环境**
- **打包版已包含** mlx-whisper（体积更大）；模型权重仍用本机 HuggingFace 缓存
- 默认模型偏大（`small`）；磁盘 HF 缓存可复用，但**进程退出后内存模型清空**，冷加载仍可达约两分钟量级

**已做（开发态）**：启动后后台 `warmup_local`；状态栏「语音模型已就绪」后再说通常不再冷等。

**规避**：等就绪提示；或设置里改 tiny/base；开发态用 venv 并装好 `mlx-whisper`；或暂时键盘输入。  
**建议方向**：默认改 macOS 系统听写（对齐 iOS），Whisper 作可选高精度。

相关：`bmahs/agent/stt.py`、`bmahs/desktop/voice.py`、`bmahs/desktop/bridge.py`、`packaging/macos/bmahs.spec`；流水 [问题记录.md](问题记录.md)

---

### 2. 发现层在休眠/切网后仍可能不稳

**现象**：用一段时间、睡眠、切 Wi‑Fi、锁屏省电后设备列表空；以前「扫描不行、重启才行」。

**原因**：运行期 UDP 组播成员资格 / Bonjour·NSD 接收路径失效。详见 [discovery-scan-vs-restart.md](discovery-scan-vs-restart.md)。

**已做**：三端扫描与 `bmahs_discover` 改为 **hard rediscover**（leave+join / 重建 socket + 可选重启 Bonjour + query）。周期 rediscover 也会 rejoin。

**仍可能**：

- 无「网络变化 / 唤醒」立刻硬恢复钩子（桌面发送侧也未按 iface 设 `IP_MULTICAST_IF`）
- 手机 Wi‑Fi 省电仍可能滤组播；局域网 AP 隔离、DHCP 换 IP、ARP 不完整等环境问题
- 用户误以为是「网络拥堵」——重启智能体不改带宽却常立刻好，主因是本机发现状态，不是拥堵

**规避**：点扫描（新逻辑）；仍不行再重启 App；确认同一局域网、关 AP 隔离。

---

### 3. 回合结束自动 release，可能拆掉刚建好的路由/开流

**现象**：`route` / 开流刚成功，过几秒声音没了，或网关 `routes` 变空。

**原因**：`AgentRuntime` 默认 `auto_release` / `autoRelease=true`，本轮结束后 release 本轮占用过的设备。桌面对 UI 镜像有 `keep_occupied`；路由/开流没有同等「保活」。

**规避**：设置里关自动释放（若有）；或由一台客户端长期占用维持转发；不要在音频进行中乱开「新对话」。

（Android 文档同条；桌面同样受影响。）

---

### 4. 单轮最多 8 次工具调用

**现象**：复杂链路（describe → occupy → stream → route …）做到一半结束。

**原因**：`max_rounds` / `maxRounds = 8`。

**规避**：拆成两句；先扫描/ping 让 ops 进目录，少一轮 describe。

---

### 5. 移动端不做画面镜像

**现象**：带屏设备有 `ui`，手机/平板不能像桌面那样看镜像画面。

**原因**：产品范围。移动端仍可生成 `ui` 相关工具名，但不拉二进制 UI 流；`ui`/`stream` URI 也不进模型上下文。

---

### 6. 多客户端不能同时占用同一设备

**现象**：电脑正在管网关/音箱时，手机控制被拒绝（或反之）。

**原因**：BMAHS `occupy` 独占。Android 默认 id 已改为 `bmahs-android`，避免与桌面 `bmahs-ctl` 撞名误判，但**仍不能**两人同时占一台设备。

**规避**：先 release，或重启设备侧租约后再换端。

---

### 7. 改设置会清空跨轮对话记忆（桌面）

**现象**：保存模型/主题等设置后，模型侧 `history` 没了，窗口气泡还在。

**原因**：`rebuild_runtime()` 新建 `AgentRuntime`。见 [context.md](context.md)。

---

### 8. Android：流式 LLM 卡住最长约 120s；确认框无超时

见 [android-known-issues.md](android-known-issues.md)「仍存在」第 2、3 条。桌面流式失败可回退非流式；确认约 60s 未操作视为拒绝。

---

### 9. 手机流式对话易静默中断（PC 少见）— 已缓解

**现象**：手机（尤其简洁语音后立刻发模）偶发空失败或曾误报「未配置模型」；PC 同配置很少出现。

**原因**：App 挂起 / 听写抢音频后立刻开 SSE / 无线休眠；加之 Failover 曾在无 `lastError` 时误用「未配置」文案。流水见 [问题记录.md](问题记录.md)（2026-09-15、2026-09-16）。

**已做**：文案修正；iOS / Android **0.1.5** 起增加听写后延迟、可恢复错误重试 1 次、前台门禁与 `llm_round` 日志。

**仍可能**：锁屏、切后台、弱网时失败——应看到「被中断 / 没有返回内容 / 回前台」等明确提示，而不是「未配置模型」。

**规避**：保持 App 在前台完成一轮回复；失败后再说一次即可。

---

## 已修复

### 会话期间同设备控制并发竞态 — 桌面

**现象**：对话进行中手动点设备栏，或后台在线检查与 `bmahs_script` 同时打同一台设备时，偶发：

- `readuntil() called while another coroutine is already waiting for incoming data`
- `connect failed: 0 bytes read on a total of undefined expected bytes`

**产品结论**：PC **允许**会话期间操作设备（右键 ops / 镜像 / 音量）。不要做成「只有模型说话时才能控」。收紧点是同一设备同一时刻只走一条控制路径。

**原因**：`DeviceSession.call` 持锁读回包时，在线检查曾无锁 `close` + `connect`，拆掉正在读的套接字，或两条协程同时 `readuntil`。

**修复**：`connect` / `call` / `close` / `probe_hello` 共用同一把锁；扫描与后台 ping 改走 `probe_hello`。对话进行中仍可调音量、右键执行 ops、开镜像；同一设备的控制排队，不并行抢读。切换对话、新开对话仍要等本轮结束。需重启桌面端。

相关：`bmahs/control.py`、`bmahs/desktop/session.py`；删除/刷新见 [known-devices.md](known-devices.md) §6–7。

---

### 扫描只发 query、重启才能发现 — 三端 hard rediscover

扫描与工具发现改为 rejoin/重建 + 可选重启 Bonjour + query。详见 [discovery-scan-vs-restart.md](discovery-scan-vs-restart.md)。

---

### 折叠工具行一点就跳到对话末尾 — 桌面

**现象**：点展开/收起工具详情，视口滚到最底部，看不清当前条。

**原因**：`ChatView._toggle_tool` → `_redraw()` 末尾固定 `_stick()`。

**修复**：展开/收起时保留滚动位置（`_redraw(stick=False)`）。`bmahs/desktop/window.py`。

---

### 镜像点击往下错位 — 桌面

映射用了帧头高度而非 JPEG 实高。详见 [mirror-tap-offset.md](mirror-tap-offset.md)。

---

### iOS 改了默认模型仍显示旧 Ollama

**原因**：UserDefaults 已持久化旧配置，改代码默认值不覆盖。

**修复**：一次性迁移：识别旧版 `:11434` + `ollama` 库存配置 → 换成 GLM 默认。`ios/.../Settings.swift`。

---

### iOS / 协议侧：JSON 数字被当成 Bool

**现象**：UDP announce 解析失败等（`v:1` 被桥成 true）。

**修复**：`JSONValue` 先处理 `NSNumber`，再处理 `Bool`。

---

### 有模型配置仍报「未配置模型。请在设置中添加模型」— 三端

**现象**：iOS（及其他端）设置里已有模型名、顶栏也显示模型，对话却经常弹出「未配置模型。请在设置中添加模型」。

**原因**：`FailoverLlmClient` 在所有配置都试完且 **未留下 `lastError`** 时，用这句当兜底文案。常见触发并非真缺配置，而是：

- URLSession / 网络请求被静默取消（切后台、锁屏、听写抢音频后立刻发请求等），取消路径不 yield error
- HTTP 200 但 SSE 空流 / 无有效内容（桌面 Python 已报「没有返回内容」，移动端原先没有）

两条文案本意不同：「填写模型名」= `model` 为空；「添加模型」= failover 兜底（易误导）。

**修复**：有模型名时改为「没有返回内容」/「模型调用失败，请稍后重试」/「请求被中断，请重试」；仅在确实没有可用 `model` 时才提示去设置添加。  
`ios/.../LlmClient.swift`、`android/.../LlmClient.kt`、`bmahs/agent/llm.py`。

**已缓解（手机，iOS / Android 0.1.5）**：听写结束后约 250ms 再发模；可恢复错误（中断/空流/短暂网络/5xx）自动重试 1 次；App 不在前台时不发起请求并提示回前台。无线挂起与切后台仍可能导致失败，但应看到明确文案而非「未配置」。

---

### Android：相对 PC 的 occupy / route / token / agent id 等问题

见 [android-known-issues.md](android-known-issues.md)「已修复」（约 1.4～1.6）：扫描后 hello ping、occupy ttl/重试、默认 `bmahs-android`、`route` 跳过 token 必填误杀、工具行可折叠详情等。

---

## 环境 / 产品边界（常被当成 Agent bug）

| 现象 | 说明 |
| --- | --- |
| 局域网休眠后手机 ARP 不完整、网关 TCP 超时 | 路由/Wi‑Fi/DHCP 问题，不是协议字段写错 |
| Mac IP 变更后旧 control 地址失效 | 设备 TXT/`ip` 过期；Bonjour resolved 优先已缓解一部分 |
| 「网络拥堵导致找不到设备」 | 多数情况下不成立；见发现文档 |
| 工具名带设备 id | 设计如此：`bmahs_op__{id}__{action}` 动态 schema，执行是固定调度。见 [device-tools.md](device-tools.md) |

---

## 相关文档

| 文档 | 内容 |
| --- | --- |
| [问题记录.md](问题记录.md) | 按用户要求追加的问题流水 |
| [android-known-issues.md](android-known-issues.md) | Android 真机对照 PC |
| [discovery-scan-vs-restart.md](discovery-scan-vs-restart.md) | 扫描 vs 重启发现 |
| [known-devices.md](known-devices.md) | 桌面 known-devices 记忆库与不可连清除规则 |
| [mirror-tap-offset.md](mirror-tap-offset.md) | 镜像 tap 错位 |
| [context.md](context.md) | 模型上下文与 history |
| [device-tools.md](device-tools.md) | 设备工具如何生成与执行 |

---

## 维护说明

日常会话问题：用户要求记录时写入 [问题记录.md](问题记录.md)。  
稳定复现的长期项：再整理进本文（现象 → 原因 → 规避 → 状态 → 相关路径）。  
能单独成篇的深挖放到独立 md，并在本文件加一条索引。
