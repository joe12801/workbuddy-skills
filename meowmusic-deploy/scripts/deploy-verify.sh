#!/bin/sh
# 部署后的四项校验，在「运行容器的宿主机」上执行。
#
#   sh deploy-verify.sh [容器名] [端口]
#   sh deploy-verify.sh meow-music 2233
#
# 任一项失败退出码为 1。全部通过代表：服务活着、设备绑定表加载了、
# 搜索链路通、缓存音频按 200 整包返回（206 会让 ESP32 播一半就停）。

C=${1:-meow-music}
P=${2:-2233}
BASE="http://127.0.0.1:$P"
FAIL=0

ok()   { printf '  [ok]   %s\n' "$1"; }
bad()  { printf '  [FAIL] %s\n' "$1"; FAIL=1; }

# 把任意字节目分号编码，用于中文歌曲目录名走 URL
urlenc() { printf '%s' "$1" | od -An -tx1 | tr -d ' \n' | sed 's/../%&/g'; }

echo "== 1/4 服务存活 ($BASE/healthz)"
CODE=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$BASE/healthz" 2>/dev/null)
[ "$CODE" = "200" ] && ok "healthz 200" || bad "healthz 返回 ${CODE:-超时}"

echo "== 2/4 设备绑定表已加载"
N=$(docker logs "$C" --tail 200 2>&1 | grep -c 'Loaded .* devices from file')
if [ "$N" -ge 1 ]; then
  docker logs "$C" --tail 200 2>&1 | grep 'Loaded .* devices from file' | tail -1 | sed 's/^/  /'
  ok "devices.json 已加载（否则音箱会判未绑定）"
else
  bad "日志里没有 'Loaded N devices from file'：检查 data/devices.json 是否为文件且已挂载"
fi

echo "== 3/4 搜索链路"
SRC=$(curl -s --max-time 45 "$BASE/api/search?query=%E6%99%B4%E5%A4%A9&limit=10" 2>/dev/null \
      | grep -o '"source":"[a-z]*"' | sort -u | tr '\n' ' ')
if [ -n "$SRC" ]; then ok "返回源: $SRC" ; else bad "搜索无结果（检查音源连通性）" ; fi

echo "== 4/4 缓存音频响应形态"
DIR=$(docker exec "$C" sh -c 'ls /app/files/cache/music 2>/dev/null | head -1' 2>/dev/null)
if [ -z "$DIR" ]; then
  echo "  [skip] 还没有缓存歌曲，先播一首再重跑本项"
else
  U="$BASE/cache/music/$(urlenc "$DIR")/music.mp3"
  HDR=$(curl -s -o /dev/null -D - --max-time 20 -H 'Range: bytes=0-' "$U" 2>/dev/null)
  LINE=$(printf '%s' "$HDR" | head -1 | tr -d '\r')
  LEN=$(printf '%s' "$HDR" | grep -i '^content-length:' | tr -dc '0-9')
  case "$LINE" in
    *" 200"*)
      [ -n "$LEN" ] && ok "200 + Content-Length=$LEN ($DIR)" \
                    || bad "200 但缺 Content-Length（设备按长度读完才停）" ;;
    *" 206"*)
      bad "返回 206 分段：ESP32 会在分段间隙判定下载结束，播几秒就停（$DIR）" ;;
    *)
      bad "响应异常: ${LINE:-无响应}" ;;
  esac
fi

echo
[ "$FAIL" -eq 0 ] && echo "==== 全部通过 ====" || echo "==== 有项目未通过，见上方 FAIL ===="
exit "$FAIL"
