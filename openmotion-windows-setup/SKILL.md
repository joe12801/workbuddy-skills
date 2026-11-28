---
name: openmotion-windows-setup
description: 在 Windows 上安装、验证与修复 OpenMotion（@openmotion/app）的 MCP 运行时与五个 Skill。当用户要在 Windows 上装 OpenMotion、安装后工具没出现、调用挂起或超时、导出失败、在 Windows 10 上遇到内置运行时要求 Windows 11、需要覆盖 FFmpeg/Chrome 路径、或要诊断和清理残留进程时使用。触发词：装 openmotion、openmotion 安装、openmotion 用不了、openmotion 工具没出来、openmotion 超时、windows 装 openmotion。
agent_created: true
---

# Windows 安装 OpenMotion

## 这个 skill 解决什么

OpenMotion 的 npm 安装器在 Windows 上有一串不写在文档里的坑：Windows 10 上内置运行时永远装不上、装完当前会话看不到工具、`preview.json` 指向死进程导致调用挂起、旧版本残留导致工具契约不匹配。这些都不是"重装一遍"能解决的，需要按层定位。

这个 skill 提供一套实测过的判断顺序和两个脚本，把「安装坏了」和「宿主没加载」分开——这两件事的现象很像，处理方式完全相反。

## 关键事实（先记住这四条）

1. **宿主不会热加载 MCP。** stdio 服务在会话启动时拉起。安装发生在会话中途，当前会话一定没有新工具。这是协议行为，不是失败。
2. **Windows 10 上内置运行时必然失败。** 校验硬卡 Build ≥ 22000。但用三个 `HYPERFRAMES_*` 环境变量覆盖后，渲染和导出完全正常。
3. **环境变量必须写进 `mcp.json` 的 `env`。** 写在 shell 里没用——宿主不继承你的终端。
4. **`openmotion tools --host workbuddy` 是分水岭。** 这条 CLI 不经过宿主，通了说明安装没问题，问题在宿主加载；不通说明安装本身有问题。

## 工作流

### 第一步：先体检，不要先重装

```powershell
node "%USERPROFILE%\.workbuddy\skills\openmotion-windows-setup\scripts\diagnose-openmotion.mjs" --probe
```

脚本只读，不改任何配置、不启后端、不下载。它检查：Node 版本、Windows Build、`install.json` 完整性、`mcp.json` 注册与启动器指向、三个外部工具是否可执行、内置组件状态、五个 Skill 归属、`preview.json` 僵尸记录，最后可选做 MCP 握手验证 11 个工具。

`--probe` 走完整握手（约 10–20 秒）。`--json` 给机器读。`--home DIR` 查非默认安装。

只有体检报出 `error` 才进安装/修复流程。体检全绿而用户说用不了，问题在宿主加载，直接看 troubleshooting 的对应条目。

### 第二步：装（或重装）

```powershell
npx --yes --package @openmotion/app -- openmotion setup --host workbuddy
```

`--host workbuddy` 不能省，默认值是 `codex`，会写错文件。

需要固定版本、换目录、Windows 10 覆盖等细节看 `references/install-windows.md`。要点：

- Node 必须 **≥ 22.18.0**。低于此版本 setup 在解包后失败，留半个目录。
- `--home` 用短的纯英文路径。内置组件解包后触 260 字符上限会直接失败。
- 不要在 `mcp.json` 里手工加 `MOTION_DATA_DIR`，启动器自己注入，手工加必然触发数据目录不匹配。

### 第三步：Windows 10 必须做覆盖

Build < 22000 时，往 `mcp.json` 的 `openmotion.env` 写三个绝对路径：

```json
"env": {
  "HYPERFRAMES_FFMPEG_PATH": "D:\\ffmpeg\\bin\\ffmpeg.exe",
  "HYPERFRAMES_FFPROBE_PATH": "D:\\ffmpeg\\bin\\ffprobe.exe",
  "HYPERFRAMES_BROWSER_PATH": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  "OPENMOTION_TELEMETRY": "0"
}
```

ffmpeg 与 ffprobe **必须来自同一发行包**，混版本会让音量分析缺字段。完整原理与验证方法见 `references/windows-10-override.md`。

### 第四步：分层验证

按顺序，前一层不通不要往下判：

1. `diagnose-openmotion.mjs --probe` → 期望 `0 个错误` + `工具契约完整 (11/11)`
2. `npx --yes --package @openmotion/app -- openmotion tools --host workbuddy` → 必须返回 11 个工具
3. 宿主内真实调用 `openmotion_get_project`

第 3 步需要用户新开会话或重连。**不要告诉用户"装好了可以直接用"**——如果他当前会话看不到工具，那是因为没重连，要明说。

### 第五步：卡住了就查残留

```powershell
node "%USERPROFILE%\.workbuddy\skills\openmotion-windows-setup\scripts\repair-openmotion.mjs" --list
```

列出 OpenMotion 进程、`preview.json` 存活状态、内置组件的 failed 记录。

- 进程多于 2 个 → 争抢后端锁，`--kill-orphans --yes` 保留最老的
- `preview.json` 指向已死 pid → `--clear-preview --yes`（会备份成 `.bak.<时间戳>`）
- 内置组件 `stage: failed` 且已被外部路径覆盖 → 无害，`--reset-native --yes` 可清理

`repair` 默认 dry-run，不加 `--yes` 只打印计划。**涉及结束进程和删文件时，先跑 dry-run 给用户看计划，确认后再加 `--yes`。**

## 报错对照

完整清单在 `references/troubleshooting.md`，含真实报错原文。最常见的五个：

| 报错 | 实质 | 方向 |
| --- | --- | --- |
| `Existing WorkBuddy openmotion MCP is not owned by this installation` | 旧条目残留，setup 拒绝覆盖 | 先删 `mcp.json` 里的 `openmotion` 再装 |
| `Existing openmotion Skills are not owned by this installation` | Skill 目录有同名但非本安装的 | 备份后删掉五个目录重装 |
| `Pinned native runtime requires Windows 11 or later` | Windows 10 限制 | 配三个 `HYPERFRAMES_*`，不影响出片 |
| 工具调用挂起超时、`tools/list` 正常 | `preview.json` 指向死进程 | `--clear-preview --yes` |
| `Installed MCP data directory mismatch` | 手工设了 `MOTION_DATA_DIR` | 删掉该变量，让启动器注入 |

## 不要做的事

- **不要为了"让它能用"重启一堆进程。** 先分清是安装问题还是加载问题。
- **不要在 npm 校验失败时换镜像绕过。** SHA256 不匹配意味着包不对，换镜像只会换一个同样可疑的包。
- **不要手工伪造 `openmotion-install.json`。** 它同时校验 `installHome` 绝对路径，伪造不通过。
- **不要删 `%LOCALAPPDATA%\openmotion` 了事。** 里面的 `data\projects` 是用户工程。卸载要先从 `mcp.json` 摘掉条目、删 Skill、再删目录。
- **不要在 Windows 10 上坚持等 `openmotion prepare` 成功。** 它必然失败，覆盖才是正解。

## 资源

- `scripts/diagnose-openmotion.mjs` — 只读体检。`--probe` 做 MCP 握手，`--json` 机器可读，`--home` 指定目录
- `scripts/repair-openmotion.mjs` — 残留清理。`--list` / `--clear-preview` / `--kill-orphans` / `--reset-native`，默认 dry-run
- `references/install-windows.md` — 安装参数、目录结构、升级回滚卸载、npm 网络策略
- `references/windows-10-override.md` — Windows 10 覆盖原理（含源码依据）与验证
- `references/troubleshooting.md` — 全部报错原文与处理