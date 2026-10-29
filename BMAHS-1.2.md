

# BMAHS （巴马斯）大模型智能体硬件标准 1.2

**BMAHS**（Big Model Agent Hardware Standard）是一项用于定义大模型智能体如何发现、连接、交互和控制外部硬件设备的标准。

本文件是 `bmahs/1.2` 草案。`bmahs/1.1` 仍以 `[BMAHS-1.1.md](BMAHS-1.1.md)` 为准，`bmahs/1.0` 仍以 `[BMAHS.md](BMAHS.md)` 为准。1.2 **不替代**已按 1.1 发布的设备：设备报文与 1.1 相同，差别只在 `protocol` 字符串，以及智能体侧新增的第 4.11 节与第 4.8.1 节。新设备声明 `protocol = bmahs/1.2` 与 `security.occupancy`。


| 项目   | 内容                                                                                                         |
| ---- | ---------------------------------------------------------------------------------------------------------- |
| 英文全称 | Big Model Agent Hardware Standard                                                                          |
| 定义   | 大模型智能体发现、连接、交互和控制外部硬件设备的标准                                                                                 |
| 文档状态 | 草案（相对 1.1：控制程序、占用令牌本机保管；设备线与 1.1 相同）                                                                       |
| 适用对象 | 硬件制造商、智能体 / Agent 运行时、协议客户端、网关                                                                             |
| 传输   | 无线或有线均可，但本版只通过 **IP** 发现与控制：IPv4 / IPv6 UDP 组播 + 可选 Bonjour / DNS-SD（RFC 6762 / 6763），使用层为 `tcp://IP:PORT` |


硬件按本标准制造并发布自己；大模型智能体与协议客户端按本标准发现设备、连上 `control`，再按 `service` 操作。本文规定**设备如何发布自己与下线、如何声明占用策略、智能体如何发现并连上、连上之后如何声明自己与报错、如何把两个媒体端点对接、以及如何用控制程序连续执行多步控制**；若设备声明有**操作界面**，还规定如何用**非 JSON 的 UI 流**传画面。具体业务命令由设备的 `service` 定义，不在本文件内。控制程序不是设备动作。

UDP 字段 `version` 仍为整数 **1**（发现主版本）。`protocol` 写 `bmahs/1.2`。

---



## 0. 相对 1.1 的变更（本版必读）

设备发现、占用、操作清单、UI 与端点对接均继承 1.1，**不**新增设备 opcode，**不**把脚本下发到固件。


| 主题                 | 1.1                         | 1.2                                                                                                   |
| ------------------ | --------------------------- | ----------------------------------------------------------------------------------------------------- |
| 设备报文               | `protocol = bmahs/1.1`      | 字段与 1.1 相同；新设备写 `protocol = bmahs/1.2`                                                                |
| 单步控制               | 一条 TCP `action`             | 不变。不必装进控制程序                                                                                           |
| 连续控制               | §4.6.2 / §4.8 只写义务，各智能体自行实现 | **§4.11 控制程序**：不经模型往返的连续控制必须按同一程序执行                                                                   |
| `last-wins` 多步     | 应当每步前看 `who`，holder 变了就停    | 执行器在该设备的后续控制前**必须** `who`；不是自己则整段停止（`superseded`），禁止抢回                                                |
| `exclusive` 多步     | 使用前 occupy，结束必须 release     | 程序文本不得写 occupy / token / release；由执行器插入。结束、失败、取消、被打断都要 release                                        |
| exclusive token 保管 | 写「保存 token」「留在运行时」，未要求跨进程   | **§4.8.1**：客户端必须把 token 落到本机持久存储。异常退出再启动后，不继续使用则必须 release；继续使用则带同一 token。仅本机存储也丢失且 `ttl=9999` 时才重启设备 |
| 等待设备状态             | 无统一做法；不得把 `announce` 当业务推送  | 程序内 `poll` 只读查询。不得订阅 `announce`                                                                       |




### 0.1 继承自 1.1、相对 1.0 的变更

同一份发现与控制栈，设备用关键字声明访问策略，**不**另做「BMAHS to C」协议。


| 主题       | 1.0                                                         | 1.1                                                                                                      |
| -------- | ----------------------------------------------------------- | -------------------------------------------------------------------------------------------------------- |
| 占用       | 所有设备独占 + `token`                                            | `security.occupancy`：`last-wins` 或 `exclusive`（缺省，兼容 1.0）                                                |
| 状态       | `offline` / `registered` / `managed`                        | `offline` / `online`。在线靠 `announce`；谁在用靠 `holder`                                                        |
| 通用动作     | 六个都必选：`describe` `info` `who` `register` `occupy` `release` | **所有设备必选** `describe` `info` `who`。`occupy` / `release` **仅** `exclusive` **必选**。`register` **不再作为必要实现** |
| 家用控制     | 先 occupy 再控制                                                | `last-wins`：最后一条控制命令生效，不签发、不校验 `token`                                                                   |
| 有画面流     | 未强制占用策略                                                     | 声明 `ui` 的设备 **必须** `occupancy=exclusive`                                                                 |
| 媒体转发     | 「网关如何 route」交给品类文档                                          | 发现层规定 **协议客户端如何对接两个端点**。网关只作为虚拟设备的端点实现者进入数据面                                                             |
| 流 TCP 鉴权 | 占用 `token` 握手                                               | 媒体流：**能拿到未公开的 URI 即可连**，不再另发流票。UI 流仍用占用 `token` 握手                                                       |


---



## 1. 目标

BMAHS 让大模型智能体把外部硬件当成可发现、可操作的工具：设备按本标准制造并实现后，任意智能体都能发现并使用它，不必为每种硬件单独写发现逻辑。

设备侧必须做到：

1. 经无线或有线加入 IP 网络，并取得地址（IPv4 和/或 IPv6）。物理链路不限；本版不规定 USB bulk、纯串口等非 IP 会话。
2. 按本协议**发布**自己（`announce`，下线发 `goodbye`）。上线就是开始广播，**不是**一次 TCP `register`。
3. 应答智能体的**发现**请求（`query`）。
4. 在 `control` 入口提供可用的业务服务，并在连接后立即声明 `type` / `service`、**带类型的操作清单**与**安全边界**（含 `occupancy`）。
5. 按自己声明的占用策略维护控制权（`last-wins` 记最后使用者；`exclusive` 签发 **token**），并用稳定 `code` 报错。
6. **本机局域网地址（**`ip` **/** `ipv6`**）变化时，必须自动刷新发现发布**（见第 3.3 节），使智能体拿到的 `control` 始终可连。
7. **用自然语言描述自己**：发布与 `hello` 中提供可读的 `name` / `summary`（及完整 `operations` / `security` 自然语言说明）（见第 4.5 节）。

智能体 / 协议客户端必须做到：

1. 发送 `query`，并/或浏览 Bonjour `_bmahs._tcp`。
2. 收集 `announce`，按 `id` 去重；把 `name` / `summary` 交给模型做设备选型。
3. 连接 `control`，读取第一行 `hello`（含自然语言自述、操作清单、安全边界与 `occupancy`），再调用清单内、且不越过安全边界的命令。
4. 遵守第 4.8 节：先读 `occupancy`，再决定是否 occupy；对接媒体端点时不得让模型经手字节或流 URI。连续执行两条及以上控制且步骤之间不回到模型时，遵守第 4.11 节。
5. 对 `exclusive` 的占用 token 按第 4.8.1 节做本机持久保管。进程异常终止后再次启动，必须仍能 `release` 尚未归还的设备；不得只把 token 放在进程内存里。

BMAHS **不**规定：云账号、公网穿透、固件升级、各硬件类型业务语义、模型本身、USB-C 电气特性与非 IP 的 USB 会话、某一网关产品的 `route` 表。这些由各 `service`、厂商私有通道或智能体运行时处理。

---



## 2. 角色与分层

```
┌─────────────┐     announce / goodbye      ┌────────────────────┐
│ BMAHS 设备   │ ──────────────────────────► │ 智能体 / 协议客户端   │
│ (真实或虚拟)  │ ◄────────────────────────── │ （模型不做数据面）     │
└──────┬──────┘           query             └─────────┬──────────┘
       │                                              │
       │  control（tcp://IP:PORT）                     │
       └──────────────────────────────────────────────┘
              第一行 hello，之后按 service 使用
       若声明 ui：另开 UI 流（见 4.9），画面不走 control JSON
       若声明 endpoints：按 4.10 对接两端点，媒体不走 control JSON
```


| 角色       | 是谁                        | 在协议里做什么                             |
| -------- | ------------------------- | ----------------------------------- |
| BMAHS 设备 | 真实硬件，或网关**虚拟出来**的节点       | 发现、hello、按 `occupancy` 接受控制；有端点则开流  |
| 智能体      | 带大模型的编排方                  | 选型、发控制；**不**搬 PCM / 帧               |
| 协议客户端    | 智能体运行时、SDK、Sink 设备自己、网关进程 | 执行控制序列；对接两端点时拷字节或让 Sink 自连          |
| 转发者      | 任意同时持有两路端点会话的客户端          | **不是**特殊设备类型。网关仅当它实现了虚拟设备的端点时出现在数据面 |



| 层        | 标识                      | 谁来定义     | 作用                             |
| -------- | ----------------------- | -------- | ------------------------------ |
| 发布 / 发现  | `protocol = bmahs/1.2`  | 本文件      | 设备发布自己、下线；智能体找到设备、得到连接方式       |
| 业务使用     | `service`，如 `light/1`   | 该硬件类型规范  | 连上之后发什么命令                      |
| 占用策略     | `security.occupancy`    | 本文件 4.6  | `last-wins` 或 `exclusive`      |
| 操作界面（可选） | 声明 `ui`                 | 本文件 4.9  | 声明了就必须实现二进制 UI 流，且必须 exclusive |
| 端点媒体（可选） | 声明 `endpoints`          | 本文件 4.10 | 声明了就必须提供端点表与对接；未声明则不得猜测媒体通道    |
| 控制程序     | 智能体本地，不在设备 `operations` | 本文件 4.11 | 连续控制的统一执行语义；设备不解释程序            |


新硬件**不要**改发现地址与组播端口，只需：

- 选一个 `type`（设备种类，小写英文，如 `light`、`display`、`lock`、`phone`）
- 定义一个 `service`（`种类/主版本`，如 `light/1`）
- 提供完整 **操作清单**（`operations`）与 **安全边界**（`security`，含 `occupancy`）
- `announce` 里用短字段 `capabilities` / `security` 做摘要
- 按第 5、6、7 节发布并提供 `control`
- 有可操作画面时：`occupancy` 必须为 `exclusive`；`capabilities` 加入 `ui`（有触控再加 `tap` / `swipe`），实现第 4.9 节
- 可产/可消费媒体时：在 `hello` 声明 `endpoints`，并实现第 4.10 节对接

网关把传统外设发布成虚拟 BMAHS 设备后，该虚拟节点与真实设备走**同一套**控制与对接；智能体不需要「这是不是虚拟的」分支。蓝牙配对、`device.publish` 等仍由 `bridge/1` 等品类文档规定，**不是**发现层步骤。

---



## 3. 传输

本版覆盖**无线和有线**，发现与控制都走 **IP**。物理怎么连由设备自己选；连上之后必须能拿到地址，并按 3.1 / 3.2 发布、按第 6 节提供 `tcp://`（或 `tcp://[IPv6]:`）的 `control`。设备取得地址后应同时启用下面两条通道。只实现 UDP 也可被智能体发现；同时实现 Bonjour 可被系统工具与 OS 原生浏览。

### 3.1 UDP 组播（必须）


| 项               | IPv4                             | IPv6                                                                      |
| --------------- | -------------------------------- | ------------------------------------------------------------------------- |
| 组播地址            | `239.255.42.42`                  | `ff02::4242`（链路本地，scope `ff02`）                                           |
| 端口              | `5354`                           | 同左                                                                        |
| 协议              | UDP                              | UDP                                                                       |
| TTL / Hop Limit | `2`                              | `2`（`IPV6_MULTICAST_HOPS`）                                                |
| 加入组播            | `IP_ADD_MEMBERSHIP`，本机 `0.0.0.0` | `IPV6_JOIN_GROUP`；建议指定网卡 ifindex                                          |
| 绑定              | `0.0.0.0:5354`                   | `[::]:5354`，且 `IPV6_V6ONLY=1`（UDP 组播接收须为 1，**与 §6.1 的 TCP 双栈监听取值不同，勿混淆**） |


共同规则：


| 项    | 值                                   |
| ---- | ----------------------------------- |
| 编码   | 一个数据报 = 一个 UTF-8 JSON 对象            |
| 最大长度 | **1400 字节**（含 JSON，避免分片）            |
| 套接字  | `SO_REUSEADDR`；支持时再开 `SO_REUSEPORT` |


设备必须同时加入 IPv4 组。有 IPv6 的设备**应当**再加入 IPv6 组；无 IPv6 栈时跳过即可，不得因此退出。智能体发现时应对两个组各发一次 `query`。

设备需要**发送 + 接收**两只逻辑套接字（每个地址族各一对亦可）：

- **发送**：向 `239.255.42.42:5354` 与（若启用）`[ff02::4242]:5354` 发送 `announce` / `goodbye`
- **接收**：绑定并加入对应组播组，接收 `query`



### 3.2 Bonjour / DNS-SD（应当）


| 项    | 值                               |
| ---- | ------------------------------- |
| 服务类型 | `_bmahs._tcp`                   |
| 域    | `local.`                        |
| 实例名  | 与 `name` 相同，建议可打印 ASCII / UTF-8 |
| 端口   | 与 `control` 中的 TCP 端口相同         |
| 主机名  | `{id}.local.`（`id` 见 4.3）       |
| 地址记录 | 同时发布 A（IPv4）与 AAAA（IPv6），有则发    |


TXT 记录必须与 UDP `announce` 字段对齐，见第 6.4 节。

地址或 TXT 摘要变化时，必须按第 3.3 节**重新注册**服务（更新 A / AAAA 与 TXT），不得长期保留过期地址。

### 3.3 地址变化时刷新发布（必须）

设备在线期间，本机用于对外服务的局域网地址可能因 DHCP、漫游、换网、接口切换等原因改变。若发现层仍广播旧 `ip` / `ipv6` / `control`，智能体将出现 `connect failed` / 超时，设备等于「看得见、连不上」。

**必须**遵守：


| 要求       | 说明                                                                                                |
| -------- | ------------------------------------------------------------------------------------------------- |
| 监视       | 持续获知本机当前局域网 IPv4 / IPv6（建议至少每数秒检测一次，或订阅系统链路 / 地址变更事件）                                             |
| 判定       | 对外发布用的 `ip`、`ipv6`，或由此生成的 `control` 主机部分，任一相对上次成功发布发生变化，即视为需要刷新                                   |
| UDP      | 立刻按第 5.1 节再发 `announce`（字段必须写入**新**地址与**新** `control`）；此后稳态周期广播亦使用新值                              |
| Bonjour  | 若已实现第 3.2 节：必须更新或重新注册 `_bmahs._tcp`，使 A / AAAA 与 TXT 中的 `ip` / `ipv6` / 相关摘要与当前 `announce` **一致** |
| `id`     | **不得**因换 IP 而更换 `id`；换址不是新设备                                                                      |
| `hello`  | 新 TCP 连接上的 `hello` / `describe` 中的 `control`（及地址相关字段）必须与当前发布一致                                    |
| 虚拟 / 多端口 | 同一进程对外发布的多个 `control`（如网关发布的虚拟设备）必须一并更新其 advertise 地址                                             |


**不要求**：地址变化时发送 `goodbye`（除非设备即将真正离线）；也不要求作废未过期的占用 `token`——占用关系跟 `id` 与进程，不跟 IP。智能体侧若连接失败，应重新发现并使用最新 `control`。

---



## 4. 公共编码规则



### 4.1 JSON

- 报文必须是 JSON 对象，编码为 UTF-8，且不得包含 BOM。
- 字段名必须全部小写，且区分大小写。
- 接收方必须忽略未知字段，以保证协议可扩展。
- 接收方必须丢弃满足下列任一条件的报文：不是 JSON 对象、`kind` 非法、`version` 不是 `1`、`protocol` 不是以 `bmahs` 开头。



### 4.2 公共头（所有 UDP 报文）


| 字段          | 类型     | 必须  | 说明                               |
| ----------- | ------ | --- | -------------------------------- |
| `version`   | number | 是   | 协议主版本，当前固定 `1`                   |
| `protocol`  | string | 是   | 本版写 `bmahs/1.2`                  |
| `kind`      | string | 是   | `announce` / `query` / `goodbye` |
| `timestamp` | number | 是   | Unix 秒（整数即可）                     |
| `id`        | string | 是   | 稳定设备（或客户端）标识                     |




### 4.3 `id` 规则

- 设备 ID 在同一台设备的生命周期内必须保持不变。
- 设备 ID 仅允许使用 `A-Z`、`a-z`、`0-9` 和 `-`；推荐全部使用小写。
- 由显示名生成设备 ID 时：将不允许的字符替换为 `-`；去掉首尾的 `-`；若结果为空，则使用 `bmahs-device`。
- 实现建议：设备 ID 可写入出厂配置或 Flash。
- 示例：`ACME-Lamp-00A1` → `acme-lamp-00a1`。



### 4.4 `type` / `service` / `want` / `control` / `capabilities` / `security` / `port`


| 字段             | 规则                                                                                                            |
| -------------- | ------------------------------------------------------------------------------------------------------------- |
| `type`         | 小写英文单词，表示硬件类型。新硬件类型由厂商自报，智能体按字符串匹配。示例：`light`、`display`、`lock`。                                               |
| `service`      | `{type}/{主版本}`，如 `light/1`。同一 `type` 可演进为 `light/2`。                                                          |
| `want`         | 仅 `query`。`*` 或 `bmahs` 或空 = 全部设备；否则为逗号分隔的 `type` 列表。匹配时大小写不敏感。                                               |
| `control`      | URI。IPv4 写 `tcp://<ipv4>:<port>`；IPv6 必须加方括号：`tcp://[<ipv6>]:<port>`（RFC 3986）。同时有双栈时，`control` **优先写 IPv4**。 |
| `capabilities` | **能力标签数组**：可含动作名与**剖面标签**（`ui` / `tap` / `swipe`）。剖面标签只作声明用，不是可调用动作；可调用面以 `operations` 为准。                    |
| `security`     | 安全边界摘要：`{"scope":"lan","auth":"none","occupancy":"last-wins"}`。**完整安全边界见 §4.5**。                              |
| `port`         | 1–65535 的整数，与 `control` 中的端口一致。                                                                               |


`query` 匹配算法（设备侧）：

1. 将 `want` 按逗号拆开、去空白、转小写。
2. 若列表为空，或含 `*` / `bmahs`，则应答。
3. 否则仅当本机 `type` 出现在列表中时应答。



### 4.5 设备必须声明：自然语言自述、操作清单、安全边界

智能体把硬件当工具用，必须先用**自然语言**理解「这是什么、能做什么、不能越什么界」，再按机器字段调用。所有 BMAHS 设备都必须提供这三份描述。UDP `announce` 只带摘要（1400 字节限制）；完整内容放在 TCP `hello`，并用 `describe` 再取一次。

#### 自然语言自述（必须）

大模型按**语义**选设备与填参数，稳定机器码（`id` / `type` / `service` / `action` / `code`）保持英文标识；**凡供选型、决策、填参、读结果的说明文字，必须是完整自然语言句子**（建议与用户界面同一语言；本文件示例用简体中文）。


| 字段                                             | 位置                      | 必须  | 写作要求                                                                      |
| ---------------------------------------------- | ----------------------- | --- | ------------------------------------------------------------------------- |
| `name`                                         | announce / hello / TXT  | 是   | 用户可读显示名，如「客厅灯」「书房手机」。**禁止**只写型号码、SKU、或纯英文内部代号而无语义                         |
| `summary`                                      | announce（应当）/ hello（必须） | 见左  | **一两句**自述：我是什么设备、主要能帮智能体做什么、使用前要注意什么（如是否须占用）。UDP 建议 ≤ 120 字，整包仍 ≤ 1400 字节 |
| `hint`                                         | hello                   | 应当  | 给模型的使用提示。`last-wins` 写「直接调业务动作」；`exclusive` 写「先 occupy，任务结束必须 release」    |
| `operations[].description`                     | hello / describe        | 是   | 完整一句：何时用、做什么；禁止空串或仅重复 `name`                                              |
| `operations[].result`                          | hello / describe        | 是   | 成功后模型应读哪些结果，用自然语言写                                                        |
| `args[].description` / `returns[].description` | hello / describe        | 是   | 含义、怎么填、单位、与兄弟参数关系                                                         |
| `security.notes`                               | hello / describe        | 是   | 边界自然语言：允许什么、禁止什么、占用策略、是否要用户确认                                             |
| `error`                                        | 失败响应                    | 是   | 给人 / 模型看的失败原因短句；**不得**只回与 `code` 相同的无信息词                                  |
| `endpoints[].description`                      | 有端点时                    | 是   | 该端点产/消费什么、给谁用（见 4.10）                                                     |


规则：

1. **发布即自述**：`announce` 的 `name` + `summary` 应让智能体在未连 `control` 前就能判断「要不要连这台」。
2. **机器码 ≠ 说明**：不得用 `type=light` 代替 `summary`；不得用 `action=on` 代替 `operations[].description`。
3. **可执行**：说明里写清前置条件（`last-wins` 不必 occupy；`exclusive` 须 occupy 并带 token）、互斥参数、常见失败。
4. **勿塞密钥**：自然语言字段禁止写入密码、`token`、账号、流 URI。
5. **语言稳定**：同一设备生命周期内 `summary` / 主要 `description` 不要频繁改写到改变语义；能力变化应升 `service` 或更新 `operations` 并立刻再 `announce`。

`announce` 自述示例（`last-wins` 灯）：

```json
{
  "name": "客厅灯",
  "summary": "客厅吸顶灯，可开关和调节亮度。后来的控制立即生效，不必 occupy。",
  "type": "light",
  "service": "light/1"
}
```

`hello` 还应带更完整的 `summary` 与 `hint`：

```json
{
  "name": "客厅灯",
  "summary": "这是客厅的吸顶灯。智能体可开关灯光、把亮度设到 0–100%。本灯为 last-wins：直接发 on/off/brightness 即可。",
  "hint": "直接调用 on、off、brightness。不必 occupy，也不必 release。亮度参数名是 level，单位 %。"
}
```

Bonjour TXT：应当含短 `name`；`summary` 若放入 TXT 须截断（建议 ≤ 80 字），完整语义以 TCP `hello` 为准。

#### 操作清单 `operations`（必须）

智能体可使用的全部动作。未出现在清单中的 `action`，设备必须拒绝（`code=unknown-action`）。智能体运行时必须把 `operations` 转成工具 schema：工具说明来自 `description`，参数定义只来自 `args`，返回说明只来自 `result` / `returns`。


| 字段            | 类型       | 必须  | 说明                                              |
| ------------- | -------- | --- | ----------------------------------------------- |
| `name`        | string   | 是   | 动作名，小写，与请求里的 `action` 相同（机器码）                   |
| `description` | string   | 是   | **自然语言**：这个动作做什么、何时用；禁止空串或仅重复 `name`            |
| `args`        | object[] | 是   | 参数对象列表；无参必须为 `[]`，禁止再写成字符串数组                    |
| `any_of`      | string[] | 可以  | 这些参数名至少提供一个。都未提供则 `code=bad-arg`                |
| `result`      | string   | 是   | **自然语言**：成功时模型应如何理解返回                           |
| `returns`     | object[] | 是   | 成功响应里会出现的字段；无额外字段则为 `[]`（仍有公共的 `ok` / `action`） |


新设备必须发对象数组。若对端仍把 `args` / `returns` 写成字符串数组（仅名字），智能体仅作兼容：按 `type=string`、`required=false`、`description=""` 理解，并应再发 `describe` 要求完整清单。

`args[]` 与 `returns[]` 每一项同一套字段：


| 字段            | 类型          | 必须          | 说明                                                                                                |
| ------------- | ----------- | ----------- | ------------------------------------------------------------------------------------------------- |
| `name`        | string      | 是           | 请求或响应 JSON 中的字段名                                                                                  |
| `type`        | string      | 是           | `string` / `int` / `number` / `bool`。`returns` 若是嵌套 JSON，可用 `object` / `array`，细节写在 `description` |
| `required`    | bool        | 是（仅 `args`） | 缺省不得省略。`returns` 不写 `required`                                                                    |
| `description` | string      | 是           | **自然语言**：说明含义、怎么填、单位、和其它参数的关系；禁止空串                                                                |
| `min` / `max` | number      | 数值应当        | 闭区间。有上下限就必须写                                                                                      |
| `enum`        | string[]    | 枚举应当        | 允许取值；有固定集合就必须写                                                                                    |
| `unit`        | string      | 可以          | 如 `%`、`K`、`s`、`Hz`                                                                                |
| `example`     | 与 `type` 一致 | 应当          | 一个合法示例                                                                                            |
| `default`     | 与 `type` 一致 | 可以          | 省略时设备使用的默认值                                                                                       |


请求里出现清单未声明的参数名，设备应当忽略或回 `bad-arg`。声明为 `required` 却缺失、类型不符、越出 `min`/`max`、不在 `enum` 中、或不满足 `any_of`：必须 `ok=false`，`code=bad-arg`。

业务动作示例（`last-wins` 灯，**不要**再写「须先 occupy」）：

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
  "result": "成功时回开关状态与当前亮度",
  "returns": [
    {"name": "state", "type": "string", "enum": ["on", "off"], "description": "灯是否亮着", "example": "on"},
    {"name": "level", "type": "int", "min": 0, "max": 100, "unit": "%", "description": "当前亮度", "example": 40}
  ]
}
```

智能体把 `operations` 转成工具时建议如下对应（不得另编参数）：


| `operations`                                                                         | 工具 schema         |
| ------------------------------------------------------------------------------------ | ----------------- |
| `name`                                                                               | 函数 / tool 名       |
| `description`                                                                        | 工具说明              |
| `args[].name` + `type` / `min` / `max` / `enum` / `description` / `example` / `unit` | 参数属性              |
| `args` 中 `required=true` 的 `name`                                                    | 必填参数列表            |
| `any_of`                                                                             | 写入工具说明，并在发请求前检查   |
| `result` + `returns`                                                                 | 不作为入参；调用后按这些字段读响应 |


`announce.capabilities` / Bonjour `capabilities` 仍只是短名列表，例如 `["on","off","brightness","describe","info","who"]`。完整 schema 只出现在 TCP `hello` / `describe`。

##### 通用动作：哪些必须实现


| 动作         | 所有设备     | `exclusive` 另加 | 说明                                        |
| ---------- | -------- | -------------- | ----------------------------------------- |
| `describe` | **必须**   | —              | 权威 operations / security / 自述             |
| `info`     | **必须**   | —              | 精简身份                                      |
| `who`      | **必须**   | —              | 最后控制者与活动流；`exclusive` 另含租约                |
| `occupy`   | 不是必须     | **必须**         | 仅独占策略签发 token                             |
| `release`  | 不是必须     | **必须**         | 仅独占策略归还独占                                 |
| `register` | **不是必须** | **不是必须**       | 1.1 **不再作为必要实现**。上线靠 `announce`；快照用 `who` |


`last-wins` 设备 **可以** 实现 `occupy` / `release` 作为不签发 `token` 的空操作（只更新或清除 `holder`），以便 1.0 客户端仍能控制；**不得**因此要求智能体先调用它们。未实现则对 `occupy` / `release` / `register` 回 `unknown-action`。

有 `input` 端点的设备 **应当** 另实现 `stream.join`（见 §4.10）；所有声明 `endpoints` 的设备必须实现该端点 `open` / `close` 所指动作（缺省 `stream.start` / `stream.accept` / `stream.stop`）。

##### 通用动作的标准定义（必须按此形状）


| 动作         | 作用                            | `args`（公共 `agent` / `token` 除外） | 成功响应的 `returns`（公共 `ok` / `action` 除外）                                                                                  |
| ---------- | ----------------------------- | ------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| `describe` | **权威来源**：回完整操作清单与安全边界         | `[]`                            | `operations`、`security`、`id`、`type`、`service`、`name`、`summary`、`hint`、`state`、`occupancy`、`holder`（若有）、`streams`（若有活动流） |
| `info`     | **精简**描述：这台是什么、现在什么状态         | `[]`                            | `id`、`type`、`service`、`name`、`summary`、`model`、`state`、`occupancy`、`holder`（若有）                                         |
| `who`      | **现在谁在用**：最后控制者与活动媒体会话        | `[]`                            | `id`、`name`、`type`、`service`、`state`、`occupancy`、`holder`（若有）、`until` / `lease_security`（仅 exclusive 占用中）、`streams`（应当） |
| `occupy`   | 取得独占权并签发 `token`（仅 exclusive） | `ttl`（可选，10–9999，见 4.6.3）       | `state`、`event`、`busy`、`holder`、`until`、`lease_security`、`token`                                                        |
| `release`  | 归还独占权、作废 `token`（仅 exclusive） | `[]`                            | `state`（`online`）、`event`（`release`）、`busy`                                                                             |


只读动作的语义边界（**必须**区分）：


| 动作         | 与其它动作的差异                                                                       | 需要 `token` | 改变占用 / holder |
| ---------- | ------------------------------------------------------------------------------ | ---------- | ------------- |
| `describe` | 唯一保证返回**完整** `operations` / `security`                                         | 否          | 否             |
| `info`     | **可以**不含完整 `operations` / `security`                                           | 否          | 否             |
| `who`      | 不返回 `operations` / `security`；`holder` 缺省表示最近无人控制（last-wins）或当前无人占用（exclusive） | 否          | 否             |


`who` 与 `holder` / `streams`：

- `holder`：最后一条**控制**命令的 `agent`（last-wins），或当前占用方（exclusive）。没有则省略。
- `streams`：活动端点会话 `[{id, endpoint, agent, since}]`，**不含** URI。问「谁在调音量」看 `holder`；问「谁在拉这条端点」看 `streams`。

通用动作条目示例（所有设备至少声明这三项）：

```json
{
  "operations": [
    {"name": "describe",
     "description": "查询本设备的完整操作清单、安全边界与自然语言自述；需要权威参数定义时用它",
     "args": [], "result": "成功时回完整 operations、security 与全部身份字段，不含 token、不含流 URI",
     "returns": [
       {"name": "operations", "type": "array", "description": "完整操作清单"},
       {"name": "security", "type": "object", "description": "完整安全边界"},
       {"name": "occupancy", "type": "string", "enum": ["last-wins", "exclusive"], "description": "占用策略"},
       {"name": "state", "type": "string", "enum": ["online", "offline"], "description": "设备当前状态"},
       {"name": "holder", "type": "string", "description": "最后控制者或占用方的 agent；无人则省略"}
     ]},
    {"name": "info",
     "description": "查询本设备的精简描述与当前状态；只想快速知道这是什么设备时用它，不要用它取参数定义",
     "args": [], "result": "成功时回身份字段与 state、occupancy",
     "returns": [
       {"name": "state", "type": "string", "enum": ["online", "offline"], "description": "设备当前状态"},
       {"name": "occupancy", "type": "string", "enum": ["last-wins", "exclusive"], "description": "占用策略"},
       {"name": "summary", "type": "string", "description": "设备自然语言自述"}
     ]},
    {"name": "who",
     "description": "查询刚才是谁在控制本设备、有没有活动媒体会话；多步任务中发现 holder 已不是自己时应当停止",
     "args": [], "result": "成功时回 holder 与 streams，不含 token、不含流 URI",
     "returns": [
       {"name": "occupancy", "type": "string", "enum": ["last-wins", "exclusive"], "description": "占用策略"},
       {"name": "holder", "type": "string", "description": "最后控制者或占用方；无人则为空"},
       {"name": "streams", "type": "array", "description": "活动媒体会话摘要"}
     ]}
  ]
}
```

`exclusive` 设备在 `operations` 中**必须**再声明 `occupy` / `release`，形状与 1.0 相同（成功 `occupy` 含 `token`；`release` 后 `state=online`）。

`announce.capabilities` **应当**包含该设备实际实现的通用动作名（至少 `describe,info,who`）。

#### 安全边界 `security`（必须）

设备承诺的能力上限。智能体不得请求 `deny` 中的能力；设备收到越界请求必须拒绝并回 `code=denied`。


| 字段                | 类型       | 必须     | 说明                                                                                                            |
| ----------------- | -------- | ------ | ------------------------------------------------------------------------------------------------------------- |
| `scope`           | string   | 是      | 网络范围：`lan` / `local` / `wan`（若开放须在文档说明）                                                                       |
| `auth`            | string   | 是      | 传输/身份鉴权：`none` / `token` / `tls`。**不是**占用策略。`occupancy=last-wins` 时常用 `none`；`exclusive` 的占用令牌见 4.6.3，不代替 TLS |
| `occupancy`       | string   | 是（1.1） | **占用策略**：`last-wins` 或 `exclusive`。UDP / hello / describe **必须**出现。缺省按 `exclusive` 理解（兼容未升级的 1.0 设备）          |
| `allow`           | string[] | 应当     | 明确允许的能力标签                                                                                                     |
| `deny`            | string[] | 是      | 明确禁止的能力。建议至少覆盖：任意读盘、任意写盘、执行命令、联网拉取、云上传、摄像头 / 麦克风偷采                                                            |
| `confirm`         | string[] | 可以     | 需要用户确认后才执行的动作名                                                                                                |
| `confirm_timeout` | int      | 可以     | 需确认动作的最长等待秒数，范围 **5–300**，缺省 **30**                                                                           |
| `notes`           | string   | 是      | **自然语言**边界说明；禁止空串                                                                                             |


`last-wins` 示例：

```json
{
  "security": {
    "scope": "lan",
    "auth": "none",
    "occupancy": "last-wins",
    "allow": ["local-light-control"],
    "deny": ["write-filesystem", "exec", "network-fetch", "cloud-upload", "camera-mic-capture"],
    "confirm": [],
    "notes": "只控制本灯的开关与亮度。后来的控制立即生效，不校验 token。不能读盘、执行命令或上传云端。"
  }
}
```

`exclusive` 示例（有 UI 的设备必须用这种占用策略）：

```json
{
  "security": {
    "scope": "lan",
    "auth": "token",
    "occupancy": "exclusive",
    "allow": ["local-ui-stream", "local-touch-inject", "exclusive-occupy"],
    "deny": ["write-filesystem", "exec", "network-fetch", "cloud-upload"],
    "confirm": ["ui.start"],
    "confirm_timeout": 30,
    "notes": "本机提供可操作画面。必须先 occupy 并携带 token；同时只允许一路 UI 流。"
  }
}
```

`announce.security` / Bonjour `security` 只带摘要：`{"scope":"lan","auth":"none","occupancy":"last-wins"}`。TXT 写成 `security=lan,none,last-wins`（三字段；1.0 只有两字段时 occupancy 视为 `exclusive`）。UDP / TXT **不得**带占用令牌或流 URI。

`auth` 与 `occupancy` 不得互相替代：`auth=none` 的设备仍可以是 `exclusive`（局域网里只靠占用 token 互斥，无 TLS）；`last-wins` 设备 **不得** 再要求控制命令携带占用 token。

#### 用户确认（`security.confirm`，可选）

`security.confirm` 列出的动作，设备**必须**在本次执行前取得**本地**用户确认：

1. **确认通道由设备本地提供**（物理按键、设备屏幕弹窗、厂商官方 App 等）。本协议**不**规定其形态，也**不**新增控制动作。
2. 设备收到需确认的动作后**最多等待** `confirm_timeout`（缺省 **30 秒**，可配置 **5–300 秒**），等待期间**不回复**该请求。
3. 在 `confirm_timeout` 内完成本地确认 → 正常执行；超时或用户否决 → `ok=false`、`code=denied`、`retryable=true`。
4. 设备**应当**在等待期间给出本地提示。
5. 智能体**应当**在调用前向用户说明将要做什么；**不得**因用户未响应而高频重试。
6. 智能体等待超时**不得短于**设备公告的 `confirm_timeout`。

采集类端点（麦克风、摄像头）的开流动作即使设备是 `last-wins`，也 **应当** 列入 `confirm`。音箱被灌流不必确认。

### 4.6 占用策略与设备自我控制（必须）

设备在**本机进程内存**维护生命周期与占用，不写路由器、不写磁盘。变化后应立刻再发一次 `announce`（或 `goodbye`）。地址变化时按第 3.3 节刷新；`id` 不变，未过期的 exclusive `token` 也不因换 IP 而作废。

#### 4.6.1 在线状态（所有设备）

```
  offline ──开始 announce──► online ──goodbye / 进程退出──► offline
```


| 状态        | 中文  | 含义                   |
| --------- | --- | -------------------- |
| `offline` | 离线  | 未入网或即将退出；发 `goodbye` |
| `online`  | 在线  | 正在发布，可被发现、可被控制       |


**不再使用** `registered` / `managed`。1.0 客户端若仍依赖这两个值：见 §9。

其它公开字段：


| 字段                         | 位置                                      | 说明                                                                                  |
| -------------------------- | --------------------------------------- | ----------------------------------------------------------------------------------- |
| `state`                    | announce / hello / TXT / goodbye        | `online` / `offline`                                                                |
| `event`                    | 应当                                      | 最近一次变迁：`online` / `offline`；exclusive 另可 `occupy` / `release`                       |
| `occupancy`                | hello / describe **必须**；announce **应当** | 与 `security.occupancy` 相同                                                           |
| `holder`                   | 有最后控制者或占用方时必须（公开）                       | last-wins：最后一条控制的 `agent`；exclusive：当前占用方                                           |
| `busy`                     | 必须                                      | `true` 当且仅当：exclusive 当前被占用，**或** 存在活动 UI 流 / 活动 `streams`                          |
| `until` / `lease_security` | exclusive 占用中应当                         | 同 4.6.3；last-wins **不得**用它们挡控制                                                      |
| `agent`                    | 控制请求应当                                  | 智能体稳定标识（建议 `[a-z0-9-]`）。只读动作缺失不得拒绝。last-wins 控制缺失时设备**应当**仍执行，holder 记为 `anonymous` |
| `token`                    | **仅 TCP**，仅 exclusive                   | occupy 成功与占用方后续控制 / `release` / UI 流握手                                              |


`release` 是 **exclusive 的动作**，不是常驻状态：成功后 `state` 仍为 `online`，`event=release`，`holder` 省略（除非仍有活动流只影响 `busy`/`streams`）。

#### 4.6.2 `last-wins`（最后控制生效）

适用于家灯、开关、多数音箱的音量/切歌等瞬时状态。协议客户端（含网关南向）与其它智能体走同一套规则，**无特权通道**。

规则：

1. **不要求** `occupy`，**不签发、不校验**占用 `token`。
2. 任何带（或缺省）`agent` 的业务控制立即执行，并更新 `holder`。后来者覆盖先来者。设备对控制 **不得** 回 `occupied`。
3. 并发控制按到达顺序串行；后写覆盖先写。
4. `holder` 只是公示。多步任务中，智能体 **应当** 在后续步骤前看 `who`；若 `holder` 已不是自己，**停止后续步骤**，不要与后来者来回拧。设备本身不拒绝旧 agent 的下一条命令（那条命令会再次成为最后控制）。
5. `occupy` / `release` 不是必须。若实现：`occupy` 只设 `holder`、不回 `token`；`release` 仅当调用方是当前 `holder` 时清除 `holder`。
6. 控制面更换 `holder` **不得**拆除已建立的媒体端点会话（见 4.10）。
7. 声明了 `ui` 的设备 **不得** 使用本策略。

```json
{"action":"brightness","agent":"bob","level":80}
{"ok":true,"action":"brightness","state":"online","holder":"bob","level":80}
{"action":"who","agent":"alice"}
{"ok":true,"action":"who","state":"online","occupancy":"last-wins","holder":"bob","streams":[]}
```



#### 4.6.3 `exclusive`（独占 + token）

适用于有 `ui` 的设备、锁、以及需要互斥编排的入口（如网关本体上的发布/配对）。语义对齐 1.0 占用，但状态名改为 `online`。

```
  online（空闲）── occupy / 空闲时第一条控制 ──► online（busy，持有 token）
       ▲                                              │
       └──────── release / 有限租约到期 ─────────────────┘
```


| 项          | 值                                                                    |
| ---------- | -------------------------------------------------------------------- |
| 默认租约       | **60 秒**：未带 `ttl` 的 `occupy`，`until = now + 60`                      |
| `ttl` 合法范围 | **10–9999**；`9999` = 无限期；越界回 `bad-arg`                               |
| 有限租约       | 到期自动空闲，旧 `token` 作废                                                  |
| 无限期        | `lease_security=9999`，`until=0`，须显式 `release`                        |
| 刷新         | 有限租约下，占用方后续**带 token** 的命令刷新 `until`                                 |
| 卡住恢复       | 有限租约到期即可。客户端崩溃不是丢 token，见 §4.8.1。仅当本机已无该 token 且 `ttl=9999` 时，重启设备进程 |


占用令牌 `token`：

1. `occupy` 成功（或空闲时第一条控制自动受管）时签发（建议 ≥ 16 个十六进制字符）。
2. 此后控制、`release`、UI 流握手 **必须** 带同一 `token`。缺失或不匹配：`code=unauthorized`。
3. 同一 `holder` 再次 `occupy` 且 token 正确：刷新租约，返回同一 `token`。
4. `release` 或有限租约到期后旧 token 立即作废。
5. **禁止**把 `token` 写入 UDP / TXT / `hello` / `who` / `describe`。
6. `token` 与签发时的 `agent` 绑定；不一致一律 `unauthorized`。
7. 设备**必须**至少支持 **2 路**并发 TCP（占用方控制 + 其它方只读）。只读动作在任何连接上可调用。
8. 受管期间其它 `agent` 的控制：`code=occupied`，带回 `holder` / `until`，不含 token。
9. 协议层**不得**提供任意智能体强夺；强清占用的标准手段是重启设备。媒体端点的抢占见 4.10，不经过这条占用锁。

```json
{"action":"occupy","agent":"alice"}
{"ok":true,"action":"occupy","state":"online","event":"occupy","busy":true,"holder":"alice","until":1712345738,"lease_security":60,"token":"a1b2c3d4e5f60708"}
{"ok":false,"action":"tap","code":"occupied","error":"书房手机正被 alice 占用，租约约 42 秒后到期","retryable":true,"state":"online","holder":"alice","until":1712345738}
{"action":"release","agent":"alice","token":"a1b2c3d4e5f60708"}
{"ok":true,"action":"release","state":"online","event":"release","busy":false}
```



#### 4.6.4 存活检测与脱网（必须）

本版**不**另设独立心跳报文。发现层用周期 `announce` 充当存活信号。


| 参数               | 默认值       | 说明                            |
| ---------------- | --------- | ----------------------------- |
| 稳态 `announce` 间隔 | **5 秒**   | 硬性下限，不得调小                     |
| 无心跳删除时限          | **60 秒**  | `clamp(12 × hb, 60 秒, 30 分钟)` |
| 删除时限上限           | **30 分钟** | 低功耗把间隔调大时的封顶                  |


出厂默认间隔 5 秒；只允许调大，调大时必须用 `hb` 公告。智能体不得要求每台设备另开 TCP 心跳。


| 通道            | 机制            | 行为                                         |
| ------------- | ------------- | ------------------------------------------ |
| 发现层           | 稳态 `announce` | 超过无心跳删除时限 → 从列表删除该 `id`，丢弃 exclusive token |
| 发现层           | `goodbye`     | 立刻删除                                       |
| 控制层 exclusive | 有限租约          | 到期空闲，旧 token 作废                            |
| 控制层 exclusive | `ttl=9999`    | 不自动到期                                      |
| 控制层           | TCP 断开        | **不等于**离线，也**不等于** `release`，也**不等于**停媒体流  |
| 媒体 TCP        | 断开            | 该端点会话死（见 4.10）                             |


`last-wins` 无租约可卡死控制权。exclusive 的占用 token 由客户端按 §4.8.1 落盘：进程崩溃后再启动，用这份 token `release`，不要因此重启设备。仅当本机存储也丢失、且租约为无限期时，恢复办法才是重启该 BMAHS 设备。

---



### 4.7 错误信封（必须）

失败响应必须是一个 JSON 对象，至少含：


| 字段          | 类型     | 必须  | 说明           |
| ----------- | ------ | --- | ------------ |
| `ok`        | bool   | 是   | 固定 `false`   |
| `action`    | string | 是   | 被拒绝的动作       |
| `code`      | string | 是   | 稳定机器码        |
| `error`     | string | 是   | **自然语言**失败原因 |
| `retryable` | bool   | 应当  | 是否值得稍后重试     |



| `code`           | `retryable` | 何时                                             |
| ---------------- | ----------- | ---------------------------------------------- |
| `occupied`       | true        | **仅 exclusive**：已被其它智能体占用。`last-wins` 控制不得使用此码 |
| `offline`        | true        | 设备已离线或即将退出                                     |
| `busy`           | true        | 暂时无法执行，或端点会话已满且 `preempt=false`                |
| `unauthorized`   | false       | exclusive 的 `token` 缺失或不匹配                     |
| `bad-arg`        | false       | 参数缺失、类型或范围错误；对接时 kind/media 不匹配                |
| `denied`         | false       | 触犯 `security.deny` 或未过 `confirm`               |
| `unknown-action` | false       | `action` 不在 `operations` 中                     |


成功响应至少含 `ok=true` 与 `action`。exclusive 占用方控制成功时**应当**回显 `token`。`last-wins` **不得**在成功响应里发占用 `token`。

注意：错误码 `busy` 与公告字段 `busy` **同名不同义**。

### 4.8 智能体与协议客户端义务（必须）

实现 BMAHS 智能体 / Agent 运行时 / 协议客户端必须遵守：

1. 读完 `hello` 后，只把 `operations` 登记为可使用工具；**必须把** `name` / `summary` / `hint` / 各 `description` / `result` / `security.notes` **交给模型**。参数 schema **必须**来自 `args`。把 `security.deny` / `confirm` / `occupancy` 当作硬约束。
2. 发现列表选型优先用 `name` + `summary`。
3. **先读** `security.occupancy`**（及 announce 摘要）。**
  - `last-wins`：直接发业务动作，带 `agent`；**不要**走 occupy-token-release；不要因列表里没有 `occupy` 而拒绝控制。连续控制时的 `who` 与停止条件以 §4.11.3 为准。
  - `exclusive`：先看是否已被他人占用；使用前 `occupy`，并按 §4.8.1 立即把 `token` 写入本机持久存储；后续控制与 `release` 带同一 `token` 与 `agent`；任务结束（含失败/取消）必须 `release`。客户端异常终止后的下一次启动，若不再继续该项占用，也必须 `release`。默认 60 s 租约可兜底；仅当本机已无该 token 且 `ttl=9999` 时才需重启设备。
   连续执行两条及以上**控制**、且步骤之间不回到模型时，**必须**按 §4.11 由协议客户端执行控制程序来落实上面两条，不得另行规定多步语义。单条控制不必装进程序。
4. 网关、MCP 宿主南向用设备时是普通 `agent`，**循环同一套协议**，不得另开特权控制口。对 `last-wins` **不得**再自动 occupy；对 `exclusive` 可代 occupy，但 token 按 §4.8.1 留在本机持久存储，**不得**交给模型，**不得**只放在进程内存。
5. 收到 `goodbye`，或超过无心跳删除时限未更新的 `announce`，从列表删除该 `id`，丢弃对应 token。
6. 未知 `service` 时只展示（`describe` / `info` / `who`），不要猜测未声明的 `action`。
7. 不得把 `token`、流 URI 写入组播、日志聚合或离开本机的遥测；**不得**把它们放入模型上下文。
8. 无 `ui` 不得猜画面通道。有 `ui` 则只按第 4.9 节收帧；`tap` / `swipe` 按**当前帧**逻辑分辨率映射。
9. 无 `endpoints` 不得猜媒体通道。有则按第 4.10 节由**协议客户端**对接两端点：优先 `stream.join`（Sink 自连）；否则客户端中继。**模型只决定「把谁接到谁」，不搬字节。** 真实 BMAHS 两端不必经网关产品的 `route`。一端是某网关虚拟出来的设备时，对该虚拟设备的 `control` 发同一套对接即可。
10. 不得要求智能体理解虚拟设备背后的蓝牙 / GATT 等私有协议。



#### 4.8.1 占用令牌的本机保管（必须）

设备把占用留在本机进程内存，控制 TCP 断开不等于 `release`（§4.6.4）。客户端若只把 `token` 放在进程内存里，崩溃、被杀死或断电之后这份令牌就没了，设备仍认为被占用，重启后无法归还（`ttl=9999` 时会一直占到有人重启设备）。保管义务在**智能体 / 协议客户端**，不在设备固件。

`last-wins` 不签发 token，本节不适用。


| 项    | 要求                                                                                                               |
| ---- | ---------------------------------------------------------------------------------------------------------------- |
| 何时写入 | `occupy` 成功，或占用方控制成功响应里出现 `token` 时，**在返回调用方或继续下一步之前**写入本机持久存储                                                   |
| 键    | 稳定 `agent` + 设备 `id`                                                                                             |
| 何时读回 | 进程每次启动，以及再次连接该 `id` 之前                                                                                           |
| 异常终止 | 崩溃、被杀死、断电后再启动，必须仍能用这份 token 对该设备 `release`                                                                       |
| 不再使用 | 本次启动不继续该项占用时，连上 `control` 后必须 `release`                                                                          |
| 继续使用 | 带同一 `token` 与同一 `agent` 续控或续租，不得当成「丢失 token」去重启设备                                                                |
| 删除   | `release` 成功；对**本次实际发送的** token 收到 `unauthorized`；已确认租约到期且 `holder` 不再是本 `agent`；收到该 `id` 的 `goodbye`，或超过无心跳删除时限 |
| 不得删除 | 传输失败、`occupied`、`busy`，或超时没拿到响应（设备可能仍认这份 token）                                                                  |
| 不得外泄 | 存储只留在本机。不得进入模型上下文、控制程序文本、UDP / TXT / `hello` / `who` / `describe`，也不得进入离开本机的日志或遥测                                |


写入控制请求的 `agent` 在同一安装的重启之间必须保持不变。token 与签发时的 `agent` 绑定（§4.6.3）；换了标识，旧 token 只能得到 `unauthorized`，不能用来释放。

设备侧不变：不把 token 写入固件磁盘；不因客户端有保管义务就在断线时自动 `release`；地址变化不作废未过期 token（§3.3）。本机存储也丢失、且租约为 `ttl=9999` 时，恢复办法仍是重启该设备进程。有限租约到期后旧 token 作废，客户端删掉本地副本即可。

### 4.9 操作界面通道（可选，声明则必须实现）

本剖面适用于有可操作画面的设备（手机、平板、带屏锁、车机、示教器、触摸面板等）。无操作界面的设备**不声明** `ui`。

**本版强制：** 声明 `ui` 的设备 `security.occupancy` **必须**为 `exclusive`。不得对画面流使用 `last-wins`（两路点击不能叠在同一块屏上）。

#### 4.9.1 声明义务

有可操作画面的设备**必须**：

- `occupancy=exclusive`
- 在 `announce.capabilities` 中含剖面标签 `ui`（有触控时再加 `tap`、`swipe`）
- 在 `hello.operations` 中含 `ui.start`、`ui.stop`
- **给出当前可操作画面的逻辑分辨率**（`width` × `height`，像素）
- 实现本节规定的二进制 UI 流

声明了 `ui` 却未实现 UI 流，或仍用控制 JSON / base64 传帧，视为违反协议。

#### 4.9.2 两通道，不得混用


| 通道     | 编码                     | 用途                                                           |
| ------ | ---------------------- | ------------------------------------------------------------ |
| 控制 TCP | 一行一个 UTF-8 JSON + `\n` | `occupy`、`ui.start` / `ui.stop`、`screenshot`、`tap` / `swipe` |
| UI 流   | **非 JSON 二进制帧**        | 只传画面；先占用 token 鉴权再出帧                                         |


`ui` URI、帧数据、`token` **不得**出现在 UDP、Bonjour TXT、`hello`、`who`、`describe`。

#### 4.9.3 控制动作（JSON，必须 occupy + token）


| 动作              | 必须性 | 说明                                                                    |
| --------------- | --- | --------------------------------------------------------------------- |
| `ui.start`      | 必须  | 启动 UI 流；成功后才返回 `ui` URI 与本次出流的实际 `width` / `height` / `codec` / `fps` |
| `ui.stop`       | 必须  | 停止 UI 流，断开占用方，作废本次 URI                                                |
| `screenshot`    | 应当  | 不得在控制 JSON 里带回整图或 base64                                              |
| `tap` / `swipe` | 可选  | 与当前帧同一坐标系                                                             |


`hello` **不得**预先给出 UI 会话地址。

#### 4.9.4 UI 流（非 JSON）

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
| `width` / `height` | 本帧逻辑宽高，**必须等于该帧 JPEG 解码后的像素宽高**  |
| `codec`            | `1` = JPEG（必须实现）；`2` = H.264（可选） |
| `flags`            | bit0 = 关键帧                       |
| `payload`          | 一帧编码数据；禁止再套 JSON                 |


建议局域网 JPEG：约 5–15 fps、长边 ≤ 720；具体上下限写在 `operations.args`。

#### 4.9.5 屏幕分辨率、坐标系与触控

逻辑分辨率是镜像与点击的唯一坐标系。必须同时满足：

1. `ui.start` 成功响应带回本次实际 `width` / `height`。
2. 每一帧帧头宽高必须等于该帧 JPEG 像素。
3. `hello` 应当给出当前屏幕逻辑宽高（仍不得带 `ui` URI）。
4. `tap` / `swipe` 与**当前帧**同坐标系；越界回 `bad-arg`。

智能体不得只信过期的 `ui.start` 宽高。旋转或缩放后须在下一帧头给出新宽高。

#### 4.9.6 占用与会话

- `ui.start` / `ui.stop` / `screenshot` / `tap` / `swipe` 必须 occupy 且带有效 token。
- 同时只允许一路 UI 流。同一占用方重复 `ui.start`：可刷新会话或回 `busy`（须在 description 写明）；其它占用方必须 `busy`。
- `release`、租约到期、`goodbye`、进程退出：**必须**停 UI 流并作废 URI。这与媒体端点默认不停流不同。
- UI 连接 token 无效：断开，不出帧。

`status` 仍为可选厂商动作，不属于通用动作。

#### 4.9.7 安全

- `security.allow` 应含 `local-ui-stream`；有触控再加 `local-touch-inject`
- `ui.start` / `tap` 可列入 `confirm`
- `scope` 应为 `lan`；UI 端口只绑局域网地址



### 4.10 端点、媒体流与对接（可选，声明则必须实现）

本通道适用于可向其它设备**提供或消费**连续媒体的设备。不参与对接的设备**不声明** `endpoints`。

发现层规定：**协议客户端如何把一个** `dir=output` **接到一个** `dir=input`**。**  
不规定某一网关产品的 `route` / `unroute` 表。

- **真实 BMAHS 两端**：智能体 / 协议客户端按本节对接，**不必**经网关。
- **一端是网关虚拟出来的设备**：对该虚拟设备的 `control` 发**同一套**对接；字节进入网关，是因为该端点的实现跑在网关进程里。
- `occupancy` 只约束**控制动作**。端点上的活动流是**独立会话**：切歌、调音量、更换 last-wins 的 `holder` **不得**拆流。
- 仅仅声明 `endpoints` **不**使设备变成 `exclusive`。

转发者不是特殊 `type`：任何能执行本节序列的协议客户端都可以对接两端点。模型不得当数据面。

#### 4.10.1 声明义务

- 在 `hello` / `describe` 中提供 `endpoints[]`（完整对象，含 `description`）
- `capabilities` 含开流动作名；有 input 时 **应当** 含 `stream.join`
- 开流成功后才返回 `stream` URI（不得出现在 UDP / TXT / 未开流的 `hello` / `who` / `describe`）



#### 4.10.2 端点对象


| 字段                 | 类型       | 必须  | 说明                                                              |
| ------------------ | -------- | --- | --------------------------------------------------------------- |
| `id`               | string   | 是   | 如 `audio_out`、`a2dp_in`                                         |
| `dir`              | string   | 是   | `output` 或 `input`                                              |
| `kind`             | string   | 是   | 本版常用 `audio`；亦可 `video` / `frame` / `byte`                      |
| `media`            | string[] | 是   | 至少 1 个 IANA 类型，如 `audio/pcm`                                    |
| `access`           | string   | 是   | output 用 `provide`，input 用 `consume`                            |
| `max_sessions`     | int      | 应当  | 默认 1                                                            |
| `preempt`          | bool     | 可以  | 会话已满时新开流是否抢占旧流。缺省：`true`（家用投播）。会议录制等可 `false`（回 `busy`）         |
| `description`      | string   | 是   | 自然语言                                                            |
| `open` / `close`   | string   | 应当  | 缺省 output=`stream.start`，input=`stream.accept`，关闭=`stream.stop` |
| `close_on_release` | bool     | 可以  | **仅 exclusive 有意义**。缺省 `false`：`release` 不停媒体流。UI 不适用本字段        |


```json
{
  "id": "audio_out",
  "dir": "output",
  "kind": "audio",
  "media": ["audio/pcm"],
  "access": "provide",
  "max_sessions": 1,
  "preempt": true,
  "description": "正在播放的音乐音频输出，可供其它设备或协议客户端拉取。",
  "open": "stream.start",
  "close": "stream.stop"
}
```



#### 4.10.3 对接规程（必须）

一次对接 = 将 **一个 output** 接到 **一个 input**，直到停止或被抢占。

前置（不够格则不要开到一半）：两端 `kind` 相同；`media[]` 有交集（选定一项作为 `format.media`）；各端按该设备 `occupancy` 取得开流权；采集端点若在 `confirm` 中则先确认。

**开流权：**


| 设备 occupancy | `stream.start` / `accept` / `join`   |
| ------------ | ------------------------------------ |
| `last-wins`  | 任何能发控制的 agent 可开；不要求 occupy、不带 token |
| `exclusive`  | 仅当前占用方，须带有效 token                    |


**方式 A：Sink 自连（真实设备默认应当）**

Sink 当 BMAHS 客户端去拉 Source。智能体不经手 URI。

```
协议客户端 → Sink:   stream.join  { peer.control, peer.id, peer.endpoint, media }
Sink     → Source: stream.start （Sink 的 agent）
Source   → Sink:   stream URI + format
Sink 连接到 URI，按 format 拉字节
```

`stream.join` 请求示例：

```json
{
  "action": "stream.join",
  "agent": "alice-runtime",
  "endpoint": "a2dp_in",
  "peer": {
    "id": "bmahs-qqmusicstream-01",
    "control": "tcp://192.168.1.20:9550",
    "endpoint": "audio_out"
  },
  "media": "audio/pcm"
}
```

成功响应只含 `ok`、`format` 摘要、公开 `streams` 项，**不含** URI。Source 侧 `streams[].agent` 应为 Sink 的设备 `id`。

有 `input` 端点的真实设备 **应当** 实现 `stream.join`。MCU 做不到则不要声明 `join`，客户端改走方式 B。虚拟 Sink 的 `stream.join` 由网关代码实现（网关进程去连真实 Source）。

**方式 B：协议客户端中继（必须总能走）**

两台设备都不能当 TCP 客户端、或须在客户端上转码时：

```
客户端 → Source: stream.start  → 得到 URI，拉
客户端 → Sink:   stream.accept → 得到 URI，灌
客户端进程拷贝字节（仍不是模型）
```

对端若声明了 `stream.join`，客户端 **应当** 优先方式 A。

**禁止：**

- 模型 / MCP 返回值中出现 PCM、流 URI、占用 token
- 规定真实设备之间必须先占用某一网关再 `route`
- 智能体把占用 token 当作 `device_token` 转交给第三方

转码、1 拉 N 推、显示名路由表：**不是**发现层对象。客户端可本地复制 PCM；Source 的 `max_sessions` 只约束该设备愿开几路 TCP。

#### 4.10.4 开流、格式与连接

- `stream.start`（output）：成功回 `stream` URI 与 `format`。端口与 `control` 分开，建议默认 **9532**，**每次开流应当换端口或确保旧 URI 立即作废**。
- `stream.accept`（input，方式 B）：成功回供对端灌入的 URI 与 `format`。
- `stream.stop`：拆本端该会话。
- 开流后 **数秒内** 无 TCP 连入：设备必须作废该 URI 并停止监听，避免空端口长期暴露。

`format` 对象（**必须**带齐）：


| 字段                                             | 类型         | 必须        | 说明                   |
| ---------------------------------------------- | ---------- | --------- | -------------------- |
| `mode`                                         | string     | 是         | `raw` 或 `framed`     |
| `media`                                        | string     | 是         | 须与端点 `media[]` 中一项一致 |
| `sample_rate` / `channels` / `bits` / `signed` | int / bool | 音频必须      |                      |
| `endian`                                       | string     | 位深 > 8 必须 | `le` / `be`          |


`framed`：每包 `[u32 BE payload_len][payload]`。禁止在 payload 内再套 JSON。

**媒体流 TCP（1.1）：** 客户端连接到未公开的 `stream` URI 后 **立即** 按 `format` 传载荷，**不再**做占用 token / 流票握手。URI 本身不得出现在发现层；能拿到 URI 即视为已通过开流授权。  
**UI 流**仍按 §4.9.4 做占用 token 握手，与本节无关。

对端 `hello.protocol` 为 `bmahs/1.0` 时，协议客户端应按 1.0 对媒体流做占用 token 握手。

禁止把连续媒体塞进控制 JSON。

#### 4.10.5 会话生命周期、抢占与停流

设备为每条活动流记录：`id`、`endpoint`、开流者 `agent`、`since`。`who` / `describe` **应当**返回 `streams[]`（无 URI）。`announce.busy` 在存在活动流或 UI 或 exclusive 占用时为 `true`。

**不得**因下列原因自动拆媒体流：last-wins 更换 `holder`；exclusive 的 `release` / 有限租约到期（除非该端点 `close_on_release=true`）；控制 TCP 断开。

**必须**拆流：`stream.stop`；对端 TCP 断开；`goodbye` / 进程退出；同一 endpoint 上合法的抢占；开流后无人连入超时。

停流合法者：

1. 对该会话发 `stream.stop` 的开流者（方式 A 上即 Sink；方式 B 上即协议客户端）。
2. 同一 endpoint 新的开流 / `join`，且 `preempt=true`（或缺省 true）：新流成功，旧 TCP 断开，旧 URI 作废。
3. 设备自己：`goodbye`、超时、硬件拔掉。

`preempt=false` 且会话已满：新开流 `code=busy`，旧流不动。

旧流被抢或对端消失的**唯一**信号是 TCP 断开；转发者必须拆掉这一侧，不得半开着灌。协议不在数据面上另发 JSON 通知。

`max_sessions>1` 时先占满再按抢占规则。

失败：Source `goodbye` 或无心跳删除 → 流 URI 作废；对端应看到断开。kind / media 无交集 → `bad-arg` 或 `denied`。

#### 4.10.6 安全

- `security.allow` 应含相应标签（如 `local-audio-stream`）
- 采集开流应当 `confirm`
- `stream` URI 禁止写入 UDP / TXT / 未开流的 `hello` / `who` / `describe`

---



### 4.11 控制程序（智能体侧；连续控制时必须）

本节只约束**智能体 / 协议客户端 / MCP 宿主 / 网关南向**。设备**不**实现、**不**声明、**不**执行控制程序。程序里的每一步 `call` 仍是 §6.3 的一行 JSON。模型可以产出程序，但**不得**看见 `token` 或流 URI。工具叫什么名字不在本文件内；程序对象与执行语义必须相同。

**何时必须用程序：** 不经模型往返，连续执行两条及以上**控制**。  
**何时不要用：** 只发一条控制。直接按 §4.8 发 `action`。

缺省或未知的 `occupancy`，以及 `hello.protocol` 为 `bmahs/1.0` 的设备，按 `exclusive` 处理（§9）。

#### 4.11.1 程序对象

```json
{
  "timeout_ms": 60000,
  "steps": [
    {"op": "call", "id": "demo-light-001", "action": "on"},
    {"op": "call", "id": "demo-light-001", "action": "brightness", "args": {"level": 40}},
    {"op": "sleep", "ms": 200}
  ]
}
```


| 字段           | 必须  | 说明                                      |
| ------------ | --- | --------------------------------------- |
| `timeout_ms` | 可以  | 整段上限，毫秒。缺省 **60000**，合法 **1000–120000** |
| `steps`      | 是   | 非空数组，最多 **32** 步                        |
| `steps[].op` | 是   | `call` / `sleep` / `who` / `poll`       |


`call`：


| 字段       | 必须  | 说明                                                    |
| -------- | --- | ----------------------------------------------------- |
| `id`     | 是   | 设备 `id`                                               |
| `action` | 是   | 必须出现在该设备已取得的 `operations` 中                           |
| `args`   | 可以  | 对象。键只能是该动作 `args[].name`。不得含 `token`、`agent`、`action` |


`sleep`：`ms` 必须，整数 **1–5000**。本机等待，不发设备报文，不刷新租约。

`who`：`id` 必须。执行器发只读 `who`。这是显式查询，不代替下面的自动检查。

`poll`：在超时内重复查询，直到 `until` 里每个字段都与该次返回值相等。


| 字段            | 必须  | 说明                                                                    |
| ------------- | --- | --------------------------------------------------------------------- |
| `id`          | 是   | 设备 `id`                                                               |
| `action`      | 是   | 只能是 `describe` / `info` / `who`，或该设备 `operations` 中 `args` **为空** 的动作 |
| `until`       | 是   | 扁平对象，只比较返回里的同名字段。缺字段视为未满足。不得用它拼出新的 `action`                           |
| `timeout_ms`  | 是   | **200–30000**，且不得超过程序剩余时间                                             |
| `interval_ms` | 可以  | 两次查询间隔。缺省 **200**，合法 **50–2000**                                      |


开始执行前做静态检查。不通过则一步都不发送，结果 `code=bad-program`：

- `steps` 为空、超过 32、或 `op` 未知
- 任一步引用的 `id` 当时未发现，或还没有 `operations`（须先 `hello` / `describe`）
- `action` 不在该设备 `operations` 中
- 出现 `token`、流 URI，或把 `occupy` / `release` 写成步骤
- `args` 含有该动作未声明的名字
- `sleep` / `poll` / `timeout_ms` 越界



#### 4.11.2 只读与控制

只读动作固定为 `describe`、`info`、`who`，以及 `poll` 所允许的空 `args` 查询。只读**不** `occupy`，也**不**把该设备记成「本程序已控制」。

其余 `action` 都是控制。

#### 4.11.3 按占用策略执行

按**该设备**的 `security.occupancy` 分支，不按整段程序选一种策略。`last-wins` 与 `exclusive` 可以出现在同一段里。

`last-wins`**：**

1. **不得** `occupy`，**不得** 带 `token`，结束时**不得** `release`。
2. 本程序向该设备发出的**第一条**控制直接发送。当时 `holder` 是别人也不停止：这一条会成为新的最后控制。
3. 已经向该设备发过控制之后，再向**同一设备**发下一条控制之前，执行器**必须**自己发 `who`（不占 `steps` 名额，不交给模型）。
4. 若返回的 `holder` 存在且不等于本 `agent`：停止**本程序全部**后续步骤，`code=superseded`。已经成功的步骤保留。**不得**再发命令把 `holder` 抢回来。
5. 设备对 `last-wins` 控制不得回 `occupied`（§4.6.2）。执行器也不得把这种设备当成占用失败。

`exclusive`**：**

1. 第一条控制之前：若 `who` 或目录显示已被**其它** `agent` 占用，不 `occupy`，停止，沿用设备码 `occupied`。
2. 否则执行器 `occupy`。程序**不得**指定 `ttl`；执行器使用缺省 **60**。**不得**在程序中申请 `ttl=9999`。
3. 此后该设备的控制由执行器注入同一 `token` 与 `agent`。成功响应里的 `token` 不得写入程序日志，不得交给模型。
4. `sleep` 与只读查询不刷新租约。若接下来的 `sleep` 或 `poll` 可能超过剩余 `until`，执行器先发一条带 `token` 的 `who` 续租，而不是把租约改成无限期。
5. 程序结束、任一步失败、`superseded`、`timeout`、`cancelled`，都必须 `release` **本程序占用过的** exclusive 设备。没占用过的不 `release`。`release` 失败则保留并继续落盘该 token（§4.8.1），按 §4.6.3 重试；不得因此再跑后续步骤。执行器进程若在 `release` 之前异常终止，下一次启动按 §4.8.1 补做释放。



#### 4.11.4 确认、取消与媒体

`security.confirm` 中的动作由**设备本地**确认（§4.5）。该步的 TCP 等待**不得短于** `confirm_timeout`（缺省 30 秒，范围 5–300）。这段等待**暂停**程序的 `timeout_ms`，避免总超时先于设备确认窗口截止。执行器不得把协议确认再改成另一套必须预先弹窗的程序字段。

用户或宿主取消：停止后续步骤，`code=cancelled`，并按 4.11.3 释放本程序占用。

对接端点仍是普通 `call`（`stream.start` / `stream.join` 等），是否带 `token` 只看该设备 occupancy（§4.10.3）。字节与 URI 不进入程序，也不进入结果日志。

程序结束、`release`、`superseded` **不得**额外发送 `stream.stop` 或拆 UI。停流只能是程序里写明的步骤，或端点自己的 `close_on_release`（§4.10.5）。声明 `ui` 的设备必为 `exclusive`，走占用分支；画面仍不进控制 JSON（§4.9）。

#### 4.11.5 结果

结果是执行器给模型和宿主的对象，**不是**设备报文。

```json
{
  "ok": false,
  "code": "superseded",
  "ran": 1,
  "log": [
    {"i": 0, "id": "demo-light-001", "action": "on", "ok": true}
  ]
}
```


| 字段     | 说明                                                |
| ------ | ------------------------------------------------- |
| `ok`   | 全部步骤成功且未被打断为 `true`                               |
| `code` | 失败时必有。设备拒绝则用 §4.7 的 `code`；否则用下表                  |
| `ran`  | 已结束的程序步数（不含执行器自动插入的 `who` / `occupy` / `release`） |
| `log`  | 每步一条短记录：序号、`id`、`action`、`ok`，以及去掉秘密后的少量返回字段      |



| `code`        | 何时                                     | 是否设备码 |
| ------------- | -------------------------------------- | ----- |
| `bad-program` | 静态检查失败，未发控制                            | 否     |
| `superseded`  | `last-wins` 的 `holder` 已不是本 agent，整段停止 | 否     |
| `cancelled`   | 宿主或用户取消                                | 否     |
| `timeout`     | 超过 `timeout_ms`，或 `poll` 超时            | 否     |
| `occupied` 等  | 设备 §4.7 信封，原样保留                        | 是     |


`log` 与展示给模型的文本**不得**含 `token`、流 URI。自动 `who` 只有在导致 `superseded` 时才需要出现：此时 `log` 外增加 `id` 与 `holder`。

进度（某步开始、等待确认、某步结束）只在智能体本机。**不得**为此新增 UDP `kind`，**不得**把 `announce` 当作 `poll` 的条件（§7.4）。

#### 4.11.6 不得

- 不得把控制程序做成设备 `action`，或要求灯、音箱、MCU 解释 `steps`。
- 不得在程序文本中写 `token`、`agent`、`occupy`、`release` 或流 URI。
- 不得对 `last-wins` 自动 occupy / release。
- `superseded` 之后不得继续发控制，包括对其它设备。
- 不得用各家私有脚本语言代替本节的程序对象。未实现 §4.11 的智能体仍可单步控制，但不得声称自己在做连续控制。

---



## 5. 报文定义



### 5.1 `announce`（设备 → 组播）

设备发布「我是谁、怎么连、怎么用」。**不要**在 UDP 里放业务数据、用户数据、`token` 或流 URI。


| 字段                          | 类型       | 必须              | 说明                                             |
| --------------------------- | -------- | --------------- | ---------------------------------------------- |
| 公共头                         |          | 是               | `kind` 必须为 `announce`；`protocol` 为 `bmahs/1.2` |
| `type` / `service` / `name` | string   | 是               | 见 4.4 / 4.5                                    |
| `summary`                   | string   | 应当              | 建议 ≤ 120 字                                     |
| `model`                     | string   | 应当              | 硬件型号                                           |
| `ip` / `ipv6`               | string   | 应当              | 局域网地址；不要 `127.0.0.1`；IPv6 不要带 `%zone`          |
| `port`                      | number   | 是               | 与 `control` 端口一致                               |
| `control`                   | string   | 是               | `tcp://…`                                      |
| `capabilities`              | string[] | 是               | 动作名与剖面标签                                       |
| `security`                  | object   | 是               | 摘要：`scope` + `auth` + `occupancy`              |
| `state`                     | string   | 是               | `online`（goodbye 用 `offline`）                  |
| `event`                     | string   | 应当              | `online` / `offline` / `occupy` / `release`    |
| `busy`                      | bool     | 是               | 见 4.6.1                                        |
| `holder`                    | string   | 有则必须            | 最后控制者或占用方                                      |
| `until`                     | number   | exclusive 占用中应当 | 租约到期 Unix 秒；无限期为 `0`                           |
| `hb`                        | number   | 可以              | 稳态间隔秒；缺省 5。调大时必须公告                             |


发送时机：入网且 `control` 已监听时连发 **3** 次、间隔约 **0.3 s**；稳态默认每 **5 秒**；匹配的 `query` 后抖动 **20–120 ms** 再发 1 次（同一发送方 1 秒内只应答一次）；`state` / `busy` / `holder` / 地址变化立刻再发。忽略自己的 `announce`。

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

无人控制时不携带 `holder`。

### 5.2 `query`（智能体 → 组播）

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

发出后 **0.2 s** 仍无结果可再发 1 次；总等待 **2–4 s**。同一 `want` 在 **1 秒内**不要重复发送。

### 5.3 `goodbye`（设备 → 组播）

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

必须连发 **2** 次，间隔约 **0.3 s**。必须停掉全部 UI 流与媒体会话。

---



## 6. 发现之后如何使用



### 6.1 连接

1. 解析 `control`。双栈设备优先连 `ip`。
2. 设备必须已在该端口监听（TCP 建议 `::` + `IPV6_V6ONLY=0`；**与 §3.1 UDP 的** `IPV6_V6ONLY=1` **相反**）。
3. 连接成功后，设备**立刻**写一行 JSON + `\n`（`hello`），再读命令。



### 6.2 `hello`（设备 → 智能体，TCP 首行）


| 字段                                             | 必须         | 说明                         |
| ---------------------------------------------- | ---------- | -------------------------- |
| `ok` / `action`                                | 是          | `true` / `hello`           |
| `protocol`                                     | 是          | `bmahs/1.2`                |
| `type` / `service` / `id` / `name` / `summary` | 是          |                            |
| `hint`                                         | 应当         |                            |
| `capabilities` / `operations` / `security`     | 是          | `security` 必须含 `occupancy` |
| `endpoints`                                    | 有端点时必须     |                            |
| `state` / `busy`                               | 是          | `state` 为 `online`         |
| `event`                                        | 应当         |                            |
| `holder`                                       | 有则必须       |                            |
| `control` / `hb`                               | 可以         |                            |
| `width` / `height`                             | 有 `ui` 时应当 | 不得附带 `ui` URI              |


`hello` **不得**包含 `token` 或未开流的 `stream` / `ui` URI。

`last-wins` 灯示例（业务动作省略展开；通用动作须出现在真实 `operations` 中）：

```json
{
  "ok": true,
  "action": "hello",
  "protocol": "bmahs/1.2",
  "type": "light",
  "service": "light/1",
  "id": "acme-lamp-00a1",
  "name": "客厅灯",
  "summary": "这是客厅的吸顶灯。智能体可开关灯光、把亮度设到 0–100%。本灯为 last-wins：直接发命令即可。",
  "hint": "直接调用 on、off、brightness。不必 occupy。",
  "capabilities": ["on", "off", "brightness", "describe", "info", "who"],
  "operations": [],
  "security": {
    "scope": "lan",
    "auth": "none",
    "occupancy": "last-wins",
    "allow": ["local-light-control"],
    "deny": ["exec", "network-fetch", "cloud-upload", "write-filesystem"],
    "confirm": [],
    "notes": "只控制本灯的开关与亮度。后来的控制立即生效。"
  },
  "state": "online",
  "event": "online",
  "busy": false,
  "control": "tcp://192.168.1.42:9527"
}
```

上例 `operations` 在实现中必须展开，且至少含 `describe` / `info` / `who` 与业务动作，形状照抄 §4.5。

### 6.3 业务通道约定

- TCP，一行一个 UTF-8 JSON，以 `\n` 结束。
- 请求至少含 `action`；控制类应当含 `agent`。`exclusive` 受管后还含 `token`。`last-wins` **不得**要求 `token`。
- 成功响应至少含 `ok=true` 和 `action`。
- 失败响应见 4.7。
- `describe` / `info` / `who` 见 4.5。不提供 `register` 也可以。

画面不得走本通道。参数字段名与 `operations.args[].name` 对齐。

`last-wins`：`{"action":"brightness","level":40,"agent":"alice"}`  
`exclusive`：`{"action":"tap","x":10,"y":20,"agent":"alice","token":"..."}`

### 6.4 Bonjour TXT

全部为字符串。`capabilities` 用逗号分隔。**不得**有 `token` 或流 URI 键。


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


TXT 建议整包 < 400 字节。

```bash
dns-sd -B _bmahs._tcp local
dns-sd -L "设备显示名" _bmahs._tcp local
```

---



## 7. 制造商实现清单



### 7.1 设备固件 / 嵌入式软件

- [ ] 取得 IPv4 / IPv6 并写入 `ip` / `ipv6`
- [ ] 固化 `id`、`type`、`service`、自然语言 `name` / `summary`、`model`
- [ ] 选定并公告 `security.occupancy`（有 `ui` 则必须 `exclusive`）
- [ ] 业务端口监听（双栈）；按 §5.1 发 `announce`（`protocol=bmahs/1.2`，`state=online`）；稳态间隔默认 5 秒
- [ ] 应答 `query`；地址变化刷新发布（§3.3）；退出发两次 `goodbye` 并停全部流
- [ ] Bonjour `_bmahs._tcp`，TXT 按 6.4
- [ ] `hello` 含完整 `operations` / `security`（含 occupancy），不含 token / 流 URI
- [ ] 实现 `describe` / `info` / `who`；`exclusive` 另实现 `occupy` / `release` 与 token
- [ ] **不要**把 `register` 当作必选；不要使用 `registered` / `managed`
- [ ] `last-wins`：控制立即执行并更新 `holder`；不回 `occupied`；不发 token
- [ ] `exclusive`：校验 token 与 agent 绑定；默认租约 60 s；至少 2 路 TCP
- [ ] 错误信封；可选 `confirm`
- [ ] **（有 UI）** exclusive + §4.9 二进制流 + 占用 token 握手；release 必停 UI
- [ ] **（有端点）** §4.10：input 宜实现 `stream.join`；媒体 TCP 无握手；URI 仅开流后返回；控制不拆流；抢占按 `preempt`



### 7.2 建议默认端口

`control` **9527**；UI 流 **9531**；媒体流 **9532**（开流响应如实返回，建议每次会话不复用已作废 URI）。

### 7.3 联调

同一局域网：发现应打印 `id`、`occupancy`、`control`、`state=online`。TCP 连上立刻 `hello`。`last-wins` 不 occupy 即可调业务动作。对接两端点时，模型侧不应出现流 URI。

本版设备线与 1.1 相同。桌面 / Android / iOS 已按 1.1 处理 `security.occupancy`（`last-wins` 不自动 occupy；缺省 `exclusive` 兼容 1.0）、`state` 归一化为 `offline|online`（§9 映射 `registered`/`managed`）。`speaker/1` 已按 last-wins、`state=online`、无媒体握手、`stream.join` 实现。其它仿真设备仍可能发 1.0 状态字，由客户端映射。§4.11 控制程序是本版新增义务，参考实现尚未要求三端都已落地。

### 7.4 不要做的事

- 不要在组播里发送密码、`token`、流 URI、用户账号、画面。
- 不要把 `announce` 当业务状态推送，也不要用它代替控制程序里的 `who` / `poll`。
- 不要使用 `127.0.0.1` 作为对外 `ip`。
- 不要修改组播地址 / 端口。
- 不要用新 `kind` 代替 `announce` / `query` / `goodbye`。
- 不要把 `register` 写成所有设备的必选动作；不要把 `registered` 写成在线空闲态。
- 不要让 `last-wins` 设备因未 occupy 而拒绝控制。
- 不要规定真实设备对接必须经网关 `route`。
- 不要让模型中继媒体或持有流 URI / token。
- 不要为媒体流再发明流票；也不要在媒体 TCP 上强制占用 token 握手（自 1.1 起；UI 流除外）。
- 不要在 `last-wins` 更换 holder 时拆掉媒体流。
- 不要在控制 JSON 里传整帧图像。
- 不要只用机器码冒充说明。
- 不要用 USB bulk 或纯串口代替 IP 上的发现与 `control`。
- 不要把控制程序做成设备 `action`，也不要要求固件解释 `steps`。
- 不要在控制程序里写 `token`、`occupy`、`release`，也不要对 `last-wins` 设备自动 occupy。
- 不要只把 occupy token 放在进程内存里。客户端异常退出后再启动，必须仍能 release。



### 7.5 智能体 / 协议客户端（控制程序）

- [ ] 单条控制仍直接发 `action`，不强制装进程序
- [ ] 连续两条及以上控制、且中间不回到模型时，按 §4.11 执行，不另写一套脚本语义
- [ ] `last-wins`：该设备的后续控制前自动 `who`；`holder` 不是自己则整段 `superseded`，不再抢回
- [ ] `exclusive`：执行器 occupy（ttl=60）并在结束、失败、取消、被打断时 release；程序文本无 token
- [ ] `exclusive` token 按 §4.8.1 落到本机持久存储；`agent` 跨重启不变；异常退出后再启动仍能 release，不继续使用则必须 release
- [ ] `confirm` 等待不短于 `confirm_timeout`，且这段等待暂停程序总超时
- [ ] 结果日志去掉 `token` 与流 URI；不用 `announce` 当 `poll` 条件

---



## 8. 新硬件类型登记表示例


| 项                  | 示例（家用灯）                               | 示例（带画面手机）                          |
| ------------------ | ------------------------------------- | ---------------------------------- |
| `type` / `service` | `light` / `light/1`                   | `phone` / `phone/1`                |
| `occupancy`        | `last-wins`                           | `exclusive`（因有 `ui`）               |
| 必选通用动作             | `describe,info,who`                   | `describe,info,who,occupy,release` |
| `capabilities`     | `on,off,brightness,describe,info,who` | 含 `ui`、`tap`、`occupy`、`release`    |
| `security.auth`    | `none`                                | `token`                            |
| 业务文档               | `light-1.md`                          | `phone-1.md`                       |


---



## 9. 兼容性


| 对端                    | 行为                                                                                                                                                  |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bmahs/1.2`           | 本文件                                                                                                                                                 |
| `bmahs/1.1`           | 设备线与 1.2 相同，只是 `protocol` 字符串不同。1.2 智能体按其 `occupancy` 执行 §4.11。1.1 智能体可以单步控制 1.2 设备，但没有控制程序                                                         |
| `bmahs/1.0`           | 发现层仍可列出。占用视为 `exclusive`；`state=registered` 当作空闲 `online`，`managed` 当作 `online` 且 `busy`。媒体流按 1.0 做占用 token 握手。1.2 智能体对其连续控制仍走 §4.11 的 exclusive 分支 |
| `version != 1`        | 必须丢弃                                                                                                                                                |
| 未知 `type` / `service` | 发现层照常列出；使用层可只显示、不控制                                                                                                                                 |


1.0 智能体遇到 1.1 / 1.2 `last-wins` 设备：

- 若对方未实现 `occupy`，旧客户端可能无法控制——这是预期断裂；升级客户端，或设备 **可以** 提供不发 token 的 occupy 空操作。
- 不得把 `state=online` 当成非法。

1.1 智能体遇到 1.0 设备：按 `exclusive` 处理（occupy + token + release）；`register` 可当 `who` 的别名调用，但自 1.1 起新逻辑不必依赖它。1.2 智能体同样按 exclusive 处理，连续控制再加 §4.11。

1.1 智能体遇到 1.2 设备：设备报文可直接用；不要因为 `protocol=bmahs/1.2` 丢弃。控制程序是智能体义务，不是设备能力位。

局域网占用令牌不是传输层认证。量产若需防伪控，应再叠加 TLS（须另发 `service` 修订，不能 silently 改发现语义）。

---



## 10. 修订记录


| 版本          | 日期                       | 说明                                                                                                                               |
| ----------- | ------------------------ | -------------------------------------------------------------------------------------------------------------------------------- |
| `bmahs/1.0` | 见 `[BMAHS.md](BMAHS.md)` | 现行候选：独占占用、六个通用动作、UI 与端点剖面                                                                                                        |
| `bmahs/1.1` | 2026-09-18               | 见 `[BMAHS-1.1.md](BMAHS-1.1.md)`：`occupancy`；去掉必选 `register` 与 `registered`/`managed`；last-wins；UI 强制 exclusive；端点对接；媒体流不再另做流票握手 |
| `bmahs/1.2` | 2026-09-19               | 本草案：设备线与 1.1 相同；新增 §4.11 控制程序                                                                                                    |


---



## 附录 A. 索引（纯索引）

**本附录不含规范内容。** 与正文冲突时以正文为准。

### A.1 结构总览

```
 发现层   protocol = bmahs/1.2    UDP / Bonjour     §3 §5
 使用层   occupancy + operations  TCP JSON          §4.5–4.8 §6
 可选 UI  exclusive + token 握手   二进制帧            §4.9
 可选端点  会话与 occupancy 正交     对接 A/B、无流票     §4.10
 控制程序  智能体本地，设备不执行     call/sleep/who/poll  §4.11
```



### A.2 章节索引


| 主题                         | 章节                |
| -------------------------- | ----------------- |
| 相对 1.1 的变更                 | §0                |
| 继承的相对 1.0 变更               | §0.1              |
| 目标与角色（含协议客户端 / 虚拟设备）       | §1、§2             |
| 传输与换址                      | §3                |
| 占用策略 last-wins / exclusive | §4.6              |
| 通用动作必选范围                   | §4.5「通用动作：哪些必须实现」 |
| 智能体与协议客户端义务                | §4.8              |
| 占用令牌的本机保管                  | §4.8.1            |
| UI 剖面（必须 exclusive）        | §4.9              |
| 端点对接（join / 中继）            | §4.10.3           |
| 媒体 TCP 无握手                 | §4.10.4           |
| 控制程序                       | §4.11             |
| 兼容 1.0 / 1.1               | §9                |




### A.3 报文与动作索引


| 条目                                                               | 定义位置                        |
| ---------------------------------------------------------------- | --------------------------- |
| `announce` / `query` / `goodbye` / `hello`                       | §5、§6.2                     |
| `describe` / `info` / `who`                                      | §4.5                        |
| `occupy` / `release`                                             | §4.5、§4.6.3（仅 exclusive 必选） |
| `register`                                                       | **自 1.1 起非必选**；§0.1、§4.5    |
| `ui.start` / `ui.stop` / `tap` / `swipe`                         | §4.9                        |
| `stream.start` / `stream.accept` / `stream.stop` / `stream.join` | §4.10                       |
| 控制程序 `call` / `sleep` / `who` / `poll`                           | §4.11（智能体本地，不是设备动作）         |




### A.4 字段索引


| 字段                             | 定义位置                            |
| ------------------------------ | ------------------------------- |
| `occupancy`                    | §4.5 `security`、§4.6.1          |
| `state` = `online` / `offline` | §4.6.1                          |
| `holder` / `busy` / `streams`  | §4.6.1、§4.10.5                  |
| `token`                        | §4.6.3、§4.8.1（客户端保管）、§4.9.4（UI） |
| 端点 `preempt`                   | §4.10.2                         |
| `stream` URI                   | §4.10.4（禁止出现在发现层）               |




### A.5 错误码索引

见 §4.7。`occupied` 仅 exclusive。`busy` 错误码 ≠ 公告字段 `busy`。

控制程序另有仅执行器使用、**不下发设备**的码：`bad-program`、`superseded`、`cancelled`、`timeout`（§4.11.5）。