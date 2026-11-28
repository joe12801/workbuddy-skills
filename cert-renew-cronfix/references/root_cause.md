# 证书续期 Cron 失效 - 根因分析与修复参考

## 问题现象

- 节点 TLS 证书过期, 客户端报 `certificate has expired` (OpenSSL Verify return code: 10)
- 服务器上明明写了 crontab 定时续期任务, 但证书到期的当月没有更新
- crontab 例如: `0 0 1 * * /usr/local/cert/update_crt.sh`
- 手动在交互式 shell 里执行脚本是成功的, 但 cron 自动执行无效

## 根本原因

cron 执行任务时的环境变量与交互式 shell 完全不同:

1. **HOME 变量为空**: cron 环境下 `HOME` 通常未设置或为空。脚本里写 `~/.acme.sh/acme.sh`, `~` 在 HOME 为空时被展开成 `/`, 实际执行的是 `/.acme.sh/acme.sh`, 路径不存在。
2. **PATH 受限**: cron 的默认 PATH 很短, 可能找不到 `systemctl` 等命令。
3. **静默失败**: 原脚本没有错误捕获, acme.sh 路径错误后照常往下走, `systemctl start nginx` 成功, 脚本最终返回 0, 从外部看"执行成功", 实际什么都没续。

诊断时若看到日志里出现 `/.acme.sh is not a directory, please check your configuration`, 即可确认此根因。

## 修复要点 (写入脚本时必须全部满足)

1. 脚本开头显式设置环境变量:
   ```bash
   export HOME=/root
   export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
   ```
2. 所有路径用绝对路径: `/usr/bin/bash /root/.acme.sh/acme.sh --cron -f`, 不用 `~`。
3. 用 `trap cleanup EXIT` 保证任何退出路径下 nginx 都能恢复。
4. acme.sh 用 standalone 模式时 (`Le_Webroot='no'`), 验证需独占 80 端口, 必须先停 nginx 再续期, 续完再起。
5. 记录日志到 `/var/log/acme_renew.log`, 便于追溯。
6. 检查续期返回码, 失败要非零退出。

## acme.sh 行为说明

- 证书有效期 90 天; acme.sh 默认在到期前 30 天续期。
- 新版 acme.sh (3.x) 支持 ARI, 会从 Let's Encrypt 获取建议续期窗口, 日志里会出现 `ARI suggestedWindow` 和 `Next renewal time picked from ARI window`。
- 续期成功后会 reinstall 到 `Le_RealFullChainPath` / `Le_RealKeyPath` (如 `/root/ygkkkca/cert.crt`), 需确认这些文件时间同步更新。
- 证书续期后需要重载使用证书的服务 (本例是 nginx 重启) 才会生效。

## 验证方法

不登录服务器也能查证书有效期 (TLS 握手会下发证书):

```bash
openssl s_client -showcerts -connect HOST:PORT -servername HOST </dev/null 2>&1 \
  | sed -n '/BEGIN CERTIFICATE/,/END CERTIFICATE/p' | head -30 \
  | openssl x509 -noout -dates -subject
```

- `notAfter` 是过期时间; `Verify return code: 10 (certificate has expired)` 表示已过期, `0 (ok)` 表示正常。

在服务器上验证脚本能被 cron 正确执行:

```bash
env HOME= /bin/bash /usr/local/cert/update_crt.sh
```

修复后应不再出现 `/.acme.sh is not a directory`, 且日志出现 `=== 续期完成, Nginx 正常 ===`。

## 批量修复流程 (batch_fix.py 封装)

1. DNS 预检 -> 失败跳过
2. SSH 连接(带超时) -> 失败跳过
3. 诊断: 读取 crontab / 续期脚本 / 证书状态, 检测 `~` bug
4. 备份原脚本到 `.bak.<时间戳>`
5. 写入修复版脚本
6. 后台触发一次 `acme.sh --cron -f`, 轮询等待完成 (避免 SSH 通道超时)
7. 验证: 证书文件时间是否更新、nginx 是否存活、脚本静态检查
8. 兜底确保 nginx 运行, 输出 JSON 报告

## 注意事项

- 批量 SSH 时并发数不宜过高 (建议 6-10), 避免目标风控或本地资源耗尽。
- 续期是后台跑的, 单台最长等待约 160 秒; 若网络慢可调大。
- 有些主机可能 SSH 不通、已关机或域名失效, 脚本会自动跳过, 不影响其他主机。
- 密码等敏感信息只在命令行传入, 不写入 skill 文件。
