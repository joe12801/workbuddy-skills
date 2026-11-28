---
name: meowmusic-ops
description: 远程运维已运行的 MeowMusic 实例：用密码 SSH 执行命令、定位部署目录、巡检容器与资源、拉新镜像重建容器、在无外网的主机之间离线传镜像、迁移 devices.json 与歌单数据。当用户要求「把最新版推到某台机器」「看下音乐服务状态」「两台机器之间传镜像」，或要把实例搬到另一台机器时使用。
agent_created: true
---

# MeowMusic 远程运维

## 何时使用
- 给某台在跑的机器更新镜像（"把最新的推上去"）
- 查服务状态、日志、资源占用
- 两台机器之间搬镜像 / 搬数据
- 目标机没有外网，需要离线导入镜像

不适用：新机器从零部署（用 `meowmusic-deploy`）；播放异常定位（用 `meowmusic-playback-triage`）；改固件（用 `meowmusic-firmware`）。

## 三条铁律
1. **先定位再动手。** 部署目录没有统一约定，猜错就会在空目录里 `up -d` 起一个全新实例、连到空数据卷。必须先确认 compose 文件路径、数据路径、当前镜像。
2. **改配置先备份。** `.env` 改动前 `cp .env .env.bak-<原因>`。
3. **不碰 `data/`。** 删除或覆盖 `data/files`、`data/devices.json` 会丢歌单、用户、设备绑定。迁移用覆盖写入，不删源。

## 1 连接

用 `scripts/rsh.py`，不要现写 paramiko 片段：

```bash
python scripts/rsh.py probe 192.168.2.221 --port 2222 --user joe1280 -p "$PASS"
python scripts/rsh.py exec  <host> --port 2222 --user joe1280 -p "$PASS" -- 'docker ps'
python scripts/rsh.py put   <host> ./img.tar.gz /vol1/tmp/img.tar.gz --port 2222 --user joe1280 -p "$PASS"
```

密码走 `-p` 或环境变量 `MEOW_SSH_PASS`，不要写进任何仓库文件或 SKILL。端口常见为 **2222**（不是 22）。

`probe` 一次给出：主机/内核/负载/内存/磁盘、全部容器、`meow-music` 的重启次数与 OOM 标记、挂载、关键环境变量、`docker stats`、容器内 ffmpeg 进程、最近 25 行日志。**绝大多数巡检先跑这一个命令就够。**

## 2 定位（每次更新前必做）

```bash
python scripts/rsh.py exec <host> ... -- '
  for d in /vol1/meowmusic /vol1/docker/meowmusic /opt/meowmusic /opt/meowmusic-docker; do
    [ -f "$d/docker-compose.yml" ] && echo "COMPOSE=$d";
  done;
  docker inspect meow-music --format "{{range .Mounts}}{{.Source}} -> {{.Destination}}{{\"\n\"}}{{end}}";
  docker images --format "{{.Repository}}:{{.Tag}} {{.CreatedAt}}" | grep meow'
```

需要确认的四件事：compose 目录、数据目录、当前 `MEOW_IMAGE`、容器实际使用的镜像构建时间（常暴露"以为更新了其实是旧镜像"）。

## 3 更新镜像

```bash
cd <COMPOSE_DIR>
docker compose pull meow-music          # 只在有外网时可用
docker compose up -d                    # 只重建有变化的服务
sleep 8 && docker ps --format '{{.Names}} | {{.Status}}'
docker logs meow-music --tail 15
```

- `up -d` 默认按 `image:` 变化重建；改 `.env` 里的环境变量也需 `up -d`（不是 `restart`）。
- 目标机拉不动镜像时不要硬等，转第 4 节离线导入。
- 更新后必须验证一次音频响应形态（见 `meowmusic-playback-triage` 第 4 步），镜像版本错了会表现为"能起服务但播放卡顿"。

## 4 跨机传镜像（目标机无外网）

```bash
# 源机导出（gzip -1 省时间，镜像层本身已压缩）
docker save <IMAGE> | gzip -1 > /vol1/tmp/x.tar.gz

# 两机直传：get 到本地再 put，或直接对传
python scripts/rsh.py get <src> /vol1/tmp/x.tar.gz ./x.tar.gz ...
python scripts/rsh.py put <dst> ./x.tar.gz /vol1/tmp/x.tar.gz ...

# 目标机导入并按 compose 里的名字打 tag
gunzip -c /vol1/tmp/x.tar.gz | docker load
docker tag <源镜像名> <compose 要的名字>
rm -f /vol1/tmp/x.tar.gz        # 两侧都清，别留几十上百 MB 垃圾
```

- 54MB 镜像在两台 N1 之间约 240 秒，属正常。
- **必须 retag。** 从别处 load 进来的镜像名往往与 `.env` 的 `MEOW_IMAGE` 不一致，不 tag 则 `up -d` 会去拉远程并超时。
- `ghproxy` 只代理 GitHub/ghcr，对 docker.io 的镜像无效；国内机器缺镜像优先配 registry mirror，其次离线导入。

## 5 数据迁移

| 内容 | 路径（相对数据目录） | 缺失后果 |
|---|---|---|
| 设备绑定 | `devices.json` | 音箱被判"未绑定"，日志 `Loaded 0 devices` |
| 歌单/用户 | `files/users.json`、`files/playlist*.json` | 登录态与歌单丢失 |
| 音频缓存 | `files/cache/music/` | 可不迁，会重新转码 |
| 汽水 Cookie | `qishui/cookies.json` | 汽水只能搜索不能取链 |

迁移 `devices.json`：源机 `cat` 出来用 SFTP 覆盖目标机同名文件，然后 `docker compose restart meow-music`（该文件是挂载的，改完必须重启才会重新加载）。验证：日志出现 `Loaded N devices from file`，且 `curl -H 'X-Device-Token: <token>' http://127.0.0.1:2233/api/esp32/verify` 返回 `success:true`。

## 6 常见坑

| 现象 | 原因 | 处理 |
|---|---|---|
| `pull` 报 `connection reset` / 超时 | 目标机无外网或代理不通 | 走第 4 节离线导入 |
| `up -d` 卡住无输出 | 在拉远端镜像（tag 不匹配或 ACR 认证超时） | 先把 `MEOW_IMAGE` 改成本地已有名字 |
| 服务起来了但音箱不认 | `devices.json` 为空 | 迁绑定表后重启 |
| 改 `.env` 无效 | 用了 `restart` 而非 `up -d` | `up -d` 会重读 `.env` |
| 磁盘持续增长 | 缓存放根分区 | 改 `MEOW_DATA_DIR` 到大盘并迁数据 |
| 汽水搜索空 | `QISHUI_ENABLED=0`，或没带 `--profile qishui` | 两者都要开 |
| 有些歌首次播放等 15~20s | 未缓存，正在整首转码 | 跑 `scripts/warm-playlist.sh` 提前转好 |
| 点歌放成同名不同人的曲 | GDStudio 歌手匹配过松（2026-11-25 前） | 升级镜像；应急说「油管+歌名」强制走 mp3api |
| 说了「油管xx」仍放旧版本 | 缓存不是 mp3api 来的 | 新版会按 `meta.json` 的 `src` 自动重建；旧版先删缓存目录 |
| 换了镜像行为没变 | `docker load` 名字不符 / 容器没重建 | `docker inspect --format '{{.Created}}'` 对时间，再 `up -d` |

## 参考
- `references/hosts.md` — 已知主机拓扑、目录差异、镜像源实测
- `scripts/rsh.py` — 远程执行/传输脚本
- `scripts/warm-playlist.sh` — 歌单预热：把未缓存的歌提前转码，播放时 0.05s 命中。
  自动读 `devices.json` 取设备 token（游客每日仅 20 首，会 429），串行执行不抢占播放。
