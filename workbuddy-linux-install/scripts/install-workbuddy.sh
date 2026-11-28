#!/usr/bin/env bash
# 在 Linux 上安装腾讯 WorkBuddy 官方构建（deb / rpm）。
#
# 官网下载页不列 Linux 入口，但官方更新接口会返回最新的真实下载地址：
#   https://copilot.tencent.com/v2/update?platform=workbuddy-linux-<arch>-<pkg>
#
# 用法:
#   install-workbuddy.sh              # 自动识别架构与包管理器，安装最新版
#   install-workbuddy.sh --check      # 只查询最新版本信息
#   install-workbuddy.sh --table      # 列出四个通道的最新版本
#   install-workbuddy.sh --url-only   # 只打印下载地址
#   install-workbuddy.sh --dry-run    # 下载并校验，但不安装
#
# 选项:
#   --arch x64|arm64      覆盖架构自动识别
#   --pkg deb|rpm         覆盖包类型自动识别
#   --dir DIR             下载目录（默认 /tmp/workbuddy-install）
#   --force               已安装同版本时也重新安装
#   --rm                  安装成功后删除安装包

set -euo pipefail

readonly API_BASE="${WORKBUDDY_API_BASE:-https://copilot.tencent.com/v2/update}"
DOWNLOAD_DIR="${WORKBUDDY_DIR:-/tmp/workbuddy-install}"
MODE="install"
ARCH=""
PKG=""
KEEP=1
FORCE=0

if [ -t 2 ]; then
    C_B=$'\033[1;34m'; C_Y=$'\033[1;33m'; C_R=$'\033[1;31m'; C_0=$'\033[0m'
else
    C_B=""; C_Y=""; C_R=""; C_0=""
fi
log()  { printf '%s==>%s %s\n' "$C_B" "$C_0" "$*" >&2; }
warn() { printf '%s警告:%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%s错误:%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

usage() {
    sed -n '2,27p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        --check)    MODE="check";   shift ;;
        --table)    MODE="table";   shift ;;
        --url-only) MODE="url-only"; shift ;;
        --dry-run)  MODE="dry-run"; shift ;;
        --arch)     [ $# -ge 2 ] || die "--arch 需要参数"; ARCH=$2; shift 2 ;;
        --pkg)      [ $# -ge 2 ] || die "--pkg 需要参数";  PKG=$2;  shift 2 ;;
        --dir)      [ $# -ge 2 ] || die "--dir 需要参数";  DOWNLOAD_DIR=$2; shift 2 ;;
        --force)    FORCE=1; shift ;;
        --rm)       KEEP=0;  shift ;;
        -h|--help)  usage ;;
        *) die "未知参数: $1（用 --help 查看用法）" ;;
    esac
done

[ -z "$ARCH" ] || case "$ARCH" in x64|arm64) ;; *) die "--arch 只能是 x64 或 arm64" ;; esac
[ -z "$PKG" ]  || case "$PKG"  in deb|rpm)   ;; *) die "--pkg 只能是 deb 或 rpm" ;; esac

detect_arch() {
    case "$(uname -m)" in
        x86_64|amd64)  printf 'x64' ;;
        aarch64|arm64) printf 'arm64' ;;
        *) die "不支持的架构 $(uname -m)：官方只构建了 x64 与 arm64" ;;
    esac
}

detect_pkg() {
    if   command -v apt-get >/dev/null 2>&1; then printf 'deb'
    elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1 \
                                      || command -v zypper >/dev/null 2>&1; then printf 'rpm'
    else die "无法识别包管理器，请用 --pkg deb 或 --pkg rpm 指定"
    fi
}

json_get() {
    # json_get <json> <key>
    local json=$1 key=$2
    if command -v python3 >/dev/null 2>&1; then
        printf '%s' "$json" | python3 -c \
            'import json,sys;print(json.load(sys.stdin).get(sys.argv[1]) or "")' "$key"
    elif command -v jq >/dev/null 2>&1; then
        printf '%s' "$json" | jq -r --arg k "$key" '.[$k] // empty'
    else
        printf '%s' "$json" | tr ',' '\n' \
            | grep -o "\"$key\"[[:space:]]*:[[:space:]]*\"[^\"]*\"" | head -n1 \
            | sed 's/.*:[[:space:]]*"//; s/"$//'
    fi
}

fetch_meta() {
    # fetch_meta <platform>
    local platform=$1 out
    out=$(curl -fsSL --connect-timeout 20 --max-time 60 \
              "$API_BASE?platform=$platform" 2>/dev/null) \
        || die "查询更新接口失败: $API_BASE?platform=$platform"
    case "$out" in
        *'"url"'*) printf '%s' "$out" ;;
        *) die "接口未返回下载地址（平台标识可能不对）: $out" ;;
    esac
}

installed_version() {
    local v=""
    if command -v dpkg-query >/dev/null 2>&1; then
        v=$(dpkg-query -W -f='${Version}' workbuddy 2>/dev/null || true)
    elif command -v rpm >/dev/null 2>&1; then
        v=$(rpm -q --qf '%{VERSION}' workbuddy 2>/dev/null || true)
    fi
    case "$v" in *"not installed"*|*"未安装"*|*"no packages"*) v="" ;; esac
    printf '%s' "$v"
}

is_up_to_date() {
    # is_up_to_date <已安装版本> <接口返回版本>
    # 接口给的是 5.11.6.44396970，而包管理器记录的是 5.11.6，
    # 二者是"前缀包含"关系，不能直接字符串相等比较。
    local cur=$1 avail=$2
    [ -n "$cur" ] || return 1
    [ "$cur" = "$avail" ] && return 0
    case "$avail" in "$cur".*) return 0 ;; esac
    return 1
}

need_root() {
    [ "$(id -u)" -eq 0 ] && return 0
    command -v sudo >/dev/null 2>&1 || die "安装需要 root 权限，请用 root 运行或先装 sudo"
    SUDO=(sudo)
}
SUDO=()

# ---------- 查询模式 ----------

cmd_table() {
    local a p
    printf '%-8s %-6s %-24s %s\n' 架构 包类型 版本 下载地址
    for a in x64 arm64; do
        for p in deb rpm; do
            local meta ver url
            meta=$(fetch_meta "workbuddy-linux-$a-$p" 2>/dev/null || true)
            if [ -z "$meta" ]; then
                printf '%-8s %-6s %-24s %s\n' "$a" "$p" "-" "(无)"
                continue
            fi
            ver=$(json_get "$meta" productVersion)
            url=$(json_get "$meta" url)
            printf '%-8s %-6s %-24s %s\n' "$a" "$p" "$ver" "$url"
        done
    done
}

[ -n "$ARCH" ] || ARCH=$(detect_arch)
[ -n "$PKG" ]  || PKG=$(detect_pkg)
PLATFORM="workbuddy-linux-$ARCH-$PKG"

[ "$MODE" = table ] && { cmd_table; exit 0; }

log "架构=$ARCH 包类型=$PKG 平台标识=$PLATFORM"
META=$(fetch_meta "$PLATFORM")
VERSION=$(json_get "$META" productVersion)
URL=$(json_get "$META" url)
SHA=$(json_get "$META" sha256hash)

[ -n "$VERSION" ] && [ -n "$URL" ] || die "接口响应缺少 version/url: $META"

case "$MODE" in
    url-only) printf '%s\n' "$URL"; exit 0 ;;
    check)
        printf '版本:   %s\n地址:   %s\nSHA256: %s\n' "$VERSION" "$URL" "${SHA:-（未提供）}"
        exit 0 ;;
esac

# ---------- 下载与校验 ----------

CURRENT=$(installed_version)
if is_up_to_date "$CURRENT" "$VERSION" && [ "$FORCE" -eq 0 ]; then
    log "已安装 $CURRENT，即为最新版。如需重装请加 --force"
    exit 0
fi
[ -z "$CURRENT" ] || log "当前版本 $CURRENT → 目标版本 $VERSION"

mkdir -p "$DOWNLOAD_DIR"
FILE="$DOWNLOAD_DIR/$(basename "$URL")"

if [ -f "$FILE" ] && [ -n "$SHA" ]; then
    if printf '%s  %s\n' "$SHA" "$FILE" | sha256sum -c --status - 2>/dev/null; then
        log "复用已下载且校验通过的安装包"
    else
        rm -f "$FILE"
    fi
fi

if [ ! -f "$FILE" ]; then
    log "下载 $FILE"
    curl -fL --retry 3 --retry-delay 2 --connect-timeout 20 \
         -o "$FILE.part" "$URL" 2>/dev/null \
        || die "下载失败: $URL"
    mv -f "$FILE.part" "$FILE"
fi

SIZE=$(du -h "$FILE" | cut -f1)
log "安装包大小 $SIZE"

if [ -n "$SHA" ]; then
    log "校验 SHA256"
    printf '%s  %s\n' "$SHA" "$FILE" | sha256sum -c --status - \
        || die "SHA256 不匹配，安装包可能损坏或被篡改，已中止"
    log "校验通过"
else
    warn "接口未提供 SHA256，跳过完整性校验"
fi

[ "$MODE" = dry-run ] && { log "--dry-run：已完成下载与校验，未安装"; exit 0; }

# ---------- 安装 ----------

need_root
log "开始安装（耗时取决于磁盘与 CPU，约 1-3 分钟）"
export DEBIAN_FRONTEND=noninteractive

case "$PKG" in
    deb)
        "${SUDO[@]}" apt-get update -qq || warn "apt-get update 失败，继续尝试安装"
        "${SUDO[@]}" apt-get install -y "$FILE"
        ;;
    rpm)
        if command -v dnf >/dev/null 2>&1; then
            "${SUDO[@]}" dnf install -y "$FILE"
        elif command -v zypper >/dev/null 2>&1; then
            "${SUDO[@]}" zypper --non-interactive install --allow-unsigned-rpm "$FILE"
        else
            "${SUDO[@]}" yum install -y "$FILE"
        fi
        ;;
esac

# ---------- 验证 ----------

NEW=$(installed_version)
[ -n "$NEW" ] || die "安装命令返回成功，但未检测到 workbuddy 包，请检查上方输出"
[ -x /opt/WorkBuddy/workbuddy ] || die "缺少主程序 /opt/WorkBuddy/workbuddy"
log "安装成功：workbuddy $NEW"
printf '  主程序: /opt/WorkBuddy/workbuddy\n  快捷方式: /usr/bin/workbuddy -> %s\n' \
    "$(readlink -f /usr/bin/workbuddy 2>/dev/null || echo /opt/WorkBuddy/workbuddy)"

if [ "$KEEP" -eq 0 ]; then
    rm -f "$FILE"
    log "已删除安装包 $FILE"
else
    log "安装包保留在 $FILE（加 --rm 可自动删除）"
fi

cat >&2 <<'NEXT'

下一步（桌面 / VNC 场景必需）：
  WorkBuddy 是 Electron 应用，不能以 root 运行，必须有图形会话。
  用 setup-desktop-user.sh <普通用户名> 配置自启与菜单项，详见 SKILL.md。
NEXT
