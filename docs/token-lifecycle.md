# Occupy Token 生命周期与持久化

设计文档：说明控制面占用令牌（`occupy` 返回的 `token`）在协议层与三端智能体中的创建、注入、续期、失效与落盘策略，以及可选演进方案。

协议权威定义见 `BMAHS.md` §4.6。实现主要在：

| 端 | 会话 / 注入 | 持久化 |
| --- | --- | --- |
| 桌面 Python | `bmahs/control.py`、`bmahs/agent/tools.py`、`bmahs/desktop/session.py` | `bmahs/token_store.py` → `~/.bmahs-agent/occupy-tokens.json` |
| Android | `net/Control.kt`、`agent/Tools.kt` | `data/TokenStore.kt` → SharedPreferences `bmahs_occupy_tokens` |
| iOS | `Control.swift`、`Tools.swift` | `TokenStore.swift` → UserDefaults（前缀 `bmahs.occupy.`） |

与「什么进模型上下文」的关系见 `docs/context.md` §5。与设备工具调度的关系见 `docs/device-tools.md`。

---

## 1. 协议语义（摘要）

- 设备在**本机内存**维护占用状态；`occupy` 签发 `token`；受管控制与 `release` 须带同一 `token` + `agent`。
- 默认租约 **60 秒**；请求 `ttl` 合法范围 **10–9999**；**`9999` = 无限期**（`until=0`），不按时间自动到期。
- 有限租约下，占用方后续**带 token** 的命令刷新 `until`。
- **TCP 断开 ≠ release**；进程退出未 `release` 时，有限租约仍可等到期自愈。
- 本地丢失 token 且租约为无限期时，其它智能体一直收到 `occupied`；本版无管理员强拆，恢复办法是**重启该 BMAHS 设备**。

智能体侧常量（`bmahs/protocol.py` 等）：

- `DEFAULT_LEASE_SEC = 60`
- `LEASE_UNLIMITED = 9999`

---

## 2. 生命周期总览

```
occupy(ttl=60) ──reply.token──► 内存 DeviceSession + TokenStore
       │
       ▼
非只读 call ──payload.token──► 设备刷新 until（有限租约）
       │
       ├─ release 成功 ──────────► 清内存 + Store
       ├─ unauthorized（本请求带了 token）► 清本地
       ├─ TCP disconnect / close ─► 保留 Store（可重连再 release）
       ├─ 租约到期（设备侧）──────► 旧 token 作废；下次带旧 token → unauthorized → 清本地
       ├─ 设备离开 catalog ──────► 桌面 wipe_token；移动端 drop + release
       └─ 进程退出 / auto_release ► release_all / release_turn
```

原则：

1. **token 不得进模型、不得当工具参数由模型填写**（运行时注入；日志/工具结果走 `strip_secret`）。
2. **默认有限期占用**，避免「丢 token + 无限期」永久占死。
3. **落盘是为了进程死后仍能 `release`**，不是为了跨设备共享令牌。

---

## 3. 创建与内存持有

### 3.1 签发

| 端 | 入口 | 内存字段 |
| --- | --- | --- |
| Python | `DeviceSession.occupy()` | `DeviceSession._token` |
| Android | `DeviceSession.occupy()` | `DeviceSession.token` |
| iOS | `DeviceSession.occupy()` | `DeviceSession.token` |

三端共性：

1. **显式携带 `ttl`**（默认 60）。注释说明：真实设备若省略 `ttl`，常见默认是 `9999`（无限期）。
2. 超时约 **30s**；传输错误重试；同 holder 的 `unauthorized` 重试（occupy 成功但响应丢失时的自愈）。
3. 任意**非只读**应答若含字符串 `token`，经 `_remember_token` / `rememberToken` 写入内存并落盘。

工具层在非只读业务动作前自动 occupy（`ToolRuntime._call` / 移动端 `Tools.call`）。桌面 UI 镜像路径也会 `session.occupy()`。

设备侧（模拟灯等）签发示例：`secrets.token_hex(8)`。

### 3.2 会话池

构造 `DeviceSession` 时从 TokenStore **预加载**该 `(agentId, deviceId)` 的 token，使重启后仍可带旧令牌尝试控制或 `release`。

---

## 4. 持久化（现状）

| | 桌面 | Android | iOS |
| --- | --- | --- | --- |
| 介质 | JSON 文件（tempfile + `os.replace` 原子写） | SharedPreferences | UserDefaults |
| 路径 / 名 | `~/.bmahs-agent/occupy-tokens.json` | `bmahs_occupy_tokens` | 键前缀 `bmahs.occupy.` |
| 结构 | `{ agentId: { deviceId: token } }` | `agentId::deviceId` → string | `bmahs.occupy.{agentId}::{deviceId}` |
| 写入时机 | `_remember_token` | `rememberToken` | 同左 |
| 读取时机 | 会话构造、`reload_token`、`release` 前 | 同左 | 同左 |
| 元数据 | **无**（仅裸 token 字符串） | 无 | 无 |

写入触发包括：occupy / 控制回包带新 token、成功 release 清令牌、带 token 的请求收到 `unauthorized` 时清令牌等。

回归：`tests/test_control.py::test_token_survives_close_and_reload`（关 TCP 后 token 仍在，可再 release）。

---

## 5. 注入到请求

### 5.1 控制 TCP

`call()`：本地有 token 且动作不在 `READONLY_ACTIONS`（如 `describe` / `info` / `who` / `register` / `hello`）时，写入 `payload["token"]`。

模型传入的 `token` / `agent` 属于运行时字段，工具校验与 schema 会跳过；由会话注入真实值。

### 5.2 路由网关 `device_token`（移动端）

Android / iOS 在 `route` 的 source/sink 缺少 `stream`+`stream_token` 时，occupy 后注入 `device_token`、`control`、`agent`，供网关代开流。

**桌面 Python 工具层当前无对等的 `enrichRoute`**，与移动端不对齐（见 `docs/android-known-issues.md` 1.5）。

### 5.3 UI 流

桌面镜像用 `occupy_token` 建立 UI 二进制流鉴权（非 JSON 控制字段同名复用语义）。

### 5.4 保密边界

- `strip_secret` / `stripForLlm` / `public_for_log` 默认去掉 `token`。
- 系统提示禁止模型编造或复述 token。
- 桌面调试开关 `SHOW_TOKEN_IN_CHAT`（默认关）仅用于本机排障。

---

## 6. 续期（Refresh）

| 机制 | 行为 |
| --- | --- |
| 协议 | 有限租约下，带 token 的控制命令刷新 `until` |
| Agent 通用 | **无**独立 lease timer；依赖后续 `call` 被动续期 |
| 桌面 UI 镜像 | `_lease_keepalive`：约每 **30s** 发 `screenshot`；本地无 token 则停止 |
| 再 occupy | 同 holder：设备可刷新租约并返回同一 token（sim 与协议自愈路径） |

Android / iOS：**无**镜像 keepalive。长静默任务依赖回合内调用频率，或默认 60s + `autoRelease`。

---

## 7. 失效路径对比

| 事件 | 桌面 Python | Android / iOS |
| --- | --- | --- |
| 成功 `release` | 清内存 + Store | 清内存 + Store |
| **`release` 失败 / 异常** | **保留**本地 token（可重试） | **`finally` / `defer` 仍清本地** |
| `unauthorized`（请求已带 token） | 清本地 | 清本地 |
| `occupied`（他人占用） | 工具层返回；不清自己 Store 中无关条目 | 同 |
| TCP `close` / 断线 | **保留** token | **保留** |
| 回合结束 `auto_release` | `release_turn`；`keep_occupied` 可跳过（镜像） | `releaseTurn`，无 keep |
| 设备离开 catalog | `drop(..., wipe_token=True)` | `drop` → release（失败时亦可能已清 Store） |
| 应用退出 | `release_all`；未成功释放则磁盘可能残留 → 下次启动可再 release | `releaseAll`；失败时本地往往已空 |
| 设备租约到期 | 旧 token 作废；unauthorized → 清本地 | 同 |
| 无 token 但 holder=自己 | 工具 `release` 前可 **reclaim occupy** | 主要靠 occupy 同 holder 重试；无完整 reclaim 分支 |

**平台裂口**：移动端「release 无论成败都清 Store」与持久化目标（死后仍能 release）冲突；在设备仍为 `managed`（尤其曾是 9999）时，会把「可恢复」变成「须重启设备」。

---

## 8. 与永久租约（9999）的关系

- **唯一能建立永久占用的操作**：`occupy` 且 `ttl=9999`（回包 `lease_security=9999`，`until=0`）。
- 三端智能体 **默认 `ttl=60`**，不主动申请 9999；系统提示只说明「显式 9999 不会自动到期」，不要求使用。
- 仓库内显式请求 9999 的代码路径：协议测试（`tests/test_protocol.py`）；模拟设备**接受**客户端传入的 9999。
- LLM 若绕过运行时、直接对设备发 `occupy`+`ttl=9999`，仍可锁死（schema 允许到 9999）。
- 错误文案（三端 Tools）：`lease==9999` 或 `until==0` 时明确提示须重启设备。

历史笔记见 `.workbuddy/memory/2026-09-09.md`（默认租约曾误为 9999、occupy 响应超时丢本地 token 等，已改为默认 60 + 强制带 ttl + 同 holder 重试）。

---

## 9. 已知问题与文档债

| 项 | 说明 |
| --- | --- |
| 移动端 release 清令牌过激 | 见 §7 |
| 无通用 keepalive | 镜像外长任务可能掉 60s 租约 |
| 桌面缺 `device_token` 注入 | 与 Android 1.5 / iOS 不对齐 |
| Store 无 TTL 元数据 | 无法本地区分「已过期」与「无限期」 |
| `docs/context.md` 旧述 | 曾写 token「不落盘」；以本文为准 |
| `auto_release` 拆路由 | 见 `docs/known-issues.md`；桌面仅镜像有 `keep_occupied` |

---

## 10. 持久化设计选项（未实现，供决策）

| 方案 | 做法 | 优点 | 代价 |
| --- | --- | --- | --- |
| **A. 维持现状** | 内存 + 本地 Store，默认 ttl=60 | 已落地；对齐 §4.6 有限租约 | 清令牌策略不一致；无元数据 |
| **B. 对齐清理语义（优先）** | 移动端改为与桌面一致：**仅 release ok / unauthorized 才清 Store** | 失败可重试；降低占死 | 过期残留依赖 unauthorized 清理（已有） |
| **C. 结构化 Store** | 存 `{token, until, lease, holder, saved_at}` | 启动可跳过明显过期；可提示无限期 | 三端格式迁移；until 以设备为准可能漂移 |
| **D. 约束 9999** | Agent 拒绝或强警告 `ttl=9999`；**灵魂原则 2**：须本机弹窗授权（见仓库根目录 `bmahs.md`） | 从源头消除丢 token 死锁 | 运维若需无限期要例外通道 |
| **E. 通用 keepalive** | 占用期间定时轻量刷新 | 长任务不掉租约 | 耗电；与 autoRelease / keep_occupied 纠缠 |
| **F. 放弃持久化** | 只靠 60s 设备自愈 | 实现简单 | 违背「死后可 release」；9999 更糟 |
| **G. 系统钥匙串 / 加密偏好** | Keychain、EncryptedSharedPreferences | 令牌当秘密存 | 复杂度↑；当前威胁模型主要是本机 |

**建议演进顺序**（仍属设计建议，非排期）：

1. **B**：三端「何时清 Store」对齐。  
2. 修正引用本文的文档交叉链接。  
3. 视需要 **C** + 桌面补齐 `enrichRoute` / `device_token`。  
4. **D / E** 按产品定：是否允许无限期、长占用是否 keepalive。

核心原则应与现实现注释一致：

> **默认有限期 + 本地可重试 release；无限期视为危险模式，不能依赖「丢了等过期」。**

---

## 11. 相关代码速查

| 主题 | 路径 |
| --- | --- |
| 常量 / `lease_until` / `normalize_ttl` | `bmahs/protocol.py` |
| Occupy / 注入 / remember | `bmahs/control.py`；`android/.../net/Control.kt`；`ios/.../Control.swift` |
| 工具自动占用与错误文案 | `bmahs/agent/tools.py`；`android/.../agent/Tools.kt`；`ios/.../Tools.swift` |
| TokenStore | `bmahs/token_store.py`；`android/.../data/TokenStore.kt`；`ios/.../TokenStore.swift` |
| 镜像 keepalive / wipe | `bmahs/desktop/session.py` |
| 协议正文 | `BMAHS.md` §4.6 |
| Android 历史修复 | `docs/android-known-issues.md`（1.4 occupy/token，1.5 device_token） |
