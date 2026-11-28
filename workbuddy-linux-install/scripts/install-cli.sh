#!/usr/bin/env bash
# 让 WorkBuddy 包内自带的 CLI 可用（无需图形界面）。
#
# 背景：deb/rpm 里除了 GUI，还带一套完整的 agent CLI：
#   /opt/WorkBuddy/resources/app.asar.unpacked/cli/dist/codebuddy-lite-wb.mjs
# 但它由 Electron 的 node 运行时执行（bin/codebuddy 的 shebang 是 `#!/usr/bin/env node`，
# 而系统通常没有 node，且 dist 入口只在 asar 外的 .mjs 里），因此直接调用会报
#   env: 'node': No such file or directory
# 或
#   Cannot find module '../dist/codebuddy'
# 正确做法是用 ELECTRON_RUN_AS_NODE=1 复用包内自带的 Electron 作为 node。
#
# 用法（root）:
#   install-cli.sh [--name wb] [--serve 8899]
#
#   --name NAME    生成的命令名（默认 wb）
#   --serve PORT   同时启动 HTTP API 服务（headless 场景）
#   --user NAME    指定运行用户（默认 root；GUI 必须非 root，CLI 两者皆可）

set -euo pipefail

CLI_NAME="wb"
SERVE_PORT=""
RUN_USER="root"

while [ $# -gt 0 ]; do
    case "$1" in
        --name)  CLI_NAME=$2;  shift 2 ;;
        --serve) SERVE_PORT=$2; shift 2 ;;
        --user)  RUN_USER=$2;  shift 2 ;;
        -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 1 ;;
    esac
done

log() { printf '==> %s\n' "$*" >&2; }
die() { printf '错误: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 root 执行"
id "$RUN_USER" >/dev/null 2>&1 || die "用户不存在: $RUN_USER"

ELECTRON=/opt/WorkBuddy/workbuddy
CLI_JS=/opt/WorkBuddy/resources/app.asar.unpacked/cli/dist/codebuddy-lite-wb.mjs
[ -x "$ELECTRON" ] || die "未找到 $ELECTRON——请先安装 workbuddy 包"
[ -f "$CLI_JS" ]   || die "未找到 CLI 入口 $CLI_JS（包版本可能不同，见 SKILL.md 排障）"

log "Electron=$ELECTRON"
log "CLI 入口=$CLI_JS"

DEST="/usr/local/bin/$CLI_NAME"
if [ -e "$DEST" ] && ! grep -q 'codebuddy-lite-wb' "$DEST" 2>/dev/null; then
    cp -n "$DEST" "$DEST.bak" 2>/dev/null || true
    log "$DEST 已存在且非本脚本生成，已备份为 $DEST.bak"
fi

cat > "$DEST" <<CLI_EOF
#!/bin/bash
# WorkBuddy CLI 启动器（由 install-cli.sh 生成）
# 用包内 Electron 充当 node 运行时，无需系统安装 node。
export HOME="\${HOME:-$([ "$RUN_USER" = root ] && echo /root || getent passwd "$RUN_USER" | cut -d: -f6)}"
export ELECTRON_RUN_AS_NODE=1
exec $ELECTRON $CLI_JS "\$@"
CLI_EOF
chmod 755 "$DEST"

log "已生成 $DEST"
VERSION=$("$DEST" -V 2>/dev/null | tail -1 || true)
[ -n "$VERSION" ] || die "启动器自检失败，请手工运行 $DEST -V 查看报错"
log "CLI 可用，版本 $VERSION"

cat >&2 <<'USAGE'

常用命令：
  wb -V                          查看版本
  wb -p "帮我总结这个目录"          单次执行（非交互，适合脚本）
  wb -p "..." --output-format json  结构化输出
  wb --permission-mode auto       自动接受编辑类操作
  wb                             进入交互式 TUI（需终端）
  wb --serve --port 8899         启动 HTTP API 服务

注意：CLI 首次使用需登录，在 TUI 里输入 /login，或复用 GUI 已登录的凭据。
USAGE

if [ -n "$SERVE_PORT" ]; then
    log "启动 HTTP 服务，端口 $SERVE_PORT"
    if ss -lnt 2>/dev/null | grep -q ":$SERVE_PORT "; then
        die "端口 $SERVE_PORT 已被占用"
    fi
    LOG=/tmp/workbuddy-serve.log
    setsid nohup runuser -u "$RUN_USER" -- "$DEST" --serve \
        --host 0.0.0.0 --port "$SERVE_PORT" --auth password \
        > "$LOG" 2>&1 < /dev/null &

    # 以端口监听为准，而不是 HTTP 状态码：
    # --auth password 下 /api/v1/health 等接口会返回 403（属正常鉴权行为）。
    for i in $(seq 1 30); do
        sleep 1
        ss -lnt 2>/dev/null | grep -q ":$SERVE_PORT " && break
    done
    ss -lnt 2>/dev/null | grep -q ":$SERVE_PORT " \
        || die "服务未监听，请查看 $LOG"

    # serve 模式启动时会生成随机访问密码并打印带密码的 URL，提取出来给用户。
    # 日志带 ANSI 颜色码（如 \033[38;5;241mPassword\033[39m），需先剥离再匹配。
    PASSWORD=$(sed -e 's/\x1b\[[0-9;]*[a-zA-Z]//g' -e 's/\r$//' "$LOG" 2>/dev/null \
               | sed -n 's/^[[:space:]]*Password[[:space:]]\{1,\}\([A-Za-z0-9_-]\{8,\}\)[[:space:]]*$/\1/p' \
               | head -1)
    IP=$(hostname -I 2>/dev/null | awk '{print $1}')
    [ -n "$IP" ] || IP="<服务器IP>"

    log "服务已启动"
    printf '  地址:   http://%s:%s/\n' "$IP" "$SERVE_PORT" >&2
    if [ -n "$PASSWORD" ]; then
        printf '  密码:   %s\n' "$PASSWORD" >&2
        printf '  直达:   http://%s:%s/?password=%s\n' "$IP" "$SERVE_PORT" "$PASSWORD" >&2
        printf '  （密码按用户持久化，非每次随机；也可在日志 %s 的 Password 行查找）\n' "$LOG" >&2
    else
        printf '  密码:   见日志 %s 的 Password 行\n' "$LOG" >&2
    fi
    printf '  API 文档: /api/docs   健康检查: /api/v1/health（需鉴权，直接访问返回 403 属正常）\n' >&2
fi
