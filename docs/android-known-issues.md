# Android App 已知问题

记录真机（Honor HiBreak）对照 PC 桌面端使用时出现过的问题。  
当前安装包约 **1.6**。实现主要在 `android/`，协议与桌面端同为 `bmahs/1.2`（JSON-RPC 2.0 控制通道；兼容 `bmahs/1.1` / `bmahs/1.0`，未声明 occupancy 的旧设备按 exclusive 处理）。

状态约定：

- **仍存在**：写本文时代码里还在，或只靠使用方式规避
- **已修复**：标明起始版本；旧 APK 仍会复现

---

## 仍存在

### 1. 回合结束自动 release，可能拆掉刚建好的转发

**现象**：对讲/对话里 `route`（或开流）显示成功，过几秒声音没了，或网关 `routes` 变空。

**原因**：`AgentRuntime` 默认 `autoRelease=true`，本轮结束后对所有用过的设备 `release`。桌面端对 UI 镜像有 `keep_occupied`，Android 没有对等的「路由期间保持占用」。

**规避**：设置里关掉自动释放（若界面未暴露该开关，则本轮不要急着重启对话）；或让电脑端占用并维持转发。

### 2. 模型流式请求卡住时，最长约 120 秒才失败

**现象**：点发送后长时间无字、无工具，界面一直 busy。点停止可打断。

**原因**：只走 OkHttp 流式 `chat/completions`，`readTimeout=120s`。流式失败后**没有**桌面端那种退回非流式 `chat()` 的路径。Wi‑Fi RTT、两条 system（1.4 已合并为一条）和 `tool_choice=auto`（1.4 已去掉）都会加重「像卡住」。

**规避**：点停止后重试；确认手机能访问模型接口。

### 3. 确认框会一直等，直到点允许/拒绝/停止

**现象**：设备 `security.confirm` 弹出「需要确认」后，对话不再往下走。

**原因**：`wait.await()` 无超时。桌面端大约 60 秒未操作视为拒绝。

**规避**：点允许、拒绝，或点停止。

### 4. 单轮最多 8 次工具调用

**现象**：复杂任务（先 describe、occupy、stream.start、再 route，中间还改参数）做到一半结束，助手说没完成。

**原因**：`maxRounds = 8`。真机 logcat 里出现过 `chat done … rounds=8`，当时 `route` 因缺 token 反复重试耗尽轮次（缺 token 已在 1.5 修，轮次上限仍在）。

**规避**：拆成两句再说；或先扫描让 ops 进目录，少一轮 describe。

### 5. 发现列表变空、扫描仍空，重启 App 又能看到

**现象**：用一段时间、锁屏、切 Wi‑Fi 后设备消失；点扫描往往仍空；杀掉进程再开会好。

**原因**：UDP 组播/NSD 接收路径失效后，旧版扫描主要是再发 query。详见 [discovery-scan-vs-restart.md](discovery-scan-vs-restart.md)。真机上也见过 `stale drop` 把 bridge / qqmusicstream / 虚拟音箱一起摘掉。

**进展**：较新构建已让扫描走 hard rediscover（leave+join / 重建 socket + 重启 NSD）。若仍复现，多半是省电滤组播或局域网环境；汇总见 [known-issues.md](known-issues.md)。

**规避**：先点扫描；仍不行再重启 App；确认手机与设备同一局域网、关闭 AP 隔离。

### 6. 电脑已占用时，手机控制会被拒绝

**现象**：PC 桌面正在管网关或音箱，手机提示已被占用。

**原因**：BMAHS 独占 occupy。1.4 起手机默认智能体 id 为 `bmahs-android`，不再和电脑的 `bmahs-ctl` 撞名，但**不能**两人同时占同一台设备。

**规避**：电脑先 release，或重启网关后再用手机。

### 7. 不做画面镜像

**现象**：带屏设备有 `ui`，手机不能像桌面窗口那样看画面。

**原因**：产品范围：移动端解析 `ui` ops，但不拉二进制 UI 流。

### 8. 排障只能看 logcat

**现象**：没有 `~/.bmahs-agent/logs/` 那种分类日志。

**规避**：USB 调试后 `adb logcat -s bmahs.agent:I bmahs.agent.tools:I bmahs.control:I bmahs.discover:I`。

---

## 已修复

### 发布蓝牙音箱失败（相对 PC）— 1.4

**现象**：网关刚启动、音箱已连接可发布，PC 能 `device.publish`，手机不行。

**原因**（叠加）：

1. 扫描只收 UDP，目录里没有完整 ops，本地把 `device.publish` 判成 `unknown-action`，TCP 都不发。
2. `occupy` 不带 `ttl`、超时 8 秒、无重试；蓝牙桥初始化一慢就超时。关 socket 还清掉 token，设备侧可能已占用且租约 9999。
3. 默认智能体 id 与 PC 同为 `bmahs-ctl`，误判「是自己占着」。
4. `device.publish` 也只有 8 秒超时。

**修复（1.4）**：扫描/启动后 TCP hello ping；`occupy` 带 `ttl=60`、超时 30 秒、重试与同 holder 自愈；关连接保留 token 并落盘；发布/蓝牙相关动作 30 秒超时；默认 id 改为 `bmahs-android`（已保存的 `bmahs-ctl` 会迁移）。

### 调用网关 `route` 提示无 token — 1.5

**现象**：logcat：

```text
call bmahs-bridge-01 route
→ {"ok":false,"code":"bad-arg","error":"缺少必填参数 token"}
```

请求没有发到网关。

**原因**：网关 ops 把 occupy 用的 `token`/`agent` 标成必填。PC 把它们当运行时字段跳过；Android 先删掉 `token` 再做必填检查，必然失败。模型补 `"token":""` 也没用。另外 `stripForLlm` 曾丢掉 `stream` URI，模型很难拼 `stream+stream_token`。

**修复（1.5）**：校验和工具 schema 跳过 `token`/`agent`；`route` 的 source/sink 若只有 control，则 occupy 后写入 `device_token`；开流结果保留 `stream` / `stream_token`。

### 对话里工具调用看不清 — 1.6

**现象**：只显示「调用 xxx」「xxx → true/false」，对不上 PC 对话框里的参数/返回。

**修复（1.6）**：默认折叠一行摘要（`设备id.动作 → 成功/失败`），点开看格式化后的参数和结果 JSON。完整模式与简洁模式日志均支持。

### 对话中途无法停止 — 更早版本

**现象**：busy 时只能等模型/工具跑完。

**修复**：发送/对讲键变为停止，取消当前 Job 并打断 OkHttp；中止后记「已中止本轮对话」，`autoRelease` 仍会 `releaseTurn()`。

### 相对 PC 更爱「卡住」、工具路径不同 — 1.4 起缓解

**现象**：同样一句话，PC 直接 `bmahs_op__…`，手机多一轮 `bmahs_describe`、先出 tool_calls 不出字。

**原因**：曾发两条 system（部分后端挑剔）；固定 `tool_choice=auto`；扫描不 ping hello，模型看不到专用 op 工具。

**修复（1.4）**：合并为一条 system、去掉 `tool_choice`、扫描 ping 补齐 ops。流式无回退、8 轮上限仍在（见上文「仍存在」）。

---

## 对照：PC 能做、当时手机做不到的控制链

发布音箱（桥）：

```text
occupy bmahs-bridge-01 →（可选 bt.scan / bt.connect）→ device.publish
→ virtual_id 如 bt-spk-…
```

音频转发（桥）：

```text
occupy 音源与网关
→ 音源 stream.start（stream + stream_token）
  或 route.source 带 control + device_token，由网关代开流
→ 网关 route（source / sink）
```

1.4 / 1.5 之后这两条链在手机上应能走到网关；若仍失败，先排除「电脑占用中」和「回合结束被 autoRelease」。

---

## 版本备忘

| versionName | 与本文相关的改动 |
| --- | --- |
| 1.4 | occupy/扫描/token/agent id/LLM 请求对齐 PC |
| 1.5 | `route` 必填 token 误杀；注入 `device_token`；保留 stream |
| 1.6 | 对话框工具调用可折叠详情 |
