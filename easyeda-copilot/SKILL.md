---
name: easyeda-copilot
display_name: 嘉立创EDA助手
display_name_en: EasyEDA Assistant
description: "在已连接的嘉立创EDA（EasyEDA）专业版里执行代码：改原理图与 PCB、管工程与文档树、按型号或立创编号做元器件选型、开发扩展。当用户提到嘉立创EDA、EasyEDA、EDA、PCB、原理图、封装、符号、电路板、选型、查料、立创编号、LCSC 时使用。"
description_zh: 通过本地 WebSocket 桥接驱动嘉立创EDA（EasyEDA）专业版：实时修改原理图与 PCB、管理工程、按型号或立创编号做元器件选型并把器件落到原理图、开发扩展，代码执行结果立刻可见。
description_en: "Drives the running EasyEDA desktop client through a local WebSocket bridge: edit schematics and PCBs, manage projects, select parts by MPN or LCSC number and place them into the schematic, and develop extensions, with results visible immediately."
examples_zh:
  - "把当前原理图里所有 0603 电阻的位号批量改成 R1xx 的格式"
  - "帮我查一下 0.1uF 0402 的电容有哪些可选型号，列个表给我挑"
  - "读出当前 PCB 的板框尺寸和层数，并列出这个工程的所有文档"
examples_en:
  - "Batch-rename every 0603 resistor designator in the current schematic to the R1xx pattern"
  - "Find candidate 0.1uF 0402 capacitors and list them in a table for me to choose"
  - "Read the board outline size and layer count, then list every document in the project"
version: 1.5.0
author: JLCEDA
license: MIT
agent_created: true
---

# 嘉立创EDA助手

通过本地 WebSocket 桥接，把 AI 的代码执行请求送进正在运行的嘉立创EDA客户端，并把执行结果带回来。所有操作最终都归结为一句话：**在 EDA 运行时里跑一段 JS，读写 `eda` 对象**。

## 运行要求

| 项 | 要求 |
| --- | --- |
| Node.js | 18 或更高版本 |
| 客户端 | 嘉立创EDA专业版，且已安装 `run-api-gateway.eext` 扩展 |
| 网络 | 补齐 API 文档时需要（可选，不影响桥接执行与实时调试） |
| 依赖 | 桥接服务依赖 `ws`，按环境自检提示安装一次即可 |

## 名词约定（严格遵守）

| 场合 | 正确写法 | 禁止写法 |
| --- | --- | --- |
| 中文 | 嘉立创EDA | 立创EDA、嘉立创 EDA Pro、EASYEDA |
| 英文 | EasyEDA | EasyEDA Pro（除非确需区分版本）、EASYEDA、easyeda |
| 需区分版本时 | 嘉立创EDA专业版 / EasyEDA Pro（带版本语境） | — |

嘉立创EDA 与 EasyEDA 是**同一产品**的中英文名称，不要当成两个软件。

## 能力概览

| 场景 | 说明 |
| --- | --- |
| 原理图操作 | 器件、导线、网络标签、总线、图框等图元的新增/查询/修改/删除 |
| PCB 操作 | 走线、焊盘、过孔、铺铜、丝印、尺寸标注、图层与规则 |
| 工程与文档树 | 工程、板子、原理图/PCB 文档的创建、重命名、复制、切换 |
| 器件与封装 | 库器件检索、封装/符号绑定、属性读写 |
| 元器件选型 | 按型号参数或立创编号（LCSC `C` 号）在器件库里查料，核对符号与封装，可直接落到原理图 |
| 数据导出 | 原理图/PCB 的结构化数据，格式规范见 `format/` |
| 扩展开发 | `extension.json` 配置、扩展打包、i18n、内联面板 |
| 实时调试 | 桥接服务直接驱动已打开的 EDA 窗口，改完立刻可见 |

## 架构

```
┌──────────────┐   HTTP/WS     ┌────────────────┐   WebSocket   ┌──────────────┐
│   AI Agent   │ ◄───────────► │  桥接服务       │ ◄───────────► │ 嘉立创EDA     │
│  (本技能)     │ 49620-49629   │ bridge-server  │ 49620-49629   │  run-api-    │
│              │               │  (Node.js)     │               │  gateway 扩展 │
└──────────────┘               └────────────────┘               └──────────────┘
```

- 桥接服务只监听 `127.0.0.1`，端口在 **49620–49629** 内自动选第一个空闲端口。
- 服务标识固定为 `easyeda-bridge`，`GET /health` 与 WS 握手都会带上该字段，用于校验连的是不是本桥接。
- EDA 侧由扩展 `run-api-gateway.eext` 主动连上来；AI 侧只需发 HTTP 请求。

## 标准工作流

### 第 0 步：先分流任务

| 用户诉求 | 走法 |
| --- | --- |
| 问「某个 API 怎么用」「能不能做 X」 | 只查 `references/`，不要启桥接 |
| 要在真实工程里改图、取数据 | 执行第 1–4 步 |
| 要查料、选型、按立创编号找器件 | 执行第 1–3 步，再转「元器件选型」 |
| 开发/调试自定义扩展 | 读 `guide/` 与 `user-guide/`，再按需执行代码 |

### 第 1 步：环境自检

```bash
node scripts/check-env.mjs
```

输出为逐行 JSON，最后一行是汇总对象，读 `summary.nextAction` 决定下一步：

| nextAction | 含义 | 动作 |
| --- | --- | --- |
| `fix-blockers` | 有缺项（Node 版本、`ws` 依赖、文档资源） | 按对应 `fix` 字段提示处理，处理后重跑 |
| `start-bridge` | 环境就绪，桥接未启动 | 进入第 2 步 |
| `ask-user-reconnect` | 桥接在跑，但 EDA 未连上 | 让用户按提示在 EDA 侧连接（见「故障排查」） |
| `ready` | 全部就绪 | 直接进入第 4 步 |

退出码：`0` 可继续，`1` 存在 blocker。`fix` 字段是写给人看的操作说明，可以直接转述给用户。

若 `docs` 项为 blocker（文档未随包附带），联网时执行一次即可补齐，无需用户操作：

```bash
node scripts/fetch-assets.mjs
```

该脚本按固定 commit 从官方仓库拉取 `references/`、`format/`、`guide/`、`user-guide/`、`README*.md`，幂等：已存在则跳过。离线环境下直接说明「API 文档不可用，只能凭已有信息作答」，不要编造签名。

### 第 2 步：启动桥接服务

后台运行，不要让它在会话里阻塞：

```bash
node scripts/bridge-server.mjs
```

- 已有实例在跑时会直接打印端口并退出（退出码 0），不会起第二个进程——可以放心重复调用。
- 启动日志里的 `Port` 就是要用的端口，后续所有请求都指向它。
- 进程需要常驻。会话结束即失效，下次使用重新启动。

### 第 3 步：确认 EDA 已连接

```bash
curl -s http://127.0.0.1:<port>/health
```

关注 `edaConnected` 与 `edaWindowCount`。若 `edaWindowCount > 1`，先列出窗口让用户选，避免改错文档：

```bash
curl -s http://127.0.0.1:<port>/eda-windows
curl -s -X POST http://127.0.0.1:<port>/eda-windows/select \
  -H 'Content-Type: application/json' -d '{"windowId":"<windowId>"}'
```

### 第 4 步：执行代码

```bash
curl -s -X POST http://127.0.0.1:<port>/execute \
  -H 'Content-Type: application/json' \
  -d '{"code":"JSON.stringify(await eda.dmt_Board.getCurrentBoardInfo())"}'
```

代码在 EDA 扩展运行时里执行，全局对象是 `eda`，调用规则为 `eda.<模块>_<类名>.<方法>()`（模块前缀小写），例如 `eda.pcb_PrimitiveLine.create()`、`eda.sch_PrimitiveComponent.create()`。

写法约定：

1. **取结果用 `JSON.stringify(...)`**。返回值会原样作为 `result` 回传，DOM/对象引用无法序列化，序列化后最稳。
2. **异步 API 直接 `await`**，不要写成 `.then` 链——单次请求 30 秒超时。
3. **一次只做一件事**。批量改图拆成多次调用，便于定位失败的那一步。
4. **先读后写**。改动前先查询目标对象（图元 ID、文档 UUID），确认存在再改。
5. **破坏性操作先问用户**。删除图元、覆盖工程、批量修改属于不可逆操作，执行前说明影响范围。

## 元器件选型

在已连接的嘉立创EDA 里直接查料：按型号参数搜、按立创编号（LCSC `C` 号）精确取，确认符号与封装齐全后再决定是否落图。

### 1. 确定检索范围

```js
JSON.stringify(await eda.lib_LibrariesList.getAllLibrariesList())
```

也可直接取常用库 UUID：`eda.lib_LibrariesList.getSystemLibraryUuid()`、`getPersonalLibraryUuid()`、`getProjectLibraryUuid()`。检索时不传 `libraryUuid` 即在默认范围查；要限定某个库就把对应 UUID 传进去。

### 2. 两种查法

按立创编号精确查（首选，结果确定）：

```js
JSON.stringify(await eda.lib_Device.searchByProperties({ supplierId: 'C1523' }))
```

按型号/参数模糊搜（适合「0.1uF 0402 16V」这类描述）：

```js
JSON.stringify(await eda.lib_Device.search('0.1uF 0402', undefined, undefined, undefined, 20, 1))
```

`search` 的参数顺序是 `key, libraryUuid, classification, symbolType, itemsPerPage, page`，**显式传分页参数**避免只拿到第一页几条结果。

批量按编号取器件（含符号、封装、3D 关联）：

```js
JSON.stringify(await eda.lib_Device.getByLcscIds(['C1523', 'C14604'], undefined, true))
```

返回项的关键字段：`uuid`、`name`、`libraryUuid`、`symbol{name,uuid,libraryUuid}`、`footprint{name,uuid,libraryUuid}`、`model3D`、`description`、`classification`、`otherProperty`。**符号或封装为空说明该器件不能直接落图**，先告诉用户，不要硬放。

### 3. 落图（必须用户确认）

```js
const [item] = await eda.lib_Device.getByLcscIds(['C1523'])
const placed = await eda.sch_PrimitiveComponent.create(item, 1000, 1000, undefined, 0, false, true, true)
JSON.stringify({ ok: !!placed })
```

`create` 的参数顺序是 `component, x, y, subPartName, rotation, mirror, addIntoBom, addIntoPcb`。想让用户自己点位置，改用 `eda.sch_PrimitiveComponent.placeComponentWithMouse(item)`。需要撤销时把返回对象直接交给 `eda.sch_PrimitiveComponent.delete(placed)`，不必另取 ID。

### 选型的四条纪律

1. **模糊搜索会骗人**。`search` 可能返回社区伪编号（形如 `C99xxxxxxx`）或近似型号（查 `C14604` 命中相近型号）。要确定结果就用 `searchByProperties({ supplierId })` 或 `getByLcscIds`。
2. **价格和库存不在 API 里**。已文档化的接口没有商城价格、库存字段；`otherProperty` 里可能有供应商参数但不保证。用户要价格/库存时，说明需到立创商城网页核对，不要自己编数。
3. **先列候选再动手**。给出「编号 / 型号 / 封装 / 描述」表格让用户挑，选定后再落图，不要一次往原理图里塞一堆。
4. **落图属于改图**。会写入用户工程，执行前说明放几个、放在哪，并按「硬性规则」要求确认。

## 桥接 HTTP API

| 方法 | 路径 | 请求体 | 响应 |
| --- | --- | --- | --- |
| GET | `/health` | — | `{service, status, edaConnected, edaWindowCount, activeWindowId, pendingRequests, timestamp}` |
| GET | `/eda-windows` | — | `{windows:[{windowId, connected, active}], activeWindowId, count}` |
| POST | `/eda-windows/select` | `{"windowId":"..."}` | `{success, activeWindowId}`；未知窗口返回 404 |
| POST | `/execute` | `{"code":"...", "windowId":"可选"}` | `{success:true, result, windowId}`；失败 `{success:false, error}` |

`/execute` 错误码：`400` 缺 `code` 字段；`503` 没有 EDA 窗口连接；`500` 执行异常或超时。

也可直接走 WebSocket：EDA 连 `ws://127.0.0.1:<port>/eda`，Agent 连 `/agent`。消息格式 `{type, id, code, result, error, timestamp}`，`type` 取值 `execute | result | error | ping | pong | handshake`。仅在需要长连接或推送时使用，普通任务用 HTTP 就够。

## API 文档查阅

官方 API 文档**不随包分发**（全量约 4 MB，超出包体上限）。首次执行 `node scripts/fetch-assets.mjs` 会按固定 commit 从官方仓库拉取到本机技能目录，之后的相对路径如下：

| 路径 | 内容 | 何时读 |
| --- | --- | --- |
| `references/_index.md` | 全部类/枚举/接口索引，带一句话描述 | 不确定 API 属于哪个类 |
| `references/_quick-reference.md` | 所有类的方法与属性签名一览 | **首选**，先在这里搜方法名 |
| `references/classes/*.md` | 单类完整签名、参数、返回值、示例 | 确认入参结构 |
| `references/enums/*.md` | 枚举值与含义 | 传枚举参数时 |
| `references/interfaces/*.md`、`types/*.md` | 接口属性、类型别名 | 构造返回/请求对象 |
| `format/` | 原理图与 PCB 数据结构规范 | 解析或生成工程数据 |
| `guide/` | 扩展开发、调用方式、错误处理、i18n、稳定性 | 开发扩展 |
| `user-guide/` | 扩展安装与使用 | 指导用户装扩展 |

检索策略：先用关键字在 `_quick-reference.md` 里定位方法与类名，再打开对应 `classes/<类名>.md` 看完整签名。方法名在文档里是**全小写**形式（如 `getallboardsinfo`），实际调用要注意 JS 侧的真实大小写。

## 故障排查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `edaConnected: false` | 扩展没装 / 没连 / EDA 刚装完扩展未重启 | 装 `run-api-gateway.eext`（https://jlc-ext.com/item/oshwhub/run-api-gateway ）→ 完全退出嘉立创EDA再打开 → 在扩展面板点「重新连接」→ 面板出现端口号即成功 |
| 端口范围全部占用 | 其他程序占用 49620–49629 | 关掉占用进程后重启桥接 |
| `缺少 node_modules/ws` | 依赖未安装 | 在技能目录执行 `npm install` |
| `Request ... timed out` | 代码里有长任务或死循环 | 缩小单次执行范围，拆分任务 |
| 返回 `undefined` | 结果不可序列化或没有显式输出 | 改为 `JSON.stringify(await ...)` |
| `No EDA window connected` | 有多个 EDA 窗口但未选活动窗口 | 走 `/eda-windows` + `/eda-windows/select` |

## 硬性规则

1. **不凭记忆写 API 签名**。任何方法名、参数、返回值，先查 `references/`；查不到就说明查不到，不猜。
2. **不编造执行结果**。`/execute` 返回什么就报什么，失败时把 `error` 原文给出。
3. **不动用户工程**。删除、覆盖、批量替换前必须说明范围并取得确认；建议提醒用户先备份或提交版本。
4. **不改桥接协议**。不要为了绕开问题去改 `bridge-server.mjs` 的消息格式或端口范围；EDA 侧已按该协议实现。
5. **首次触发做能力介绍**。在首条回复里简要说明本技能能做什么、需要用户准备什么（Node.js 18+、装了扩展的 EDA 客户端）。
6. **可行性问题先核对文档**。用户问「能不能处理 X」时，先查 `references/`，再给出「能/不能/需要变通」的结论。

## 附带脚本

| 脚本 | 作用 |
| --- | --- |
| `scripts/check-env.mjs` | 检查 Node 版本、`ws` 依赖、文档资源、桥接状态、EDA 连接，输出 JSON 汇总 |
| `scripts/fetch-assets.mjs` | 按固定 commit 幂等补齐官方 API 文档资源 |
| `scripts/bridge-server.mjs` | WebSocket 桥接服务，暴露 `/health`、`/eda-windows`、`/execute` |
