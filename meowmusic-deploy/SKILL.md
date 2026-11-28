---
name: meowmusic-deploy
description: 把 MeowMusicServer（喵喵音乐）部署到任意 Docker 主机：目录约定、devices.json 必须预建成文件、docker compose 或单容器启动、镜像源四级回退（Docker Hub / GHCR / 阿里云 ACR / 离线 save-load）、部署后四项校验、升级与回滚。当用户要求「在新服务器装一套」「部署 MeowMusic」「换台机器重建音乐服务」，或需要给别人的服务器写一份可直接照做的部署步骤时使用。
agent_created: true
---

# MeowMusic 部署到任意 Docker 主机

## 何时使用
- 在新机器（云服务器 / NAS / 树莓派）从零起一套 MeowMusic
- 旧机器崩了要重建，或把服务搬到另一台
- 别人让你帮他在自己服务器上装一套

不适用：本地开发编译（用仓库根目录 `docker-compose.yml` 构建）；已有实例的日常更新与排障（`meowmusic-ops`）。

## 四条硬性约束（跳过会返工）

1. **`data/devices.json` 必须先建成文件**。该路径不存在时，Docker 会把挂载点建成同名**目录**，服务写不进设备绑定表，音箱永远"未绑定"。
   ```bash
   [ -f data/devices.json ] || echo '{"devices":{}}' > data/devices.json
   ```
2. **`MEOW_DATA_DIR` 指向大容量盘**。缓存持续增长（实测 461 首 ≈ 455MB），放根分区会把系统写满。
3. **`PLAYLIST_SONGS_MAX` 不超过 150**。ESP32 一次性解析整包 JSON，198 首（≈9KB）会内存不足，表现为"歌单拉到了但零音频请求"。
4. **端口要放行**。默认 2233；音箱必须能直接访问到这台机器的 IP，跨网段/防火墙会表现为能搜索不能播放。

## 1 前置检查（在目标机执行）

```bash
docker -v && docker compose version && uname -m
df -h | tail -3
```

- 无 Docker → 官方 `get.docker.com` 脚本安装。
- `uname -m` 是 `x86_64` 或 `aarch64` 都直接可用多架构镜像；`armv7l` 会报 `no matching manifest`，无解。

## 2 目录与文件准备

```bash
mkdir -p /opt/meowmusic && cd /opt/meowmusic
mkdir -p data/files data/cache
[ -f data/devices.json ] || echo '{"devices":{}}' > data/devices.json

curl -O https://raw.githubusercontent.com/joe12801/MeowMusicServer-multisource/main/deploy/docker-compose.yml
curl -o .env https://raw.githubusercontent.com/joe12801/MeowMusicServer-multisource/main/deploy/.env.example
chmod 600 .env
```

`.env` 至少改三处：`MEOW_IMAGE`、`MEOW_PORT`、`MEOW_DATA_DIR`（指到大盘，如 `/data/meowmusic/data`）。

## 3 启动

**方式 A：compose（推荐）**
```bash
docker compose pull && docker compose up -d
docker compose ps
```

**方式 B：单容器，无 compose 文件**
```bash
docker run -d --name meow-music --restart unless-stopped \
  -p 2233:2233 -e TZ=Asia/Shanghai -e PLAYLIST_SONGS_MAX=150 \
  -v /data/meowmusic/files:/app/files \
  -v /data/meowmusic/cache:/app/cache \
  -v /data/meowmusic/devices.json:/app/devices.json \
  joe1280/meowmusic:latest
```

只写 `-v .../data/files` 和 `-v .../data/cache` 两个挂载并不够——`devices.json` 必须单独挂，否则容器内是临时文件，重启即丢绑定。

## 4 镜像源选择

目标机拉不动 `docker.io` 是常态。按顺序试，不行就离线：

| 顺序 | 做法 | 判据 |
|---|---|---|
| 1 | 直连 Docker Hub `joe1280/meowmusic:latest` | `docker pull` 30 秒内开始下载 |
| 2 | `ghcr.io/joe12801/meowmusic:latest` | 只对 ghcr 生效，ghproxy 可加速 |
| 3 | 阿里云 ACR（个人版加速地址） | 需要账号，跨境慢 |
| 4 | 离线导入（见下） | 前三条全超时 |

离线导入（源机已有镜像）：
```bash
# 源机
docker save joe1280/meowmusic:latest | gzip -1 > /tmp/meow.tar.gz
# 传到目标机（同网段可用 scripts/rsh.py put），然后
gunzip -c /tmp/meow.tar.gz | docker load
```

## 5 验证（四项都过才算完）

```bash
sh scripts/deploy-verify.sh meow-music 2233
```

脚本检查：`healthz` 返回 200、搜索接口有结果、缓存音频返回 **200 + Content-Length**（不是 206）、日志出现 `Loaded N devices`。手工版：

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:2233/healthz
curl -s 'http://127.0.0.1:2233/api/search?query=晴天&limit=5' | head -c 300
docker logs meow-music --tail 20 | grep -E 'Loaded .* devices|listening|port'
```

浏览器能出页面但音箱无声，先确认第 3 条约束（歌单条数）和防火墙，再转 `meowmusic-playback-triage`。

## 6 升级与回滚

```bash
docker compose pull && docker compose up -d        # 升级
# 回滚：把 MEOW_IMAGE 改成寄到具体提交的 tag
MEOW_IMAGE=joe1280/meowmusic:sha-1cd923f ; docker compose up -d
```

数据都在 `MEOW_DATA_DIR`，备份/迁移只需 `tar czf meow-data.tgz -C <data> .`，停容器再打包可避免缓存写一半。

## 7 排障速查

| 现象 | 原因 | 处理 |
|---|---|---|
| `no matching manifest` | armv7 无镜像 | 换设备或自行构建 |
| `pull` 卡住 / `connection reset` | 无外网 | 第 4 节离线导入 |
| 挂载点变成目录 | 没预建 `devices.json` | 删目录、建文件、重建容器 |
| 页面能开、音箱无声 | 防火墙 / 歌单超 150 | 放行端口；调小 `PLAYLIST_SONGS_MAX` |
| 缓存把盘写满 | 数据目录在根分区 | 迁到 `MEOW_DATA_DIR` 大盘 |
| 首次播放等 60~90 秒 | 外部源转码中 | 正常，缓存后即秒开 |

## 参考
- `references/images.md` — 镜像 tag 规则、各源实测、CI 触发方式
- `scripts/deploy-verify.sh` — 部署后四项校验
- `scripts/rsh.py` — 目标机是远程主机时用于执行/传文件
