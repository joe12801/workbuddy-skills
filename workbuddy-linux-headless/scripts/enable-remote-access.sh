#!/usr/bin/env bash
# 让远程桌面可以从 tailnet / 浏览器直接访问，不用 SSH 隧道。
#   1) x11vnc 改听 Tailscale 地址（没有 Tailscale 则退回 127.0.0.1）+ -noipv6
#   2) 可选装 noVNC（浏览器直接开，免装 VNC 客户端）
# 用法：
#   bash enable-remote-access.sh --desktop-user joe1280 [--novnc] [--port 6080]
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

DESKTOP_USER="${SUDO_USER:-}"
VNC_PORT=5900
NOVNC_PORT=6080
WITH_NOVNC=0

while [ $# -gt 0 ]; do
  case "$1" in
    --desktop-user) DESKTOP_USER="$2"; shift 2 ;;
    --novnc)        WITH_NOVNC=1; shift ;;
    --port)         NOVNC_PORT="$2"; shift 2 ;;
    *) echo "未知参数 $1"; exit 1 ;;
  esac
done
[ -n "$DESKTOP_USER" ] || { echo "需要 --desktop-user"; exit 1; }

SVC=/usr/local/bin/workbuddy-vnc.sh
log() { echo "[$(date +%H:%M:%S)] $*"; }
[ -f "$SVC" ] || { echo "找不到 $SVC，先跑 install-workbuddy-headless.sh"; exit 1; }

TSIP=$(ip -4 addr show tailscale0 2>/dev/null | awk '/inet /{print $2}' | cut -d/ -f1 || true)
BIND="${TSIP:-127.0.0.1}"
log "1. Tailscale IP = ${TSIP:-none}，x11vnc 将监听 $BIND:$VNC_PORT"

# --- 改写 exec x11vnc 行：只做一次，幂等 ---
if grep -q 'TSIP=' "$SVC"; then
  log "   已改写过，跳过"
else
  python3 - "$SVC" <<'PY'
import sys, re
p = sys.argv[1]
s = open(p).read()
m = re.search(r'^exec x11vnc .*$', s, re.M)
assert m, "没找到 exec x11vnc 那一行"
new = '''# 优先只监听 Tailscale 地址（同 tailnet 设备可直连），没有则退回回环
TSIP=$(ip -4 addr show tailscale0 2>/dev/null | awk '/inet /{print $2}' | cut -d/ -f1)
if [ -n "$TSIP" ]; then LISTEN_OPT="-listen $TSIP"; echo "x11vnc 监听 $TSIP:5900"; else LISTEN_OPT="-localhost"; echo "x11vnc 仅监听 127.0.0.1:5900"; fi
exec x11vnc -display :99 $LISTEN_OPT -forever -shared -rfbport 5900 -noipv6 \\'''
s = s[:m.start()] + new + s[m.end():]
open(p, 'w').write(s)
print("   patched exec line")
PY
fi

# --- 可选：noVNC ---
if [ "$WITH_NOVNC" = "1" ]; then
  log "2. 安装 novnc + websockify"
  apt-get install -y --no-install-recommends novnc websockify 2>&1 | tail -3
  cat > /etc/systemd/system/novnc.service <<SVCEOF
[Unit]
Description=noVNC web console for WorkBuddy virtual desktop
After=workbuddy-vnc.service

[Service]
ExecStart=/usr/bin/websockify --web=/usr/share/novnc ${BIND}:${NOVNC_PORT} ${BIND}:${VNC_PORT}
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
SVCEOF
  systemctl daemon-reload
  systemctl enable novnc.service >/dev/null 2>&1 || true
  systemctl restart novnc.service
else
  log "2. 跳过 noVNC（加 --novnc 可启用）"
fi

log "3. 重启虚拟桌面"
systemctl daemon-reload
systemctl restart workbuddy-vnc

log "4. 等端口"
for _ in $(seq 1 25); do
  sleep 3
  ss -lnt 2>/dev/null | grep -q ":${VNC_PORT}" && break
done
ss -lnt 2>/dev/null | grep -E ":${VNC_PORT}|:${NOVNC_PORT}" || echo "  端口未监听，看 journalctl -u workbuddy-vnc -n 50"

log "5. 访问方式"
echo "  VNC 客户端: $BIND:$VNC_PORT"
[ "$WITH_NOVNC" = "1" ] && echo "  浏览器:     http://$BIND:$NOVNC_PORT/vnc.html"
echo "  VNC 密码:   安装时 --vnc-pass 传的那个值的前 8 位"
log DONE
