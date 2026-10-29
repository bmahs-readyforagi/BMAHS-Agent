# 设备状态展示设计（草案 v0.1，待评审）

状态：**待评审**。评审通过前不改代码。

## 1. 需求与范围理解

在 App 的**设备列表行**上展示运行状态：

1. **音箱类**（`speaker` 及变体）：是否有音源在出声——用一个**动态波形**指示
2. **音源设备**（`localmusic` / `qqmusicstream` / `player` 等）：播放状态——当前曲目、播放/暂停、循环模式等

> 解读确认：「在设备上显示」理解为 **App 设备列表 UI 上的展示**（音箱/音源硬件本身无屏，无法在其上显示）。如理解有偏差请在评审时指出。

范围：桌面（主）+ Android + iOS 三端对齐；数据面（轮询/解析）三端同规则，UI 各端自绘。

## 2. 数据来源分析（决定方案的硬约束）

| 信号 | 来源 | 说明 |
| --- | --- | --- |
| `busy` | announce / hello / `event` 通知 | **协议有**。「音箱有活动流」的最佳代理信号（§release 语义：活动流影响 `busy`）。无音源细节 |
| `event` 通知 | JSON-RPC 推送（设备声明才发） | 状态变化推送（含 `busy`/`holder`）；协议明言**不得依赖它保正确性**，只作刷新触发 |
| `status` op | 控制通道轮询 | 只读（在 `READONLY_ACTIONS`，**无需 occupy**）；厂商方法，返回体不统一 |
| `nowplaying` op | 控制通道轮询 | 音乐源设备声明（如 `bmahs-localmusic-01`）；**不在** READONLY 集合，严格设备可能要求 occupy——轮询需容忍失败 |
| 真实音量/波形幅度 | **协议没有** | 任何字段都不携带音频振幅 |

**结论**：
- 「音箱是否有音源」= `busy=true`（主信号）+ `status` op 交叉验证（声明时）
- 「音源播放状态」= 轮询 `nowplaying` / `status`（只读、无占用）
- **波形只能是装饰性动画**（有/无音源驱动动与不动），不是真实振幅——这是协议决定的，评审确认见 §11-Q2

## 3. 总体设计

```
 announce(event/hello) ──busy 变化──┐
                                    ├─▶ Device.audio_active / Device.nowplaying ─▶ 设备行 UI
 状态轮询器（5s/15s 自适应）─────────┘        （新字段，行键作用域）        （原地更新，不整列表重绘）
```

### 3.1 状态模型（三端 `Device` 新增）

```
audio_active: bool          # 音箱：是否有活动流（busy 或 status 交叉确认）
nowplaying: dict | null     # 音源：解析后的播放状态（见 §5）
status_stale: bool          # 轮询连续失败 → 数据标记陈旧（UI 置灰）
```

- 数据挂在 Device 对象上（行键作用域，孪生行各自独立——复用 v0.1.6 行键）
- 行键路由、twin 行为与现有规则完全一致

### 3.2 状态轮询器

**候选筛选**（每轮重新计算）：
- 在线 + 有 control 端点 + 未 stale
- 声明了 `status` 或 `nowplaying`（或别名 `now_playing`）任一 op
- 音箱类：声明 `status` 时纳入（交叉验证 busy）；无 `status` 则纯靠 announce 的 busy，不轮询

**频率（自适应）**：
- `nowplaying` 有 `position` 且播放中 → **5s**（刷新进度）
- 播放中无进度 / 暂停 → **15s**
- 停止且 3 轮无变化 → **60s** 低频保活
- 离线 / 无 control / stale → 停轮，保留最后值并置 `status_stale`
- 同批设备加 ±20% 抖动，避免整点齐射

**调用规则**：
- 优先 `status`（READONLY，确定无 occupy）
- 仅 `nowplaying` 声明时：先按只读直调；若设备返回权限/占用错误 → 该设备拉黑（本会话不再轮询），日志记录
- 复用 SessionPool 既有会话（懒连接；会话生命周期规则不变）
- 超时 3s；单轮失败不清空旧值（置 `status_stale` 计数，连续 3 次才标记）

**负载**：每台音乐设备每 5–60s 一条小 JSON-RPC（<500B），对网关/设备可忽略；设备台数上限即目录规模（实践 <20）。

### 3.3 事件触发刷新

`event` 通知（busy/holder 变化）与 announce 到达时立即触发一次即时轮询（不等周期）——降低曲目切换的显示延迟（典型 <2s）。

## 4. 解析规则（宽松，别名归一）

`nowplaying` / `status` 返回体厂商不一，按**别名表**取第一个命中字段：

| 语义 | 别名 | 类型 |
| --- | --- | --- |
| 曲目 | `title` / `track` / `song` / `name` | str |
| 艺术家 | `artist` / `artist_name` / `by` | str |
| 状态 | `state` / `status`（`playing`/`paused`/`stopped`/`idle`）/ `playing`(bool) | 归一为 playing/paused/stopped |
| 循环 | `repeat` / `repeat_mode`（`off`/`none`/`all`/`one`） | 归一 |
| 随机 | `shuffle`（bool 或 `on`/`off`） | bool |
| 进度 | `position` / `progress` / `elapsed` + `duration` | float 秒（都有才显示） |

- 全部取不到 → `nowplaying = null`（行上不显示状态区，不报错）
- 未知字段一律忽略；解析永不抛异常

## 5. UI 设计

### 5.1 音箱行：动态波形

- 位置：行内图标右侧 / 名称行尾（桌面放 meta 行，移动放名称行尾），尺寸约 80×18
- 形态：12 根竖条均衡器
  - **有声源**（`audio_active=true`）：条高按随机游走 + 正弦混合动画（10fps），峰值 100%，主色调
  - **无声源**：全部压到 2px 基线，灰色
  - `status_stale`：静止 + 置灰 + 提示「状态未知」
- 实现：
  - 桌面：`WaveformWidget(QWidget)` 自绘 + QTimer(100ms)
  - Android：Compose `Canvas` + `rememberInfiniteTransition`（暂停时用静态绘制）
  - iOS：SwiftUI `TimelineView(.animation)` + `Canvas`
- 动画只在该行可见时运行（离屏停表，省电）

### 5.2 音源行：播放状态

- 有 `nowplaying` 时行尾/第二行显示：
  `♪ {title} — {artist}`（截断 60 字符）＋ 状态图标：▶ / ⏸ / ■、🔁(all) / 🔂(one)、⤨(shuffle)
  有进度时：`mm:ss / mm:ss`
- `status_stale`：内容置灰 + 图标 ⏱
- 无数据：不显示状态区（行高不变，避免列表抖动）

### 5.3 状态矩阵

| audio_active / nowplaying.state | 波形 | 状态区 |
| --- | --- | --- |
| 有声源 | 动画 | —（音箱无曲目概念，仅波形） |
| 无声源 | 基线灰 | — |
| playing | — | 曲目 + ▶ + 循环/随机（+进度） |
| paused | — | 曲目 + ⏸ |
| stopped / 无数据 | — | 隐藏（stale 时灰显旧值） |

### 5.4 刷新策略（UI 层）

- 状态字段变化 → **原地更新该行**（文本/重绘），不重建 DeviceRow（保持 v0.1.6 行键身份与展开/音量状态）
- 设备列表增删才走既有 `_render_devices` 全量路径

## 6. 改动落点（预估，评审后实施）

| 端 | 文件 | 改动 |
| --- | --- | --- |
| 桌面 | `bmahs/device.py` | `audio_active` / `nowplaying` / `status_stale` 字段（public_dict 透出） |
| 桌面 | `bmahs/agent/status_poller.py`（新增） | 候选筛选 + 自适应周期 + 别名解析（纯函数，可单测） |
| 桌面 | `bmahs/desktop/session.py` / `bridge.py` | 挂轮询器、event 触发即时刷新、变更推 UI |
| 桌面 | `bmahs/desktop/window.py` | `WaveformWidget`、音源状态区、原地刷新 |
| Android | `protocol/Device.kt` + `agent/StatusPoller.kt`（新增）+ `Tools.kt` 复用 READONLY 判定 | 同规则 |
| Android | `ui/ChatScreen.kt` | 波形 Canvas + 状态区 |
| iOS | `Device.swift` + `StatusPoller.swift`（新增） | 同规则 |
| iOS | `ChatView.swift` | TimelineView 波形 + 状态区 |

三端解析别名表与归一规则**逐字一致**（各自单测断言同一组 fixture）。

## 7. 测试计划

- **单元（三端同 fixture）**：别名解析（命中/缺失/类型错/中文曲名/长文本截断）、候选筛选（离线/无 control/未声明 op/已拉黑）、自适应周期状态机、stale 计数
- **集成（桌面）**：起仿真音源设备（见 Q5），断言轮询写入 `nowplaying`、busy 翻转触发即时刷新
- **UI**：波形动效/状态区走真机/本机目检（动画不做自动断言）
- **回归**：既有 117/35/31 用例全绿；孪生行状态互不串扰

## 8. 边界与风险

| 场景 | 处理 |
| --- | --- |
| `nowplaying` 要求 occupy（严格设备） | 首次失败即拉黑本会话，不影响 `status` 通道与 announce 信号 |
| 返回体完全不同（无别名命中） | `nowplaying=null`，UI 无状态区，日志 debug 留样 |
| 设备高频切歌 | 5s 周期 + event 即时刷新，显示延迟 ≤2s，可接受 |
| 轮询与模型操作抢会话 | 共用 SessionPool 会话（串行锁现状不变）；只读 op 不占用，不打断模型回合 |
| 行滚动/离屏 | 动画停表；轮询继续（数据与 UI 解耦） |
| 孪生行（同 id 双 control） | 状态按行键独立，互不串扰 |

## 9. 验收标准

1. 音箱接到音源后 ≤2s 波形开始动画；拆流后 ≤2s 回落基线
2. 音源播放时行内显示曲目/艺术家/▶/循环/随机；暂停、切歌、改循环 ≤15s 内更新（切歌有 event 时 ≤2s）
3. 设备离线：状态区灰显「状态未知」，不消失不报错；恢复后自动刷新
4. 无 `nowplaying`/`status` 的设备：行外观与现状一致（零回归）
5. 三端展示信息一致（同一 fixture 数据下）

## 10. 排期建议

| 阶段 | 内容 | 预估 |
| --- | --- | --- |
| 1 | 桌面：状态模型 + StatusPoller + 解析单测 | 0.5–1 天 |
| 2 | 桌面：WaveformWidget + 音源状态区 + session 接入 | 0.5–1 天 |
| 3 | Android / iOS 对齐（各） | 0.5–1 天 |
| 4 | 集成验证（localmusic 真机 + 仿真）+ 回归 | 0.5 天 |

## 11. 待评审确认的开放问题

1. **范围**：三端都做，还是先桌面？（建议三端同批，数据面一次对齐）
2. **波形定性**：协议无振幅数据，波形为**装饰性动画**（有声源=动，无=静止），是否接受？（真实振幅需协议扩展 `level` 字段，属设备侧工作，不在本期）
3. **「音箱有音源」判据**：`busy=true` 是否在你的真机上可靠反映活动流？（如不可靠，需设备侧在 announce 补字段——请给出实际设备行为）
4. 音源状态是否也进**简洁对讲机模式**的列表？（建议不进，保持简洁）
5. 仓内 `bmahs/sim.py` 目前无音源仿真（localmusic 仿真在你另一套环境）。是否本期在 sim 里加一个最小音源设备（声明 `nowplaying`/`status`）供 E2E 测试？（建议：是）
6. 轮询周期 5s/15s/60s 是否接受？（对设备侧的负载约束，如需更保守可调）
