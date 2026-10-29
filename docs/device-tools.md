# 设备工具如何生成与执行

说明智能体调用的 `bmahs_op__设备id__动作` 是什么：给大模型看的清单是按当前设备**实时拼出来的**；真正跑设备的代码是仓库里**写死的通用调度**，不会在运行时生成新 Python 程序。

实现主要在 `bmahs/agent/tools.py`（Android / iOS 同源逻辑在各自 `Tools`）。和「上下文怎么拼」的关系见 `docs/context.md`。

## 1. 你在界面里看到的名字

聊天里折叠的工具行类似：

```text
调用 bmahs_op__bmahs-bridge-01__occupy
bmahs_op__bmahs-bridge-01__route → true
```

这不是预先写好的函数文件名，而是：

```text
bmahs_op__{device_id}__{action}
```

- `bmahs_op__`：固定前缀（`OP_TOOL_PREFIX`）
- `device_id`：设备 id，如 `bmahs-bridge-01`、`bt-spk-2c780e6b3847`
- `action`：设备在 `hello.operations` / `ops` 里声明的动作名，如 `occupy`、`route`、`unroute`

拼名：`op_tool_name(device_id, action)`。  
拆名：`parse_op_tool_name(name)` → `(device_id, action)`。

## 2. 两层分别是什么

| 层 | 是否动态 | 含义 |
| --- | --- | --- |
| 工具 schema（名字、说明、参数 JSON Schema） | **是**，每次调模型前按 catalog 重建 | 只给 LLM 选工具用 |
| 执行器（occupy / 调 op / release） | **否**，固定代码 | 按工具名拆 id+动作，走 TCP |

因此：

- **不是**运行时编译/写出一段新 Python 再 exec。
- **是**「菜单按在线设备现炒」+「后厨永远是同一套炒菜流程」。

## 3. 工具清单何时生成

入口：`ToolHost.llm_tools()`（每轮 LLM 请求调用一次）。

固定工具（始终存在）：

- `bmahs_list_devices` — 列目录
- `bmahs_discover` — 扫描 / 硬恢复发现
- `bmahs_describe` — TCP hello，把完整 `ops` 写入 catalog
- `bmahs_todo` — 本轮多步任务清单（replace / update / clear）；闲聊与单步瞬时控制可不调用

动态工具：

```text
for device in catalog.list():
    for op in device.ops:
        tools.append(op_to_tool(device, op))
```

后备：

- `bmahs_call` — 尚未生成专用 `bmahs_op__…` 时，用 `device_id` + `action` + args 直接调

要点：

- 只有设备已经通过 `hello`/`describe` 填好 `device.ops` 后，才会出现对应的 `bmahs_op__…`。
- 设备离线或从 catalog 移除后，下一轮请求里就不会再带那些工具。
- 同一句用户消息的工具循环里，若中途 `describe` 成功，**同轮下一次** LLM 请求就会带上新生成的 per-op 工具。

## 4. `op_to_tool` 生成什么

对单个 `(device, op)`：

- `function.name` = `bmahs_op__{id}__{op.name}`
- `description` = 设备声明的 desc，以及 result / returns / any_of 等说明（不含 token）
- `parameters`：
  - 固定带 `device_id`（enum 锁死为该设备）
  - 其余字段只来自 `op.args`
  - **不**把 `token` / `agent` 暴露给模型（运行时自动带）

模型只能填 schema 里的字段；不能发明未声明的动作名当合法工具（除非走 `bmahs_call`，且运行时仍会按设备实际 ops / 通用动作校验）。

## 5. 执行时发生什么

模型返回 `tool_calls` 后，`ToolHost.execute(name, arguments)`：

1. 若是固定工具 → 走对应分支（list / discover / describe / call）。
2. 若是 `bmahs_op__…` → `parse_op_tool_name` 得到 `(device_id, action)`。
3. 校验参数；需要 `confirm` 的先弹窗。
4. `SessionPool` 对该设备建立/复用 TCP 会话：`hello` → 必要时 `occupy` → 发送动作 → 读应答。
5. 结果经 `strip_secret` 去掉 `token` 后，以 tool 消息回给模型；窗口里再画一行「调用 … / → …」。

占用令牌只存在 `DeviceSession` 内存里，从不进工具 schema、不进模型上下文、不进设置落盘。

## 6. 和「设备能力从哪来」的关系

```
设备 announce（UDP/Bonjour）
        │  只有 id / caps 摘要 / control 等
        ▼
DeviceCatalog
        │  尚无完整 ops 时：模型应先 bmahs_describe
        ▼
TCP hello / describe → apply_hello 写入 device.ops
        │
        ▼
下一趟 llm_tools() → 为每个 op 生成 bmahs_op__…
        │
        ▼
模型选工具 → execute → TCP 调真实设备
```

`caps` 只是摘要，**不能**当成可调用清单；允许的 `action` 以 `device.ops`（或协议规定的通用动作）为准。

## 7. 为何要做成「每设备一条工具」

- 模型直接看到「对哪台设备、哪个动作、要哪些参数」，少猜 `device_id`。
- `device_id` 用 enum 钉死，降低串台。
- 多设备并存时，工具名自带 id，比单一 `bmahs_call` 更清晰。
- `bmahs_call` 仍保留，用于还没 describe、或特殊兜底。

## 8. 相关代码

| 位置 | 职责 |
| --- | --- |
| `bmahs/agent/tools.py` | `op_tool_name` / `parse_op_tool_name` / `op_to_tool` / `llm_tools` / `execute` |
| `bmahs/agent/runtime.py` | 每轮把 `llm_tools()` 交给模型，跑工具循环 |
| `bmahs/control.py` | TCP 会话、occupy token |
| `docs/token-lifecycle.md` | token 生命周期与三端持久化 |
| `bmahs/device.py` | `Device.ops`、catalog |
| Android `agent/Tools.kt`、iOS `Tools.swift` | 移动端同等命名与生成逻辑 |

## 9. 一句话

**工具长什么样**：按当前已 hello 的设备 ops，调用前动态生成给 LLM 的 schema。  
**工具怎么跑**：永远是同一套解析名字 → 校验 → occupy → TCP 调动作的调度代码，不是执行时新写出来的程序。
