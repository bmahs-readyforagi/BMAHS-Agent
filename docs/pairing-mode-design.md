# 配网模式网络分流设计（草案 v0.1，待评审）

状态：**待评审**。评审通过前不改代码。

## 1. 背景与问题

网关出厂/配网时开放一个**无互联网的 Wi-Fi 热点**，手机连入该热点完成配网（发现网关、执行配网操作、把家庭 Wi-Fi 参数交给网关）。此时：

- BMAHS 本地通信（UDP 组播发现、TCP 控制）只能走热点 Wi-Fi ✓
- 模型服务（大模型 API、云 ASR，均为 `open.bigmodel.cn` 等公网域名）从热点不可达 ✗

结果：配网窗口内智能体「有手没嘴」——能发现、能控制网关，但语音/对话全部失败，配网引导体验断裂。

**需求**：手机处于配网热点时，本地通信流量走 Wi-Fi，模型流量走蜂窝（5G）。

**范围**：手机 App（Android 为主，全量支持；iOS 受平台限制，见 §3.2，先做降级基线）。桌面版暂不涉及（桌面通常有线/家庭网）。

## 2. 流量清单与目标路由

| 流量 | 协议/端点 | 常规路由 | 配网模式目标路由 |
| --- | --- | --- | --- |
| UDP 组播发现 | 239.255.42.42:5354 | 默认网络 | **Wi-Fi（显式绑定）** |
| Bonjour 补充发现 | mDNS `_bmahs._tcp` | 默认网络 | Wi-Fi 尽力；NSD 无绑定 API，配网期间可能失效（UDP 通道为主，可接受） |
| BMAHS 控制连接 | TCP `:9540–9580` | 默认网络 | **Wi-Fi（显式绑定）** |
| known-devices seed 探测 | TCP | 默认网络 | Wi-Fi（与控制同路） |
| 模型 API（chat_stream / tools） | HTTPS | 默认网络 | **蜂窝（显式绑定，双保险）** |
| 云 ASR（OnlineAsr，可选） | HTTPS/WSS | 默认网络 | 蜂窝（与模型同路） |
| 本地唤醒 / 本地 STT（Vosk 等） | 无网络 | — | 不受影响 |

原则：**本地流量显式绑 Wi-Fi，公网流量显式绑蜂窝**，不依赖系统默认路由的行为（OEM ROM 差异、验证时延都会影响默认路由）。

## 3. 平台可行性

### 3.1 Android：可行，全量实现（P0）

系统模型：Android 允许应用同时持有多个 `Network` 并把不同 socket 绑到不同网络。

1. **拿到「无互联网 Wi-Fi」网络对象**：
   ```
   cm.requestNetwork(
       NetworkRequest.Builder().addTransportType(TRANSPORT_WIFI).build(),
       pairingCallback)   // 不要求 INTERNET capability
   ```
   `onAvailable(network)` 中检查
   `network.capabilities.hasCapability(NET_CAPABILITY_VALIDATED)`：
   - `false` ⇒ 系统判定该 Wi-Fi 无互联网 ⇒ 即配网热点候选
   - `true` ⇒ 有互联网的 Wi-Fi（不进入配网分流）
2. **本地 socket 绑定 Wi-Fi**（均 API 23+，App minSdk 已满足）：
   - UDP：`DatagramSocket.bind(network, address)`
   - TCP：`NetworkUtils.connect(network, InetSocketAddress, timeoutMs)`
   - 组播 `joinGroup(group, networkInterface)` 与现有 `MulticastLock` 逻辑不变
3. **模型流量绑定蜂窝**：`requestNetwork(TRANSPORT_CELLULAR)` 得到 `llmNetwork`，OkHttp 通过自定义 `SocketFactory`（预绑定 `llmNetwork` 的 socket）走蜂窝。
   - 备选（POC 失败时）：不显式绑蜂窝，依赖系统智能网络切换（Wi-Fi 判无互联网后默认路由自动落到蜂窝）。显式绑定更稳，推荐首选；备选保留作降级。
4. **已知限制**：
   - NSD（Bonjour）无公开网络绑定 API ⇒ 配网期间 Bonjour 发现可能走蜂窝而失效。可接受：UDP 组播是主发现通道，且配网场景下设备本来就少。
   - 「无互联网」判定基于系统网络验证，通常数秒内出结果；个别 ROM 有延迟 ⇒ 配网模式必须提供**手动开关**兜底。

### 3.2 iOS：平台限制，分两阶段

iOS 同一时刻只有一条活动数据路径（连 Wi-Fi 则全部流量走 Wi-Fi），**没有公开的按连接指定接口** API（URLSession / Network.framework 均未暴露）。

- **阶段 1（P0，保证基线）——感知 + 降级**：
  - `NWPathMonitor` 跟踪活动路径；对模型服务做一次轻量可达性探测（HEAD 请求，3–5s 超时，间隔 ≥ 15s），确认「Wi-Fi 无模型」
  - 识别配网场景后顶部横幅：「当前网络无法访问模型服务。配网操作可用，语音/对话暂不可用。」
  - 配网模式下延长设备行 stale 超时（至 900s 量级），避免列表抖动
  - 控制、发现、设备列表体验完整；模型不可用并明确提示
- **阶段 2（P1，POC 验证）——完整分流**：
  - 验证 `com.apple.developer.networking.multiconnectivity`（Multi-Connectivity Travel，MCTravel）entitlement：
    - 需要新的 App ID 声明（iOS/App/BMAHSAgent.entitlements 扩展）
    - POC 验证点：连接热点 Wi-Fi 期间，新建 HTTPS 连接能否保持在蜂窝上
    - 语义符合 ⇒ 与 Android 对齐的完整体验；不符合/不可申请 ⇒ 维持阶段 1

## 4. 模式状态机

```
NORMAL ──(A 自动提示确认 / B 手动开)──▶ PAIRING
PAIRING ──(C Wi-Fi 恢复互联网 / D 手动关 / E Wi-Fi 断开)──▶ NORMAL
```

- **A 自动检测**：Wi-Fi 已连接 + 无 `NET_CAPABILITY_VALIDATED` + UDP 通道正在收到 BMAHS announce ⇒ 弹提示「检测到配网网络，是否进入配网模式？」（**提示而非自动进入**，防误伤无互联网的普通 Wi-Fi）
- **B 手动**：设置页开关「配网模式（Wi-Fi 本地 + 5G 模型）」
- 状态字段（Android）：`pairingMode: Boolean`、`lanNetwork: Network?`、`llmNetwork: Network?`
- 退出时：解除 requestNetwork、socket 重连默认网络、LLM 客户端切回默认

## 5. Android 改动落点（预估，评审后实施）

| 文件 | 改动 |
| --- | --- |
| `net/PairingNetwork.kt`（新增） | requestNetwork / NetworkCallback / 暴露 lanNetwork、llmNetwork；状态事件回调 |
| `net/Discovery.kt` | socket 创建后若 `pairingMode` 则 `bind(lanNetwork)`；其余不变 |
| `net/Control.kt` | DeviceSession 建连：配网模式走 `NetworkUtils.connect(lanNetwork, …)` |
| `agent/LlmClient.kt` | 配网模式 OkHttpClient 用绑定蜂窝的 SocketFactory（POC 验证点） |
| `voice/OnlineAsrClient.kt` | 与模型同路（蜂窝） |
| `ui/SettingsScreen.kt` + `ui/MainViewModel.kt` | 开关、横幅、自动检测提示 |

测试：单元（路由选择、绑定失败回退、状态机迁移）+ 真机（真实无互联网热点 + 5G）。

## 6. iOS 改动落点

| 文件 | 改动 |
| --- | --- |
| `BMAHSCore/NetworkMonitor.swift`（新增） | NWPathMonitor + 模型可达性探测 + 配网状态 |
| `App/ChatView.swift` / `SettingsView.swift` | 横幅、开关 |
| `App/AppVersion` 无关 | — |
| 阶段 2 | `BMAHSAgent.entitlements` 增加 multiconnectivity（待 POC 结论） |

## 7. UX 设计

- 设置页：开关 + 说明文案（「适用于网关配网热点：本地设备走 Wi-Fi，模型走蜂窝数据」）
- 顶栏角标：配网模式下显示「配网」徽标；副状态区分「模型✓/模型✗」（可达性探测结果）
- 自动检测弹窗：一次性确认，拒绝后本次不再弹（会话级记忆）
- 模型不可用错误文案统一：「当前网络无法访问模型服务。配网操作仍可执行；如需对话，请让设备接入互联网或（Android）确认蜂窝数据可用。」

## 8. 边界与风险

| 场景 | 处理 |
| --- | --- |
| 热点有互联网但封锁模型域名 | 可达性探测针对**模型服务**而非泛互联网 ⇒ 仍会提示；Android 显式绑蜂窝直接解决 |
| 蜂窝关闭/无数据 | 配网模式内模型不可用、控制可用，按 §7 文案降级 |
| 热点有 captive portal（验证通过但实际不通） | 模型探测兜底；手动开关兜底 |
| 双热点（网关热点 + 其他无互联网 Wi-Fi） | 以手动确认为主，自动检测只提示 |
| 省电 | 可达性探测间隔 ≥ 15s；不持续 ping |
| 绑定失败（socket bind 异常） | 回退默认路由 + 日志，不阻塞功能 |
| OEM ROM 网络切换差异 | 双显式绑定（本地→Wi-Fi、模型→蜂窝）规避对默认路由的依赖 |

## 9. 验收标准

**Android（P0）**
1. 手机连入无互联网配网热点：设备列表正常、控制/占用正常
2. 同场景下与大模型对话走 5G 正常（含流式、工具调用）
3. 关闭蜂窝：模型不可用，文案正确，控制仍正常
4. 网关配网完成、Wi-Fi 获得互联网后：自动/手动退出配网模式，全部流量回默认
5. 无互联网但非配网 Wi-Fi：只提示不自动进入；手动可进

**iOS（P0 基线）**
1. 横幅/角标/文案正确出现与消失
2. 配网期间设备列表稳定（stale 延长）、控制正常
3. 模型不可用提示正确

**iOS（P1，若 MCTravel POC 通过）**
- 与 Android 1–4 对齐

## 10. 实施排期建议

| 阶段 | 内容 | 预估 |
| --- | --- | --- |
| 1 | Android P0：PairingNetwork + Discovery/Control 绑定 + LLM/ASR 蜂窝路由 + UI | 1–2 天 |
| 2 | iOS P0 基线：感知 + 横幅 + stale 延长 | 0.5 天 |
| 3 | iOS P1：MCTravel POC（需 App ID 变更） | 1–2 天（含申请等待） |
| 4 | 真机回归 + 更新 `docs/known-issues.md` / README | 0.5 天 |

## 11. 待评审确认的开放问题

1. **模型流量是否显式绑蜂窝**（双保险）？推荐：是。
2. **自动检测采用「提示确认」**而非自动进入，是否认可？
3. **云 ASR 配网期间是否随模型走蜂窝**？推荐：是。
4. **iOS MCTravel entitlement 是否现在申请**（需改 App ID，可能影响现网证书）？
5. 桌面版是否需要同款能力（当前判断：不需要，评审确认）？
