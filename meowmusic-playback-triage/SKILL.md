---
name: meowmusic-playback-triage
description: 定位 ESP32 音箱的播放故障——无声、一卡一卡、播一会就停、首曲播错、歌单只播前几首、换服务器后不工作。按固定证据链排查：设备绑定、有没有音频请求、缓存命中、响应是 200 还是 206、转码进程 CPU、主机资源、WiFi 链路，每类日志特征对应一个根因，并附 8 个真实案例。用户说「播不出来」「没声音」「播放卡」时先跑它，再决定是否改代码。
agent_created: true
---

# 播放故障排查（ESP32 音箱）

## 何时使用
- "播不出来" / "没声音" / "一卡一卡" / "播一会就停"
- "播第一首不是那首" / "歌单只播了前几首"
- 服务端刚更新过、或音箱刚换过服务器

**先取证，别先改代码。** 上一轮的真实教训：先怀疑歌单排序、再怀疑 UA 判定，两轮都错，最后真相是预热转码把 CPU 吃满 + 缓存响应从 200 变成了 206。按下面的顺序取证，一次就能定位。

## 0 先缩小范围（三个问题，30 秒）

| 问 | 含义 |
|---|---|
| 单曲能播吗？歌单呢？ | 单曲正常 + 歌单异常 → 看第 8 步条数 / 分批拉取；两者都异常 → 公共链路 |
| 是"从来没有声音"还是"有声音但断断续续"？ | 前者偏请求/取链，后者偏 CPU/网络/响应形态 |
| 服务端或固件最近改过什么？ | 有任何改动都先对齐时间线（容器启动时间 vs 故障起始时间） |

## 1 设备绑定与鉴权

```bash
docker logs meow-music --tail 200 | grep -E 'Loaded .* devices|esp32/verify|未绑定|unauthorized'
curl -s -H 'X-Device-Token: <token>' http://127.0.0.1:2233/api/esp32/verify
```

`Loaded 0 devices` 或 verify 不返回 `success:true` → 设备被判未绑定，后面全部无从谈起（换服务器后最常见）。

## 2 有没有音频请求（最关键的一步）

```bash
docker logs meow-music --timestamps --since 15m 2>&1 \
  | grep -E 'stream_pcm|/cache/music|full-body|Cache miss|取链' | tail -40
```

| 日志证据 | 结论 | 下一步 |
|---|---|---|
| **完全没有** `stream_pcm` / `/cache` 请求 | 设备根本没在播：绑定失败、还连着旧服务器、或网络不通 | 第 1 步 + 抓设备串口看请求地址 |
| 有 `stream_pcm`，无 `/cache/music` | 取链失败（音源全挂）或转码超时 | 第 3 步 |
| 有 `/cache/music` 但 `full-body` 的字节数 < 文件大小 | 发送中途断开 | 第 5/6 步 |
| `full-body 200: N/N` 完整 | 服务端发送没问题，问题在后续消费 | 第 5/6/7 步 |

这一条能把"服务端问题"和"设备/网络问题"直接切开，省掉大部分瞎猜。

## 3 缓存命中与文件完整性

```bash
ls /app/files/cache/music | wc -l                       # 容器内
du -sm /app/files/cache/music
docker exec meow-music ffprobe -v error \
  -show_entries format=duration,bit_rate:stream=codec_name,sample_rate,channels \
  -of default=nw=1 "/app/files/cache/music/<歌手-歌名>/music.mp3"
```

正常值：`mp3 / 24000Hz / 1ch / ≈32kbps`，时长与歌曲长度吻合（缓存 455MB / 461 首 ≈ 1MB/首）。时长异常短（几秒）说明转码被中断，删掉该目录重播。

## 4 响应形态：200 还是 206（核心判据）

```bash
curl -s -o /dev/null -D - --max-time 20 -H 'Range: bytes=0-' \
  "http://127.0.0.1:2233/cache/music/<urlencoded-歌手-歌名>/music.mp3" | head -6
```

- **200 + `Content-Length` + 整包** → 正确。固件按长度读完才停。
- **206 Partial Content** → 故障。固件 `DownloadAudioStream()` 里 `Read()==0` 就认为下载结束，206 分段间隙会让它提前收尾：表现"播几秒停一下、又续上"，即"一卡一卡"。
- 分流规则在 `music_cache.go` 的 `wantsMidStreamRange()`：只有 **start > 0** 的 Range（浏览器拖进度条）才走 206；`bytes=0-`、`bytes=-N`、无 Range 一律 200 整包。若这里被改回 `http.ServeContent` 直通，故障立刻复现。
- **不要用 UA 判断设备**。同一设备 200ms 内两次请求可能带不同 UA，按 UA 分流会时好时坏。

## 5 转码与 CPU 抢占

```bash
docker exec meow-music sh -c 'ps -eo pid,pcpu,etime,comm,args | grep ffmpeg | grep -v grep'
docker logs meow-music --since 30m | grep -E 'Prewarm|开始转码|耗时'
```

判据：ffmpeg 持续 90%+ CPU、`[Prewarm]` 一首接一首不停 → 发送协程被调度饿死，ESP32 接收缓冲抽干 → 卡顿。**这与"歌已经缓存过"不矛盾**：卡的不是取链，是发送。

应有的防护（缺一条就会复发）：`nice -n 19` 包装、`-threads 1`、`audioBusy()` 播放中让路、启动预热延迟 10 分钟、预热每首间隔 3 秒。

## 6 主机资源

```bash
uptime; cat /proc/loadavg; free -m; docker stats --no-stream
```

4 核 N1 上 load 2.6、free 只剩几十 MB 时，任何实时发送都会抖。注意宿主机上的其他重负载（如 NVR 三路 rtsp→aac 转码，实测吃 0.65 核）不属于本服务，但一样抢 CPU。

## 7 链路

```bash
ping -c 30 -i 0.2 <音箱IP> ; ip -br addr ; cat /proc/net/wireless
```

音箱走 WiFi 时看信号与丢包；NAS 用 `wlan0` 而非有线（`end0` DOWN）时，链路本身也会造成"一卡一卡"。

## 8 歌单条数与拉取方式

- 服务端 `PLAYLIST_SONGS_MAX` 默认 150。超过会让 ESP32 一次性解析整包 JSON 时内存不足，症状是 **歌单能拉到但零音频请求**（198 首 ≈9KB 时必现，150 首稳定）。
- 固件 v1.6.6 起 `load_playlist_songs` 按 50 首分页拉取，服务端 `/api/user/playlist/songs` 支持 `offset/limit` 并返回 `{total,offset,limit,songs}`。分页后 198 首可完整播放，上限只在"单页太大"时才起作用。

## 9 播错歌 / 歌名不符

GDStudio 等源在同名缺失时会"同歌手择优"，把《長城》给成《灰色轨迹》。修复靠 `songTitleMatches()` 校验 + 清掉错误缓存目录 `cache/music/<歌手>-<歌名>/`。排查时对比缓存时长与目标歌曲时长即可确认（296s vs 325s）。

## 10 输出结论的格式

定位后按这个结构回复，别只给"已修复"：

1. **证据**：哪条日志/哪个响应头/哪个进程
2. **根因**：一句话，指明是代码、配置还是资源
3. **改动**：文件 + 提交号（若改了代码）
4. **验证**：修复前后同一命令的对比输出
5. **遗留**：仍然存在的风险（如内存紧张、其他重负载）

## 参考
- `references/known-issues.md` — 已发生过的故障库（症状 → 根因 → 修复提交）
- `scripts/triage.sh` — 在目标机一次采集第 2~7 步的证据
- `scripts/rsh.py` — 远程执行
