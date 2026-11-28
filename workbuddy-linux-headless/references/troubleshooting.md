# 故障排查手册（headless Linux 上跑 WorkBuddy）

按「症状 → 原因 → 修法」组织。诊断命令默认以桌面用户身份、`DISPLAY=:99` 执行。

## 1. `Missing X server or $DISPLAY`

```
ERROR:ui/ozone/platform/x11/ozone_platform_x11.cc:250] Missing X server or $DISPLAY
ERROR:ui/aura/env.cc:257] The platform failed to initialize.  Exiting.
```

原因：没有可用的 X 服务器，或 `:99` 已经死了。WorkBuddy 是 Electron 应用，纯命令行环境必然报这个。

排查：
```bash
pgrep -af "Xvf[b]"
ls -l /tmp/.X11-unix/
sudo -u <user> env DISPLAY=:99 xdotool getdisplaygeometry   # 能输出 1600 900 说明 X 活着
```

## 2. Xvfb 启动即段错误（普通用户）

```
[     1] failed to open /dev/dri/card0
(EE) Segmentation fault at address 0x8
Fatal server error: Server aborting
```

原因：Xvfb 带 GLX 时会走 glamor → 尝试打开 `/dev/dri/card0`；非 root 且不在 `video`/`render` 组时打不开，直接崩。

修法（二选一，推荐第一种）：
- 启动参数加 `-extension GLX`（禁用 GLX），Chromium 会自动走 SwiftShader 软渲染；
- 或 `usermod -aG video,render <user>`（要重新登录/重启服务生效）。注意：即使加了组，本类 ARM headless 机器上带 GLX 的 Xvfb 仍可能不稳，优先禁 GLX。

自检：`sudo -u <user> timeout 6 Xvfb :98 -screen 0 1600x900x24 -ac -extension GLX -noreset`，6 秒后没退出（退出码 124）就是正常的。

## 3. 窗口存在但全屏黑 / 应用秒退

```
ERROR:content/browser/gpu/gpu_process_host.cc:951] GPU process launch failed: error_code=1002
FATAL:content/browser/gpu/gpu_data_manager_impl_private.cc:415] GPU process isn't usable. Goodbye.
```

原因：受限的用户命名空间/VPS 安全策略让 Chromium 的 GPU 进程起不来，Electron 随即 FATAL 退出（窗口先创建过，所以 X 里还能看到窗口残留，但内容是黑的）。

修法：启动参数必须加 `--no-sandbox --disable-gpu-sandbox`。

判定是否渲染成功（最实用的验收手段）：
```bash
sudo -u <user> env DISPLAY=:99 import -window root /tmp/s.png
identify -format "%k\n" /tmp/s.png
```
- `2` 或很小 → 纯色（黑屏），没渲染；
- 几百~几千 → 正常，界面出来了。

文件大小也能辅助判断：全黑 PNG 只有 ~329 字节，正常界面 60KB+。

## 4. `Could not create server lock file: /tmp/.X99-lock`

原因：上次 X 崩溃留下 root 属主的锁文件或 socket，普通用户删不掉。

修法：让 root 在启动前清理，写进 systemd：
```ini
ExecStartPre=+/bin/sh -c 'pkill -x Xvfb || true; sleep 1; rm -f /tmp/.X99-lock /tmp/.X11-unix/X99'
```
`+` 前缀表示这条以 root 权限执行。

## 5. 服务总是失败，报 `fatal signal was delivered to the control process`

原因：`pkill -f "Xvfb :99"` 会**自匹配**——执行它的那个 shell 命令行里也含这串字符，于是把自己杀了。

修法：用精确进程名 `pkill -x Xvfb`；`pgrep -f` 同理，写成 `pgrep -f "[d]eploy.sh"` 这种方括号技巧。

## 6. 远端脚本报 `$'\r': command not found`

原因：Windows 下写出的脚本带 CRLF。上传后先 `sed -i 's/\r$//' script.sh` 再执行（`remote.py push/deploy` 已内置）。

## 7. SSH 执行中途 `RC=-1` / 无输出

原因：
- 命令末尾接了 `| tail -N`，输出被管道缓冲，长时间没有回显，链路/网关超时掐断；
- 跨境 SSH 链路（如日本 VPS）偶发丢包。

修法：
- 长任务不要靠管道回显，改成「后台跑 + 写远端日志 + 轮询日志」（`remote.py deploy` / `log`）；
- 给 paramiko 加 `transport.set_keepalive(20)`，或用 `ssh -o ServerAliveInterval=20`；
- 注意：`RC=-1` 不等于失败，务必回去查实际状态（服务是否 active、包是否装上），不要急着重跑破坏性操作。

## 8. VNC 连不上

- 端口只绑在 `127.0.0.1`，必须先建 SSH 隧道：`ssh -L 5900:127.0.0.1:5900 user@host`；第二台同时用就错开本地端口 `-L 5901:127.0.0.1:5900`。
- 非 22 端口记得 `-p <port>`（例如 2222）。
- VNC 密码只取**前 8 位**，超长部分会被忽略。
- 隧道建好后先确认服务在听：`ss -lnt | grep 5900`。

## 9. 应用能起但登录/聊天一直转圈

仓库提供 TLS 修复：`bash install.sh --fix-tls`（对应 issue #1，TLS 1.3 相关）。仅在确实出现该症状时使用。

## 10. 常用命令速查

```bash
systemctl status workbuddy-vnc
systemctl restart workbuddy-vnc
journalctl -u workbuddy-vnc -n 50 --no-pager
tail -f ~/.vnc/workbuddy.log      # 应用日志
tail -f ~/.vnc/x11vnc.log         # VNC 日志

export DISPLAY=:99
xdotool getdisplaygeometry
xwininfo -root -tree | grep -i workbuddy
```
