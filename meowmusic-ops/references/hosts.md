# 已知主机拓扑

> 本文件记录本机可访问的主机信息，属于私有运维笔记。对外分享 skill 前清空此文件。
> 密码不落盘：运行时通过 `-p` 或环境变量 `MEOW_SSH_PASS` 传入。

## 主机

| 地址 | 名称 | 架构 | SSH | 用户 | 部署目录 | 数据目录 | 备注 |
|---|---|---|---|---|---|---|---|
| 192.168.2.220 | N1BOX（旧主机） | aarch64 | 2222 | joe1280 | `/vol1/meowmusic/deploy` | `/vol1/meowmusic/data` | 走 wlan0，另有 NVR 三路 rtsp 转码常驻吃 CPU |
| 192.168.2.221 | FNOS-N1-Black（新主机） | aarch64 | 2222 | joe1280 | `/vol1/docker/meowmusic`（无 `deploy/` 子目录） | `/vol1/docker/meowmusic/data` | 容器内 nginx/服务端口 2233，与 220 相同；4 核 Cortex-A53（`CPU part 0xd03`），**没有装 NVR**，转码慢是 CPU 本身 |

> 排障提醒：221 上 `ffmpeg` 转码一首 4 分钟歌要 15~20 秒，属硬件极限，与网络/`nice`/线程数/VBR 均无关（四组对照实测只差 1~2 秒）。别再把 220 的 NVR 负载记到 221 头上。

两台都是 aarch64 + Docker，多架构镜像直接可用。**部署目录结构不同**（220 多一层 `deploy/`），这是最容易搞错的地方。

## 镜像源

| 源 | 地址 | 连通性 |
|---|---|---|
| Docker Hub | `joe1280/meowmusic:latest` | 需代理；220 通，221 不通 |
| GHCR | `ghcr.io/joe12801/meowmusic:latest` | 需代理；221 曾用此名指向本地已有镜像 |
| 阿里云 ACR | `crpi-*.cn-guangzhou.personal.cr.aliyuncs.com/joeloveqt-project/meowmusic:latest` | 220 通，221 认证超时 |
| 离线 | `docker save \| gzip -1` → SFTP → `docker load` | 通用兜底 |

CI 构建推 Docker Hub + GHCR 双仓库，`latest` 与 `sha-<短提交>` 两种 tag，回滚用后者。

## 各机容器

220：`meow-music`、`qishui-proxy`、`lrcapi`、`gomusic`、`aria2-next`、`onvif-nvr`
221：`meow-music`、`lrcapi`、`gomusic`、`qishui-proxy`（后两个在 `qishui` profile 下）

两台内存都约 1.9G，`free` 常只剩几十 MB、swap 已用数百 MB。排查播放问题时要看 `docker stats` 与 ffmpeg 进程，不要只看服务日志。

## 设备

| MAC | 用户 | 说明 |
|---|---|---|
| `CC:BA:97:22:ED:28` | joe1280 | 小智音箱，token 存设备 NVS，换服务器需同步 `devices.json` |

固件当前指向 `http://192.168.2.221:2233`（`main/server_config.h` 的 `MUSIC_SERVER_URL`）。
