#!/usr/bin/env bash
# WorkBuddy for Linux 一键远程桌面安装脚本（headless Debian/Ubuntu，x64/arm64）
#
# 做的事：官方 deb 安装 → Xvfb 虚拟屏 → openbox → 启动 WorkBuddy → x11vnc 暴露到 127.0.0.1:5900
# 用法：
#   sudo bash install-workbuddy-headless.sh                        # 桌面用户默认取 sudo 调用者
#   sudo bash install-workbuddy-headless.sh --desktop-user joe1280 --vnc-pass ab870361
#   sudo bash install-workbuddy-headless.sh --skip-install         # 只配远程桌面，不重装 WorkBuddy
#
# 参数：
#   --desktop-user <u>  运行 WorkBuddy 的普通用户（默认 $SUDO_USER）
#   --vnc-pass <p>      VNC 密码，只有前 8 位有效（默认随机生成 8 位）
#   --geometry <WxH>    虚拟屏分辨率（默认 1600x900）
#   --port <n>          x11vnc 端口（默认 5900，只绑 127.0.0.1）
#   --skip-install      跳过 WorkBuddy 本体安装
set -euo pipefail

DESKTOP_USER="${SUDO_USER:-}"
VNC_PASS=""
GEOMETRY="1600x900x24"
VNC_PORT=5900
DISPLAY_NUM=99
SKIP_INSTALL=0

while [ $# -gt 0 ]; do
  case "$1" in
    --desktop-user) DESKTOP_USER="${2:?}"; shift 2 ;;
    --vnc-pass)     VNC_PASS="${2:?}"; shift 2 ;;
    --geometry)     GEOMETRY="${2:?}"; shift 2 ;;
    --port)         VNC_PORT="${2:?}"; shift 2 ;;
    --skip-install) SKIP_INSTALL=1; shift ;;
    -h|--help)      sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "未知参数: $1" >&2; exit 2 ;;
  esac
done

log()  { printf '\n=== %s ===\n' "$*"; }
die()  { printf '\n[错误] %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 root / sudo 运行"
[ -n "$DESKTOP_USER" ] || die "请指定 --desktop-user <用户名>（运行 WorkBuddy 的普通用户）"
id "$DESKTOP_USER" >/dev/null 2>&1 || die "用户 $DESKTOP_USER 不存在"
[ -n "$VNC_PASS" ] || VNC_PASS="$(head -c 6 /dev/urandom | base64 | tr -dc 'a-zA-Z0-9' | head -c 8)"
VNC_PASS="${VNC_PASS:0:8}"
# Xvfb 的 -screen 必须带色深（WxHxD），只给 1600x900 会报 Invalid screen configuration
case "$GEOMETRY" in
  *x*x*) ;;
  *x*) GEOMETRY="${GEOMETRY}x24" ;;
  *)   die "--geometry 格式应为 WxH 或 WxHxD，例如 1600x900 或 1600x900x24" ;;
esac
DUSER_HOME=$(getent passwd "$DESKTOP_USER" | cut -d: -f6)
DUSER_GRP=$(id -gn "$DESKTOP_USER")

export DEBIAN_FRONTEND=noninteractive

log "0. 环境检查"
uname -m
command -v apt-get >/dev/null || die "本脚本只支持 apt 系发行版（Debian/Ubuntu）"
[ -e /usr/share/xsessions ] && echo "检测到已有桌面环境，本方案仍可用（不影响）" || echo "无桌面环境，按 headless 方案配置"

log "1. 安装依赖"
apt-get update -y
apt-get install -y --no-install-recommends \
  curl ca-certificates xvfb x11vnc openbox xterm x11-utils dbus-x11 imagemagick

if [ "$SKIP_INSTALL" -eq 0 ]; then
  log "2. 安装 WorkBuddy 本体（官方 CDN 的 deb）"
  if dpkg -s workbuddy >/dev/null 2>&1; then
    echo "已安装：$(dpkg-query -W -f='${Version}' workbuddy)，跳过（如需升级加 --force 用 install.sh）"
  else
    tmp=$(mktemp -d)
    if ! curl -fsSL --retry 3 --connect-timeout 15 --max-time 120 \
        https://raw.githubusercontent.com/ziyue67/workbuddy-linux/main/install.sh \
        -o "$tmp/install.sh"; then
      echo "GitHub 直连失败，改用镜像"
      curl -fsSL --retry 3 --connect-timeout 15 --max-time 120 \
        https://ghproxy.net/https://raw.githubusercontent.com/ziyue67/workbuddy-linux/main/install.sh \
        -o "$tmp/install.sh" || die "install.sh 下载失败"
    fi
    bash "$tmp/install.sh" --recommends --rm
    rm -rf "$tmp"
  fi
else
  log "2. 跳过 WorkBuddy 安装（--skip-install）"
fi
command -v workbuddy >/dev/null || die "workbuddy 命令不存在，安装失败"

log "3. 桌面用户与权限"
# WorkBuddy 需要能写自己的 home（有些 NAS/VPS 创建用户时不建 home）
install -d -o "$DESKTOP_USER" -g "$DUSER_GRP" -m 755 "$DUSER_HOME"
install -d -o "$DESKTOP_USER" -g "$DUSER_GRP" -m 700 "$DUSER_HOME/.vnc"
# 加入 video/render，避免后续启用 GLX 时访问 /dev/dri 失败
usermod -aG video,render "$DESKTOP_USER" || true
sudo -u "$DESKTOP_USER" x11vnc -storepasswd "$VNC_PASS" "$DUSER_HOME/.vnc/passwd"
chown "$DESKTOP_USER:$DUSER_GRP" "$DUSER_HOME/.vnc/passwd"
chmod 600 "$DUSER_HOME/.vnc/passwd"

log "4. 启动脚本"
cat > /usr/local/bin/workbuddy-vnc.sh <<EOS
#!/usr/bin/env bash
# 由 install-workbuddy-headless.sh 生成，勿手改（改参数请重跑安装脚本）
export DISPLAY=:$DISPLAY_NUM
export HOME=$DUSER_HOME
cd "\$HOME" || exit 1

pkill -x openbox 2>/dev/null || true
sleep 1

# 关键：必须 -extension GLX
# 原因：headless 机上 glamor 会尝试打开 /dev/dri/card0，普通用户打不开即段错误
Xvfb :$DISPLAY_NUM -screen 0 $GEOMETRY -ac -extension GLX +extension RANDR -noreset &
sleep 3

if command -v dbus-launch >/dev/null 2>&1; then
  eval "\$(dbus-launch --sh-syntax)" || true
fi

openbox > "\$HOME/.vnc/openbox.log" 2>&1 &
sleep 2

# 关键：必须 --no-sandbox
# 原因：受限的用户命名空间会让 GPU 进程启动失败（error_code=1002），Electron 直接 FATAL 退出（表现为黑屏/秒退）
nohup /usr/bin/workbuddy --no-sandbox --disable-gpu-sandbox > "\$HOME/.vnc/workbuddy.log" 2>&1 &
sleep 1

exec x11vnc -display :$DISPLAY_NUM -localhost -forever -shared -rfbport $VNC_PORT \\
  -rfbauth "\$HOME/.vnc/passwd" -o "\$HOME/.vnc/x11vnc.log" -noxdamage -quiet -nowf
EOS
chmod 755 /usr/local/bin/workbuddy-vnc.sh

log "5. systemd 服务"
systemctl stop workbuddy-vnc.service 2>/dev/null || true
cat > /etc/systemd/system/workbuddy-vnc.service <<EOS
[Unit]
Description=WorkBuddy virtual desktop (Xvfb :$DISPLAY_NUM + openbox + x11vnc on 127.0.0.1:$VNC_PORT)
After=network.target

[Service]
Type=simple
User=$DESKTOP_USER
Environment=HOME=$DUSER_HOME
Environment=DISPLAY=:$DISPLAY_NUM
# 以 root 清掉上次残留的 X 锁/socket（可能是 root 属主，普通用户删不掉）
ExecStartPre=+/bin/sh -c 'pkill -x Xvfb || true; sleep 1; rm -f /tmp/.X${DISPLAY_NUM}-lock /tmp/.X11-unix/X${DISPLAY_NUM}'
ExecStart=/usr/local/bin/workbuddy-vnc.sh
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOS

systemctl daemon-reload
systemctl enable workbuddy-vnc.service >/dev/null
systemctl restart workbuddy-vnc.service

log "6. 验证"
# 先等 x11vnc 把端口挂上（Xvfb 要 3 秒、openbox 2 秒，重启后立刻查必然查不到）
LISTENING=0
for i in $(seq 1 10); do
  sleep 5
  LISTENING=$(ss -lnt 2>/dev/null | grep -c ":$VNC_PORT" || true)
  [ "${LISTENING:-0}" -gt 0 ] && break
done
systemctl is-active workbuddy-vnc.service || die "服务未启动，查看 journalctl -u workbuddy-vnc -n 50"
# 注意：不要用 `ss | grep -q`，pipefail 下 grep 提前退出会让 ss 吃 SIGPIPE，误判成"未监听"
[ "${LISTENING:-0}" -gt 0 ] || die "x11vnc 未监听 $VNC_PORT（看 journalctl -u workbuddy-vnc -n 50，常见是残留进程或 X 起不来）"

# WorkBuddy 首次启动很慢（低配 NAS/ARM 上可能 60~90 秒），必须轮询等它渲染出来，
# 不能用固定 sleep 30 就判定失败。阈值取 100：黑屏=1~2 色，加载中几十色，登录页约 2380 色。
CHECK=/tmp/workbuddy-check.png
RENDERED=0
for i in $(seq 1 12); do
  sleep 10
  if sudo -u "$DESKTOP_USER" env HOME="$DUSER_HOME" DISPLAY=":$DISPLAY_NUM" \
       import -window root "$CHECK" 2>/dev/null; then
    COLORS=$(identify -format "%k" "$CHECK" 2>/dev/null || echo 0)
    echo "  ${i}0s：截屏颜色数 $COLORS"
    if [ "${COLORS:-0}" -gt 100 ]; then RENDERED=1; break; fi
  else
    echo "  ${i}0s：X 服务器还取不到画面"
  fi
done

if [ "$RENDERED" -eq 1 ]; then
  echo "界面已渲染（颜色数 ${COLORS}），截图：$CHECK"
else
  echo "警告：120 秒内界面仍未完整渲染（最后颜色数 ${COLORS:-0}），检查 $DUSER_HOME/.vnc/workbuddy.log"
fi

echo
echo "==================== 安装完成 ===================="
echo "WorkBuddy 版本：$(dpkg-query -W -f='${Version}' workbuddy 2>/dev/null)"
echo "虚拟屏：:$DISPLAY_NUM  ${GEOMETRY}   （VNC 仅监听 127.0.0.1:$VNC_PORT）"
echo "VNC 密码：$VNC_PASS"
echo
echo "在本地建立 SSH 隧道后连接："
echo "  ssh -p <SSH端口> -L ${VNC_PORT}:127.0.0.1:${VNC_PORT} ${DESKTOP_USER}@<服务器地址>"
echo "  然后用 VNC 客户端连 127.0.0.1:${VNC_PORT}"
echo
echo "服务管理：systemctl status|restart workbuddy-vnc"
echo "应用日志：$DUSER_HOME/.vnc/workbuddy.log"
echo "================================================="
