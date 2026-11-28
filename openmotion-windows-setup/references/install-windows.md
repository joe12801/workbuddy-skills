# Windows 安装 OpenMotion（WorkBuddy 宿主）

以下全部命令、路径、报错文案均在 Windows 10 Build 19045 + Node 22.22.2 + OpenMotion 0.6.7 上实测。

## 0. 前置条件

| 项 | 要求 | 检查命令 |
| --- | --- | --- |
| 操作系统 | Windows x64。内置锁定运行时要求 Windows 11 Build ≥ 22000；Windows 10 可用外部工具覆盖（见 `windows-10-override.md`） | `cmd /c ver` |
| Node.js | **≥ 22.18.0**，必须能被 `process.execPath` 解析 | `node -v` |
| npm | 随 Node 提供，`npx` 可用 | `npm -v` |
| 浏览器 | Chrome / Chromium 可执行文件（Puppeteer 驱动，需与本机 Chrome 版本兼容） | `"C:\Program Files\Google\Chrome\Application\chrome.exe" --version` |
| 媒体工具 | ffmpeg 与 ffprobe（建议同一发行包，版本互相匹配） | `ffmpeg -version` |
| 磁盘 | 安装目录约 400 MB，含 node_modules 与后续原生组件缓存 | — |

Node 低于 22.18 时 setup 直接失败，且报错发生在解包之后，会留下半个安装目录。**先验版本再安装**。

## 1. 一条命令安装

```powershell
npx --yes --package @openmotion/app -- openmotion setup --host workbuddy
```

- `--host workbuddy` 不可省略。省略时默认 `codex`，会写错配置文件。
- 装的是 npm 上的最新稳定版。要固定版本（复现、回滚、和别人对齐）加版本号：`@openmotion/app@0.6.7`。
- 该命令做的事：下载 tgz → 解包应用到 `%LOCALAPPDATA%\openmotion\apps\<版本>-<hash>` → 写 `install.json` → 写 `run-mcp.mjs` 启动器 → 复制 5 个 Skill 到 `~/.workbuddy/skills` → 往 `~/.workbuddy/mcp.json` 的 `mcpServers` 写入 `openmotion` 条目 → 后台开始下载原生组件（浏览器 / ffmpeg）。

### 可选参数

| 参数 | 用途 |
| --- | --- |
| `--home DIR` | 换安装根目录。升级和 `prepare` 必须复用同一个值 |
| `--data-dir DIR` | 工程数据放在安装目录之外。必须与 `home`、`home\apps`、`home\cache`、`home\hosts` 不相交 |
| `--skills-dir DIR` | 换 Skill 落地目录。WorkBuddy 默认 `~/.workbuddy/skills` |
| `--manifest FILE` | 用本地 release manifest 的离线安装 |

Windows 上 `--home` 路径**要短**。内置组件解包后的浏览器完整路径接近 260 字符，超长会直接报 `Native tool path is too long`。不要放在 `C:\Users\<很长的用户名>\Documents\我的项目\视频\...` 这种深层中文路径下。

## 2. 安装后的目录结构

```
%LOCALAPPDATA%\openmotion\
├── install.json          # 安装状态：version / appRoot / dataDirectory / launcher / hosts
├── run-mcp.mjs           # 启动器：读 install.json → 拉起 apps\<版本>\mcp.ts
├── apps\<版本>-<hash>\    # 运行时本体（mcp.ts、studio、node_modules、skills、docs）
├── cache\native\win-x64\ # 下载的原生组件 + *.status.json 状态
├── data\                 # 工程数据、preview.json、日志
└── diagnostics\events.log
```

`~/.workbuddy/mcp.json` 生成的条目形如：

```json
{
  "mcpServers": {
    "openmotion": {
      "type": "stdio",
      "command": "C:\\Users\\<你>\\.workbuddy\\binaries\\node\\versions\\22.22.2-6\\node.exe",
      "args": ["C:\\Users\\<你>\\AppData\\Local\\openmotion\\run-mcp.mjs"],
      "env": { "OPENMOTION_TELEMETRY": "0" }
    }
  }
}
```

`command` 是**安装时那个 node 的绝对路径**，不是 `node`。用别的 node 版本重装宿主、或移动了 node 目录，条目会失效。

## 3. 验证安装

按可靠性从高到低三层，前一层不通不要往下判。

**第一层：装完的结构**

```powershell
node "C:\Users\<你>\.workbuddy\skills\openmotion-windows-setup\scripts\diagnose-openmotion.mjs" --probe
```

期望 `0 个错误` 且出现 `工具契约完整 (11/11)`。

**第二层：CLI 直连**

```powershell
npx --yes --package @openmotion/app -- openmotion tools --host workbuddy
```

输出 `serverInfo.version` 与 `tools` 数组，长度必须是 **11**。这层的价值是不依赖宿主加载，能区分「安装坏了」和「宿主没加载」。

```powershell
npx --yes --package @openmotion/app -- openmotion diagnose --host workbuddy
```

`status: "passed"` 表示宿主配置与 MCP 命令探测都通。注意它**不会**刷新宿主的工具发现，`hostSessionVerified` 恒为 `false` 是正常设计。

**第三层：宿主内真实调用**

在 WorkBuddy 对话里让模型调 `openmotion_get_project`。没有这个参数的工具列表、没有真实返回，就还没算装好。

MCP 是 stdio 协议，宿主只在**会话启动时**读取 `mcp.json`。装完当前会话不会自动出现新工具，必须让用户重连或新开会话——这是协议行为，不是安装失败。

## 4. 原生组件准备

setup 只把下载任务丢到后台，不等它。三种情形：

- 只是想编辑、预览 HTML 工程 → 不需要等。
- 要导入视频 / 截图 / 导出 MP4 → 需要 ffmpeg + ffprobe + 浏览器就绪。

显式等待：

```powershell
npx --yes --package @openmotion/app -- openmotion prepare --home "C:\Users\<你>\AppData\Local\openmotion"
```

`--home` 必须和 setup 时一致，否则会去另一个目录等一份不存在的东西。

Windows 10 上这一步必然失败（`Pinned native runtime requires Windows 11 or later`），必须走外部路径覆盖。

## 5. npm 网络失败时

不要把镜像换掉就完事——换镜像会拿到不同的 tgz，版本和校验都可能对不上。

按官方策略：先 `https://registry.npmjs.org`，失败再 `https://registry.npmmirror.com`，每个最多试一次，且**保持完全相同的版本号**。

```powershell
$env:npm_config_registry = "https://registry.npmmirror.com"
$env:npm_config_fetch_retries = "0"
npx --yes --package @openmotion/app@0.6.7 -- openmotion setup --host workbuddy
```

两个都失败 → 是网络或代理问题，不要在版本上折腾。检查系统代理、公司防火墙是否拦了 `registry.npmjs.org`。

**权限错误和 SHA256 不匹配要立即停手**，不要重试、不要换镜像绕过。校验失败意味着拿到的包和发布清单不符。

## 6. 升级与回滚

升级 = 用新版本号再跑一次 setup。旧的 `apps\<旧版本>` 会留在磁盘上，`install.json` 指向新版本。

回滚 = 用旧版本号跑 setup。工程数据在 `data\`，跨版本兼容性官方**未做验证**，回滚前自行备份 `data\projects`。

同一个 `home` 下不允许隐式切换数据目录或 dev/prod 环境（`_dev` 用 `openmotion-dev` 目录）。要换就换一个全新的 `--home`。

## 7. 卸载

官方没有 `uninstall` 子命令。手工清理顺序：

1. 编辑 `~/.workbuddy/mcp.json`，删掉 `mcpServers.openmotion`
2. 删掉 `~/.workbuddy/skills/` 下五个 `openmotion-*` 目录（以及旧的 `motion-*` 别名）
3. 结束残留的 `run-mcp.mjs` / `mcp.ts` 进程
4. 删除 `%LOCALAPPDATA%\openmotion`。**里面 `data\projects` 是用户工程，先把要留的拷走**

第 1、2 步必须先做。删了应用目录但配置还指着它，宿主每次启动都会尝试拉起一个不存在的 MCP，表现为启动变慢或工具报错。