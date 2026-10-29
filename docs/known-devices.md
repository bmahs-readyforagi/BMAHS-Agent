# 本机已知设备记忆库（known-devices）

设计文档：说明**桌面智能体**如何把曾见过的设备 `control` 地址记在本机、启动/扫描时如何后台探测，以及**不可连时何时从记忆库清除、何时不进设备清单**。设备栏的删除与刷新见第 6、7 节。

与「发给模型的上下文」无关（见 [context.md](context.md)）；与 UDP/Bonjour 发现故障见 [discovery-scan-vs-restart.md](discovery-scan-vs-restart.md)；占用 token 持久化见 [token-lifecycle.md](token-lifecycle.md)。

---

## 1. 归属与存放

| 项 | 说明 |
| --- | --- |
| 归属 | **本机桌面客户端**（当前用户 `~/.bmahs-agent/`），不是设备固件、也不是云端 |
| 文件 | `~/.bmahs-agent/known-devices.json` |
| 实现 | `bmahs/sighting_store.py`；回填调度在 `bmahs/desktop/session.py` |
| Android / iOS | **无**对等记忆库；移动端主要靠 UDP / Bonjour 发现 |

与另外两种「本机记忆」区分：

| 名字 | 文件 / 位置 | 用途 |
| --- | --- | --- |
| **known-devices**（本文） | `known-devices.json` | 记住 `control` URI，组播静默时 TCP 回填 |
| Occupy TokenStore | `occupy-tokens.json` 等 | 记住 `occupy` 令牌，便于 release |
| 对话会话 | `conversations/` | 聊天气泡与 `llm_history` |

---

## 2. 何时写入

发现层拿到可用的 `tcp://…` control 时调用 `sighting_store.remember(...)`（如 UDP announce / Bonjour resolve / TCP 回填成功后）。

写入字段大致为：`id`、`type`、`name`、`control`、`svc`、`seen_at`；成功看见时清零 `fail_count` / `last_fail_at`。

约束：

- 仅接受 `control` 以 `tcp://` 开头的条目。
- 跳过回环地址（`127.0.0.1` / `::1`），避免换机后无意义。
- 同一 `id` 覆盖更新；按 `seen_at` 排序；落盘最多保留 **`MAX_ENTRIES = 64`** 条。

---

## 3. 后台探测策略（性能约束）

**优先级：先扫网络，再慢慢扫记忆文件。**  
启动 / 用户扫描的主路径永远是 UDP 组播 + Bonjour（以及清单内设备的 TCP hello 刷新）。  
`known-devices.json` **不是**启动时要读完的设备来源，只是组播静默时的补救；TCP seed 很重，必须延后、限流、不挡首屏。

```text
启动 / 扫描
    │
    ├─【主路径】discovery：组播 rejoin + Bonjour + query
    │         → 列表先刷新（网络上活着的设备）
    │         →（扫描）对清单内设备 ping hello
    │
    └─【次路径】延后后台 task：读 known-devices.json
              → 品类过滤 + 预算 5 + 短超时
              → 连通才追加进清单
```

注意：这里的「记忆」指本机 `~/.bmahs-agent/known-devices.json`，**不是** Markdown 设计文档。

### 3.1 调度：网络优先、记忆延后

| 时机 | 行为 |
| --- | --- |
| `session.start` | `discovery.start()`（网络 query）→ 立刻 `_emit_devices` → **延后**约 `QUERY_WAIT` 再跑 seed task |
| `session.scan` | hard rediscover → 等应答 → ping 清单内设备 → emit 并标记 scan done → **再**后台 seed（短 delay） |
| 再次扫描 / stop | 取消未完成的 seed task |

Seed **从不** `await` 在启动完成或「扫描完成」日志之前；成功回填后才增量刷新列表。

### 3.2 品类过滤（默认可 seed）

仅下列 type 进入探测队列（大小写不敏感）：

- `bridge`
- `qqmusicstream` / `qqmusic` / `musicstream` / `filestream` / `stream`
- `player`

**灯（`light` 等）、音箱、耳机等不参与 seed**——它们应靠 UDP/Bonjour 出现；记忆库里即使有记录本轮也不探，避免成排 `wifi-lighting-*` 拖垮启动。

### 3.3 每轮预算

| 常量 | 值 | 含义 |
| --- | --- | --- |
| `SEED_BUDGET` | **5** | 每轮最多探测台数 |
| `SEED_CONCURRENCY` | **3** | 并发上限 |
| `SEED_TIMEOUT_SEC` | **1.0** | 单次 TCP hello 超时（单次尝试，不再 2×2.5s） |

候选排序：type 优先级（bridge → 音乐流 → player）→ 较新的 `seen_at`。

粗算最坏：约 `ceil(5/3) × 1s ≈ 2s` 量级，不再随记忆库总条数线性膨胀。

### 3.4 连通与清单

```text
known-devices.json
        │  启动 / 扫描（后台）
        ▼
  load_seed_candidates（品类 + 冷却 + 预算 5）
        │
        ▼
  短超时 TCP hello（并发 ≤3，不先入清单）
        │
        ├─ 成功 ──► 写入 DeviceCatalog ──► UI 可见；fail_count 清零
        └─ 失败 ──► 不写清单；记失败 / 冷却 / 或删除（见 §4）
```

---

## 4. 不可连设备何时从记忆库清除 / 冷却

| 时机 | 行为 |
| --- | --- |
| TCP 探测失败（第 1 次） | **不删**；`fail_count=1`，冷却 **1 小时** 内不再探 |
| 再失败（第 2 次） | **不删**；`fail_count=2`，冷却 **6 小时** |
| 连续失败 ≥ **3** 次 | **从记忆库删除** |
| 探测成功或再次被发现 `remember` | `fail_count` / `last_fail_at` 清零 |
| `seen_at` 超过 **14 天** | `load()` 跳过，不再探测 |
| 条目超过 **64** | 新 `remember` 时只留最新 64 条 |
| 用户手动删/改 JSON | 立刻生效 |

说明：冷却是为了「暂时离线还能救」；连败删除是为了「死灯 / 换网段地址」尽快退出热路径。灯类本就不进 seed，主要靠 14 天与 64 条上限衰减。

---

## 5. 与设备清单（DeviceCatalog）的关系

| | DeviceCatalog（界面 / 模型目录） | known-devices（记忆库） |
| --- | --- | --- |
| 谁看见 | UI 列表、`catalog_prompt`、工具选型 | 仅本机回填逻辑 |
| 组播/Bonjour 在线 | 正常出现 | 同步 `remember` |
| 仅记忆库、TCP 不通 | **不出现** | 冷却或连败删除（§4） |
| 仅记忆库、TCP 通（且可 seed 品类） | 以 `source=seed` 出现 | 刷新 `seen_at`，清失败计数 |
| 用户在设备栏删除 | 立刻从当前清单移除，并记入忽略名单（§6） | 删掉该条，避免刷新用旧地址回填 |

删除只改本机，不通知设备下线。忽略名单挡住后续公告，直到用户点扫描（§7）才清空。刷新不会靠记忆库把已删、且没有重新公告的设备加回来。

---

## 6. 删除设备

入口：设备栏右键「删除设备（清除本地信息）」→ 确认框 → `DesktopSession.forget_device`。确认文案写「重新上线后会再次出现」；代码实际是先忽略，扫描才放行。

按顺序做这些事，全部在本机：

1. 若正在镜像这台设备，先停镜像。
2. 关掉这条控制连接，并清掉本机保存的占用令牌。
3. 从内存目录 `DeviceCatalog` 删掉这一行。目录键等于这个 id，或某一行显示出来的 id 已被改成这个 id，都会一起去掉。
4. 从 `known-devices.json` 删掉这条，避免下次用旧 `control` 再探回来。
5. 把这个 id 写入 `~/.bmahs-agent/ignored-devices.json`，并交给发现层。此后同一 id 的 UDP 公告和 Bonjour 解析直接丢掉，不进清单。记忆库回填也会跳过它。
6. 丢掉本轮占用记账，刷新设备栏。

忽略名单会跨过重启：进程启动时读回这份文件，`start()` 不清它。只有用户点扫描才会 `ignore_store.clear()` 并清空内存中的忽略集合。

这不是设备 `goodbye`。设备可以继续发公告，列表里仍然没有它，直到扫描清掉忽略。

另外两条移除路径不是用户删除，也不写忽略文件：

| 路径 | 何时 | 会不会再出现 |
| --- | --- | --- |
| `goodbye` / 心跳过期 | 设备告别，或公告超过心跳窗口没再见到 | 下次真实公告会再进清单 |
| hello 与公告 id 不一致 | 连上控制口，回包 id 不是这条公告 | 同一 id 加同一个 `control` 不再接收；控制口变了才重新接受。只记在进程内存 |

---

## 7. 刷新（扫描）

入口：设备栏扫描，或工具 `bmahs_discover`。实现是 `DesktopSession.scan`，不是先把清单清空再重来。

顺序：

1. **清忽略名单。** 删过的设备不再被挡住。仍在网上发公告的，这一轮可以再进清单。已经从 `known-devices.json` 删掉的，不会单靠记忆库回来。
2. **硬恢复发现。** `hard_rediscover(restart_bonjour=True)`：IPv4 / IPv6 组播先退出再加入，重启 Bonjour 浏览器，然后发两次 UDP `query`（间隔约 0.2 秒）。只发 query 恢复不了已经失效的组播成员或卡住的 mDNS。
3. **等应答约 3 秒**（`QUERY_WAIT_SEC`）。这段时间到达的公告按普通发现写入清单。
4. **对当前清单里有 `control` 的设备做 TCP hello。** 失败只标不可达，不从清单删除。真正移除仍只走 `goodbye` 或心跳过期。
5. **刷新界面**，日志记扫描完成。
6. **后台再探记忆库**（§3）。不挡住「扫描完成」。忽略名单此时已空，但用户删过的 id 已不在 `known-devices.json` 里。

和启动的差别：

| | 启动 `session.start` | 用户扫描 `session.scan` |
| --- | --- | --- |
| 忽略名单 | 从文件读入，保持隐藏 | 清空，允许删过的设备回来 |
| 发现 | 新建 socket、启动 Bonjour、发 query | 组播重新加入，并重启 Bonjour，再 query |
| 清单内 hello | 不做整表 ping | 对已在清单且有 `control` 的设备 ping |
| 记忆库回填 | 延后约 3 秒 | 扫描完成后再后台跑 |

另有一条每 30 秒的周期恢复：只重新加入组播并发 query，不重启 Bonjour，也不清忽略名单。它不能把用户删掉的设备加回来。

---

## 8. 日志对照

| 日志 | 含义 |
| --- | --- |
| `seed probe budget=N candidates=…` | 本轮实际探测队列 |
| `seeded from remembered control …` | 回填成功，已进清单 |
| `remembered control unreachable … (kept\|dropped\|missing)` | 回填失败；`dropped` 表示连败已删记忆 |
| `known-devices probe fail … cooldown=…s` | 已记失败并进入冷却 |
| `known-devices drop … after N probe failures` | 连败删条 |
| `seeded N device(s) via TCP fallback` | 本轮成功台数 |

---

## 9. 相关代码

| 路径 | 职责 |
| --- | --- |
| `bmahs/sighting_store.py` | 读写、品类/预算常量、冷却与连败删除；`forget` 删一条记忆 |
| `bmahs/ignore_store.py` | 删除后的忽略名单；扫描时清空 |
| `bmahs/desktop/session.py` | `forget_device`、`scan`；记忆库回填 |
| `bmahs/desktop/window.py` | 删除确认框与设备栏菜单 |
| `bmahs/discover.py` | 发现时 `remember`；忽略名单内的公告直接丢弃；`hard_rediscover` |
