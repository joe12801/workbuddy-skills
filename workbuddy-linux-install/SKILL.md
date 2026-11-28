---
name: workbuddy-linux-install
display_name: "Linux 服务器装 WorkBuddy（已有远程桌面）"
description: 在已有图形会话（VNC/远程桌面/XFCE/GNOME）的 Linux 服务器上，从官方源安装并配置腾讯 WorkBuddy 中国版桌面端，装完能长期稳定自启。当用户说「给服务器装 WorkBuddy」「Linux 上装 workbuddy」「官网下载页没有 Linux 版」，或遇到 Running as root without --no-sandbox is not supported、Missing X server or $DISPLAY、VNC 里看不到窗口、每次重启都要手动开、想用包内 CLI 时使用。机器完全没有桌面需先用 Xvfb 搭虚拟屏的，用 workbuddy-linux-headless，不要用本技能。
description_en: "Install and configure Tencent WorkBuddy desktop (China edition) on a Linux server that already has a graphical session (VNC / remote desktop / XFCE / GNOME), including stable autostart. Use when asked to install WorkBuddy on a Linux server, when the official download page has no Linux entry, or when hitting 'Running as root without --no-sandbox is not supported', 'Missing X server or $DISPLAY', no visible window over VNC, needing to launch manually after every reboot, or reusing the bundled CLI. For machines with no desktop at all (pure SSH, NAS) that need an Xvfb virtual screen first, use workbuddy-linux-headless instead."
license: Complete terms in LICENSE.txt
allowed-tools:
disable: false
agent_created: true
---

# Linux 上安装 WorkBuddy

在**已有图形会话**的 Linux 服务器（典型是 VNC + XFCE 的云主机）上，从官方源安装腾讯 WorkBuddy 中国版，并配好能长期稳定运行的启动方式。

## 快速开始

三步走完，全程约 15 分钟（下载 400MB 占主要时间）：

```bash
# 1. 装官方包（自动识别架构/PMS、取地址、校验 SHA256、安装、验证）
bash scripts/install-workbuddy.sh

# 2. 配普通用户的桌面启动与开机自启（<用户名> 换成真实账号）
bash scripts/setup-desktop-user.sh <用户名> --display :1 --launch

# 3. VNC 里点 Sign in 完成登录（手机验证码 → workbuddy:// 回跳）
```

先确认机器条件满足再动手，见下节「前提判断」。若机器压根没有桌面，改用 `workbuddy-linux-headless` 技能。

## 与 workbuddy-linux-headless 的分工

两个技能都装 WorkBuddy，但解决的不是同一个问题，**先判断机器有没有桌面**：

| 机器状态 | 用哪个 | 为什么 |
|---|---|---|
| 已有 VNC/远程桌面 + 桌面环境（XFCE 等） | **本技能** | 复用现成会话，配 autostart 即可，不必再搭 Xvfb |
| 完全没有桌面（纯 SSH 服务器、NAS） | `workbuddy-linux-headless` | 需要 Xvfb + x11vnc + systemd 才能造出可看的界面 |

`ls /tmp/.X11-unix/` 有 `X0`/`X1` 且 `pgrep xfce4-session` 有输出 → 本技能。
目录为空、`/usr/share/xsessions` 也为空 → headless 技能。

两者都在已有桌面但硬要套 Xvfb，会多开一套 X、多占几百 MB，且登录态与自启都更绕。

## 前提判断

动手前先确认三件事，任何一个不满足都要先解决：

```bash
# 1. 图形会话：WorkBuddy 是 Electron 应用，纯 SSH 无头环境跑不起 GUI
ls /tmp/.X11-unix/ ; pgrep -a 'vncserver|Xvfb|Xorg' 

# 2. 是否有可用的普通用户：root 无法运行 Electron
awk -F: '$3>=1000 && $3<65000 {print $1}' /etc/passwd

# 3. 资源：低于 2G 内存不建议
free -h ; nproc ; df -h /
```

无图形会话时只有两条路：装 VNC/Xvfb（见 `references/troubleshooting.md` 的 Xvfb 一节），或放弃 GUI 改用包内 CLI（`scripts/install-cli.sh`）。**不要**在纯 SSH 里反复尝试启动 GUI，那必然失败。

## 安装流程

### 第 1 步：安装官方包

```bash
bash scripts/install-workbuddy.sh
```

脚本自动完成架构/PMS 识别、从官方更新接口取地址、SHA256 校验、安装、验证。常用变体：

```bash
bash scripts/install-workbuddy.sh --check      # 只看最新版本，不装
bash scripts/install-workbuddy.sh --dry-run    # 下载校验但不安装
bash scripts/install-workbuddy.sh --arch arm64 --pkg deb   # 强制指定通道
```

安装前想先确认依赖能解析，用 `apt-get install -s <deb>` 模拟，不要直接装上再回滚。

### 第 2 步：以普通用户配置桌面启动

```bash
bash scripts/setup-desktop-user.sh <用户名> --display :1 --launch
```

做四件事：写 XDG 自启项、修正菜单项启动参数、生成带完整会话环境的启动器 `/usr/local/bin/wb-workbuddy`、可选立即启动并截图验证。

`--launch` 末尾会输出进程数，**6-10 之间为正常**（Electron 主进程 + zygote + 渲染 + daemon）。为 0 或 1-2 说明启动失败，查看 `~/workbuddy-launch.log`。

### 第 3 步：完成登录

首次启动会自动调起系统浏览器打开登录页，手机验证码登录后通过 `workbuddy://` 协议回跳。

服务器没装浏览器时登录会无动作，先装：`apt-get install -y chromium`。

回跳后浏览器标签不会自动关闭，手动关掉即可。验证协议注册正常：
```bash
xdg-mime query default x-scheme-handler/workbuddy   # 应输出 workbuddy.desktop
```

### 第 4 步（可选）：配置纯命令行用法

无 GUI 或需要脚本化调用时：

```bash
bash scripts/install-cli.sh --name wb            # 生成 wb 命令
bash scripts/install-cli.sh --serve 8899         # 附带启动 HTTP API 服务
```

生成后 `wb -p "任务描述"` 单次执行、`wb` 进交互 TUI、`wb --serve` 起 API 服务。CLI 凭据与 GUI 独立，需单独 `/login`。

`--serve` 会输出带密码的直达 URL，密码按用户持久化，日志里也能查到。注意 `/api/v1/health` 在默认鉴权下返回 403 是正常现象，判断服务就绪要看端口监听而不是 HTTP 状态码。

## 关键约束

这几条是硬性的，违反任何一条都会失败：

| 约束 | 原因 | 应对 |
|---|---|---|
| 不能用 root 运行 GUI | Chromium 沙箱安全策略 | 用普通用户；`--no-sandbox` 仅调试 |
| 必须有 DISPLAY | Electron 是 GUI 应用 | 从 VNC/桌面会话启动，或起 Xvfb |
| 需要 `--password-store=basic` | 服务器通常无 gnome-keyring | 已写进自启项和菜单项，无需手工加 |
| 建议 `--disable-dev-shm-usage` | 小内存机器 `/dev/shm` 可能仅 64MB | 同上 |
| 不要用 systemd 常驻 GUI | 服务没有 X，且不随会话走 | 用 XDG autostart |

另有一个易错的判断逻辑：**版本号不能直接字符串比较**。包管理器记 `5.11.6`，官方接口返回 `5.11.6.44396970`，直接用相等判断会永远认为「需要升级」并重复下载 400MB。脚本里已用前缀匹配处理。

## 验证清单

```bash
dpkg-query -W -f='${Version}' workbuddy                    # 版本
pgrep -u <user> -c -f 'WorkBuddy/workbuddy'                # 进程数 6-10
ls ~<user>/.config/autostart/workbuddy.desktop              # 自启项存在
DISPLAY=:1 XAUTHORITY=~<user>/.Xauthority \
  import -window root /tmp/verify.png                      # 截图确认界面
```

截图这一步别省——进程数正常但界面空白是常见情况，只有看图才能确认真的可用。

## 排障

遇到报错先查 `references/troubleshooting.md`，按「症状 → 原因 → 处理」组织，覆盖：

- `Running as root without --no-sandbox` / `Missing X server or $DISPLAY`
- 进程在但窗口不可见、画面空白
- 依赖不满足、Debian 13 的 t64 库改名、`/dev/shm` 过小
- 登录页打不开、登录后不回跳、CLI 与 GUI 凭据不同步
- 官网无 Linux 入口时如何取官方包（平台标识矩阵）
- 自启失效的常见原因
- 资源占用实测参考值

## 资源

```
scripts/
  install-workbuddy.sh    从官方接口下载、校验、安装（支持 --check/--dry-run/--table）
  setup-desktop-user.sh   为非 root 用户配置自启、菜单项、会话启动器
  install-cli.sh          生成无图形界面的 CLI 启动器，可选起 HTTP API 服务
references/
  troubleshooting.md      按症状组织的排障手册
```
