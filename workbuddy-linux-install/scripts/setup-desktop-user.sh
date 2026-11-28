#!/usr/bin/env bash
# 为普通用户配置 WorkBuddy 桌面版的运行环境（自启、菜单项、启动器）。
#
# 背景：WorkBuddy 是 Electron 应用，有两类硬性限制——
#   1. 拒绝以 root 身份运行（Running as root without --no-sandbox is not supported）
#   2. 必须有图形会话（否则 Missing X server or $DISPLAY）
# 因此 root 直跑必然失败，必须由普通用户在 X / VNC 会话里启动。
#
# 用法（root 执行）:
#   setup-desktop-user.sh <用户名> [--display :1]
#
# 作用:
#   - 校验用户、图形会话与 X 授权
#   - 写 ~/.config/autostart/workbuddy.desktop 实现登录自启
#   - 修正 /usr/share/applications/workbuddy.desktop 的 Exec 参数
#   - 生成 /usr/local/bin/wb-workbuddy 以当前会话环境启动 GUI
#   - 可选 --launch 立即启动一次并截图验证

set -euo pipefail

TARGET_USER=""
DISPLAY_NUM=""
DO_LAUNCH=0

for arg in "$@"; do
    case "$arg" in
        --display)  ;; # 由下一轮取值
        --launch)   DO_LAUNCH=1 ;;
        -h|--help)  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        :*)         DISPLAY_NUM=$arg ;;
        -*)         echo "未知参数: $arg" >&2; exit 1 ;;
        *)          TARGET_USER=$arg ;;
    esac
done
# 支持 --display :1 形式
prev=""
for arg in "$@"; do
    if [ "$prev" = "--display" ]; then DISPLAY_NUM=$arg; fi
    prev=$arg
done

log()  { printf '==> %s\n' "$*" >&2; }
die()  { printf '错误: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 root 执行本脚本"
[ -n "$TARGET_USER" ] || die "缺少用户名。用法: $0 <用户名> [--display :1]"
id "$TARGET_USER" >/dev/null 2>&1 || die "用户不存在: $TARGET_USER"
[ "$TARGET_USER" != "root" ] || die "目标用户不能是 root——WorkBuddy 拒绝以 root 运行"

HOME_DIR=$(getent passwd "$TARGET_USER" | cut -d: -f6)
[ -d "$HOME_DIR" ] || die "用户家目录不存在: $HOME_DIR"

# ---------- 定位图形会话 ----------

detect_display() {
    # 优先选该用户名下正在运行的 Xvfb / XtigerVNC / Xorg
    local d
    for d in $(ls /tmp/.X11-unix/ 2>/dev/null | sed 's/^X/:/' | sort -t: -k2 -n); do
        if [ -f "/tmp/.X${d#:}-lock" ] && \
           ps -eo user,args 2>/dev/null | grep -q "^$TARGET_USER .*[XV].*${d#:}"; then
            printf '%s' "$d"; return 0
        fi
    done
    for d in $(ls /tmp/.X11-unix/ 2>/dev/null | sed 's/^X/:/' | sort -t: -k2 -n); do
        printf '%s' "$d"; return 0
    done
    return 1
}

if [ -z "$DISPLAY_NUM" ]; then
    DISPLAY_NUM=$(detect_display || true)
fi
[ -n "$DISPLAY_NUM" ] || die "未检测到图形会话。请先启动 VNC / X：
    vncserver -interface 0.0.0.0 -localhost no -geometry 1920x1080 -depth 24 :1
  或用 --display :1 显式指定。"

XAUTH="$HOME_DIR/.Xauthority"
[ -f "$XAUTH" ] || die "缺少 $XAUTH（图形会话未初始化或从未登录过桌面）"

log "目标用户=$TARGET_USER 家目录=$HOME_DIR 显示=$DISPLAY_NUM"

# 截图与窗口前置需要这些工具，缺失时补装（仅 --launch 需要）
if [ "$DO_LAUNCH" -eq 1 ]; then
    MISSING=""
    command -v import  >/dev/null 2>&1 || MISSING="$MISSING imagemagick"
    command -v xdotool >/dev/null 2>&1 || MISSING="$MISSING xdotool"
    if [ -n "$MISSING" ]; then
        log "补装验证工具:$MISSING"
        command -v apt-get >/dev/null 2>&1 && apt-get install -y -qq $MISSING >/dev/null 2>&1 || true
    fi
fi

# 复用运行中的桌面会话环境，保证 dbus / XDG_RUNTIME_DIR 正确
SESSION_PID=$(pgrep -u "$TARGET_USER" -f 'xfce4-session|gnome-session|startplasma|lxsession' | head -1 || true)
DBUS_ADDR=""
LANG_ENV="zh_CN.UTF-8"
if [ -n "$SESSION_PID" ]; then
    DBUS_ADDR=$(tr '\0' '\n' < "/proc/$SESSION_PID/environ" 2>/dev/null \
                | sed -n 's/^DBUS_SESSION_BUS_ADDRESS=//p' || true)
    LANG_ENV=$(tr '\0' '\n' < "/proc/$SESSION_PID/environ" 2>/dev/null \
               | sed -n 's/^LANG=//p' || true)
    [ -n "$LANG_ENV" ] || LANG_ENV="zh_CN.UTF-8"
    log "检测到桌面会话 pid=$SESSION_PID"
else
    log "未检测到桌面会话进程，dbus 将由应用自行拉起"
fi

XDG_RT="/run/user/$(id -u "$TARGET_USER")"
WBU_FLAGS="--disable-dev-shm-usage --password-store=basic"

# ---------- 1. 登录自启 ----------

AUTOSTART_DIR="$HOME_DIR/.config/autostart"
mkdir -p "$AUTOSTART_DIR"
cat > "$AUTOSTART_DIR/workbuddy.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=WorkBuddy
Comment=WorkBuddy AI 工作台
Exec=/opt/WorkBuddy/workbuddy $WBU_FLAGS
Terminal=false
X-GNOME-Autostart-enabled=true
StartupNotify=false
DESKTOP
log "已写入自启项 $AUTOSTART_DIR/workbuddy.desktop"

# ---------- 2. 修正系统菜单项 ----------

MENU=/usr/share/applications/workbuddy.desktop
if [ -f "$MENU" ]; then
    if ! grep -q 'password-store=basic' "$MENU"; then
        cp -n "$MENU" "$MENU.bak"
        sed -i "s|^Exec=.*|Exec=/opt/WorkBuddy/workbuddy $WBU_FLAGS %U|" "$MENU"
        log "已修正菜单启动参数（原文件备份为 $MENU.bak）"
    else
        log "菜单项已含所需参数，跳过"
    fi
    command -v update-desktop-database >/dev/null 2>&1 \
        && update-desktop-database /usr/share/applications 2>/dev/null || true
fi

# ---------- 3. 生成启动器 ----------

LAUNCHER=/usr/local/bin/wb-workbuddy
cat > "$LAUNCHER" <<LAUNCHER_EOF
#!/bin/bash
# 以目标用户的桌面会话环境启动 WorkBuddy GUI。
# 由 setup-desktop-user.sh 生成，可手工调整 DISPLAY。
set -e
USER_NAME="$TARGET_USER"
U_HOME="$HOME_DIR"
export DISPLAY="\${DISPLAY:-$DISPLAY_NUM}"
export XAUTHORITY="\$U_HOME/.Xauthority"
export HOME="\$U_HOME"
export USER="\$USER_NAME"
export LANG="$LANG_ENV"
export XDG_RUNTIME_DIR="$XDG_RT"
DBUS_ADDR="$DBUS_ADDR"
if [ -n "\$DBUS_ADDR" ]; then export DBUS_SESSION_BUS_ADDRESS="\$DBUS_ADDR"; fi

if [ "\$(id -un)" = "\$USER_NAME" ]; then
    exec /opt/WorkBuddy/workbuddy $WBU_FLAGS "\$@"
else
    exec runuser -u "\$USER_NAME" -- env \\
        DISPLAY="\$DISPLAY" XAUTHORITY="\$XAUTHORITY" HOME="\$U_HOME" \\
        USER="\$USER_NAME" LANG="\$LANG" XDG_RUNTIME_DIR="$XDG_RT" \\
        \${DBUS_ADDR:+DBUS_SESSION_BUS_ADDRESS="\$DBUS_ADDR"} \\
        /opt/WorkBuddy/workbuddy $WBU_FLAGS "\$@"
fi
LAUNCHER_EOF
chmod 755 "$LAUNCHER"
log "已生成启动器 $LAUNCHER（可在任何会话直接运行）"

chown -R "$TARGET_USER:$TARGET_USER" "$AUTOSTART_DIR" 2>/dev/null || true
chmod 644 "$AUTOSTART_DIR/workbuddy.desktop"
[ -f "$XAUTH" ] && chown "$TARGET_USER:$TARGET_USER" "$XAUTH" 2>/dev/null || true

# ---------- 4. 可选：立即启动 ----------

if [ "$DO_LAUNCH" -eq 1 ]; then
    log "启动 WorkBuddy 并等待窗口出现"
    setsid nohup "$LAUNCHER" > "$HOME_DIR/workbuddy-launch.log" 2>&1 < /dev/null &

    READY=0
    for i in $(seq 1 30); do
        sleep 2
        if pgrep -u "$TARGET_USER" -f 'type=renderer' >/dev/null 2>&1; then
            READY=1
            log "渲染进程已就绪（等待 $((i*2)) 秒）"
            break
        fi
    done
    [ "$READY" -eq 1 ] || log "警告：$((30*2)) 秒内未见渲染进程，可能启动失败，请查看 $HOME_DIR/workbuddy-launch.log"

    # 多等一会让首屏绘制完成，否则截到的是空白或旧画面
    sleep 8

    # 把 WorkBuddy 窗口提到最前，避免截图被其他窗口（如文件管理器）遮挡
    WID=$(runuser -u "$TARGET_USER" -- env DISPLAY="$DISPLAY_NUM" XAUTHORITY="$XAUTH" \
          xdotool search --onlyvisible --class 'WorkBuddy' 2>/dev/null | tail -1 || true)
    if [ -n "$WID" ]; then
        runuser -u "$TARGET_USER" -- env DISPLAY="$DISPLAY_NUM" XAUTHORITY="$XAUTH" \
            bash -c "xdotool windowactivate '$WID' 2>/dev/null; xdotool windowraise '$WID' 2>/dev/null" || true
        sleep 3
        log "已将 WorkBuddy 窗口置前 (wid=$WID)"
    else
        log "警告：未找到 WorkBuddy 窗口，截图可能不含应用界面"
    fi

    runuser -u "$TARGET_USER" -- env DISPLAY="$DISPLAY_NUM" XAUTHORITY="$XAUTH" \
        import -window root /tmp/workbuddy-verify.png 2>/dev/null \
        && log "截图已保存 /tmp/workbuddy-verify.png（请人工确认界面是否正常）" \
        || log "截图失败（需 imagemagick，且 DISPLAY/XAUTHORITY 正确）"

    PROC=$(pgrep -u "$TARGET_USER" -c -f 'WorkBuddy/workbuddy' 2>/dev/null || echo 0)
    REND=$(pgrep -u "$TARGET_USER" -c -f 'type=renderer' 2>/dev/null || echo 0)
    echo "  进程总数: $PROC（稳定后在 6-10 之间）"
    echo "  渲染进程: $REND（稳定后在 4-6，为 0 表示窗口未创建）"
    echo "  注：刚启动瞬间子进程还在拉起，进程数会偏小，隔几秒再查更准。"
fi

cat >&2 <<'DONE'

配置完成。验证要点：
  1) 进程数应在 6-10 之间（Electron 主进程 + zygote + 渲染 + daemon）
  2) VNC 里应能看到 WorkBuddy 主界面；首次启动会调起浏览器做手机号登录
  3) 重启后无需手动操作，登录桌面即自动打开
DONE
