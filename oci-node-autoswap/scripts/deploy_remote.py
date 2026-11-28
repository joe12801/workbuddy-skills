#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把 node_auto_swap.py + config.json + OCI 密钥部署到探测节点（国内服务器）。

用法：
  python deploy_remote.py --host <探测节点IP> --port <SSH端口> \
      --user <用户名> --password <密码> \
      --workdir /vol1/1000/node_swap \
      --config /本地/config.json \
      --key /本地/oci_key.pem \
      [--script /本地/node_auto_swap.py]

说明：
  - 用 SFTP 上传到绝对路径（飞牛等系统的家目录 /home/user 可能不存在，故必须给绝对路径）
  - 上传后校验 python 语法 + 跑一次 check
  - 若 SFTP 到目标路径失败，自动回退到 base64 分块传输
"""
import argparse, os, sys, base64
import paramiko


def sftp_put(c, local, remote):
    """SFTP 上传；失败则用 base64 分块兜底"""
    try:
        sftp = c.open_sftp()
        sftp.put(local, remote)
        sftp.close()
        return 'sftp'
    except Exception as e:
        # 兜底：base64 分块写入
        data = open(local, 'rb').read()
        b64 = base64.b64encode(data).decode()
        c.exec_command(f': > {remote}', timeout=10)
        for i in range(0, len(b64), 3000):
            c.exec_command(f"printf '%s' '{b64[i:i+3000]}' | base64 -d >> {remote}", timeout=15)
        return f'base64 (sftp失败: {e})'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', required=True)
    ap.add_argument('--port', type=int, default=22)
    ap.add_argument('--user', required=True)
    ap.add_argument('--password', required=True)
    ap.add_argument('--workdir', required=True, help='探测节点上的绝对工作目录，如 /vol1/1000/node_swap')
    ap.add_argument('--config', required=True, help='本地 config.json 路径')
    ap.add_argument('--key', required=True, help='本地 OCI API 私钥 PEM 路径')
    ap.add_argument('--script', default=None, help='本地 node_auto_swap.py 路径（默认取脚本同目录）')
    args = ap.parse_args()

    script = args.script or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'node_auto_swap.py')

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(args.host, port=args.port, username=args.user, password=args.password,
              timeout=20, allow_agent=False, look_for_keys=False)

    def run(cmd, timeout=30):
        i, o, e = c.exec_command(cmd, timeout=timeout)
        return o.read().decode('utf-8', 'ignore')

    # 建目录（含 pylibs/logs）
    run(f'mkdir -p {args.workdir}/pylibs {args.workdir}/logs', timeout=15)

    # 上传三个文件
    for local, name in [(script, 'node_auto_swap.py'),
                        (args.config, 'config.json'),
                        (args.key, 'oci_key.pem')]:
        how = sftp_put(c, local, f'{args.workdir}/{name}')
        print(f'[OK] {name} ({os.path.getsize(local)} bytes, {how})')

    # 权限
    run(f'chmod 600 {args.workdir}/config.json {args.workdir}/oci_key.pem', timeout=15)

    # 校验语法 + check
    print('=== 语法检查 ===')
    print(run(f'cd {args.workdir} && PYTHONPATH={args.workdir}/pylibs python3 -m py_compile node_auto_swap.py 2>&1', 30))
    print('=== check ===')
    print(run(f'cd {args.workdir} && PYTHONPATH={args.workdir}/pylibs python3 node_auto_swap.py check 2>&1', 90))

    c.close()
    print('\n部署完成。下一步：setup_probe.py 装依赖 + 配 cron。')


if __name__ == '__main__':
    main()
