# 排障参考：Linux 上的 WorkBuddy

本文按「症状 → 原因 → 处理」组织。所有条目均来自真实安装过程的实测结果。

## 一、启动类

### `Running as root without --no-sandbox is not supported`

现象：以 root 运行 `/opt/WorkBuddy/workbuddy`，立即 FATAL 退出。

原因：Electron 内置的 Chromium 沙箱禁止 root 运行（上游 chromium 的安全策略，非 WorkBuddy 特有）。

处理（按优先级）：
1. **换普通用户运行**（推荐）。这是唯一"干净"的方案；拉起的进程树、文件权限、后续升级都不会出问题。
2. 临时绕过：`workbuddy --no-sandbox`。仅用于调试，官方不建议，且部分功能（如沙箱隔离）会失效。

注意：`chrome-sandbox` 已由 postinst 设为 `4755 root:root`，在普通用户下运行**不需要** `--no-sandbox`，沙箱可正常工作。

### `Missing X server or $DISPLAY` / `The platform failed to initialize`

现象：非 root 用户运行，但 SSH 会话里直接敲命令。

原因：Electron 是 GUI 应用，必须有 X 服务；SSH 纯命令行会话没有 `DISPLAY`。

处理：从已有的图形会话启动，或自行起一个虚拟显示。
```bash
# 方式 A：复用 VNC 桌面（推荐，可交互）
export DISPLAY=:1
export XAUTHORITY=/home/<user>/.Xauthority
/opt/WorkBuddy/workbuddy --disable-dev-shm-usage --password-store=basic &

# 方式 B：纯 headless 场景用 Xvfb，再配 VNC 观看
apt-get install -y xvfb x11vnc
Xvfb :2 -screen 0 1920x1080x24 &
DISPLAY=:2 /opt/WorkBuddy/workbuddy --disable-dev-shm-usage --password-store=basic &
x11vnc -display :2 -forever -nopw -listen 0.0.0.0 -rfbport 5902
```
不要尝试 `xvfb-run workbuddy`——它会随命令结束杀掉整个进程树，窗口瞬间消失。

### 进程起来了但看不到窗口

排查顺序：
```bash
# 1. 有没有渲染进程（没有说明窗口未创建成功）
pgrep -u <user> -af 'type=renderer'

# 2. X 上有没有窗口
DISPLAY=:1 XAUTHORITY=/home/<user>/.Xauthority xwininfo -root -tree | grep -i workbuddy

# 3. 截图看实际画面
DISPLAY=:1 XAUTHORITY=/home/<user>/.Xauthority import -window root /tmp/s.png
```
窗口存在但画面空白 → 大概率是 `startupWMClass` 相关的窗口管理器问题，多等 10-20 秒；仍空白则查看 `~/.workbuddy/app` 下的日志。

## 二、依赖类

### 缺少 `libsecret` / 卡在 `password-store`

现象：启动后卡住或报 keyring 相关错误；系统未装 `gnome-keyring`。

处理：启动参数加 `--password-store=basic`，让 Electron 用明文存储代替系统钥匙串。VNC / 服务器环境这是标准做法。

副作用：登录态以明文存在 `~/.config/WorkBuddy/` 下。多用户共享机器时应自行评估。

### Debian 13 依赖包名变化

Debian 13 (trixie) 完成了 64 位时间迁移，部分库改名带 `t64` 后缀。实测本包的依赖在 trixie 上可正常解析，无需手工干预；仅额外拉入 `libayatana-appindicator3-1`（托盘图标库，属 Recommends）。

如果 `apt-get install ./xxx.deb` 报依赖不满足，先看是不是库名变了：
```bash
apt-get install -s ./workbuddy.deb    # 先模拟，不实际安装
```
模拟能过再正式装。**务必先 `-s` 模拟**，避免把系统装到一半。

### `/dev/shm` 太小

容器或小内存 VPS 上 `/dev/shm` 可能只有 64MB，Electron 渲染进程会崩。

处理：加 `--disable-dev-shm-usage`（本次安装一直带着这个参数，属稳妥做法）。
```bash
df -h /dev/shm   # 小于 256M 就应该加
```

## 三、登录类

### 登录页打不开 / 登录后不回跳

登录流程：应用调起**系统浏览器**打开 `workbuddy.cn/login?...`，扫码/验证码后通过自定义协议 `workbuddy://` 回跳应用。

检查两件事：
```bash
# 1. 协议处理器是否注册（应由 postinst 完成）
xdg-mime query default x-scheme-handler/workbuddy
# 期望输出：workbuddy.desktop

# 2. 有没有可用的浏览器
which firefox chromium google-chrome
```
若协议未注册：
```bash
update-desktop-database /usr/share/applications
```
若服务器没装浏览器，登录会无反应——`apt-get install -y chromium` 即可。

回跳后浏览器标签页不会自动关闭，属正常现象，手动关掉即可，不影响应用。

### 登录后 CLI 仍提示未认证

GUI 与 CLI 的凭据分开存储。CLI 需单独登录：
```bash
wb                              # 进 TUI 后输入 /login
# 或
wb -p "test"                    # 会提示 Authentication required
```

### serve 模式访问接口返回 403

`--serve --auth password`（默认）会开启鉴权，`/api/v1/health` 等接口在未带凭据时返回 **403 属正常**，不代表服务没起来。

判断服务是否就绪要看**端口监听**，不要看 HTTP 状态码：
```bash
ss -lnt | grep :8899
```

访问密码在启动日志里（按用户持久化，不是每次随机）：
```bash
grep -a Password /tmp/workbuddy-serve.log
```
注意日志带 ANSI 颜色码，原样 `grep` 能匹配到 `Password` 字样，但提取值时要先剥掉颜色码：
```bash
sed -e 's/\x1b\[[0-9;]*[a-zA-Z]//g' /tmp/workbuddy-serve.log | grep '^ *Password'
```
浏览器访问带密码的完整 URL（日志里 Web UI 那行，含 `?password=`）即可直接进入，不必手工输入。

`--auth none` 会关闭鉴权，等价于把「任意本地进程可执行命令、读写文件」的权限暴露出去。仅限完全可信的内网环境，公网服务器**不要**这样开。

## 四、包获取类

### 官网下载页没有 Linux 入口

用官方更新接口取真实地址，无需第三方镜像：
```bash
curl -s "https://copilot.tencent.com/v2/update?platform=workbuddy-linux-arm64-deb"
```

完整的平台标识矩阵（`<arch>` ∈ `x64`/`arm64`，`<pkg>` ∈ `deb`/`rpm`）：

| platform 参数 | 说明 |
|---|---|
| `workbuddy-linux-x64-deb` | x86_64 + Debian/Ubuntu |
| `workbuddy-linux-arm64-deb` | ARM64 + Debian/Ubuntu |
| `workbuddy-linux-x64-rpm` | x86_64 + RHEL/SUSE |
| `workbuddy-linux-arm64-rpm` | ARM64 + RHEL/SUSE |

返回 JSON 含 `productVersion`、`url`、`sha256hash`。**`sha256hash` 必须校验**——安装包约 400MB，下载中断导致的静默损坏很容易被忽略。
```bash
curl -fsSL "$(curl -s '...platform=workbuddy-linux-arm64-deb' | python3 -c 'import json,sys;print(json.load(sys.stdin)["url"])')" -o wb.deb
sha256sum wb.deb   # 与接口返回的 sha256hash 比对
```

注意：不带架构后缀的 `workbuddy-linux` 会返回 `invalid platform` 错误，别用。

### 安装后想确认版本

```bash
dpkg-query -W -f='${Version}' workbuddy     # Debian 系
rpm -q --qf '%{VERSION}\n' workbuddy        # RPM 系
```

**版本号有两套格式，别用字符串相等去比较：**

| 来源 | 示例 |
|---|---|
| 包管理器记录 | `5.11.6` |
| 官方更新接口 `productVersion` | `5.11.6.44396970` |

接口返回的是「版本 + 构建号」，包管理器只记前段。直接 `[ "$cur" = "$avail" ]` 判断会永远判定「需要升级」，导致每次跑都重复下载 400MB。正确做法是前缀匹配：

```bash
case "$avail" in "$cur".*) echo "已是最新" ;; esac
```

另外，应用自身也会定期请求 `https://www.workbuddy.cn/v2/update?platform=workbuddy-linux-arm64-deb&version=...`，无更新时返回 **HTTP 204**——这条日志也印证了 platform 参数的确切命名规则，与本文档的矩阵一致。

## 五、自动启动

### systemd 服务方式不可行

WorkBuddy 是 GUI 应用，绑在 `graphical-session` 上，不要写 `multi-user.target` 的 systemd 服务——没有 X 就起不来。

正确做法是用 XDG autostart，由桌面会话拉起：
```
~/.config/autostart/workbuddy.desktop
```
这在 XFCE / GNOME / KDE 上都生效，且天然继承会话的 `DISPLAY`、`DBUS_SESSION_BUS_ADDRESS`、`XDG_RUNTIME_DIR`。

### VNC 重启后应用没起来

检查 VNC 服务本身是否随系统启动：
```bash
systemctl status vncserver@1
systemctl is-enabled vncserver@1     # 应为 enabled
```
VNC 起来但应用没起 → 看 autostart 文件是否在**运行 VNC 的那个用户**的家目录下（常见错误：装在了 root 家目录）。

## 六、资源占用

实测参考（Debian 13 / 1 核 / 5.8G 内存 / ARM64）：

| 项目 | 数值 |
|---|---|
| 安装后磁盘占用 | 约 1.9 GB |
| 安装包大小 | 约 400 MB |
| 常驻内存 | 空载 400-700 MB |
| 进程数 | 7-10 个（Electron 多进程架构）|
| 首次启动到窗口出现 | 30-60 秒（1 核机器）|

1 核 CPU 可以跑，但首次启动明显慢，界面操作有延迟。建议 2 核以上。
内存低于 2G 不建议——Electron + 渲染进程容易 OOM。

进程数速查（用于判断启动是否成功）：

```bash
pgrep -u <user> -c -f 'WorkBuddy/workbuddy'   # 总数 8 左右为正常
pgrep -u <user> -c -f 'type=renderer'         # 渲染进程 5 左右为正常
```

渲染进程数为 0 说明窗口没创建成功，此时截图必然是空桌面——不必再查界面，直接看日志。
