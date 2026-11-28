# 已发生的故障库

按症状查。每条都给了「证据 → 根因 → 修复」，可直接照抄判断。

## 1 歌单能拉到但完全没有声音（198 首）

- **证据**：日志有 `playlist/songs` 返回 198 条，之后**零** `stream_pcm` / `/cache` 请求。
- **根因**：ESP32 一次性解析整包 JSON 数组，≈9KB 时内存不足；解析失败但 HTTP 已 200，上层表现得像"拉到了"。
- **修复**：`PLAYLIST_SONGS_MAX` 默认 150（A/B 实测 60/100/150 可播，198 必无声）；固件 v1.6.6 改为每页 50 首分批拉取，服务端 `/api/user/playlist/songs` 支持 `offset/limit` 并返回 `{total,offset,limit,songs}`。

## 2 播几秒就停 / 一卡一卡（响应变成 206）

- **证据**：`curl -H 'Range: bytes=0-' .../music.mp3` 返回 `206 Partial Content`；同一设备 200ms 内对同一 URL 连发两次请求。
- **根因**：`1cd923f` 把 `serveCachedAudio` / `serveLocalFile` 换成 `http.ServeContent`，固件带 `Range: bytes=0-` 就拿到 206。固件 `DownloadAudioStream()` 中 `Read()==0` 即判定下载结束。
- **修复**：`wantsMidStreamRange()` 按 Range 语义分流——只有 `start>0` 才 206，其余一律 200 + `Content-Length` + 整包。**不要用 UA 判断**（同设备 UA 不统一，按 UA 分流会时好时坏）。

## 3 连"已经缓存过"的歌也一卡一卡

- **证据**：`docker exec ... ps` 看到 `ffmpeg ... /music.mp3.tmp` 常驻 90%+ CPU；日志 `[Prewarm] ✅` 一首接一首（18~25s/首）；宿主机另有 NVR 三路 rtsp 转码，load 2.6、free 仅几十 MB。
- **根因**：启动 3 分钟后自动 `warmFavorites()` 连转 10 首，加上 `-threads 0` 吃满 4 核，Go 的 HTTP 发送协程被延迟 → ESP32 接收缓冲抽干。**缓不缓存与此无关，卡的是发送侧。**
- **修复**：`ffmpeg.go` 统一 `nice -n 19` + `-threads 1`；`audioStreams` 计数 + `audioBusy()` 让预热在播放时让路；预热延迟 3→10 分钟、每首间隔 3 秒。

## 4 第一首播成别的歌

- **证据**：缓存目录 `<歌手>-<歌名>/music.mp3` 的时长与目标歌不符（296s vs 325s）。
- **根因**：GDStudio 无同名候选时"同歌手择优"兜底，把《長城》给成《灰色轨迹》，且错误结果被缓存。
- **修复**：`search.go` 增加 `songTitleMatches()`（容忍 `晴天` vs `晴天 (Live)`），`helper.go` 在 GDStudio 返回歌名不符时继续回退 mp3api/yuafeng，全失败才用；**必须删掉错误缓存目录**否则继续命中旧文件。

## 5 换服务器后音箱"未绑定"

- **证据**：新机日志 `Loaded 0 devices from file`，`/api/esp32/verify` 不返回 `success:true`。
- **根因**：设备 token 在 NVS 里没变，但新机 `devices.json` 是空的（甚至可能是被 Docker 建成同名**目录**）。
- **修复**：覆盖 `data/devices.json`（必须是文件）→ 重启容器 → verify 通过。预建命令：`echo '{"devices":{}}' > data/devices.json`。

## 6 汽水搜索为空

- **证据**：点"汽水"筛选返回空；日志无 qishui 相关请求。
- **根因**：`.env` 里 `QISHUI_ENABLED=0`，且 `gomusic` / `qishui-proxy` 在 compose 的 `qishui` profile 下，不显式启用就不启动。
- **修复**：`QISHUI_ENABLED=1` + `docker compose --profile qishui up -d`。验证：`source=qishui` 单源筛选应有结果（不传 source 时 qishui 排在末尾，limit 小容易看不到）。

## 7 首次播放等 60~90 秒然后无声

- **证据**：日志里 ffmpeg 转码耗时 60~90s，之后客户端已断开。
- **根因**：外部源（mp3api/yuafeng）首次转码慢，而 HttpClient 默认超时 30s（`CreateHttp(0)`）。
- **修复**：固件音频流超时 30s→180s、`/stream_pcm` 元数据 30s→60s。二次播放命中缓存即秒开。

## 8 "已经更新了但行为没变"

- **证据**：`docker images --format '{{.Repository}}:{{.Tag}} {{.CreatedAt}}'` 显示镜像构建时间早于修复提交。
- **根因**：`latest` 不等于最新；或跨机 `docker load` 后没 `retag`，`up -d` 仍用旧镜像。
- **修复**：核对镜像构建时间 → 重新构建/导入 → `retag` 成 `.env` 里的 `MEOW_IMAGE` → `up -d`。

## 9 未缓存的歌首次要等 15~22 秒（整首转完才回包）

- **证据**：冷热对比 `ttfb-compare.sh` → 冷 22.9s / 热 0.107s；日志
  `[Cache] transcoded "music.mp3" -> 1122069 bytes in 21.4s`，随后才 `Serving from cache`。
- **先分清是「下载」还是「编码」**（两者都可能是主因，取决于机器和网络）：
  - 221 上实测：整首 10.4MB 下载 **2s**，ffmpeg 编码 **17s** → 瓶颈在编码；
  - 某些网络下上游只有 340KB/s，下载就要 21s → 瓶颈在下载。
  - 判断方法：把直链 `curl` 到本地计时，再对本地文件跑一次 ffmpeg 计时。
- **排除顺序**（别一上来就改代码）：`nice -n 19`（18→17s）、`-threads 0`（16s）、
  去掉 VBR 走 CBR（18s）——四个变量只差 1~2 秒，都不是原因。
- **根因**：`music_cache.go` 把播放从"边下边转边发"改成"整首转码落盘、再按
  Content-Length 整包返回"。这是修 ESP32 chunked 断流的代价：**每首没缓存的歌
  都要等完整转码时间**。编码侧瓶颈是 CPU：4 核 Cortex-A53（`CPU part 0xd03`）
  编一首 4 分钟歌就是 15~20 秒，与 NVR/网络/优先级无关。
- **修复方向**（按风险从低到高）：
  1. 预热常听歌单（`deploy/warm-playlist.sh`），把冷启动挪到有人听之前：
     脚本要带 `X-Device-Token`（游客每日 20 首，会 429），幂等，命中 0.05s；
  2. 折中改法：先转前 3~5 秒立即开始发送，后台续转（改完必须用同一组冷/热命令
     复测，并验证 ESP32 不断流）；
  3. **不要**简单回滚成 chunked 推流 —— 断流会一起回来。
- **顺带**：`MUSIC_MP3API_PREWARM=0` 可关掉每首歌都触发的 mp3api 后台预热。
  （更正：早前记的「该源 20s 超时、0 结果」是测错接口；`/api/search?q=&limit=&api_key=`
  实测 1.6s 返回 5 条，`/api/music` 取流首字节 3.5s。它只是排在链路末尾、几乎轮不到。）
- **误判提醒**：用户说"卡"时先分清是"开头等很久"还是"播到一半断续"，后者才是 #2 的 206 分段问题。

## 10 放的歌不是点的那首（同名不同歌手）

- **典型**：点 Beyond《长城》，放出来是一段轻音乐。
- **证据**：`docker logs | grep 'GDStudio] HIT'` → `HIT "长城" by "Bobby Cole"`。
  国内源（酷我/网易云/QQ/酷狗）对 Beyond 的《长城》全部因版权下架，
  GDStudio 的网易云镜像里只有 Bobby Cole 的同名曲，被打分逻辑误判成原唱。
- **根因**：`gdOverlap` 按**字符集合**算歌手重合度，`Beyond` 与 `Bobby Cole`
  共享 b/o/y/e → 0.67 ≥ 0.5 → +40 分「歌手匹配」，总分 145 过线。
- **修复**（2026-11-25，commit a85851b）：拉丁名字改**整词**比较，新增
  `artistMatched` 过滤，歌手对不上就整源放弃，交给 mp3api 兜底。
- **应急**（不重新出镜像）：删掉错误缓存目录后重跑预热脚本；
  或直接说「油管的长城」——服务端认歌名开头的「油管/youtube」，强制走 mp3api
  并重建缓存（见 `source_hint.go`）。
- **排查技巧**：`grep '"duration"' */meta.json` 看时长是否离谱
  （如《长城》201s 而原版 296s）；`meta.json` 的 `src` 字段记录来源音源。

## 判定因果的方法

别用"改了 A 之后坏了"下结论，用时间戳对齐：

```bash
docker logs <c> --timestamps --since 3h | grep -E 'stream_pcm|cache' | head -5
docker inspect <c> --format '{{.State.StartedAt}}'
git log --pretty='%h %ad %s' --date=format:'%m-%d %H:%M' -5
```

真实案例里，故障（01:41 拉 207 首）早于部署（01:47），一次就排除了"排序改动导致"的误判。
