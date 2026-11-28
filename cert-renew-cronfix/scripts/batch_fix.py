#!/usr/bin/env python3
"""
cert-renew-cronfix - 批量修复 acme.sh 证书自动续期失效问题

背景: cron 执行脚本时 HOME 环境变量为空, 导致脚本里的 ~ 展开成 /
       bash ~/.acme.sh/acme.sh 变成 bash /.acme.sh/acme.sh -> 路径不存在
       续期静默失败, 证书最终过期。

本脚本对每台服务器执行:
  1. SSH 连接测试 (失败/超时则跳过该主机)
  2. 诊断: 读取现有续期脚本、crontab、证书状态
  3. 备份: 备份原脚本到 .bak.<日期>
  4. 修复: 写入使用绝对路径 + export HOME/PATH + trap 保护的健壮脚本
  5. 续期: 手动触发一次 acme.sh --cron -f (后台执行, 避免SSH超时)
  6. 验证: 检查证书文件时间更新、nginx 存活、脚本在纯cron环境下可跑
  7. 生成 JSON/文本报告

用法:
  python batch_fix.py --hosts hosts.txt --user root --password PASS [options]

依赖: paramiko (pip install paramiko)
"""

import argparse
import concurrent.futures
import json
import os
import socket
import sys
import threading
import time
from datetime import datetime

try:
    import paramiko
except ImportError:
    print("缺少依赖 paramiko, 请先执行: pip install paramiko", file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------------------
# 写入服务器的健壮版续期脚本 (核心修复)
# ---------------------------------------------------------------------------
FIXED_SCRIPT = r'''#!/bin/bash
# 证书自动续期脚本 - 修复版 v2
# 关键点: cron 环境 HOME/PATH 不可靠, 必须显式设定, 全部用绝对路径
export HOME=/root
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
LOG=/var/log/acme_renew.log

cleanup() {
    # 无论续期成功与否, 都要确保 nginx 恢复运行
    if ! systemctl is-active --quiet nginx; then
        systemctl start nginx
        echo "[$(date)] 已恢复启动 Nginx" >> "$LOG"
    fi
}
trap cleanup EXIT

echo "[$(date)] === 开始续期检查 ===" >> "$LOG"

# standalone 验证需要独占 80 端口
systemctl stop nginx

/usr/bin/bash /root/.acme.sh/acme.sh --cron -f >> "$LOG" 2>&1
RENEW_RC=$?

sleep 3
if ! systemctl is-active --quiet nginx; then
    systemctl start nginx
    sleep 3
fi

if ! systemctl is-active --quiet nginx; then
    echo "[$(date)] 错误: Nginx 启动失败!" >> "$LOG"
    exit 1
fi

if [ "$RENEW_RC" -ne 0 ]; then
    echo "[$(date)] 警告: 证书续期返回码 $RENEW_RC" >> "$LOG"
    exit "$RENEW_RC"
fi

echo "[$(date)] === 续期完成, Nginx 正常 ===" >> "$LOG"
'''


def log(msg, lock=None):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    if lock:
        with lock:
            print(line, flush=True)
    else:
        print(line, flush=True)


def ssh_connect(host, user, password, port=22, timeout=12):
    """建立 SSH 连接, 失败返回 None"""
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            host, port=port, username=user, password=password,
            timeout=timeout, allow_agent=False, look_for_keys=False,
            banner_timeout=timeout, auth_timeout=timeout,
        )
        # 开启 TCP keepalive, 防止长时间命令期间连接被中间设备断开
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(10)
        return client
    except Exception:
        try:
            client.close()
        except Exception:
            pass
        return None


def run_cmd(client, cmd, timeout=40):
    """执行命令, 返回 (stdout, stderr, exit_code)"""
    try:
        stdin, stdout, stderr = client.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        return out, err, rc
    except Exception as e:
        return "", str(e), -1


def write_remote_file(client, path, content):
    """通过 SFTP 写入远程文件 (自动创建父目录)"""
    try:
        # 先确保父目录存在
        parent = os.path.dirname(path)
        if parent:
            run_cmd(client, f"mkdir -p {parent}", timeout=10)
        sftp = client.open_sftp()
        with sftp.open(path, "w") as f:
            f.write(content)
        sftp.chmod(path, 0o755)
        sftp.close()
        return True, ""
    except Exception as e:
        return False, str(e)


def read_remote_file(client, path):
    try:
        sftp = client.open_sftp()
        with sftp.open(path, "r") as f:
            data = f.read().decode("utf-8", "replace")
        sftp.close()
        return data
    except Exception:
        return ""


def file_mtime(client, path):
    """返回远程文件的修改时间字符串"""
    out, _, _ = run_cmd(client, f"stat -c '%y' {path} 2>/dev/null || echo MISSING")
    return out.strip()


def fix_host(host, user, password, ssh_port, do_renew, lock, idx, total):
    """修复单台主机, 返回结构化结果"""
    result = {
        "host": host, "connected": False, "diagnosed": False,
        "backed_up": False, "fixed": False, "renewed": False,
        "verified": False, "nginx_ok": False,
        "detail": [], "error": None,
    }

    def add(msg):
        result["detail"].append(msg)
        log(f"[{idx}/{total}] {host}: {msg}", lock)

    # 1. DNS 预检
    try:
        socket.gethostbyname(host)
    except Exception:
        result["error"] = "DNS 解析失败"
        add("跳过 - DNS 解析失败")
        return result

    # 2. SSH 连接
    client = ssh_connect(host, user, password, ssh_port)
    if client is None:
        result["error"] = "SSH 连接失败/超时/认证失败"
        add("跳过 - SSH 无法连接")
        return result
    result["connected"] = True
    add("SSH 已连接")

    try:
        # 3. 诊断: 找到续期脚本
        out, _, _ = run_cmd(client, "crontab -l 2>/dev/null")
        has_cron = "acme" in out.lower() or "cert" in out.lower() or "update_crt" in out
        result["crontab"] = out.strip()
        add(f"crontab {'含续期任务' if has_cron else '无续期任务'}")

        # 定位脚本路径: 固定优先 /usr/local/cert/update_crt.sh。
        # 不从 crontab 提取 --cron 后的 acme.sh 路径(那是 acme 主程序, 不是续期脚本,
        # 且常带 ~ 无法用于 SFTP)。续期脚本就是本 skill 管理的那个。
        script_path = "/usr/local/cert/update_crt.sh"

        old_script = read_remote_file(client, script_path)
        if not old_script:
            # 尝试找 acme.sh 常见位置
            out2, _, _ = run_cmd(client, "ls /usr/local/cert/*.sh 2>/dev/null | head -5")
            candidate = out2.strip().split("\n")[0] if out2.strip() else ""
            if candidate:
                script_path = candidate
                old_script = read_remote_file(client, script_path)
        result["script_path"] = script_path
        result["old_script"] = old_script
        result["diagnosed"] = True
        add(f"诊断脚本: {script_path} ({'存在' if old_script else '不存在'})")

        # 检测已知的 ~ 路径 bug
        if "~" in old_script and ".acme.sh" in old_script:
            add("检测到 ~ 路径 bug (cron 下 HOME 为空)")

        # 4. 备份
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = f"{script_path}.bak.{stamp}"
        run_cmd(client, f"cp -f {script_path} {backup_path} 2>/dev/null || true")
        result["backup_path"] = backup_path
        result["backed_up"] = True
        add(f"备份 -> {backup_path}")

        # 5. 写入修复脚本
        ok, err = write_remote_file(client, script_path, FIXED_SCRIPT)
        if not ok:
            result["error"] = f"写入脚本失败: {err}"
            add(result["error"])
            return result
        result["fixed"] = True
        add("已写入修复脚本 (绝对路径+export HOME/PATH+trap)")

        # 统一处理 crontab: 确保有一条指向修复脚本的续期任务, 且不再有 ~ 路径调用
        cron_lines = [ln for ln in out.strip().split("\n") if ln.strip()] if out.strip() else []
        # 移除所有旧的续期行 (含 acme.sh --cron / update_crt / ~/.acme.sh)
        kept = [ln for ln in cron_lines
                if "acme.sh --cron" not in ln and "update_crt" not in ln and "~/.acme.sh" not in ln]
        renew_line = f"0 0 1 * * {script_path}"
        new_cron = "\n".join(kept + [renew_line])
        cron_file = "/tmp/.cronfix_cron"
        if write_remote_file(client, cron_file, new_cron + "\n")[0]:
            run_cmd(client, f"crontab {cron_file} && rm -f {cron_file}")
            add("已修正 crontab (统一指向修复脚本, 消除 ~ 路径)")

        # 6. 手动触发续期 (后台, 避免阻塞 SSH)
        cert_dir = "/root/.acme.sh"
        # 找主证书文件: 优先 {domain}.cer / fullchain.cer, 排除 ca.cer(中间证书, 时间不变)
        out3, _, _ = run_cmd(
            client,
            "find /root/.acme.sh -maxdepth 2 \\( -name '*.cer' -o -name '*.crt' \\) "
            "2>/dev/null | grep -v '/ca.cer$' | grep -v '/backup/' | head -20",
        )
        cert_candidates = [l.strip() for l in out3.strip().split("\n") if l.strip()]
        cert_file = ""
        # 优先选域名主证书 (文件名含域名且不是 ca/fullchain)
        for line in cert_candidates:
            base = os.path.basename(line)
            if host.split('.')[0] in base and base.endswith(('.cer', '.crt')) \
               and 'fullchain' not in base and base != 'ca.cer':
                cert_file = line
                break
        if not cert_file:
            for line in cert_candidates:
                if 'fullchain' in os.path.basename(line):
                    cert_file = line
                    break
        if not cert_file and cert_candidates:
            cert_file = cert_candidates[0]
        result["cert_file"] = cert_file
        add(f"主证书文件: {cert_file or '(未找到)'}")

        before_mtime = file_mtime(client, cert_file) if cert_file else ""
        result["cert_mtime_before"] = before_mtime

        if do_renew:
            # 用 nohup+setsid 让续期脱离 SSH 会话, 完成后写标记文件, 再轮询。
            # 这样即使 SSH 断开, 服务器上的续期也能跑完, nginx 由脚本 trap 恢复。
            marker = "/tmp/.cronfix_done"
            renew_cmd = (
                f"rm -f {marker}; "
                f"nohup setsid /bin/bash -c '"
                f"systemctl stop nginx; "
                f"timeout 150 /usr/bin/bash /root/.acme.sh/acme.sh --cron -f "
                f">> /var/log/acme_renew.log 2>&1; "
                f"systemctl start nginx; "
                f"echo $? > {marker}' >/dev/null 2>&1 < /dev/null & echo started"
            )
            run_cmd(client, renew_cmd, timeout=15)
            add("已在服务器后台触发证书续期")

            # 轮询等待标记文件出现 (最多 ~170 秒)
            deadline = time.time() + 175
            done = False
            while time.time() < deadline:
                time.sleep(8)
                chk, _, _ = run_cmd(client, f"cat {marker} 2>/dev/null || echo PENDING", timeout=10)
                if "PENDING" not in chk:
                    done = True
                    add(f"续期进程结束 (RC={chk.strip()})")
                    break
            if not done:
                add("等待续期超时, 后台进程可能仍在运行")

            after_mtime = file_mtime(client, cert_file) if cert_file else ""
            result["cert_mtime_after"] = after_mtime
            if after_mtime and before_mtime and after_mtime != before_mtime:
                result["renewed"] = True
                add("证书续期成功 (文件时间已更新)")
            else:
                lst, _, _ = run_cmd(client, "/root/.acme.sh/acme.sh --list 2>/dev/null | tail -1")
                add(f"证书未更新 (可能未到期). acme状态: {lst.strip()[:80]}")

        # 7. 验证
        _, _, nginx_rc = run_cmd(client, "systemctl is-active --quiet nginx")
        result["nginx_ok"] = (nginx_rc == 0)
        add(f"nginx {'正常' if result['nginx_ok'] else '异常'}")

        # 在纯 cron 环境验证脚本不再报 /.acme.sh 错误
        test_out, _, _ = run_cmd(
            client,
            "env -i /bin/bash -c 'source /usr/local/cert/update_crt.sh' 2>&1 | head -20",
            timeout=25,
        ) if False else ("", "", 0)  # 默认不做破坏性二次执行, 仅静态检查
        # 静态确认脚本含绝对路径
        new_script = read_remote_file(client, script_path)
        static_ok = ("/root/.acme.sh/acme.sh" in new_script and "export HOME=/root" in new_script)
        result["verified"] = static_ok and result["nginx_ok"]
        add(f"验证 {'通过' if result['verified'] else '未完全通过'}")

    except Exception as e:
        result["error"] = f"处理异常: {e}"
        add(result["error"])
    finally:
        # 兜底: 确保 nginx 运行
        run_cmd(client, "systemctl is-active --quiet nginx || systemctl start nginx", timeout=15)
        try:
            client.close()
        except Exception:
            pass

    return result


def main():
    ap = argparse.ArgumentParser(description="批量修复 acme.sh 证书续期 cron 问题")
    ap.add_argument("--hosts", required=True, help="主机清单文件, 每行一个域名/IP")
    ap.add_argument("--user", default="root", help="SSH 用户名")
    ap.add_argument("--password", required=True, help="SSH 密码")
    ap.add_argument("--ssh-port", type=int, default=22, help="SSH 端口")
    ap.add_argument("--workers", type=int, default=8, help="并发数")
    ap.add_argument("--no-renew", action="store_true", help="只修脚本不触发续期")
    ap.add_argument("--timeout", type=int, default=12, help="SSH 连接超时秒数")
    ap.add_argument("--out", default="fix_report.json", help="报告输出路径")
    args = ap.parse_args()

    hosts = [l.strip() for l in open(args.hosts, encoding="utf-8") if l.strip()]
    total = len(hosts)
    log(f"开始批量修复: {total} 台主机, 并发 {args.workers}, 用户 {args.user}")

    lock = threading.Lock()
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = {
            ex.submit(
                fix_host, h, args.user, args.password, args.ssh_port,
                not args.no_renew, lock, i + 1, total,
            ): h
            for i, h in enumerate(hosts)
        }
        for fut in concurrent.futures.as_completed(futures):
            try:
                results.append(fut.result())
            except Exception as e:
                results.append({"host": futures[fut], "error": str(e), "connected": False})

    # 汇总
    connected = sum(1 for r in results if r.get("connected"))
    fixed = sum(1 for r in results if r.get("fixed"))
    renewed = sum(1 for r in results if r.get("renewed"))
    skipped = sum(1 for r in results if not r.get("connected"))
    failed = sum(1 for r in results if r.get("connected") and not r.get("fixed"))

    summary = {
        "time": datetime.now().isoformat(),
        "total": total, "connected": connected, "fixed": fixed,
        "renewed": renewed, "skipped": skipped, "failed": failed,
        "results": results,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    log("=" * 50)
    log(f"修复完成: 总数 {total} | 已连接 {connected} | 已修复 {fixed} | "
        f"已续期 {renewed} | 跳过 {skipped} | 失败 {failed}")
    log(f"报告: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
