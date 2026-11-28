# Windows 故障排查

每条都带真实报错文案，按报错原文检索即可。

---

## `Existing WorkBuddy openmotion MCP is not owned by this installation`

setup 拒绝覆盖已存在的 `openmotion` 条目。触发条件在 `scripts/npm-hosts.mjs`：

```js
assert(!current || (saved?.configFile === configFile && equalTransport(current, transport)), ...)
```

即：条目存在，但 `install.json` 里没有对应的 host 记录，或 `command`/`args` 与本次要写的不完全一致。

**成因**：手工加过 MCP、改过 args、或用另一个 Node 路径装过。

**处理**：判断旧条目还要不要。要 → 手工核对 `command` 是否等于当前 `process.execPath`，`args` 是否同名同序；不要 → 先从 `mcp.json` 删掉 `openmotion` 再 setup。setup 不会替你删别人的配置。

---

## `Existing openmotion Skills are not owned by this installation: ...\.workbuddy\skills\openmotion-director`

Skill 目录存在，但缺少或错配 `openmotion-install.json`（WorkBuddy 扁平布局用这个文件标记归属，内容含 `managedBy / installHome / host`）。

```js
assert(!existing || (scope?.managedBy === owner && scope.installHome === home && ...))
```

**成因**：手抄过 Skill、从别的机器拷过、或用 `npx skills add` 装过一份同名 Skill。

**处理**：确认那五个目录里没有你自己改过的内容，然后删掉重装。有改动先备份 `SKILL.md`。

不要试图伪造 `openmotion-install.json`——它同时校验 `installHome` 绝对路径，路径不一致照样拦。

---

## 工具装好了，但当前会话里没有 `openmotion_*` 工具

MCP 走 stdio，宿主在**会话启动时**读取 `mcp.json` 并 spawn 子进程。安装发生在会话中途时，当前会话的工具表已经冻结。

按顺序判断：

1. `diagnose-openmotion.mjs --probe` 有 `工具契约完整 (11/11)`？没有 → 是安装问题，往下看其它条目。
2. 有 → 安装没问题，是宿主没加载。让用户新开会话或重连 MCP。
3. 新会话还没有 → 看宿主日志里 MCP 启动是否报错，通常是 `command` 指向的 node 被删或路径变了。

**不要**为了让它"立刻可用"去重启一堆进程。先确认是加载问题还是安装问题，两条路的处理完全不同。

---

## 工具调用挂起，几十秒后超时，无任何返回

最典型的僵尸状态。`tools/list` 正常（那是纯内存操作），但 `tools/call` 需要后端服务，而后端服务的记录指向一个已经退出的进程。

检查：

```powershell
node "%USERPROFILE%\.workbuddy\skills\openmotion-windows-setup\scripts\repair-openmotion.mjs" --list
```

看 `preview.json` 那行的 `pid ... → 存活 / 已死`。已死就是它。

```powershell
node "...\repair-openmotion.mjs" --clear-preview --yes
```

删除后再试。`repair` 会先改名成 `.bak.<时间戳>` 备份，不做硬删除。

**同时检查进程数**。`--list` 显示 4 个 `run-mcp.mjs` / `mcp.ts` 进程是常见情况（每个宿主会话一个，异常退出会留尸体）。多个进程争抢 backend 锁同样表现为挂起。保留最老的一个、结束其余：

```powershell
node "...\repair-openmotion.mjs" --kill-orphans --yes
```

脚本默认 dry-run，不加 `--yes` 只打印计划。

---

## `Pinned native runtime requires Windows 11 or later`

不是错误，是 Windows 10 的限制。**不影响渲染和导出**，只要配置了外部工具。

见 `windows-10-override.md`。核心是三个 `HYPERFRAMES_*` 变量写进 `mcp.json` 的 `env`。

---

## `Native tool path is too long; choose a shorter --home directory`

内置组件解包后在 Windows 上有 260 字符路径上限。

```js
if (process.platform === 'win32') assert(filename.length < 260, ...)
```

**处理**：换短 `--home`，例如 `C:\om`。同时避免深层中文目录——中文本身不占更多字节，但每层目录名都在累加长度。

已经装坏了就换新 `--home` 重装，不要在原目录上打补丁。

---

## `Installed MCP data directory mismatch; no requested operation was applied`

CLI 的 `tools` / `call` 会比对：MCP 进程自报的 `dataDirectory` 是否等于 `install.json` 里的。

```js
path.resolve(read.structuredContent.dataDirectory) === path.resolve(state.dataDirectory)
```

**成因**：`mcp.json` 的 `env` 里手工加了 `MOTION_DATA_DIR`，且和 `install.json` 不一致；或 `install.json` 是旧版本留下的。

**处理**：不要手工设 `MOTION_DATA_DIR`。让启动器用 `install.json` 里的值——`run-mcp.mjs` 已经自动注入 `MOTION_DATA_DIR: state.dataDirectory`。真要换数据目录，重跑 setup 时用 `--data-dir`。

---

## `MCP_PROBE_TIMEOUT` / `MCP_STARTUP_FAILED`

`openmotion diagnose` 的结果码。

- `MCP_PROBE_TIMEOUT`（`ETIMEDOUT`）：命令能 exec 但 15 秒内没完成握手。通常是后端被占用或组件准备卡在下载。
- `MCP_STARTUP_FAILED`：进程直接退出。看 stderr，多数是 node 路径失效或 `appRoot` 被移动。

`diagnose` 明确不刷新宿主发现、不重连。它 `passed` 不等于会话里能用，`hostSessionVerified: false` 是设计的常态。

---

## 导出的 MP4 没声音 / 没有画面运动

不是安装问题，是工程问题。安装层面只需确认 ffmpeg 存在。

但要先排除一个安装相关的可能：外部 ffmpeg 是 essentials 精简版，缺某些编码器。用 full 版，或 `ffmpeg -encoders | findstr aac` 确认有 AAC 编码器。

---

## 静音或音频异常

`ffprobe` 若来自与 `ffmpeg` 不同的发行包，读流参数会缺字段，导致音量分析、静音检测给出错误结论。**两个工具必须同批下载**。

---

## 中文路径

应用本身能装在中文路径下，但要注意：

- `mcp.json` 里路径用双反斜杠，中文不需要转义
- 命令行传 `--home` 用双引号包裹
- 内置组件解包的 260 字符限制会因中文目录名更快触顶

建议 `--home` 用纯英文短路径，工程数据目录才放中文名。

---

## 排查顺序总结

按这个顺序走，每步都能明确排除一类原因：

1. `diagnose-openmotion.mjs` → 结构对不对
2. `openmotion tools --host workbuddy` → 不依赖宿主，CLI 能不能通
3. `diagnose-openmotion.mjs --probe` → MCP 握手与工具契约
4. `repair-openmotion.mjs --list` → 有没有僵尸进程 / 失效记录
5. 宿主内真实调一次 `openmotion_get_project` → 端到端

前四步任意一步失败都是安装或环境问题，第五步失败而前四步通过则几乎一定是宿主加载问题。