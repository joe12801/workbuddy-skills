# Windows 10 上让 OpenMotion 能出片

## 问题本质

OpenMotion 的 npm 安装包不含原生二进制，setup 后在后台下载一套**版本锁定**的组件（Chromium 156 / FFmpeg 9.0.2）。下载前的校验在 `scripts/npm-runtime.mjs`：

```js
if (process.platform === 'win32')
  assert(Number(os.release().split('.')[2]) >= 22000, 'Pinned native runtime requires Windows 11 or later');
```

`os.release()` 的第三段就是 Build 号。Windows 10 是 19045，Windows 11 是 22000+。所以 Windows 10 上内置组件**永远下载不了**，`cache\native\win-x64\*.status.json` 会写死成：

```json
{ "stage": "failed", "errorCode": "platform",
  "error": "Pinned native runtime requires Windows 11 or later" }
```

## 关键在于：这不阻塞渲染

同一个文件里有这段（`configureNativeEnvironment`）：

```js
process.env.HYPERFRAMES_FFMPEG_PATH  ||= process.env.FFMPEG_PATH      || native.paths.HYPERFRAMES_FFMPEG_PATH;
process.env.HYPERFRAMES_FFPROBE_PATH ||= process.env.FFPROBE_PATH     || native.paths.HYPERFRAMES_FFPROBE_PATH;
process.env.HYPERFRAMES_BROWSER_PATH ||= process.env.MOTION_BROWSER_PATH || native.paths.HYPERFRAMES_BROWSER_PATH;
```

`||=` 意味着：只要这三个变量**已经存在**，内置路径根本不参与。而 `ready()` 里对每个组件单独判断：

```js
const overridden = (native, key) => process.env[key] && process.env[key] !== native.paths[key];
```

三个变量都指向外部路径时该组件直接算 ready，连 Windows 版本断言的代码都走不到。所以：

> **Windows 10 的可用性 = 三个 HYPERFRAMES_* 变量是否都设对。**

实测覆盖后 `capture` / `media` / `export` 三项能力全部为 `true`，13 秒 1080×1920 成片正常导出。

## 配置方法

变量必须写在**真正拉起 MCP 的那个进程**的环境里。写在 setup 时的 shell 里没用——宿主从 `mcp.json` 读，而不是继承你的终端。

编辑 `~/.workbuddy/mcp.json`：

```json
{
  "mcpServers": {
    "openmotion": {
      "type": "stdio",
      "command": "C:\\Users\\<你>\\.workbuddy\\binaries\\node\\versions\\22.22.2-6\\node.exe",
      "args": ["C:\\Users\\<你>\\AppData\\Local\\openmotion\\run-mcp.mjs"],
      "env": {
        "HYPERFRAMES_FFMPEG_PATH": "D:\\ffmpeg-master-latest-win64-gpl\\bin\\ffmpeg.exe",
        "HYPERFRAMES_FFPROBE_PATH": "D:\\ffmpeg-master-latest-win64-gpl\\bin\\ffprobe.exe",
        "HYPERFRAMES_BROWSER_PATH": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
        "OPENMOTION_TELEMETRY": "0"
      }
    }
  }
}
```

必须绝对路径、必须 `.exe`、反斜杠在 JSON 里双写。三个缺一个，对应能力就掉。

改完要重启会话才生效（stdio 服务在会话启动时拉起，不会热读）。

## 组件来源与选择

| 组件 | 推荐 | 注意 |
| --- | --- | --- |
| ffmpeg / ffprobe | [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 的 `ffmpeg-release-full` | 两个必须同批下载。混版本会在 `ffprobe` 读流参数时字段缺失 |
| 浏览器 | 本机已装 Chrome | 版本需能被包内 Puppeteer 拉起。Chrome 太新偶尔报协议不兼容，退一个 major 版本通常就好 |

`ffmpeg-release-essentials` 也能用，但如果要处理 HEVC / AV1 或更多封装格式，用 full。

解压后放浅路径。`D:\ffmpeg-master-latest-win64-gpl\bin\` 这种就很好；别塞进 `C:\Users\<长用户名>\Downloads\新建文件夹 (3)\`。

## 一个必须知道的副作用

覆盖之后，`cache\native\win-x64\` 里那两个 `stage: "failed"` 的 status 文件**不会自动消失**。它们是历史记录，不影响功能，但会误导后续排查（看起来像坏的）。

可以删，也可以留着。诊断脚本认得这种情况，会报 `info` 级而不是 `error` 级：

```
· [native-browser] 内置 browser 下载失败，但已被外部路径覆盖
```

要清干净：

```powershell
node "%USERPROFILE%\.workbuddy\skills\openmotion-windows-setup\scripts\repair-openmotion.mjs" --reset-native --yes
```

## 反过来：Windows 11 也一样可以覆盖

在 Windows 11 上覆盖不是必需的，但有正当理由：

- 公司网络拦了 GitHub Releases，内置 Chromium 下不下来
- 想用系统 Chrome 复用已登录会话（不适用于渲染，但截图类操作有用）
- 内置组件损坏，不想重装整个应用

覆盖逻辑完全相同，优先级也一样。

## 判断覆盖是否真的生效

不要靠「没报错」推断。跑：

```powershell
node "%USERPROFILE%\.workbuddy\skills\openmotion-windows-setup\scripts\diagnose-openmotion.mjs"
```

看两项：三个 `tool-*` 都是 `✓ 可执行`（说明路径对且真的能跑），以及没有 `error` 级的 `native-*`。

功能级验证是导出一次：能出 MP4 且文件大小合理（13 秒竖屏 1080p 大约 2–8 MB，取决于码率和画面复杂度）。导出 0 字节或几 KB 说明编码器没跑起来。