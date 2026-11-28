#!/bin/sh
# 播放故障取证脚本，在「跑容器的宿主机」上执行。
#
#   sh triage.sh [容器名] [端口] [音箱IP]
#   sh triage.sh meow-music 2233 192.168.2.226
#
# 对应 SKILL.md 第 2~7 步，一次把证据收齐。只读，不改任何东西。

C=${1:-meow-music}
P=${2:-2233}
DEV=${3:-}
BASE="http://127.0.0.1:$P"

urlenc() { printf '%s' "$1" | od -An -tx1 | tr -d ' \n' | sed 's/../%&/g'; }
hdr() { printf '\n\033[1m== %s ==\033[0m\n' "$1"; }

hdr "0 容器状态 / 重启 / OOM"
docker inspect "$C" --format 'Restarts={{.RestartCount}} OOM={{.State.OOMKilled}} StartedAt={{.State.StartedAt}} Image={{.Config.Image}}' 2>&1
docker ps --format '{{.Names}}\t{{.Status}}' | head -8

hdr "1 设备绑定"
docker logs "$C" --tail 300 2>&1 | grep -E 'Loaded .* devices from file' | tail -2
docker logs "$C" --tail 300 2>&1 | grep -iE 'esp32/verify|未绑定|unauthorized' | tail -5

hdr "2 播放时间线（最近 15 分钟）"
docker logs "$C" --timestamps --since 15m 2>&1 \
  | grep -E 'stream_pcm|/cache/music|full-body|Cache miss|取链|超时|timeout' | tail -30

hdr "3 缓存规模"
docker exec "$C" sh -c 'ls /app/files/cache/music 2>/dev/null | wc -l; du -sm /app/files/cache/music 2>/dev/null' 2>&1

hdr "4 最新 3 首缓存的音频参数"
docker exec "$C" sh -c '
for d in $(ls -t /app/files/cache/music 2>/dev/null | head -3); do
  echo "--- $d  $(stat -c %s /app/files/cache/music/$d/music.mp3 2>/dev/null) bytes"
  ffprobe -v error -show_entries format=duration,bit_rate:stream=codec_name,sample_rate,channels \
    -of default=nw=1 /app/files/cache/music/$d/music.mp3 2>&1 | tr "\n" " "
  echo
done' 2>&1

hdr "5 响应形态（关键：应为 200 + Content-Length）"
DIR=$(docker exec "$C" sh -c 'ls /app/files/cache/music 2>/dev/null | head -1' 2>/dev/null)
if [ -z "$DIR" ]; then
  echo "  无缓存歌曲，先播一首再重跑"
else
  U="$BASE/cache/music/$(urlenc "$DIR")/music.mp3"
  echo "  $U"
  curl -s -o /dev/null -D - --max-time 20 -H 'Range: bytes=0-' "$U" 2>/dev/null | head -6
  echo "  -- 浏览器式 Range（应为 206，可忽略）"
  curl -s -o /dev/null -D - --max-time 20 -H 'Range: bytes=100000-' -H 'User-Agent: Mozilla/5.0' "$U" 2>/dev/null | head -3
fi

hdr "6 转码进程与预热"
docker exec "$C" sh -c 'ps -eo pid,pcpu,etime,comm,args 2>/dev/null | grep ffmpeg | grep -v grep' 2>&1 | head -5
docker logs "$C" --since 30m 2>&1 | grep -E 'Prewarm' | tail -5

hdr "7 主机负载"
uptime; cat /proc/loadavg; free -m | head -3
docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} MEM={{.MemUsage}}' 2>&1 | head -8
docker inspect "$C" --format 'PLAYLIST_SONGS_MAX/预热相关环境: {{range .Config.Env}}{{println .}}{{end}}' 2>&1 \
  | grep -E 'PLAYLIST_SONGS_MAX|PREWARM' | head -4

if [ -n "$DEV" ]; then
  hdr "8 链路（$DEV）"
  ping -c 20 -i 0.2 "$DEV" 2>&1 | tail -3
  cat /proc/net/wireless 2>/dev/null | tail -2
  ip -br addr 2>/dev/null | head -4
fi

echo
echo "判读方法见 SKILL.md 第 2 步的表格：没有请求 / 有请求无缓存 / 200 vs 206 分别指向不同根因。"
