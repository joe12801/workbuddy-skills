# 环境踩坑全集（部署前必读）

## 1. 探测节点出口 IP 必须真是国内

"被封"判定的前提是**从国内视角探测**。本机/路由器若开着代理，出口会变成海外 IP（如 Oracle IP），探测结果完全失真。
- 部署前先确认：`curl https://api.ipify.org` → 查归属地，必须是国内。
- 用户路由器代理一开一关，出口 IP 会变，所以要用**常在线的国内服务器**（飞牛 NAS/国内云主机）当探测节点。
- 脚本内 HTTP 请求用 `ProxyHandler({})` 绕过代理环境变量。

## 2. 飞牛 NAS 家目录不存在（高频）

飞牛 NAS 上常见用户目录 `/home/<user>` **不存在**（用户数据在 `/vol1/1000/` 这类路径）。后果：
- `pip --user` / `~` 路径全部失败
- `Could not chdir to home directory` 警告（无害但会污染输出）

解决：
- 统一工作目录用绝对路径（如 `/vol1/1000/node_swap`）
- pip 用 `--target=<workdir>/pylibs`，运行时 `PYTHONPATH=<workdir>/pylibs`
- cron 命令里写死绝对路径 + PYTHONPATH，不依赖 HOME

## 3. pip 安装超时 / 竞争

- SSH 直接跑 pip 易超时 → 用 `nohup` 后台执行 + 国内镜像源（清华）。
- 曾有两个 pip 进程同时跑互相竞争 → 确保只留一个（必要时 kill 旧的）。
- 后台安装脚本要写成远程文件再执行，避免 shell 引号嵌套出错。

## 4. 换 IP 后 SSH 连不上 / 探测误判

- 换 IP 后 DNS 缓存仍指向旧 IP，SSH 走域名会连旧 IP → **必须用新 IP 直连 SSH**（`ssh_connect(host=new_ip)`）并重试。
- 验证新端口时用**新 IP 直连**，不要只信域名解析（`nslookup` 会滞后）。

## 5. state 路径写错到上层

早期版本用 `dirname(BASE)` 计算 state/log 路径，结果写到工作目录的上层。现版本全部基于 `BASE`（脚本所在目录）。迁移旧节点时要检查 state 文件位置。

## 6. 旧 state 字段兼容

v1 用 `last_ip`/`last_port`，v2 用 `current_ip`/`port_cursor`。`load_state()` 已做迁移：若新字段为空则取旧字段值。注意 default_state 预填 `port_cursor` 可能覆盖旧值——脚本已修正为先读旧 state 再决定。

## 7. nginx 端口读取

不要依赖 config 里的 `proxy_port`（可能是旧值）。脚本从 `/etc/nginx/nginx.conf` 实时正则解析 `listen N ssl` 得到当前端口，再替换。改端口后 `nginx -t` 校验，失败自动回滚，再 `systemctl reload nginx`。

## 8. OCI region 不匹配误判密钥无效

见 `oci_ip_change.md`：identity endpoint 按 region 分区，账号 region 必须匹配，否则误报密钥失效。

## 9. 端口突变导致客户端断连

接入已有节点时不要把 port_cursor 强行重置到 port_pool.start。保留当前真实端口作为起点，自然 +1；只有换 IP 后才重置。

## 10. SFTP 上传路径

飞牛等系统家目录不存在，SFTP 到 `~/xxx` 会失败。部署脚本统一用绝对路径；若 SFTP 仍失败，回退到 base64 分块传输（`printf ... | base64 -d >> file`）。
