# 镜像与发布

## tag 规则

| tag | 含义 | 用途 |
|---|---|---|
| `latest` | `main` 分支最新构建 | 日常部署 |
| `sha-<7位提交>` | 对应具体提交 | 锁定版本、回滚 |
| `v1.6.x` | 带固件的正式发布，同时在 GitHub Release 附固件 | 固件 + 服务端配套升级 |

镜像里已打包 ffmpeg（`golang:1.25-alpine` 多阶段构建 → `alpine:3.20`），宿主机不需要装 Go 或 ffmpeg。压缩后约 107MB。

## 构建

`.github/workflows/docker-build-deploy.yml`：push 到 `main` 触发，buildx + QEMU 出 `amd64` + `arm64` 两个架构，同时推 Docker Hub 与 GHCR。

`deploy-nas.yml` 是另一条 workflow，只有 `workflow_dispatch` 手动触发，跑在 self-hosted runner 上，**只对维护者自己的 NAS 生效**；给别人的机器部署时忽略它，手动 `pull && up -d` 即可。

## 仓库地址

| 仓库 | 地址 |
|---|---|
| Docker Hub | `joe1280/meowmusic` |
| GHCR | `ghcr.io/joe12801/meowmusic` |
| 阿里云 ACR | `crpi-*.cn-guangzhou.personal.cr.aliyuncs.com/joeloveqt-project/meowmusic` |

国内机器 `docker.io` 常不可达；`ghcr.io` 可被 ghproxy 类加速，但 docker.io 的镜像（如 `guohuiyuan/go-music-api`、`node:20-alpine`）不行。

## 判断镜像新旧

`latest` 不等于"刚构建的"。用构建时间核对：

```bash
docker images --format '{{.Repository}}:{{.Tag}} {{.CreatedAt}}' | grep meow
```

实例跑旧镜像的典型症状：代码修复已上线但行为没变（例如仍返回 206）。此时先从有网的机器 `docker save` → 传输 → `docker load` → `retag` → `up -d`。

## 固件发布

固件仓库 `joe12801/xiaozhi-esp32-music` 打 tag（如 `v1.6.6`）后发 Release，附两个文件：

- app-only：`xiaozhi_music_app_0x20000.bin`，写 `0x20000`，保留 NVS/WiFi/绑定
- 整包：`xiaozhi_music_full.bin`，写 `0x0`，换设备或救砖用

发布后必须验证下载链接返回 200，否则附件没上传成功。
