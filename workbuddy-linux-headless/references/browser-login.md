# 在 headless 服务器上完成 WorkBuddy 登录

WorkBuddy 的登录**不是账号密码框**：点 `Sign in` 后它会用系统浏览器打开
`https://www.workbuddy.cn/login?platform=workbuddy&state=...&loginSessionId=...`，
在网页里扫码/收验证码完成授权，客户端靠 `loginSessionId` 拉取凭据。

所以 headless 机器上必须解决「浏览器」和「浏览器在虚拟屏里的稳定性」两件事。

## 一、没有浏览器会怎样

点 `Sign in` 后界面停在：

> Browser didn't open automatically? Copy the login link and open it in your browser to sign in.

此时应用日志（`~/.vnc/workbuddy.log`）里已经有一条完整登录 URL：

```bash
grep -oE "https://www.workbuddy.cn/login[^ \"']+" ~/.vnc/workbuddy.log | tail -1
```

两种走法：

| 走法 | 适用 | 代价 |
|---|---|---|
| 把 URL 发给用户，用他自己的浏览器登录 | 应急、一次性 | 每次 state 过期都要重来；扫码后客户端是否自动跳转需实测 |
| **机器内装 Firefox**（推荐） | 要长期用 | 约 200MB 磁盘；低内存机器要配 swap |

## 二、装浏览器

```bash
bash scripts/install-login-browser.sh --desktop-user joe1280 --block-google
```

做四件事：装 `firefox-esr` + `fonts-noto-cjk`（不装中文字体就是一片方块）、
写 `BROWSER=/usr/bin/firefox-esr` 到 `/etc/environment.d`、
预置 profile、写 `policies.json` 关掉所有遮挡弹窗。

装完在 VNC 里点 `Sign in`，Firefox 会带着完整 `state` + `loginSessionId` 自动弹出。

## 三、四个必踩的坑

### 1. WebGL 编译失败 → 登录页卡在骨架屏

Xvfb 禁用了 GLX，Firefox 仍会尝试 WebGL：

```
WebGL context was lost
GL_EXT_shader_texture_lod unsupported
```

登录页背景动画依赖 WebGL，于是 JS 卡住、二维码永远不出来。
**必须** `webgl.disabled=true` + `dom.webgpu.enabled=false`（脚本已通过 locked 策略强制）。

### 2. DoH 绕过 `/etc/hosts`

改完 hosts 发现仍然 `Transferring data from www.googletagmanager.com...`，
因为 Firefox 默认走 DNS over HTTPS。**必须** `network.trr.mode=5`（关闭）。

### 3. 国内网络下 Google 统计脚本挂起

`www.googletagmanager.com` 的脚本长期 pending，浏览器 `load` 事件不触发，
登录框（懒加载）不渲染。`--block-google` 把相关域名指到 `127.0.0.1`，让它快速失败。

### 4. 翻译弹窗与语音条遮挡

`user.js` 对 ESR 的翻译弹窗不生效（`browser.translations.automaticallyPopup` 被覆盖），
必须写企业策略 `policies.json`：`TranslateEnabled: false` + locked 的
`browser.translations.enable=false`。Debian 打包路径有差异，三个候选目录都写一份：

```
/usr/lib/firefox-esr/distribution/policies.json
/etc/firefox-esr/policies/policies.json
/etc/firefox/policies/policies.json
```

### 5. 进程被 kill 后恢复旧标签

如果上次是 `pkill -9` 结束的，下次启动会弹 `about:sessionrestore` 盖住登录页。
除了 `resume_from_crash=false`，还要删残留：

```bash
rm -f $PROF/sessionstore.jsonlz4 $PROF/sessionstore-backups/*
```

## 四、低内存机器（≤2G）

Firefox + Electron 同屏，内存必然吃紧，表现为浏览器窗口只有 1x1、迟迟不渲染。
先加 swap（btrfs 上必须先关 COW，否则 `swapon` 报 `Invalid argument`）：

```bash
fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
chattr +C /swapfile 2>/dev/null || true   # btrfs 必须
chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

实测 1.9G 内存 + 3G swap（zram 958M + swapfile 2G）可用；
Firefox 从启动到二维码出现要 **2~3 分钟**，别当卡死处理。

## 五、VNC 里怎么点

窗口管理是 openbox，应用最大化后 Firefox 会盖在上面：

- `Alt+Tab` 切回 WorkBuddy；
- 点 `Sign in`（已点过则显示 `Retry Sign In`）；
- 用 xdotool 模拟点击时注意坐标换算：**整屏截图是 1600 宽，窗口 1440 宽**，
  换算比例要用 `1600/截图实际宽度`，不是窗口宽度。用错比例会点到空白处。

```bash
W=$(sudo -u joe1280 env DISPLAY=:99 xdotool search --name "WorkBuddy" | tail -1)
sudo -u joe1280 env DISPLAY=:99 xdotool windowactivate $W
sudo -u joe1280 env DISPLAY=:99 xdotool mousemove <x> <y> click 1
```
