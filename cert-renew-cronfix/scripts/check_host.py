#!/usr/bin/env python3
"""
单台/少量主机快速诊断工具 - 只读取信息, 不做任何修改。

用法:
  python check_host.py --host example.com --user root --password PASS [options]
  python check_host.py --hosts hosts.txt --user root --password PASS
"""
import argparse
import concurrent.futures
import sys

try:
    import paramiko
except ImportError:
    print("缺少依赖 paramiko, 请先执行: pip install paramiko", file=sys.stderr)
    sys.exit(2)

DIAG_CMDS = [
    ("系统时间", "date"),
    ("crontab", "crontab -l 2>/dev/null"),
    ("续期脚本", "cat /usr/local/cert/update_crt.sh 2>/dev/null || echo '(无脚本)'"),
    ("脚本权限", "ls -l /usr/local/cert/update_crt.sh 2>/dev/null"),
    ("acme证书列表", "/root/.acme.sh/acme.sh --list 2>/dev/null"),
    ("证书文件时间", "find /root/.acme.sh -maxdepth 2 -name '*.cer' -printf '%TY-%Tm-%Td %TH:%TM %p\\n' 2>/dev/null | head -20"),
    ("nginx状态", "systemctl is-active nginx 2>/dev/null"),
    ("80端口占用", "ss -tlnp 2>/dev/null | grep ':80 ' | head -5"),
    ("续期日志", "tail -15 /var/log/acme_renew.log 2>/dev/null || echo '(无日志)'"),
]


def check(host, user, password, port, timeout):
    print(f"\n{'='*60}\n主机: {host}\n{'='*60}")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        c.connect(host, port=port, username=user, password=password,
                  timeout=timeout, allow_agent=False, look_for_keys=False,
                  banner_timeout=timeout, auth_timeout=timeout)
    except Exception as e:
        print(f"  连接失败: {e}")
        return
    for label, cmd in DIAG_CMDS:
        try:
            _, stdout, stderr = c.exec_command(cmd, timeout=20)
            out = stdout.read().decode("utf-8", "replace").strip()
            err = stderr.read().decode("utf-8", "replace").strip()
            print(f"\n--- {label} ---")
            print(out or err or "(空)")
        except Exception as e:
            print(f"\n--- {label} ---\n  读取失败: {e}")
    c.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", help="单个主机域名/IP")
    ap.add_argument("--hosts", help="主机清单文件(每行一个)")
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", required=True)
    ap.add_argument("--ssh-port", type=int, default=22)
    ap.add_argument("--timeout", type=int, default=12)
    args = ap.parse_args()
    hosts = []
    if args.host:
        hosts.append(args.host)
    if args.hosts:
        hosts += [l.strip() for l in open(args.hosts, encoding="utf-8") if l.strip()]
    if not hosts:
        ap.error("请提供 --host 或 --hosts")
    for h in hosts:
        check(h, args.user, args.password, args.ssh_port, args.timeout)


if __name__ == "__main__":
    main()
