#!/usr/bin/env bash
# 在没有浏览器的服务器上装 Firefox，让 WorkBuddy 的 Sign in 能在虚拟桌面里弹出网页授权。
# 同时收敛掉所有会遮挡登录页的弹窗（翻译/首启/会话恢复/语音），并处理三个
# 只有 headless 环境才出现的坑：WebGL 编译失败、DoH 绕过 hosts、Google 资源挂起。
# 用法：bash install-login-browser.sh --desktop-user joe1280 [--block-google]
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive

DESKTOP_USER="${SUDO_USER:-}"
BLOCK_GOOGLE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --desktop-user) DESKTOP_USER="$2"; shift 2 ;;
    --block-google) BLOCK_GOOGLE=1; shift ;;
    *) echo "未知参数 $1"; exit 1 ;;
  esac
done
[ -n "$DESKTOP_USER" ] || { echo "需要 --desktop-user"; exit 1; }

DHOME=$(getent passwd "$DESKTOP_USER" | cut -d: -f6)
DGRP=$(id -gn "$DESKTOP_USER")
PROF="$DHOME/.mozilla/firefox/wbprofile"
log() { echo "[$(date +%H:%M:%S)] $*"; }

log "1. 安装 firefox-esr + 中文字体"
apt-get update -qq 2>&1 | tail -2 || true
apt-get install -y --no-install-recommends firefox-esr fonts-noto-cjk 2>&1 | tail -3
command -v firefox-esr >/dev/null || { echo "FAIL: firefox-esr 未装上"; exit 1; }

log "2. 设为默认浏览器（systemd 环境没有 BROWSER 变量，xdg-open 会找不到）"
update-alternatives --install /usr/bin/x-www-browser x-www-browser /usr/bin/firefox-esr 200 >/dev/null 2>&1 || true
update-alternatives --set x-www-browser /usr/bin/firefox-esr >/dev/null 2>&1 || true
mkdir -p /etc/environment.d
printf 'BROWSER=/usr/bin/firefox-esr\n' > /etc/environment.d/50-workbuddy-browser.conf

log "3. 预置 profile"
install -d -o "$DESKTOP_USER" -g "$DGRP" "$PROF"
cat > "$PROF/user.js" <<'PROFEOF'
// 无 GLX 的 Xvfb：全部走软件渲染，禁用 WebGL（否则登录页背景动画卡死）
user_pref("gfx.webrender.software", true);
user_pref("layers.acceleration.disabled", true);
user_pref("webgl.disabled", true);
user_pref("webgl.force-enabled", false);
user_pref("dom.webgpu.enabled", false);
user_pref("media.hardware-video-decoding.enabled", false);
// 首启与弹窗
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("browser.startup.page", 1);
user_pref("browser.tabs.warnOnClose", false);
// 会话恢复：kill 过进程后别弹 restore 页
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.sessionstore.max_resumed_crashes", 0);
// 遥测
user_pref("toolkit.telemetry.enabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("app.update.enabled", false);
// DoH 会让 /etc/hosts 的屏蔽失效
user_pref("network.trr.mode", 5);
PROFEOF
cat > "$DHOME/.mozilla/firefox/profiles.ini" <<'INIEOF'
[Profile0]
Name=wb
IsRelative=1
Path=wbprofile
Default=1

[General]
StartWithLastProfile=1
Version=2
INIEOF
chown -R "$DESKTOP_USER:$DGRP" "$DHOME/.mozilla"

log "4. 企业策略（user.js 关不掉翻译弹窗，必须 policies.json）"
POLICY='{
  "policies": {
    "DontCheckDefaultBrowser": true,
    "OverrideFirstRunPage": "",
    "OverridePostUpdatePage": "",
    "TranslateEnabled": false,
    "DisableFeedbackCommands": true,
    "DisableFirefoxScreenshots": true,
    "DisablePocket": true,
    "DisableTelemetry": true,
    "UserMessaging": {
      "ExtensionRecommendations": false,
      "FeatureRecommendations": false,
      "UrlbarInterventions": false,
      "SkipOnboarding": true,
      "MoreFromMozilla": false
    },
    "Preferences": {
      "browser.translations.enable": { "Value": false, "Status": "locked" },
      "browser.translations.automaticallyPopup": { "Value": false, "Status": "locked" },
      "media.webspeech.synth.enabled": { "Value": false, "Status": "locked" },
      "webgl.disabled": { "Value": true, "Status": "locked" },
      "dom.webgpu.enabled": { "Value": false, "Status": "locked" },
      "network.trr.mode": { "Value": 5, "Status": "locked" },
      "datareporting.policy.dataSubmissionEnabled": { "Value": false, "Status": "locked" },
      "toolkit.telemetry.enabled": { "Value": false, "Status": "locked" }
    }
  }
}'
# Debian 打包路径有差异，三个候选都写
for d in /usr/lib/firefox-esr/distribution /etc/firefox-esr/policies /etc/firefox/policies; do
  mkdir -p "$d"
  printf '%s\n' "$POLICY" > "$d/policies.json"
done
python3 -c "import json;json.load(open('/usr/lib/firefox-esr/distribution/policies.json'));print('   policies.json ok')"

if [ "$BLOCK_GOOGLE" = "1" ]; then
  log "5. 屏蔽国内无法访问的统计域名（否则登录页会卡在 Transferring data...）"
  for h in www.googletagmanager.com googletagmanager.com www.google-analytics.com google-analytics.com fonts.googleapis.com fonts.gstatic.com; do
    grep -qE "^127\.0\.0\.1 +$h$" /etc/hosts || echo "127.0.0.1 $h" >> /etc/hosts
  done
  grep -c googletagmanager /etc/hosts
else
  log "5. 跳过 Google 域名屏蔽（--block-google 可启用，国内网络建议开）"
fi

log "6. 收敛现状"
pkill -u "$DESKTOP_USER" -f firefox-esr 2>/dev/null || true
free -m | head -2
log "DONE  下一步：在 VNC 里点 Sign in，Firefox 会自动带完整 state 链接弹出"
