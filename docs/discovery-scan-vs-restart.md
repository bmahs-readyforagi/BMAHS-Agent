# 扫描找不到设备，重启却能发现

记录智能体「经常找不到设备：点扫描仍空，重启 App 一般就能找到」的诊断结论。  
现象跨桌面 / Android / iOS；协议见 `BMAHS.md` 发现与 announce 相关条款。相关实现主要在：

- 桌面：`bmahs/discover.py`、`bmahs/net.py`、`bmahs/desktop/session.py`
- Android：`android/.../net/Discovery.kt`、`MainViewModel.scan`
- iOS：`ios/Sources/BMAHSCore/Discovery.swift`、`ChatViewModel.scan`

## 现象

- 运行一段时间（尤其睡眠、切 Wi‑Fi、锁屏省电之后），设备列表变空或扫不出新设备。
- 点「扫描」往往仍空。
- **关掉再开智能体**（或重装进程）后，通常立刻又能发现。
- 设备侧一般仍在正常 announce；问题多出在智能体本机发现层。

## 不是什么

**主要不是网络拥堵。**

拥堵是偶发、双侧都吃亏；不会稳定呈现「只有重启智能体能好、设备侧通常正常」。  
重启智能体并不降低局域网负载，却经常立刻恢复，说明故障在**本机发现状态机**，不在带宽。

也基本不是「扫描按 `lastSeen` 误删」：三端 scan 已明确只主动 `query`，真正移除靠 goodbye / hb 过期 / Bonjour lost。  
`prune_stale` 可能让列表变空，但若收得到周期 announce（约 5s），本应续命；根因仍是**收不到包**。

## 真正原因

运行期 **UDP 组播成员资格 / 接收路径**（以及有时 **Bonjour/NSD 浏览器**）失效后，手动扫描**只发 query、不做恢复**；重启才会完整重建发现层。

```
休眠 / 切 Wi‑Fi / VPN / 路由变化
        │
        ▼
内核静默丢掉 IGMP 成员资格，或 Wi‑Fi 过滤组播，
或 Bonjour 浏览僵死
（sendto query 仍可能“成功”，不证明本机还在组内）
        │
        ├─ 手动扫描 ──► 只发 query ──► 应答进不了本机 ──► 列表仍空
        │                 （scan 也不重启 Bonjour）
        │
        └─ 重启 App ──► 新 socket + 重新 join
                        + 新 Bonjour browser + 启动 query
                        ──► 又能看见
```

### 启动 vs 扫描做了什么

| 动作 | 实际步骤 | 结果 |
| --- | --- | --- |
| App 启动 / 重启 | 建 socket → 加入组播 → 开 prune/rediscover → 启 Bonjour → `query` | 接收路径重建，通常能发现 |
| 手动扫描 | 基本只发 UDP `query`（桌面还会对**已知**设备 TCP ping；失败只标 unreachable，不删目录） | 组播已掉队时无效 |

### 三端差异（摘要）

| 能力 | 桌面 | Android | iOS |
| --- | --- | --- | --- |
| 周期 rediscover | 约 30s：`rejoin`（DROP 再 ADD）+ `query` | `join`（多半无 leave）+ `query` | **仅 `query`，无 rejoin** |
| 手动 scan | 只 `query`（+ 已知设备 ping） | 只 `query` ×2 | 只 `query` ×2 |
| Bonjour 刷新 | scan / rediscover **都不** stop/start | 同左（NSD） | 同左 |
| 网卡变化钩子 | 无（靠周期 rejoin） | 弱 | 无 |

桌面 `bmahs/net.py` 注释已写明：macOS sleep/wake 后组播成员资格会被静默丢掉，需要 **先 DROP 再 ADD**；`discover.py` 的 `_rediscover_loop` 也写了若不周期 rejoin，智能体会「瞎到重启为止」。  
但用户点扫描时**不会立刻 rejoin**，只能干等下一个 30s 周期；若 socket/Bonjour 已坏，仅周期 rejoin 也可能不够。

Android 有 `MulticastLock`，但省电/锁屏仍可能丢组播；`rejoinMulticast()` 若不 `leave` 再 `join`，在「内核以为还在组内、实际已丢」时往往无效。  
iOS 缺口最大：无 iface 级 rejoin，周期 rediscover 与手动扫描都只发 query。

历史上日志里设备常以 `source=bonjour` 被发现，说明 UDP 通道曾长期失效，Bonjour 在当救命通道——而 **scan 并不刷新 Bonjour**。

## 根因优先级

1. **组播成员资格未恢复**（最高）  
2. **Bonjour/NSD 浏览器未刷新**（高）  
3. **手机 Wi‑Fi 省电过滤组播**（中高，Android 更明显）  
4. **网卡/路由变化后收发面不一致**（中）  
5. **扫描误删 / prune 过激**（低，已基本排除为「扫不出」主因）  
6. **纯网络拥堵**（很低）

## 建议改法（已落地）

「扫描」与工具 `bmahs_discover` 已改为**硬恢复（hard rediscover）**，不再只发 `query`：

1. **leave + join**（桌面 `rejoin_multicast_*`；Android leave+join，失败则重建 socket；iOS DROP+ADD，失败则重建 socket）。  
2. **重启 Bonjour/NSD**（手动扫描与工具发现开启；周期 rediscover 默认不重启，避免 30s 抖动）。  
3. 再发双次 `query`。  
4. 日志：`hard rediscover` / `rejoin … ok` / `bonjour restarted`。

入口：

- 桌面：`Discovery.hard_rediscover`；`session.scan`、`AgentRuntime._rediscover`、周期 loop（`restart_bonjour=False`）。  
- Android：`Discovery.hardRediscover`；`MainViewModel.scan`、`Tools.bmahs_discover`、周期 loop。  
- iOS：`Discovery.hardRediscover`；`ChatViewModel.scan`、`Tools.bmahs_discover`、周期 timer。

仍可继续加强：网络变化 / 休眠唤醒钩子立刻 hard rediscover；桌面发送侧按 iface 设 `IP_MULTICAST_IF`。

## 验证步骤

1. 睡眠或切一次 Wi‑Fi → **先别重启** → 点扫描。  
   - 空着，约 35s 后桌面自己出现 → 周期 rejoin 在工作，扫描缺这一步。  
   - 一直空到重启 → 需要硬恢复（移动端更常见）。  
2. 出问题时装着 App 不动，另开终端：`python3 -m bmahs discover`。  
   - CLI 能发现、App 扫描不能 → 几乎坐实运行中发现层僵死，不是设备或拥堵。  
3. 看 `~/.bmahs-agent/logs/discover.log`：扫描后数秒内有无 announce；重启后 `source=` 是 `udp` 还是 `bonjour`。  
4. Android：对比插电关省电 vs 锁屏省电下的扫描成功率。

## 一句话

协议与目录 prune 大体健康；故障点在「运行期组播/Bonjour 接收状态损坏，而扫描只假设发送 query 就够」。  
现已让扫描走硬恢复，与重启发现层对齐。

桌面在组播之外还有本机 **known-devices** TCP 回填（连上才进清单、失败不立刻清记忆库），见 [known-devices.md](known-devices.md)。
