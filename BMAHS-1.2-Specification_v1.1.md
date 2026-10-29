# BMAHS（巴马斯）大模型智能体硬件规范

# BMAHS Specification — Big Model Agent Hardware Specification（JSON-RPC 2.0）

**协议标识：**`bmahs/1.2`**（控制通道采用 JSON-RPC 2.0 编码）** 

**文档状态：正式规范（基于 BMAHS-1.1-Specification_v1.0 修订）**  
**发布日期：2026-09-25**

> **本版核心变更（**`bmahs/1.1` **→** `bmahs/1.2`**）**：
>
> 1. TCP 控制通道报文由「自定义 JSON 对象」改为 **JSON-RPC 2.0** 信封（`jsonrpc` / `id` / `method` / `params` / `result` / `error`）；
> 2. 错误信封并入 JSON-RPC `error` 对象，原 BMAHS 字符串错误码保留于 `error.data.bmahs_code`；
> 3. TCP 首行 `hello` 由普通 JSON 改为 **JSON-RPC 通知（notification）**，无 `id`、无需应答；
> 4. 因编码破坏性变更，协议标识由 `bmahs/1.1` 升为 `bmahs/1.2`；UDP 发现层报文结构不变，仅 `protocol` 字段更新。
> 5. 占用策略（occupancy）、UI 剖面、端点与媒体流剖面的**语义完全不变**，二进制帧格式不变。

---



## 目录

1. 范围
2. 规范性引用
3. 术语与约定
4. 需求关键词
5. 协议总体架构
6. 传输层规范
7. 公共编码规则（发现层 UDP）
8. 消息编码规范：JSON-RPC 2.0（使用层 TCP）
9. 错误码规范
10. 设备描述与自述规范
11. 占用策略与状态机
12. 智能体与协议客户端义务
13. UI 剖面（可选剖面）
14. 端点与媒体流剖面（可选剖面）
15. 发现报文定义（UDP）
16. 连接后使用流程（TCP / JSON-RPC）
17. Bonjour / DNS-SD TXT 记录规范
18. 一致性要求与实现清单
19. 兼容性规范
20. 安全性考虑
21. 修订记录

---



## 1. 范围



### 1.1 本规范规定的内容

本规范定义大模型智能体（Big Model Agent）发现、连接、交互和控制外部硬件设备的标准化协议 **BMAHS（Big Model Agent Hardware Specification，bmahs/1.2）**，具体包括：

- 设备在网络中的**发布（announce）与下线（goodbye）**机制；
- 智能体对设备的**发现（query）**机制；
- 设备**连接入口（control）**的建立与握手；
- 基于 **JSON-RPC 2.0** 的控制报文编码：方法调用、参数、结果与错误；
- 设备**自然语言自述、操作清单（operations）与安全边界（security）**的声明规范；
- **占用策略（occupancy）**：`last-wins` 与 `exclusive` 两种控制权模型；
- **可选 UI 剖面**：可操作画面设备的二进制画面流规范；
- **可选端点剖面**：连续媒体端点的声明、开流与两端点对接规范；

具体硬件品类的业务命令语义（如 `robot/1`、`speaker/1`）由相应品类文档定义，不在本规范范围内。

---



## 2. 规范性引用


| 引用                  | 说明                                                                                         |
| ------------------- | ------------------------------------------------------------------------------------------ |
| RFC 2119            | 需求关键词（MUST / MUST NOT / SHOULD / SHOULD NOT / MAY）                                         |
| RFC 3986            | URI 语法（`tcp://[IPv6]:port` 方括号规则）                                                          |
| RFC 6762 / RFC 6763 | mDNS / DNS-SD（Bonjour）服务发现                                                                 |
| **JSON-RPC 2.0**    | 使用层消息信封规范（[https://www.jsonrpc.org/specification）](https://www.jsonrpc.org/specification）) |
| IANA Media Types    | 媒体类型注册表（注意：`audio/pcm` 为事实写法，正式注册等价为 `audio/L16` 系列）                                       |


---



## 3. 术语与约定


| 术语                         | 定义                                                              |
| -------------------------- | --------------------------------------------------------------- |
| **BMAHS 设备**               | 按本规范实现发布与控制的真实硬件，或用软件虚拟化出来的节点                                   |
| **智能体（Agent）**             | 携带大模型、负责设备管理与任务编排的软件实体                                          |
| **协议客户端（Protocol Client）** | 智能体运行时、SDK、Sink 设备自身或网关进程；执行控制序列与媒体对接，**不**是大模型                 |
| **control**                | 设备的控制入口 TCP 端点，URI 形如 `tcp://IP:PORT`，承载 JSON-RPC 2.0 消息        |
| **hello**                  | TCP 连接建立后设备立即发送的 JSON-RPC **通知**（notification），`method="hello"` |
| **occupancy**              | 占用策略声明：`last-wins` 或 `exclusive`                                |
| **holder**                 | 最后一条控制命令的 `agent`（last-wins）或当前占用方（exclusive）                   |
| **token**                  | `exclusive` 设备签发的占用令牌；禁止出现在发现层                                  |
| **端点（endpoint）**           | 设备声明可提供（output）或消费（input）连续媒体的通道                                |
| **发现层**                    | UDP 组播 + Bonjour 组成的设备发布与发现平面（**非** JSON-RPC）                   |
| **使用层**                    | TCP 上的 JSON-RPC 2.0 控制平面                                        |
| **数据面**                    | UI 流与媒体流所在的二进制传输平面                                              |


---



## 4. 需求关键词

本规范中的关键词 **必须（MUST / SHALL）**、**不得（MUST NOT / SHALL NOT）**、**应当（SHOULD）**、**不应当（SHOULD NOT）**、**可以（MAY）** 按 RFC 2119 解释。

为实现一致性声明而必须实现的项目在第 18 章以清单形式汇总。

---



## 5. 协议总体架构



### 5.1 分层模型

```
┌───────────────────────────────────────────────────────────────┐
│  发现层   protocol = bmahs/1.2    UDP 组播 + Bonjour（非 RPC）   │  第 6、15 章
├───────────────────────────────────────────────────────────────┤
│  使用层   JSON-RPC 2.0 over TCP（一行一消息）                     │  第 8、9、16 章
│           occupancy + operations 语义约束                        │  第 10、11 章
├───────────────────────────────────────────────────────────────┤
│  UI 剖面（可选）   exclusive + token 握手 + 二进制帧              │  第 13 章
├───────────────────────────────────────────────────────────────┤
│  端点剖面（可选）   会话与 occupancy 正交，join/中继对接           │  第 14 章
└───────────────────────────────────────────────────────────────┘
```



### 5.2 角色与数据面边界


| 角色       | 职责                                                             | 约束                            |
| -------- | -------------------------------------------------------------- | ----------------------------- |
| BMAHS 设备 | 发布自己、应答发现、发 `hello` 通知、按 occupancy 接受 JSON-RPC 控制、按声明提供 UI/端点流 | 虚拟设备与真实设备同构                   |
| 智能体      | 发起发现、选型、下发控制方法调用                                               | **不得**承担数据面（不得经手 PCM、帧、流 URI） |
| 协议客户端    | 执行 JSON-RPC 调用序列；对接两端点时拷贝字节或驱动 Sink 自连                         | 与智能体使用同一套协议规则                 |
| 转发者      | 任意能完成 §14.3 对接规程的客户端                                           | 非特殊设备类型，无需登记                  |




### 5.3 交互总览

```
设备 ── announce / goodbye ──► 智能体 / 协议客户端
     ◄──────── query ────────
      control（tcp://IP:PORT）：
        设备立即推送 hello 通知（JSON-RPC notification）
        之后双向 JSON-RPC 2.0：请求 / 响应 / 错误
      若声明 ui：另开 UI 流（第 13 章），画面不走 JSON-RPC
      若声明 endpoints：按第 14 章对接两端点，媒体不走 JSON-RPC
```



### 5.4 新硬件类型接入要求

新硬件接入本协议时**应当**：

1. 选择一个小写英文 `type`（如 `phone`、`tv`、`pc`、`speaker`）；
2. 定义 `service = {type}/{主版本}`；
3. 提供完整 `operations`（操作清单）与 `security`（安全边界，含 `occupancy`）；
4. 在 `announce` 中以 `capabilities` / `security` 做摘要；
5. 按第 15、16 章实现发布与 `control`；
6. 有可操作画面时：`occupancy` **必须**为 `exclusive`，`capabilities` 加入 `ui`（有触控再加 `tap` / `swipe`），并实现第 13 章；
7. 可产/可消费媒体时：在 `hello` 通知参数中声明 `endpoints`，并实现第 14 章。

新硬件**不得**修改发现组播地址与端口。

---



## 6. 传输层规范



### 6.1 传输范围

本协议覆盖有线与无线物理链路，但发现与控制**必须**通过 IP 进行（IPv4 和/或 IPv6）。使用层为 `tcp://IP:PORT`。

### 6.2 UDP 组播发现（必须实现）


| 项               | IPv4                             | IPv6                           |
| --------------- | -------------------------------- | ------------------------------ |
| 组播地址            | `239.255.42.42`                  | `ff02::4242`（链路本地）             |
| 端口              | `5354`                           | 同左                             |
| 协议              | UDP                              | UDP                            |
| TTL / Hop Limit | `2`                              | `2`（`IPV6_MULTICAST_HOPS`）     |
| 加入组播            | `IP_ADD_MEMBERSHIP`，本机 `0.0.0.0` | `IPV6_JOIN_GROUP`，建议指定 ifindex |
| 接收绑定            | `0.0.0.0:5354`                   | `[::]:5354`，且 `IPV6_V6ONLY=1`  |


**规范性要求：**

- 设备**必须**加入 IPv4 组；有 IPv6 栈的设备**应当**再加入 IPv6 组，无 IPv6 栈时**可以**跳过，不得因此退出协议。
- 一个 UDP 数据报**必须**且只能承载一个 UTF-8 JSON 对象。
- 数据报总长（含 JSON）**不得**超过 **1400 字节**，以避免 IP 分片。
- 套接字**必须**设置 `SO_REUSEADDR`；平台支持时**可以**再开 `SO_REUSEPORT`。
- 智能体发现时**应当**对 IPv4 与 IPv6 两个组各发一次 `query`。
- 设备**必须**维护发送与接收两只逻辑套接字（每个地址族各一对亦可）。

> **注意**：UDP 接收绑定的 `IPV6_V6ONLY=1` 与 §16.1 TCP 双栈监听的取值**相反**，实现时不得混淆。



### 6.3 Bonjour / DNS-SD（应当实现）


| 项    | 值                               |
| ---- | ------------------------------- |
| 服务类型 | `_bmahs._tcp`                   |
| 域    | `local.`                        |
| 实例名  | 与 `name` 相同，建议可打印 ASCII / UTF-8 |
| 端口   | 与 `control` 中的 TCP 端口一致         |
| 主机名  | `{id}.local.`                   |
| 地址记录 | 同时发布 A（IPv4）与 AAAA（IPv6），有则发布   |


TXT 记录**必须**与 UDP `announce` 字段对齐（见第 17 章）。地址或 TXT 摘要变化时，**必须**按 §6.4 重新注册服务。

### 6.4 地址变化时的发布刷新（必须实现）

设备在线期间局域网地址发生变化（DHCP 续租、漫游、换网、接口切换等）时，**必须**：


| 要求      | 规范                                                                    |
| ------- | --------------------------------------------------------------------- |
| 监视      | 持续获知本机当前局域网 IPv4 / IPv6（建议至少每数秒检测一次，或订阅系统链路/地址变更事件）                   |
| 判定条件    | 发布用 `ip` / `ipv6` 或由其生成的 `control` 主机部分任一变化，即触发刷新                     |
| UDP     | 立即按 §15.1 重发 `announce`（写入新地址与新 `control`），稳态周期广播随之更新                 |
| Bonjour | 已实现 §6.3 者**必须**更新/重注册 `_bmahs._tcp`，A / AAAA 与 TXT 与当前 `announce` 一致 |
| `id`    | **不得**因换 IP 更换 `id`                                                   |
| `hello` | 新连接上的 `hello` 通知（§8.5）中地址相关字段**必须**与当前发布一致                            |
| 虚拟/多端口  | 同一进程发布的多个 `control` **必须**一并刷新                                        |


**不要求**：换址时发送 `goodbye`（除非设备真正即将离线）；不要求作废未过期的 exclusive `token`（占用关系跟 `id` 与进程，不跟 IP）。

---



## 7. 公共编码规则（发现层 UDP）



### 7.1 JSON 编码

- 所有 UDP 报文**必须**是 JSON 对象，UTF-8 编码，**不得**含 BOM。
- 字段名**必须**全小写，区分大小写。
- 接收方**必须**忽略未知字段（保证前向可扩展）。
- 接收方**必须**丢弃满足任一条件的报文：非 JSON 对象；`kind` 非法；`version` 不为 `1`；`protocol` 不以 `bmahs` 开头。

> **边界说明**：UDP 发现报文是单向广播数据报，**不采用** JSON-RPC 2.0 信封（无请求/响应关联语义）。JSON-RPC 2.0 仅适用于第 8 章定义的 TCP 控制通道。



### 7.2 公共头（所有 UDP 报文）


| 字段          | 类型     | 必须  | 说明                               |
| ----------- | ------ | --- | -------------------------------- |
| `version`   | number | 是   | 发现主版本，当前固定 `1`                   |
| `protocol`  | string | 是   | 本版写 `bmahs/1.2`                  |
| `kind`      | string | 是   | `announce` / `query` / `goodbye` |
| `timestamp` | number | 是   | Unix 秒（整数即可）                     |
| `id`        | string | 是   | 稳定设备（或客户端）标识                     |



> `id` 是设备（或智能体）的**稳定标识**（§7.3），与 JSON-RPC 2.0 信封中的 `id`（请求/响应关联号）**无关**——UDP 发现报文本身不是 JSON-RPC 报文（见 §7.1 边界说明）。



### 7.3 设备标识 `id` 规则

- `id` 在设备生命周期内**必须**保持不变。
- 仅允许字符 `A-Z`、`a-z`、`0-9`、`-`；推荐全小写。
- 由显示名生成时：不允许的字符替换为 `-`，去掉首尾 `-`；结果为空则用 `bmahs-device`。
- **应当**写入出厂配置或 Flash 固化。
- 示例：`ACME-Lamp-00A1` → `acme-lamp-00a1`。



### 7.4 关键机器字段规则


| 字段             | 规则                                                                             |
| -------------- | ------------------------------------------------------------------------------ |
| `type`         | 小写英文单词；由厂商自报，智能体按字符串匹配                                                         |
| `service`      | `{type}/{主版本}`，如 `light/1`；同 `type` 可演进为 `light/2`                             |
| `want`         | 仅 `query`。`*` / `bmahs` / 空 = 全部设备；否则逗号分隔 `type` 列表，匹配不区分大小写                   |
| `control`      | URI。IPv4：`tcp://<ipv4>:<port>`；IPv6 必须加方括号：`tcp://[<ipv6>]:<port>`；双栈时优先写 IPv4 |
| `capabilities` | 能力标签数组：方法名 + 剖面标签（`ui` / `tap` / `swipe`）；剖面标签仅声明用，可调用面以 `operations` 为准       |
| `security`     | 安全边界摘要对象：`{"scope":"lan","auth":"none","occupancy":"last-wins"}`               |
| `port`         | 1–65535 整数，与 `control` 端口一致                                                    |


`query` **匹配算法（设备侧）**：

1. 将 `want` 按逗号拆分、去空白、转小写；
2. 列表为空，或含 `*` / `bmahs` → 应答；
3. 否则仅当本机 `type` 出现在列表中时应答。

---



## 8. 消息编码规范：JSON-RPC 2.0（使用层 TCP）



### 8.1 总则

- 控制通道为 TCP；**一行一个 UTF-8 JSON 消息，以** `\n` **结束**；**不得**含 BOM；一行**不得**内嵌换行符。
- 所有控制消息**必须**是合法的 JSON-RPC 2.0 对象，包含 `"jsonrpc":"2.0"` 字段。
- 消息分四类：
  1. **请求（Request）**：含 `id`，`method`，`params`（对象形式）——智能体/客户端 → 设备；
  2. **成功响应（Result）**：含与请求相同的 `id` 与 `result` 对象——设备 → 调用方；
  3. **错误响应（Error）**：含与请求相同的 `id` 与 `error` 对象——设备 → 调用方；
  4. **通知（Notification）**：无 `id`——设备 → 客户端的单向推送（`hello`、`event`）。
- `method`（方法名）与 BMAHS 动作名一致：小写，可含 `.`（如 `ui.start`、`stream.join`）——JSON-RPC 2.0 允许。
- `params` **必须**使用**对象形式**（Named Params），**不得**使用数组位置参数。
- 收到无法解析的行（非法 JSON、缺 `jsonrpc` 字段、`jsonrpc` 不为 `"2.0"`）：设备**必须**回错误响应 `code=-32600`（Invalid Request）；无法解析出 `id` 时 `id=null`。
- 客户端**必须**忽略来自设备的未知 `method` 通知。
- 同一 TCP 连接上**必须**支持请求流水线（pipelining）：响应顺序不必与请求顺序一致，按 `id` 关联。



### 8.2 请求（智能体/协议客户端 → 设备）

```json
{"jsonrpc":"2.0","id":1,"method":"brightness","params":{"agent":"alice","level":40}}
```


| 字段        | 必须  | 说明                                                      |
| --------- | --- | ------------------------------------------------------- |
| `jsonrpc` | 是   | 固定 `"2.0"`                                              |
| `id`      | 是   | 字符串或整数；**不得**为 `null`；同一连接内发起方保证唯一                      |
| `method`  | 是   | BMAHS 动作名（见 §10.4 通用动作、品类文档业务动作、§13.3 UI 动作、§14.4 端点动作） |
| `params`  | 是   | **对象**。公共参数 + 该动作 `operations[].args` 声明的业务参数           |


**公共** `params` **字段**：


| 字段      | 必须                | 说明                                 |
| ------- | ----------------- | ---------------------------------- |
| `agent` | 控制类应当             | 智能体稳定标识（建议 `[a-z0-9-]`）。只读方法缺失不得拒绝 |
| `token` | 仅 exclusive 受管时必须 | `occupy` 成功返回的占用令牌（§11.3）          |


**参数校验规范**（与 v1.0 一致）：`params` 中出现 `operations` 未声明的业务参数名，设备**应当**忽略或回 `bad-arg`；`required` 缺失、类型不符、越出 `min`/`max`、不在 `enum`、不满足 `any_of`：**必须**回错误响应，`error.data.bmahs_code="bad-arg"`（JSON-RPC `code=-32602` 或 `-32006`，见第 9 章）。

### 8.3 成功响应（设备 → 调用方）

```json
{"jsonrpc":"2.0","id":1,"result":{"state":"online","holder":"alice","level":40}}
```

- `result` **必须**是对象；原 1.x 报文中的 `ok:true` / `action` 字段**废止**（由 JSON-RPC 信封的 `result` 与请求 `method`/`id` 隐含）。
- `result` 内容 = 该方法 `operations[].returns` 声明的字段（见 §10.3）。
- exclusive 占用方控制成功时**应当**在 `result` 中回显 `token`；`last-wins` **不得**回传占用 `token`。



### 8.4 错误响应（设备 → 调用方）

```json
{"jsonrpc":"2.0","id":2,"error":{"code":-32001,"message":"书房手机正被 alice 占用，租约约 42 秒后到期","data":{"bmahs_code":"occupied","retryable":true,"holder":"alice","until":1712345738}}}
```


| 字段              | 必须  | 说明                                                                                      |
| --------------- | --- | --------------------------------------------------------------------------------------- |
| `error.code`    | 是   | **整数**，JSON-RPC 错误码（映射见第 9 章）                                                           |
| `error.message` | 是   | **自然语言**失败原因短句；**不得**只回与错误码相同的无信息词                                                      |
| `error.data`    | 是   | 对象，**必须**含 `bmahs_code`（字符串）与 `retryable`（bool）；**可以**附加该错误码的关联字段（如 `holder` / `until`） |




### 8.5 通知（设备 → 客户端）

`hello` **通知（必须）**——TCP 连接建立后设备**立刻**发送的第一行，取代 1.x 的普通 JSON `hello`：

```json
{"jsonrpc":"2.0","method":"hello","params":{
  "protocol":"bmahs/1.2",
  "type":"light","service":"light/1","id":"acme-lamp-00a1",
  "name":"客厅灯",
  "summary":"这是客厅的吸顶灯。智能体可开关灯光、把亮度设到 0–100%。本灯为 last-wins：直接发命令即可。",
  "hint":"直接调用 on、off、brightness。不必 occupy。",
  "capabilities":["on","off","brightness","describe","info","who"],
  "operations":[],
  "security":{"scope":"lan","auth":"none","occupancy":"last-wins","allow":["local-light-control"],"deny":["exec","network-fetch","cloud-upload","write-filesystem"],"confirm":[],"notes":"只控制本灯的开关与亮度。后来的控制立即生效。"},
  "state":"online","busy":false,
  "control":"tcp://192.168.1.42:9527"
}}
```

- 通知**不得**包含 `id`；客户端收到后**不得**回任何响应。
- `params` 字段集与 1.x `hello` 完全一致（`protocol` / `type` / `service` / `id` / `name` / `summary` / `hint` / `capabilities` / `operations` / `security`（含 occupancy）/ `endpoints`（有端点时）/ `state` / `busy` / `event`（应当）/ `holder`（有则必须）/ `control` / `hb` / `width`、`height`（有 ui 时应当））。
- `params` **不得**包含 `token` 或未开流的 `stream` / `ui` URI。

`event` **通知（可选）**——设备状态变化推送（如租约到期、被动拆流）：

```json
{"jsonrpc":"2.0","method":"event","params":{"event":"occupy","holder":"alice","state":"online","busy":true}}
```

声明实现 `event` 通知的设备**应当**在 `hello` 通知 `params` 中以 `notifications:["event"]` 声明；客户端**不得**依赖 `event` 通知实现正确性（应以轮询 `who` / `describe` 为准）。

### 8.6 批量调用

JSON-RPC 2.0 批量数组（`[...]`）**不得**使用——控制通道为逐行单消息语义，便于嵌入式设备解析。

---



## 9. 错误码规范



### 9.1 BMAHS 错误码 → JSON-RPC 错误码映射（必须）


| BMAHS `bmahs_code` | JSON-RPC `code`              | `retryable` | 触发条件                                             |
| ------------------ | ---------------------------- | ----------- | ------------------------------------------------ |
| `unknown-action`   | **-32601**（Method not found） | false       | `method` 不在 `operations` 中                       |
| `bad-arg`          | **-32602**（Invalid params）   | false       | 参数缺失、类型或范围错误；对接时 kind/media 不匹配                  |
| `parse-error`      | **-32700**                   | false       | 行不是合法 JSON                                       |
| `invalid-request`  | **-32600**                   | false       | 非法 JSON-RPC 信封（缺 `jsonrpc`、`method` 非字符串等）       |
| `internal-error`   | **-32603**                   | false       | 设备内部错误                                           |
| `occupied`         | **-32001**                   | true        | **仅 exclusive**：已被其它智能体占用。`last-wins` 控制**不得**使用 |
| `offline`          | **-32002**                   | true        | 设备已离线或即将退出                                       |
| `busy`             | **-32003**                   | true        | 暂时无法执行，或端点会话已满且 `preempt=false`                  |
| `unauthorized`     | **-32004**                   | false       | exclusive 的 `token` 缺失或不匹配                       |
| `denied`           | **-32005**                   | false       | 触犯 `security.deny` 或未过 `confirm`                 |
| `bad-state`        | **-32006**                   | false       | 方法在当前状态下不可用（如未 `ui.start` 即 `tap`）               |


**规范性要求**：

- 设备**必须**在 `error.data.bmahs_code` 中回传 BMAHS 字符串错误码；客户端**应当**以 `bmahs_code`（而非裸整数）作为稳定判据。
- JSON-RPC 保留区间 `-32768 ~ -32000` 中的 `-32700 / -32600 / -32601 / -32602 / -32603` 含义与 JSON-RPC 2.0 规范一致；BMAHS 专用码占用 `-32001 ~ -32006`。
  > **注意**：错误码 `busy` 与公告字段 `busy` 同名不同义。

---



## 10. 设备描述与自述规范



### 10.1 三份必备描述

每台 BMAHS 设备**必须**提供以下三份描述，供智能体在调用前以自然语言理解设备：

1. **自然语言自述**（`name` / `summary` / `hint`）；
2. **操作清单**（`operations`）；
3. **安全边界**（`security`）。

UDP `announce` 仅携带摘要（受 1400 字节限制）；完整内容置于 `hello` 通知参数，并可通过 `describe` 方法再次获取。

### 10.2 自然语言自述（必须）

**原则**：大模型按语义选设备与填参数；稳定机器码（`id` / `type` / `service` / `method` / `bmahs_code`）保持英文标识；**凡供选型、决策、填参、读结果的说明文字，必须是完整自然语言句子**（建议与用户界面同一语言；本规范示例使用简体中文）。


| 字段               | 位置                      | 必须  | 写作要求                                                                 |
| ---------------- | ----------------------- | --- | -------------------------------------------------------------------- |
| `name`           | announce / hello / TXT  | 是   | 用户可读显示名（如「客厅灯」）；**禁止**仅写型号码、SKU 或无语义内部代号                             |
| `summary`        | announce（应当）/ hello（必须） | 见左  | 一两句自述：是什么设备、主要能做什么、使用注意（如是否须占用）。UDP 建议 ≤ 120 字                       |
| `hint`           | hello 通知 params         | 应当  | 给模型的使用提示：`last-wins` 写「直接调方法」；`exclusive` 写「先 occupy，任务结束必须 release」 |
| `security.notes` | hello / describe        | 是   | 边界自然语言说明；**禁止**空串                                                    |
| `error.message`  | 错误响应                    | 是   | 给人/模型看的失败原因短句；**不得**只回与错误码相同的无信息词                                    |


**附加规则**：

1. **发布即自述**：`announce` 的 `name` + `summary` 应使智能体未连 `control` 即可判断「要不要连这台」。
2. **机器码 ≠ 说明**：不得以 `type=light` 代替 `summary`；不得以 `method=on` 代替 `operations[].description`。
3. **可执行**：说明应写清前置条件（`last-wins` 不必 occupy；`exclusive` 须 occupy 并带 token）、互斥参数、常见失败。
4. **勿塞密钥**：自然语言字段**禁止**写入密码、`token`、账号、流 URI。
5. **语言稳定**：同一设备生命周期内 `summary` / 主要 `description` 不得频繁改写到改变语义；能力变化应升 `service` 或更新 `operations` 并立即重新 `announce`。

Bonjour TXT 中的 `summary` 若放入**应当**截断（建议 ≤ 80 字），完整语义以 `hello` 通知为准。

### 10.3 操作清单 `operations`（必须）

`operations` 为智能体可调用的**全部**方法。规范要求：

- 未出现在清单中的 `method`，设备**必须**拒绝（`unknown-action`，JSON-RPC `-32601`）；
- 智能体运行时**必须**把 `operations` 转换为工具 schema：工具说明取自 `description`，参数定义**只**取自 `args`，返回说明**只**取自 `result` / `returns`；
- 新设备**必须**使用对象数组；对遗留字符串数组形式的 `args` / `returns`，智能体仅作兼容理解（`type=string`、`required=false`、`description=""`），并**应当**再调 `describe` 要求完整清单。

**operations 项字段**（`name` 即 JSON-RPC `method`）：


| 字段            | 类型       | 必须  | 说明                                  |
| ------------- | -------- | --- | ----------------------------------- |
| `name`        | string   | 是   | 方法名，与请求 `method` 相同（机器码），小写，可含 `.`  |
| `description` | string   | 是   | **自然语言**：做什么、何时用；禁止空串或仅重复 `name`    |
| `args`        | object[] | 是   | 参数对象列表；无参必须为 `[]`                   |
| `any_of`      | string[] | 可以  | 这些参数名至少提供一个；都未提供则 `bad-arg`         |
| `result`      | string   | 是   | **自然语言**：成功时模型应如何理解返回               |
| `returns`     | object[] | 是   | 成功响应 `result` 对象会出现的字段；无额外字段则为 `[]` |


**args[] / returns[] 项字段**：


| 字段            | 类型        | 必须        | 说明                                                                                             |
| ------------- | --------- | --------- | ---------------------------------------------------------------------------------------------- |
| `name`        | string    | 是         | `params`（args）或 `result`（returns）中的字段名                                                         |
| `type`        | string    | 是         | `string` / `int` / `number` / `bool`；`returns` 嵌套 JSON 可用 `object` / `array`，细节写 `description` |
| `required`    | bool      | 是（仅 args） | 缺省不得省略；`returns` 不写                                                                            |
| `description` | string    | 是         | **自然语言**：含义、填法、单位、与兄弟参数关系；禁止空串                                                                 |
| `min` / `max` | number    | 数值应当      | 闭区间；有上下限就必须写                                                                                   |
| `enum`        | string[]  | 枚举应当      | 有固定集合就必须写                                                                                      |
| `unit`        | string    | 可以        | 如 `%`、`K`、`s`、`Hz`                                                                             |
| `example`     | 与 type 一致 | 应当        | 一个合法示例                                                                                         |
| `default`     | 与 type 一致 | 可以        | 省略时设备使用的默认值                                                                                    |


**operations → JSON Schema / 工具 schema 映射**（不得另编参数）：


| `operations`                                                                         | 工具 schema                     |
| ------------------------------------------------------------------------------------ | ----------------------------- |
| `name`                                                                               | 函数 / tool / JSON-RPC method 名 |
| `description`                                                                        | 工具说明                          |
| `args[].name` + `type` / `min` / `max` / `enum` / `description` / `example` / `unit` | 参数属性 / JSON Schema 属性         |
| `args` 中 `required=true` 的 `name`                                                    | 必填参数列表                        |
| `any_of`                                                                             | 写入工具说明，并在发请求前检查               |
| `result` + `returns`                                                                 | 不作入参；调用后按 `result` 对象字段读响应    |


**业务动作示例**（`last-wins` 灯，**不要**再写「须先 occupy」）：

```json
{
  "name": "brightness",
  "description": "把灯的亮度调到指定百分比；看电影等需要调暗时使用。后来的设置立即覆盖先前的。",
  "args": [
    {
      "name": "level",
      "type": "int",
      "required": true,
      "min": 0,
      "max": 100,
      "unit": "%",
      "example": 40,
      "description": "亮度，0 最暗、100 最亮"
    }
  ],
  "result": "成功时 result 对象含开关状态与当前亮度",
  "returns": [
    {"name": "state", "type": "string", "enum": ["on", "off"], "description": "灯是否亮着", "example": "on"},
    {"name": "level", "type": "int", "min": 0, "max": 100, "unit": "%", "description": "当前亮度", "example": 40}
  ]
}
```



### 10.4 通用方法



#### 10.4.1 必选范围


| 方法         | 所有设备   | `exclusive` 另加 | 说明                            |
| ---------- | ------ | -------------- | ----------------------------- |
| `describe` | **必须** | —              | 权威 operations / security / 自述 |
| `info`     | **必须** | —              | 精简身份                          |
| `who`      | **必须** | —              | 最后控制者与活动流；`exclusive` 另含租约    |
| `occupy`   | 不必须    | **必须**         | 仅独占策略签发 token                 |
| `release`  | 不必须    | **必须**         | 仅独占策略归还独占                     |


- `last-wins` 设备**可以**实现不签发 `token` 的 `occupy` / `release` 空操作（仅更新/清除 `holder`），以兼容旧客户端；**不得**因此要求智能体先调用它们。
- 未实现 `occupy` / `release` / `register` 时，对相应请求**必须**回 `unknown-action`。
- 有 `input` 端点的设备**应当**另实现 `stream.join`（§14.3）；所有声明 `endpoints` 的设备**必须**实现该端点 `open` / `close` 所指方法（缺省 `stream.start` / `stream.accept` / `stream.stop`）。



#### 10.4.2 标准形状定义


| 方法         | 作用                          | `params`（公共 `agent` / `token` 除外） | 成功 `result`                                                                                                             |
| ---------- | --------------------------- | --------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `describe` | **权威来源**：完整操作清单与安全边界        | `{}`                              | `operations`、`security`、`id`、`type`、`service`、`name`、`summary`、`hint`、`state`、`occupancy`、`holder`（若有）、`streams`（若有）    |
| `info`     | **精简**描述：是什么、什么状态           | `{}`                              | `id`、`type`、`service`、`name`、`summary`、`model`、`state`、`occupancy`、`holder`（若有）                                         |
| `who`      | **谁在用**：最后控制者与活动媒体会话        | `{}`                              | `id`、`name`、`type`、`service`、`state`、`occupancy`、`holder`（若有）、`until` / `lease_security`（仅 exclusive 占用中）、`streams`（应当） |
| `occupy`   | 取得独占权并签发 token（仅 exclusive） | `ttl`（可选，10–9999，见 §11.3）         | `state`、`event`、`busy`、`holder`、`until`、`lease_security`、`token`                                                        |
| `release`  | 归还独占权、作废 token（仅 exclusive） | `{}`                              | `state`（`online`）、`event`（`release`）、`busy`                                                                             |




#### 10.4.3 只读方法语义边界（必须区分）


| 方法         | 与其它方法的差异                                                                       | 需要 token | 改变占用 / holder |
| ---------- | ------------------------------------------------------------------------------ | -------- | ------------- |
| `describe` | 唯一保证返回**完整** `operations` / `security`                                         | 否        | 否             |
| `info`     | **可以**不含完整 `operations` / `security`                                           | 否        | 否             |
| `who`      | 不返回 `operations` / `security`；`holder` 缺省表示最近无人控制（last-wins）或当前无人占用（exclusive） | 否        | 否             |


`holder` **与** `streams` **定义**：

- `holder`：最后一条**控制**调用的 `agent`（last-wins），或当前占用方（exclusive）；无则省略。
- `streams`：活动端点会话 `[{id, endpoint, agent, since}]`，**不含** URI。
- 问「谁在调音量」看 `holder`；问「谁在拉这条端点」看 `streams`。

`announce.capabilities` **应当**包含设备实际实现的通用方法名（至少 `describe,info,who`）。

### 10.5 安全边界 `security`（必须）

`security` 是设备承诺的能力上限。智能体**不得**请求 `deny` 中的能力；设备收到越界请求**必须**拒绝并回 `denied`（`-32005`）。


| 字段                | 类型       | 必须     | 说明                                                                           |
| ----------------- | -------- | ------ | ---------------------------------------------------------------------------- |
| `scope`           | string   | 是      | 网络范围：`lan` / `local` / `wan`（开放 `wan` 须另在文档说明）                               |
| `auth`            | string   | 是      | 传输/身份鉴权：`none` / `token` / `tls`。**不是**占用策略                                  |
| `occupancy`       | string   | 是（1.2） | `last-wins` 或 `exclusive`。UDP / hello / describe **必须**出现。缺省按 `exclusive` 理解 |
| `allow`           | string[] | 应当     | 明确允许的能力标签                                                                    |
| `deny`            | string[] | 是      | 明确禁止的能力。**建议**至少覆盖：任意读盘、任意写盘、执行命令、联网拉取、云上传、摄像头/麦克风偷采                         |
| `confirm`         | string[] | 可以     | 需用户确认后才执行的方法名                                                                |
| `confirm_timeout` | int      | 可以     | 需确认动作的最长等待秒数，范围 **5–300**，缺省 **30**                                          |
| `notes`           | string   | 是      | **自然语言**边界说明；禁止空串                                                            |


**规范约束**：

- `auth` 与 `occupancy` **不得**互相替代：`auth=none` 的设备仍可为 `exclusive`（仅靠占用 token 互斥，无 TLS）；`last-wins` 设备**不得**再要求控制调用携带占用 token。
- `announce.security` / Bonjour `security` 仅带摘要对象；TXT 写为 `security=lan,none,last-wins`。
- UDP / TXT **不得**携带占用令牌或流 URI。



### 10.6 用户确认机制（`security.confirm`，可选）

`security.confirm` 列出的方法，设备**必须**在本次执行前取得**本地**用户确认：

1. **确认通道由设备本地提供**（物理按键、设备屏幕弹窗、厂商官方 App 等）；本协议**不**规定其形态，也**不**新增控制方法。
2. 设备收到需确认调用后**最多等待** `confirm_timeout`（缺省 30 秒，可配置 5–300 秒），等待期间**不回复**该请求（即不发送对应 `id` 的响应）。
3. 等待期内完成本地确认 → 正常执行；超时或用户否决 → 错误响应 `denied`（`-32005`），`retryable=true`。
4. 设备**应当**在等待期间给出本地提示。
5. 智能体**应当**在调用前向用户说明将要做什么；**不得**因用户未响应而高频重试。
6. 智能体的等待超时**不得**短于设备公告的 `confirm_timeout`。
7. 采集类端点（麦克风、摄像头）的开流方法即使设备为 `last-wins`，也**应当**列入 `confirm`。音箱被灌流不必确认。

---



## 11. 占用策略与状态机

设备**必须**在本机进程内存中维护生命周期与占用状态；**不得**写入路由器或磁盘。状态变化后**应当**立即重发 `announce`（或发 `goodbye`）。地址变化按 §6.4 处理；`id` 不变，未过期的 exclusive `token` 不因换 IP 作废。

### 11.1 在线状态机（所有设备）

```
  offline ──开始 announce──► online ──goodbye / 进程退出──► offline
```


| 状态        | 含义                   |
| --------- | -------------------- |
| `offline` | 未入网或即将退出；发 `goodbye` |
| `online`  | 正在发布，可被发现、可被控制       |


1.2 **废止** `registered` / `managed` 两个状态值（兼容处理见第 19 章）。

**公开状态字段**：


| 字段                         | 位置                               | 说明                                                                                    |
| -------------------------- | -------------------------------- | ------------------------------------------------------------------------------------- |
| `state`                    | announce / hello / TXT / goodbye | `online` / `offline`                                                                  |
| `event`                    | 应当                               | 最近一次变迁：`online` / `offline`；exclusive 另可 `occupy` / `release`                         |
| `occupancy`                | hello / describe 必须；announce 应当  | 与 `security.occupancy` 一致                                                             |
| `holder`                   | 有最后控制者或占用方时必须                    | last-wins：最后一条控制的 `agent`；exclusive：当前占用方                                             |
| `busy`                     | 必须                               | `true` 当且仅当：exclusive 当前被占用，**或**存在活动 UI 流 / 活动 `streams`                             |
| `until` / `lease_security` | exclusive 占用中应当                  | 同 §11.3；last-wins **不得**用它们挡控制                                                        |
| `agent`                    | 控制调用应当                           | 智能体稳定标识（建议 `[a-z0-9-]`）。只读方法缺失不得拒绝；last-wins 控制缺失时设备**应当**仍执行，`holder` 记为 `anonymous` |
| `token`                    | **仅 TCP**，仅 exclusive            | occupy 成功及占用方后续控制 / `release` / UI 流握手                                                |


**规范性说明**：`release` 是 exclusive 的**方法**而非常驻状态——成功后 `state` 仍为 `online`，`event=release`，`holder` 省略（除非仍有活动流，仅影响 `busy`/`streams`）。

### 11.2 `last-wins`（最后控制生效）

适用于家用灯、开关、多数音箱的音量/切歌等瞬时状态控制。协议客户端（含网关南向）与其它智能体走**同一套**规则，无特权通道。

**规范性要求**：

1. **不要求** `occupy`；**不签发、不校验**占用 `token`。
2. 任何带（或缺省）`agent` 的业务控制**立即执行**，并更新 `holder`；后来者覆盖先来者。设备对控制**不得**回 `occupied`。
3. 并发控制按到达顺序串行；后写覆盖先写。
4. `holder` 仅为公示。多步任务中智能体**应当**在后续步骤前调用 `who`；若 `holder` 已不是自己，**应当停止**后续步骤。设备本身不拒绝旧 agent 的下一条调用。
5. `occupy` / `release` 非必须。若实现：`occupy` 仅设 `holder`、不回 `token`；`release` 仅当调用方为当前 `holder` 时清除 `holder`。
6. 控制面更换 `holder` **不得**拆除已建立的媒体端点会话（§14.5）。
7. 声明了 `ui` 的设备**不得**使用本策略。

**示例**：

```json
{"jsonrpc":"2.0","id":1,"method":"brightness","params":{"agent":"bob","level":80}}
{"jsonrpc":"2.0","id":1,"result":{"state":"online","holder":"bob","level":80}}
{"jsonrpc":"2.0","id":2,"method":"who","params":{"agent":"alice"}}
{"jsonrpc":"2.0","id":2,"result":{"state":"online","occupancy":"last-wins","holder":"bob","streams":[]}}
```



### 11.3 `exclusive`（独占 + token）

适用于带 `ui` 的设备、锁、以及需要互斥编排的入口（如网关本体的发布/配对）。

**状态机**：

```
  online（空闲）── occupy / 空闲时第一条控制 ──► online（busy，持有 token）
       ▲                                              │
       └──────── release / 有限租约到期 ─────────────────┘
```


| 项          | 值                                               |
| ---------- | ----------------------------------------------- |
| 默认租约       | **60 秒**：未带 `ttl` 的 `occupy`，`until = now + 60` |
| `ttl` 合法范围 | **10–9999**；`9999` = 无限期；越界回 `bad-arg`          |
| 有限租约       | 到期自动空闲，旧 `token` 作废                             |
| 无限期        | `lease_security=9999`，`until=0`，须显式 `release`   |
| 刷新         | 有限租约下，占用方后续**带 token** 的调用刷新 `until`            |
| 卡住恢复       | 默认 60 s 到期自动兜底；仅 `ttl=9999` 且丢失 token 时，重启设备进程  |


**占用令牌** `token` **规范**：

1. `occupy` 成功（或空闲时第一条控制自动受管）时签发；**应当** ≥ 16 个十六进制字符。
2. 此后控制、`release`、UI 流握手**必须**携带同一 `token`；缺失或不匹配：`unauthorized`（`-32004`）。
3. 同一 `holder` 再次 `occupy` 且 token 正确：刷新租约，返回同一 `token`。
4. `release` 或有限租约到期后旧 token **立即作废**。
5. **禁止**把 `token` 写入 UDP / TXT / `hello` / `who` / `describe`。
6. `token` 与签发时的 `agent` **绑定**；不一致一律 `unauthorized`。
7. 设备**必须**至少支持 **2 路**并发 TCP（占用方控制 + 其它方只读）；只读方法在任何连接上可调用。
8. 受管期间其它 `agent` 的控制：错误响应 `occupied`（`-32001`），`data` 附 `holder` / `until`，不含 token。
9. 协议层**不得**提供任意智能体强夺；强清占用的标准手段是**重启设备**。媒体端点的抢占见 §14.5，不经过占用锁。

**示例**：

```json
{"jsonrpc":"2.0","id":1,"method":"occupy","params":{"agent":"alice"}}
{"jsonrpc":"2.0","id":1,"result":{"state":"online","event":"occupy","busy":true,"holder":"alice","until":1712345738,"lease_security":60,"token":"a1b2c3d4e5f60708"}}
{"jsonrpc":"2.0","id":2,"method":"tap","params":{"agent":"eve","x":10,"y":20}}
{"jsonrpc":"2.0","id":2,"error":{"code":-32001,"message":"书房手机正被 alice 占用，租约约 42 秒后到期","data":{"bmahs_code":"occupied","retryable":true,"holder":"alice","until":1712345738}}}
{"jsonrpc":"2.0","id":3,"method":"release","params":{"agent":"alice","token":"a1b2c3d4e5f60708"}}
{"jsonrpc":"2.0","id":3,"result":{"state":"online","event":"release","busy":false}}
```



### 11.4 存活检测与脱网

本版**不**设独立心跳报文；发现层以周期 `announce` 充当存活信号。


| 参数               | 默认值                           | 说明          |
| ---------------- | ----------------------------- | ----------- |
| 稳态 `announce` 间隔 | **5 秒**                       | 硬性下限，不得调小   |
| 无心跳删除时限          | `clamp(12 × hb, 60 秒, 30 分钟)` | 超时从列表删除     |
| 删除时限上限           | **30 分钟**                     | 低功耗调大间隔时的封顶 |


出厂默认间隔 5 秒；**只允许调大**，调大时**必须**以 `hb` 字段公告。智能体**不得**要求每台设备另开 TCP 心跳。


| 通道            | 机制            | 行为                                      |
| ------------- | ------------- | --------------------------------------- |
| 发现层           | 稳态 `announce` | 超过删除时限 → 从列表删除该 `id`，丢弃 exclusive token |
| 发现层           | `goodbye`     | 立刻删除                                    |
| 控制层 exclusive | 有限租约          | 到期空闲，旧 token 作废                         |
| 控制层 exclusive | `ttl=9999`    | 不自动到期                                   |
| 控制层           | TCP 断开        | **不等于**离线 / `release` / 停媒体流            |
| 媒体 TCP        | 断开            | 该端点会话终止（§14.5）                          |


`last-wins` 无租约可卡死控制权；exclusive 无限期占用丢失 token 时，恢复办法仍是重启该 BMAHS 设备。

---



## 12. 智能体与协议客户端义务（必须）

实现 BMAHS 的智能体 / Agent 运行时 / 协议客户端**必须**遵守：

1. 收到 `hello` 通知后，仅把 `operations` 登记为可用方法；**必须**把 `name` / `summary` / `hint` / 各 `description` / `result` / `security.notes` 交给模型。参数 schema **必须**来自 `args`。把 `security.deny` / `confirm` / `occupancy` 当作硬约束。
2. 发现列表选型优先使用 `name` + `summary`。
3. **先读** `security.occupancy`（及 announce 摘要）：
  - `last-wins`：直接发业务方法调用，`params` 带 `agent`；**不要**走 occupy-token-release；不要因清单中没有 `occupy` 而拒绝控制。多步任务每步前调 `who`；`holder` 变了即停。
  - `exclusive`：先查是否已被占用；使用前 `occupy` 并保存 `token`；后续控制与 `release` 带同一 `token` 与 `agent`；任务结束（含失败/取消）**必须** `release`。默认 60 s 租约兜底；仅 `ttl=9999` 卡住时才需重启设备。
4. 网关等南向使用设备时是普通 `agent`，**循环同一套协议**，不得另开特权控制口：对 `last-wins` **不得**再自动 occupy；对 `exclusive` 可代 occupy，但 token 留在运行时，**不得**交给模型。
5. 收到 `goodbye`，或超过删除时限未收到 `announce` 更新，从列表删除该 `id`，丢弃对应 token。
6. 未知 `service` 时只展示（`describe` / `info` / `who`），**不得**猜测未声明的 `method`。
7. **不得**把 `token`、流 URI 写入组播、日志聚合或离开本机的遥测；**不得**将其放入模型上下文。
8. 无 `ui` **不得**猜测画面通道；有 `ui` 则仅按第 13 章收帧；`tap` / `swipe` 按**当前帧**逻辑分辨率映射。
9. 无 `endpoints` **不得**猜测媒体通道；有则按第 14 章由**协议客户端**对接两端点：优先 `stream.join`（Sink 自连），否则客户端中继。**模型只决定「把谁接到谁」，不搬字节。** 真实 BMAHS 两端不必经网关产品的 `route`；一端为网关虚拟设备时，对该虚拟设备的 `control` 发同一套对接。
10. **不得**要求智能体理解虚拟设备背后的蓝牙 / GATT 等私有协议。
11. **不得**使用 JSON-RPC 批量数组（§8.6）；`id` 关联的响应与请求必须在同一 TCP 连接上匹配。
12. 收到错误响应时**应当**以 `error.data.bmahs_code` 判定错误类别并决定重试策略（`retryable=false` 的错误不得自动重试）。

---



## 13. UI 剖面（可选，声明则必须实现）

适用于有可操作画面的设备（手机、平板、带屏锁、车机、示教器、触摸面板等）。无操作界面的设备**不得**声明 `ui`。

**强制规则**：声明 `ui` 的设备，`security.occupancy` **必须**为 `exclusive`。**不得**对画面流使用 `last-wins`（两路点击不能叠加在同一块屏上）。

### 13.1 声明义务

有可操作画面的设备**必须**：

- `occupancy=exclusive`；
- `announce.capabilities` 含剖面标签 `ui`（有触控再加 `tap`、`swipe`）；
- `hello` 通知 `params.operations` 含 `ui.start`、`ui.stop`；
- 给出当前可操作画面的**逻辑分辨率**（`width` × `height`，像素）；
- 实现本章规定的二进制 UI 流。

声明 `ui` 却未实现 UI 流，或仍以控制 JSON / base64 传帧，视为**违反协议**。

### 13.2 双通道隔离


| 通道     | 编码                          | 用途                                                           |
| ------ | --------------------------- | ------------------------------------------------------------ |
| 控制 TCP | 一行一个 JSON-RPC 2.0 消息 + `\n` | `occupy`、`ui.start` / `ui.stop`、`screenshot`、`tap` / `swipe` |
| UI 流   | **非 JSON 二进制帧**             | 只传画面；先做占用 token 握手再出帧                                        |


`ui` URI、帧数据、`token` **不得**出现在 UDP、Bonjour TXT、`hello`、`who`、`describe`。`hello` 通知**不得**预先给出 UI 会话地址。

### 13.3 控制方法（JSON-RPC，必须 occupy + token）


| 方法              | 必须性 | 说明                                                                            |
| --------------- | --- | ----------------------------------------------------------------------------- |
| `ui.start`      | 必须  | 启动 UI 流；成功 `result` 中返回 `ui` URI 与本次出流实际 `width` / `height` / `codec` / `fps` |
| `ui.stop`       | 必须  | 停止 UI 流，断开占用方，作废本次 URI                                                        |
| `screenshot`    | 应当  | 不得在控制 JSON 里回传整图或 base64                                                      |
| `tap` / `swipe` | 可选  | 与当前帧同一坐标系                                                                     |


示例：

```json
{"jsonrpc":"2.0","id":4,"method":"ui.start","params":{"agent":"alice","token":"a1b2c3d4e5f60708"}}
{"jsonrpc":"2.0","id":4,"result":{"ui":"tcp://192.168.1.30:9531","width":390,"height":844,"codec":1,"fps":10}}
```



### 13.4 UI 流二进制协议

连接 `ui.start` 返回的 URI 后：

1. **鉴权**：客户端先发占用令牌 `[u8 token_len][token 字节]`。失败则断开，不出帧。
2. **应答**：设备回 1 字节：`0x00` 成功；其它值失败并断开。
3. **出帧**：

```
[u32 BE payload_len][u16 BE width][u16 BE height][u8 codec][u8 flags][payload]
```


| 字段                 | 说明                               |
| ------------------ | -------------------------------- |
| `payload_len`      | 载荷字节数（大端 u32）                    |
| `width` / `height` | 本帧逻辑宽高，**必须**等于该帧 JPEG 解码后的像素宽高  |
| `codec`            | `1` = JPEG（必须实现）；`2` = H.264（可选） |
| `flags`            | bit0 = 关键帧                       |
| `payload`          | 一帧编码数据；**禁止**再套 JSON             |


**建议参数**：局域网 JPEG 约 5–15 fps、长边 ≤ 720；具体上下限写在 `operations.args`。

### 13.5 分辨率、坐标系与触控

逻辑分辨率是镜像与点击的**唯一**坐标系。必须同时满足：

1. `ui.start` 成功响应 `result` 带回本次实际 `width` / `height`；
2. 每一帧帧头宽高**必须**等于该帧 JPEG 像素尺寸；
3. `hello` 通知**应当**给出当前屏幕逻辑宽高（仍不得带 `ui` URI）；
4. `tap` / `swipe` 与**当前帧**同坐标系；越界回 `bad-arg`。

智能体**不得**只信过期的 `ui.start` 宽高；旋转或缩放后须在下一帧头给出新宽高。

### 13.6 占用与会话生命周期

- `ui.start` / `ui.stop` / `screenshot` / `tap` / `swipe` **必须**处于占用态且带有效 token。
- **同时只允许一路 UI 流**。同一占用方重复 `ui.start`：可以刷新会话或回 `busy`（须在 description 写明）；其它占用方**必须**回 `busy`。
- `release`、租约到期、`goodbye`、进程退出：**必须**停止 UI 流并作废 URI（与媒体端点默认不停流不同）。
- UI 连接 token 无效：断开，不出帧。

`status` 为可选厂商方法，不属于通用方法。

### 13.7 UI 安全要求

- `security.allow` **应当**含 `local-ui-stream`；有触控再加 `local-touch-inject`；
- `ui.start` / `tap` **可以**列入 `confirm`；
- `scope` **应当**为 `lan`；UI 端口只绑局域网地址。

---



## 14. 端点与媒体流剖面（可选，声明则必须实现）

适用于可向其它设备**提供或消费**连续媒体的设备。不参与媒体对接的设备**不得**声明 `endpoints`。

本剖面的规范化对象：**协议客户端如何把一个** `dir=output` **端点接到一个** `dir=input` **端点**。不规定任一网关产品的 `route` / `unroute` 表。

- **真实 BMAHS 两端**：智能体 / 协议客户端按本章对接，**不必**经网关。
- **一端为网关虚拟设备**：对该虚拟设备的 `control` 发同一套对接；字节进入网关是因为该端点实现运行于网关进程。
- `occupancy` 只约束**控制方法**；端点上的活动流是**独立会话**：切歌、调音量、更换 last-wins 的 `holder` **不得**拆流。
- 仅仅声明 `endpoints` **不**使设备变为 `exclusive`。



### 14.1 声明义务

- 在 `hello` 通知 params / `describe` 的 `result` 中提供 `endpoints[]`（完整对象，含 `description`）；
- `capabilities` 含开流方法名；有 `input` 时**应当**含 `stream.join`；
- 开流成功后才返回 `stream` URI（**不得**出现在 UDP / TXT / 未开流的 `hello` / `who` / `describe`）。



### 14.2 端点对象定义


| 字段                 | 类型       | 必须  | 说明                                                              |
| ------------------ | -------- | --- | --------------------------------------------------------------- |
| `id`               | string   | 是   | 如 `audio_out`、`a2dp_in`                                         |
| `dir`              | string   | 是   | `output` 或 `input`                                              |
| `kind`             | string   | 是   | 本版常用 `audio`；亦可 `video` / `frame` / `byte`                      |
| `media`            | string[] | 是   | 至少 1 个 IANA 类型（如 `audio/L16`；`audio/pcm` 为兼容事实写法）               |
| `access`           | string   | 是   | output 用 `provide`，input 用 `consume`                            |
| `max_sessions`     | int      | 应当  | 默认 1                                                            |
| `preempt`          | bool     | 可以  | 会话已满时新开流是否抢占旧流。缺省 `true`（家用投播）；会议录制等可 `false`（回 `busy`）         |
| `description`      | string   | 是   | **自然语言**：该端点产/消费什么、给谁用                                          |
| `open` / `close`   | string   | 应当  | 缺省 output=`stream.start`，input=`stream.accept`，关闭=`stream.stop` |
| `close_on_release` | bool     | 可以  | **仅 exclusive 有意义**。缺省 `false`：`release` 不停媒体流。UI 不适用本字段        |


示例：

```json
{
  "id": "audio_out",
  "dir": "output",
  "kind": "audio",
  "media": ["audio/L16"],
  "access": "provide",
  "max_sessions": 1,
  "preempt": true,
  "description": "正在播放的音乐音频输出，可供其它设备或协议客户端拉取。",
  "open": "stream.start",
  "close": "stream.stop"
}
```



### 14.3 对接规程（必须）

一次对接 = 将**一个 output** 接到**一个 input**，直到停止或被抢占。

**前置条件**（不满足则不得开到一半）：两端 `kind` 相同；`media[]` 有交集（选定一项作为 `format.media`）；各端按该设备 `occupancy` 取得开流权；采集端点若在 `confirm` 中则先取得确认。

**开流权**：


| 设备 occupancy | `stream.start` / `accept` / `join`   |
| ------------ | ------------------------------------ |
| `last-wins`  | 任何能发控制的 agent 可开；不要求 occupy、不带 token |
| `exclusive`  | 仅当前占用方，须带有效 token                    |


**方式 A：Sink 自连（真实设备默认应当采用）**

Sink 作为 BMAHS 客户端去拉取 Source。智能体不经手 URI。

```
协议客户端 → Sink:   stream.join  { params: { peer: {...}, media } }
Sink     → Source: stream.start （Sink 的 agent）
Source   → Sink:   result 含 stream URI + format
Sink 连接到 URI，按 format 拉取字节
```

`stream.join` 请求示例：

```json
{
  "jsonrpc": "2.0",
  "id": 7,
  "method": "stream.join",
  "params": {
    "agent": "alice-runtime",
    "endpoint": "a2dp_in",
    "peer": {
      "id": "bmahs-qqmusicstream-01",
      "control": "tcp://192.168.1.20:9550",
      "endpoint": "audio_out"
    },
    "media": "audio/L16"
  }
}
```

成功响应 `result` 只含 `format` 摘要、公开 `streams` 项，**不含** URI。Source 侧 `streams[].agent` **应当**为 Sink 的设备 `id`。

有 `input` 端点的真实设备**应当**实现 `stream.join`；MCU 做不到则不得声明 `join`，客户端改走方式 B。虚拟 Sink 的 `stream.join` 由网关代码实现。

**方式 B：协议客户端中继（必须总能走通）**

两台设备均不能当 TCP 客户端、或须在客户端转码时：

```
客户端 → Source: stream.start  → result 得到 URI，拉取
客户端 → Sink:   stream.accept → result 得到 URI，灌入
客户端进程拷贝字节（仍不是模型）
```

对端若声明了 `stream.join`，客户端**应当**优先方式 A。

**禁止事项**：

- 模型返回值中出现 PCM、流 URI、占用 token；
- 规定真实设备对接必须先占用某网关再 `route`；
- 智能体把占用 token 当作 `device_token` 转交第三方。

转码、1 拉 N 推流、显示名路由表**不是**发现层对象。客户端可本地复制 PCM；Source 的 `max_sessions` 只约束该设备愿开几路 TCP。

### 14.4 开流、格式与媒体 TCP


| 方法                          | 规范                                                                                              |
| --------------------------- | ----------------------------------------------------------------------------------------------- |
| `stream.start`（output）      | 成功 `result` 含 `stream` URI 与 `format`。端口与 `control` 分开，建议默认 **9532**；**每次开流应当换端口或确保旧 URI 立即作废** |
| `stream.accept`（input，方式 B） | 成功 `result` 含供对端灌入的 URI 与 `format`                                                              |
| `stream.stop`               | 拆除本端该会话                                                                                         |
| 超时                          | 开流后**数秒内**无 TCP 连入：设备**必须**作废该 URI 并停止监听                                                        |


`format` **对象（必须带齐）**：


| 字段                                             | 类型         | 必须        | 说明                   |
| ---------------------------------------------- | ---------- | --------- | -------------------- |
| `mode`                                         | string     | 是         | `raw` 或 `framed`     |
| `media`                                        | string     | 是         | 须与端点 `media[]` 中一项一致 |
| `sample_rate` / `channels` / `bits` / `signed` | int / bool | 音频必须      |                      |
| `endian`                                       | string     | 位深 > 8 必须 | `le` / `be`          |


`framed` 模式：每包 `[u32 BE payload_len][payload]`；**禁止**在 payload 内再套 JSON。

**媒体流 TCP**：客户端连接到未公开的 `stream` URI 后**立即**按 `format` 传载荷，**不做**占用 token / 流票握手（与 1.1 一致）。URI 本身不得出现在发现层；能拿到 URI 即视为已通过开流授权。

**例外**：UI 流仍按 §13.4 做占用 token 握手。对端 `hello` 通知 `params.protocol` 为 `bmahs/1.0` / `bmahs/1.1` 时，协议客户端**应当**按对端版本对媒体流做占用 token 握手（1.0/1.1 规则）。

**禁止**把连续媒体塞进 JSON-RPC 控制消息。

### 14.5 会话生命周期、抢占与停流

设备为每条活动流记录：`id`、`endpoint`、开流者 `agent`、`since`。`who` / `describe` 的 `result` **应当**含 `streams[]`（无 URI）。`announce.busy` 在存在活动流、UI 流或 exclusive 占用时为 `true`。

**不得**因下列原因自动拆媒体流：

- last-wins 更换 `holder`；
- exclusive 的 `release` / 有限租约到期（除非该端点 `close_on_release=true`）；
- 控制 TCP 断开。

**必须**拆流的情形：

- `stream.stop`；
- 对端 TCP 断开；
- `goodbye` / 进程退出；
- 同一 endpoint 上合法的抢占；
- 开流后无人连入超时。

**停流合法者**：

1. 对该会话发 `stream.stop` 的开流者（方式 A 即 Sink；方式 B 即协议客户端）；
2. 同一 endpoint 新的开流 / `join`，且 `preempt=true`（或缺省 true）：新流成功，旧 TCP 断开，旧 URI 作废；
3. 设备自身：`goodbye`、超时、硬件拔除。

`preempt=false` 且会话已满：新开流回 `busy`（`-32003`），旧流不动。

旧流被抢或对端消失的**唯一**信号是 TCP 断开；转发者**必须**拆除这一侧，不得半开着灌。协议**不**在数据面上另发 JSON 通知。

`max_sessions>1` 时先占满，再按抢占规则处理。

**失败情形**：Source `goodbye` 或无心跳删除 → 流 URI 作废，对端应看到 TCP 断开；kind / media 无交集 → `bad-arg` 或 `denied`。

### 14.6 端点安全要求

- `security.allow` **应当**含相应标签（如 `local-audio-stream`）；
- 采集开流**应当**列入 `confirm`；
- `stream` URI **禁止**写入 UDP / TXT / 未开流的 `hello` / `who` / `describe`。

---



## 15. 发现报文定义（UDP，非 JSON-RPC）



### 15.1 `announce`（设备 → 组播）

设备发布「我是谁、怎么连、怎么用」。**不得**在 UDP 中放业务数据、用户数据、`token` 或流 URI。


| 字段                          | 类型       | 必须              | 说明                                          |
| --------------------------- | -------- | --------------- | ------------------------------------------- |
| 公共头                         | —        | 是               | `kind=announce`；`protocol=bmahs/1.2`        |
| `type` / `service` / `name` | string   | 是               | 见 §7.4 / §10.2                              |
| `summary`                   | string   | 应当              | 建议 ≤ 120 字                                  |
| `model`                     | string   | 应当              | 硬件型号                                        |
| `ip` / `ipv6`               | string   | 应当              | 局域网地址；**不得**用 `127.0.0.1`；IPv6 不带 `%zone`   |
| `port`                      | number   | 是               | 与 `control` 端口一致                            |
| `control`                   | string   | 是               | `tcp://…`                                   |
| `capabilities`              | string[] | 是               | 方法名与剖面标签                                    |
| `security`                  | object   | 是               | 摘要：`scope` + `auth` + `occupancy`           |
| `state`                     | string   | 是               | `online`（goodbye 用 `offline`）               |
| `event`                     | string   | 应当              | `online` / `offline` / `occupy` / `release` |
| `busy`                      | bool     | 是               | 见 §11.1                                     |
| `holder`                    | string   | 有则必须            | 最后控制者或占用方                                   |
| `until`                     | number   | exclusive 占用中应当 | 租约到期 Unix 秒；无限期为 `0`                        |
| `hb`                        | number   | 可以              | 稳态间隔秒；缺省 5；调大时必须公告                          |


**发送时机规范**：


| 时机                | 要求                                          |
| ----------------- | ------------------------------------------- |
| 入网且 `control` 已监听 | 连发 **3** 次，间隔约 **0.3 s**                    |
| 稳态                | 默认每 **5 秒**（硬性下限，见 §11.4）                   |
| 收到匹配 `query`      | 抖动 **20–120 ms** 后发 1 次；同一发送方 1 秒内只应答一次     |
| 状态变化              | `state` / `busy` / `holder` / 地址变化时**立刻**再发 |
| 自环                | 忽略自己的 `announce`                            |


示例（`last-wins` 灯）：

```json
{
  "version": 1,
  "protocol": "bmahs/1.2",
  "kind": "announce",
  "timestamp": 1712345678,
  "id": "acme-lamp-00a1",
  "type": "light",
  "service": "light/1",
  "name": "客厅灯",
  "summary": "客厅吸顶灯，可开关和调节亮度。后来的控制立即生效，不必 occupy。",
  "model": "ACME-BULB-1",
  "ip": "192.168.1.42",
  "ipv6": "fd12:3456:789a:1::42",
  "port": 9527,
  "capabilities": ["on", "off", "brightness", "describe", "info", "who"],
  "security": {"scope": "lan", "auth": "none", "occupancy": "last-wins"},
  "control": "tcp://192.168.1.42:9527",
  "state": "online",
  "event": "online",
  "busy": false,
  "hb": 5
}
```

无人控制时**不得**携带 `holder`。

### 15.2 `query`（智能体 → 组播）

```json
{
  "version": 1,
  "protocol": "bmahs/1.2",
  "kind": "query",
  "timestamp": 1712345678,
  "id": "bmahs-ctl",
  "want": "*"
}
```

发出后 **0.2 s** 仍无结果可再发 1 次；总等待 **2–4 s**。同一 `want` 在 **1 秒内**不得重复发送。

### 15.3 `goodbye`（设备 → 组播）

```json
{
  "version": 1,
  "protocol": "bmahs/1.2",
  "kind": "goodbye",
  "timestamp": 1712345678,
  "id": "acme-lamp-00a1",
  "type": "light",
  "service": "light/1",
  "name": "客厅灯",
  "ip": "192.168.1.42",
  "port": 9527,
  "state": "offline",
  "event": "offline"
}
```

**必须**连发 **2** 次，间隔约 **0.3 s**；**必须**同时停止全部 UI 流与媒体会话。

---



## 16. 连接后使用流程（TCP / JSON-RPC）



### 16.1 连接建立

1. 解析 `control`；双栈设备优先连 `ip`（IPv4）。
2. 设备**必须**已在该端口监听（TCP 建议 `::` + `IPV6_V6ONLY=0`；与 §6.2 UDP 的取值相反）。
3. 连接成功后，设备**立刻**发送一行 `hello` 通知（JSON-RPC notification，§8.5），再等待命令。



### 16.2 业务通道约定

- TCP，一行一个 JSON-RPC 2.0 消息，以 `\n` 结束。
- 请求 `method` 为动作名；`params` 至少满足该动作 `args`；控制类**应当**含 `agent`。`exclusive` 受管后还含 `token`；`last-wins` **不得**要求 `token`。
- 成功 → `result` 对象（内容按 `returns`）；失败 → `error` 对象（第 9 章）。
- `describe` / `info` / `who` 见 §10.4；不提供 `register` 亦可。
- **画面与连续媒体不得走本通道**；`params` 字段名与 `operations.args[].name` 对齐。

请求示例：

```json
{"jsonrpc":"2.0","id":1,"method":"brightness","params":{"level":40,"agent":"alice"}}
{"jsonrpc":"2.0","id":2,"method":"tap","params":{"x":10,"y":20,"agent":"alice","token":"..."}}
```



### 16.3 典型时序

```
客户端                                设备
  │ ── TCP connect ─────────────────►  │
  │ ◄─ hello 通知（无 id）────────────  │
  │ ── describe {id:1} ─────────────►  │
  │ ◄─ result: operations+security ──  │
  │（exclusive 设备）                   │
  │ ── occupy {agent, ttl?} ────────►  │
  │ ◄─ result: token, until ─────────  │
  │ ── 业务方法 {token, ...} ────────►  │
  │ ◄─ result / error ───────────────  │
  │ ── release {agent, token} ──────►  │
  │ ◄─ result ───────────────────────  │
```

---



## 17. Bonjour TXT 记录规范

全部为字符串；`capabilities` 用逗号分隔；**不得**含 `token` 或流 URI 键。建议整包 < 400 字节。


| TXT 键                              | 对应 UDP 字段              | 必须             |
| ---------------------------------- | ---------------------- | -------------- |
| `txtvers`                          | 固定 `1`                 | 是              |
| `protocol`                         | `protocol`             | 是（`bmahs/1.2`） |
| `type` / `service` / `id` / `name` | 同名                     | 是              |
| `summary` / `model`                | 同名                     | 应当             |
| `capabilities`                     | `capabilities`         | 是              |
| `security`                         | `scope,auth,occupancy` | 是              |
| `ip` / `ipv6`                      | 同名                     | 应当 / 有则应当      |
| `state`                            | `state`                | 是（`online`）    |
| `event`                            | `event`                | 应当             |
| `busy`                             | `busy`                 | 是（`0` / `1`）   |
| `holder`                           | `holder`               | 有则应当           |
| `hb`                               | `hb`                   | 调大间隔时必须        |


验证命令：

```bash
dns-sd -B _bmahs._tcp local
dns-sd -L "设备显示名" _bmahs._tcp local
```

---



## 18. 一致性要求与实现清单



### 18.1 设备固件 / 嵌入式软件一致性清单

- [ ] 取得 IPv4 / IPv6 并写入 `ip` / `ipv6`
- [ ] 固化 `id`、`type`、`service`、自然语言 `name` / `summary`、`model`
- [ ] 选定并公告 `security.occupancy`（有 `ui` 则必须 `exclusive`）
- [ ] 业务端口双栈监听；按 §15.1 发 `announce`（`protocol=bmahs/1.2`，`state=online`）；稳态间隔默认 5 秒
- [ ] 应答 `query`；地址变化刷新发布（§6.4）；退出发两次 `goodbye` 并停全部流
- [ ] Bonjour `_bmahs._tcp`，TXT 按 §17
- [ ] TCP 连接后立刻发 `hello` **通知**（JSON-RPC，无 id），params 含完整 `operations` / `security`（含 occupancy），不含 token / 流 URI
- [ ] 请求解析符合 JSON-RPC 2.0：`jsonrpc` 校验、`id` 关联、对象形式 `params`、非法请求回 `-32600`
- [ ] 实现 `describe` / `info` / `who`；`exclusive` 另实现 `occupy` / `release` 与 token
- [ ] 错误响应含整数 `code`（第 9 章映射）、自然语言 `message`、`data.bmahs_code` 与 `data.retryable`
- [ ] 不把 `register` 当作必选；不使用 `registered` / `managed`
- [ ] `last-wins`：控制立即执行并更新 `holder`；不回 `occupied`；不发 token
- [ ] `exclusive`：校验 token 与 agent 绑定；默认租约 60 s；至少 2 路 TCP
- [ ] 可选 `confirm`（§10.6）；可选 `event` 通知
- [ ] （有 UI）exclusive + §13 二进制流 + 占用 token 握手；release 必停 UI
- [ ] （有端点）§14：input 宜实现 `stream.join`；媒体 TCP 无握手；URI 仅开流后返回；控制不拆流；抢占按 `preempt`



### 18.2 建议默认端口


| 用途                           | 默认端口                                |
| ---------------------------- | ----------------------------------- |
| `control`（JSON-RPC over TCP） | **9527**                            |
| UI 流                         | **9531**                            |
| 媒体流                          | **9532**（开流响应如实返回；建议每次会话不复用已作废 URI） |




### 18.3 联调验收要点

同一局域网内：

1. 发现应打印 `id`、`occupancy`、`control`、`state=online`；
2. TCP 连上立刻收到 `hello` 通知（含 `jsonrpc:"2.0"`、无 `id`）；
3. 发送非法 JSON-RPC 行应得到 `-32600` 错误；未知方法应得到 `-32601`；
4. `last-wins` 设备不 occupy 即可调用业务方法；响应 `id` 与请求 `id` 一一对应；
5. 对接两端点时，模型侧上下文不应出现流 URI。



### 18.4 禁止行为清单（规范性）

- 不得在组播里发送密码、`token`、流 URI、用户账号、画面；
- 不得把 `announce` 当业务状态推送；
- 不得以 `127.0.0.1` 作为对外 `ip`；
- 不得修改组播地址 / 端口；
- 不得用新 `kind` 代替 `announce` / `query` / `goodbye`；
- 不得把 `register` 写成所有设备的必选方法；不得把 `registered` 写成在线空闲态；
- 不得让 `last-wins` 设备因未 occupy 而拒绝控制；
- 不得规定真实设备对接必须经网关 `route`；
- 不得让模型中继媒体或持有流 URI / token；
- 不得为媒体流再发明流票；不得在媒体 TCP 上强制占用 token 握手（UI 流除外）；
- 不得在 `last-wins` 更换 holder 时拆掉媒体流；
- 不得在控制 JSON 里传整帧图像；
- 不得只用机器码冒充说明；
- 不得用 USB bulk 或纯串口代替 IP 上的发现与 `control`；
- **不得**在控制通道使用 JSON-RPC 批量数组或位置参数（`params` 必须为对象）；

---



## 19. 兼容性规范


| 对端                        | 行为                                                                                                                                                                        |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bmahs/1.2`               | 按本规范处理（JSON-RPC 2.0 控制通道）                                                                                                                                                 |
| `bmahs/1.1` / `bmahs/1.0` | 发现层仍可列出。控制通道按**对端版本**处理：1.1/1.0 使用自定义 JSON 报文（`ok`/`action` 信封），占用视为 `exclusive`；`state=registered` 当作空闲 `online`；`managed` 当作 `online` 且 `busy`；1.1/1.0 的媒体流做占用 token 握手 |
| `version != 1`            | **必须**丢弃                                                                                                                                                                  |
| 未知 `type` / `service`     | 发现层照常列出；使用层可只显示、不控制                                                                                                                                                       |


**编码协商**：发现层 `protocol` 字段声明的是该设备**控制通道**（使用层 TCP）的编码——`bmahs/1.2` 为 JSON-RPC 2.0，`bmahs/1.1` 及以下为自定义 JSON。它**不**表示发现报文本身是 JSON-RPC 2.0：UDP 发现报文按 §7.1 始终是普通 JSON 对象（无 `method` / `params` / `result`，无请求-响应关联）。客户端**必须**按 `hello`（1.2 为通知，1.1/1.0 为响应式对象）的实际形态自动识别，不得假设。

**旧版智能体遇到 1.2 设备**：`hello` 通知含 `method:"hello"` 字段，旧客户端可能无法解析——这是**预期断裂**；应升级客户端。

**1.2 智能体遇到旧版设备**：按 1.1/1.0 规则处理（`exclusive`：occupy + token + release；`register` 可当 `who` 别名）。

**传输安全说明**：局域网占用令牌不是传输层认证。量产若需防伪控，**应当**叠加 TLS；TLS 须通过新的 `service` 修订引入，**不得**静默改变发现语义。JSON-RPC 通道同理：`id` 与 `method` 明文可见，敏感场景应叠加 TLS 或本地链路加密。

---



## 20. 安全性考虑

1. **发现层保密边界**：UDP / Bonjour TXT 为明文广播，**不得**承载任何敏感信息（token、流 URI、账号、画面、业务数据）。
2. **token 的定位**：占用令牌仅实现**局域网内控制互斥**，不是身份认证，也不是传输加密；**不得**离开本机（日志聚合、遥测、模型上下文）。
3. **JSON-RPC 层注意**：`id` 可被用于关联探测；设备**不得**在 `hello` / 错误响应中泄露内部路径、堆栈或固件版本细节（`model` 字段除外）；错误 `message` 面向用户，**不得**包含调试堆栈。
4. **媒体 URI 的定位**：`stream` URI 仅在开流成功后返回，持有 URI 即视为已通过开流授权；未公开 URI 不得出现在任何发现层载体。
5. **采集类端点**：麦克风、摄像头开流**应当**列入 `confirm`，由本地用户确认；等待期内不回复请求。
6. **危险能力默认拒绝**：`security.deny` **建议**至少覆盖任意读盘、任意写盘、执行命令、联网拉取、云上传、摄像头/麦克风偷采。
7. **网络范围**：`scope=lan` 设备应只绑定局域网地址（UI 端口、媒体端口同理）；开放 `wan` 须另行文档说明并叠加传输层安全。
8. **量产加固路径**：需防伪控时应叠加 TLS，并以 `service` 修订形式引入。

---



## 21. 修订记录


| 规范版本                         | 日期             | 说明                                                                                                                                                                                                                                                      |
| ---------------------------- | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bmahs/1.0`                  | 见 `BMAHS.md`   | 独占占用、六个通用动作、UI 与端点剖面                                                                                                                                                                                                                                    |
| `bmahs/1.1`                  | 2026-09-18（草案） | `occupancy` 占用策略；去掉必选 `register` 与 `registered`/`managed` 状态；新增 `last-wins`；UI 强制 `exclusive`；端点由协议客户端对接；媒体流不再另做流票握手                                                                                                                                    |
| BMAHS-1.1-Specification v1.0 | 2026-09-22     | 基于 1.1 草案整理为正式规范文本；未引入新协议语义                                                                                                                                                                                                                             |
| `bmahs/1.2`**（本文档 v1.0）**    | **2026-09-22** | **控制通道改为 JSON-RPC 2.0 信封**（`jsonrpc`/`id`/`method`/`params`/`result`/`error`）；`hello` 改为 JSON-RPC 通知；错误码并入 JSON-RPC `error`（`data.bmahs_code` 保留 BMAHS 码）；新增 `bad-state`；禁止批量数组与位置参数；端点 `media` 示例改用正式注册的 `audio/L16`（`audio/pcm` 为兼容写法）。占用策略、UI、端点语义不变 |
| **本文档 v1.1**                 | **2026-09-25** | **移除 MCP 兼容层**：删除原第 17 章「MCP 兼容性规范」及全部相关引用，BMAHS 作为独立协议发布；后续章节顺延重编号；未变更任何协议语义                                                                                                                                                                           |
| 本文档 v1.0（勘误）                 | 2026-09-23     | 命名勘误：BMAHS 全称由 *Big Model Agent Hardware Standard* 更正为 **Big Model Agent Hardware Specification**（B-M-A-H-S 缩写不变），中文标题同步由「硬件标准规范」改为「硬件规范」；未变更任何协议语义                                                                                                     |


---



## 附录 A. 索引



### A.1 章节索引


| 主题                         | 章节    |
| -------------------------- | ----- |
| JSON-RPC 2.0 编码规范          | §8    |
| 错误码与 JSON-RPC 映射           | §9    |
| 占用策略 last-wins / exclusive | §11   |
| 通用方法必选范围                   | §10.4 |
| 智能体与协议客户端义务                | §12   |
| UI 剖面（必须 exclusive）        | §13   |
| 端点对接（join / 中继）            | §14.3 |
| 媒体 TCP 无握手                 | §14.4 |
| 一致性清单与禁止行为                 | §18   |
| 兼容 1.0 / 1.1               | §19   |




### A.2 报文与方法索引


| 条目                                                               | 定义位置                        |
| ---------------------------------------------------------------- | --------------------------- |
| `announce` / `query` / `goodbye`（UDP，非 RPC）                      | §15                         |
| `hello` / `event`（JSON-RPC 通知）                                   | §8.5                        |
| `describe` / `info` / `who`                                      | §10.4                       |
| `occupy` / `release`                                             | §10.4、§11.3（仅 exclusive 必选） |
| `register`                                                       | **非必选**；§10.4.1             |
| `ui.start` / `ui.stop` / `tap` / `swipe`                         | §13                         |
| `stream.start` / `stream.accept` / `stream.stop` / `stream.join` | §14                         |




### A.3 字段索引


| 字段                             | 定义位置            |
| ------------------------------ | --------------- |
| `occupancy`                    | §10.5、§11.1     |
| `state` = `online` / `offline` | §11.1           |
| `holder` / `busy` / `streams`  | §11.1、§14.5     |
| `token`                        | §11.3、§13.4（UI） |
| `bmahs_code`（error.data）       | §8.4、§9         |
| 端点 `preempt`                   | §14.2           |
| `stream` URI                   | §14.4（禁止出现在发现层） |




### A.4 错误码索引

见 §9。`occupied`（-32001）仅限 exclusive 使用；错误码 `busy` 与公告字段 `busy` 同名不同义。
