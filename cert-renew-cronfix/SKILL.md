---
name: cert-renew-cronfix
description: "批量诊断并修复 Linux 服务器上 acme.sh/Let's Encrypt 证书自动续期失效的问题。当出现节点/网站 TLS 证书过期(crt 报 certificate has expired)、但服务器上已配置 crontab 定时续期却没生效时使用。典型根因是 cron 环境下 HOME 为空导致脚本中 ~/.acme.sh 展开成 /.acme.sh。支持批量 SSH 连接多台服务器、跳过无法连接的主机、自动备份+修复+触发续期+验证。触发词: 证书过期、证书续期失败、acme.sh 没有更新、cron 续期没效果、批量修复证书、certificate has expired、批量修 crt。"
license: MIT
metadata:
  version: 1.0.0
  author: joe12801
---

# Cert Renew Cronfix - 证书续期 Cron 失效批量修复

## 用途

修复"服务器配了定时续期脚本却没生效、证书最终过期"的问题, 并支持对一批服务器批量执行。核心是根因诊断 + 健壮脚本替换 + 手动触发一次续期 + 验证。

## 何时使用

- 客户端/TLS 检测报 `certificate has expired` (OpenSSL `Verify return code: 10`), 但服务器上有 crontab 续期任务
- 用户说"我写了脚本更新证书但没效果"
- 需要批量修复多台同类服务器的证书续期问题
- 无法登录服务器也想确认证书是否过期 (见下方"外部验证")

## 快速决策流程

1. **先判断是不是证书问题**: 不登录服务器也能验证。执行:
   ```bash
   openssl s_client -showcerts -connect HOST:PORT -servername HOST </dev/null 2>&1 \
     | sed -n '/BEGIN CERTIFICATE/,/END CERTIFICATE/p' | head -30 \
     | openssl x509 -noout -dates -subject
   ```
   看 `notAfter` 和 `Verify return code`。若域名配了 CDN/中转, 下发证书可能不是源站证书, 需以源站为准。
2. **登录服务器诊断**: 用 `scripts/check_host.py` (只读, 不修改) 查看 crontab、续期脚本内容、证书列表、证书文件时间、nginx 状态、80 端口占用、续期日志。
3. **确认根因**: 若续期脚本里含 `~/.acme.sh/...` 且日志出现 `/.acme.sh is not a directory`, 即为 cron 环境 HOME 为空导致。详见 `references/root_cause.md`。
4. **批量修复**: 用 `scripts/batch_fix.py`。
5. **汇总报告**: 输出 JSON, 统计成功/跳过/失败。

## 批量修复标准流程

### 步骤 1: 准备主机清单

每行一个域名或 IP, 保存为文本文件 (可参考 `assets/hosts_sample.txt`)。域名可先做 DNS 预检过滤无效项。

### 步骤 2: 先跑诊断 (推荐)

```bash
python scripts/check_host.py --hosts hosts.txt --user root --password 'PASSWORD'
```
确认这批服务器确实是同一类问题 (同样的 `~` 路径 bug)。

### 步骤 3: 执行批量修复

```bash
python scripts/batch_fix.py \
  --hosts hosts.txt \
  --user root --password 'PASSWORD' \
  --workers 8 \
  --out fix_report.json
```

可选参数:
- `--no-renew`: 只修脚本不触发续期 (适合只想先改脚本的场景)
- `--ssh-port`: SSH 端口, 默认 22
- `--timeout`: 连接超时秒数, 默认 12

脚本对每台主机执行: DNS 预检 → SSH 连接(失败跳过) → 诊断 → 备份原脚本 → 写入修复版脚本 → 后台触发续期 → 轮询等待 → 验证证书/ngnix → 输出 JSON 报告。

### 步骤 4: 解读报告

报告 JSON 含 `total / connected / fixed / renewed / skipped / failed`, 以及每台的详细 `detail` 日志。
- `skipped`: SSH 连不上、域名失效、认证失败 — 正常现象, 跳过即可
- `fixed=true` 但 `renewed=false`: 脚本已修好, 但证书本就未到期或续期未触发, 定期检查即可
- 有 `error`: 需人工介入查看该台详情

## 修复脚本的关键点 (不可省略)

写入服务器的续期脚本必须满足 (batch_fix.py 已内置此模板):
1. `export HOME=/root` 和完整 `PATH` — 解决 cron 环境 HOME 为空
2. 全部绝对路径, 不用 `~`: `/usr/bin/bash /root/.acme.sh/acme.sh --cron -f`
3. `trap cleanup EXIT` — 任何退出路径都恢复 nginx
4. standalone 验证需独占 80 端口: 先停 nginx, 续期, 再起 nginx
5. 日志写入 `/var/log/acme_renew.log`
6. 检查续期返回码, 失败非零退出

## 环境依赖

- Python 3 + `paramiko` (`pip install paramiko`)
- 目标服务器: root 或sudo权限、systemd 管理 nginx、acme.sh 安装在 `/root/.acme.sh`

## 资源

- `scripts/batch_fix.py`: 批量诊断+修复+续期+验证主脚本
- `scripts/check_host.py`: 只读诊断脚本
- `references/root_cause.md`: 根因分析、acme.sh 行为、验证方法详解
- `assets/hosts_sample.txt`: 主机清单样例 (91 个域名)
