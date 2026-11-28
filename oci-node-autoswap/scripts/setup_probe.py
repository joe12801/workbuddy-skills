#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
探测节点环境准备：装依赖 + 配 cron + 自检。

前置：已用 deploy_remote.py 把脚本/config/密钥上传到工作目录。

用法：
  python setup_probe.py --host <探测节点IP> --port <SSH端口> \
      --user <用户名> --password <密码> \
      --workdir /vol1/1000/node_swap \
      [--interval 5] [--no-cron]

设计要点（踩坑）：
  - 飞牛等 NAS 的用户家目录 /home/user 可能不存在 -> 不能用 pip --user / ~
  - 统一用 pip --target=<workdir>/pylibs + PYTHONPATH 加载
  - pip 后台执行（nohup）避免 SSH 超时；用国内镜像源加速
  - cron 命令里写死绝对路径 + PYTHONPATH，不依赖 HOME
"""
import argparse
import paramiko


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', required=True)
    ap.add_argument('--port', type=int, default=22)
    ap.add_argument('--user', required=True)
    ap.add_argument('--password', required=True)
    ap.add_argument('--workdir', required=True)
    ap.add_argument('--interval', type=int, default=5, help='探测间隔分钟，默认5')
    ap.add_argument('--mirror', default='https://pypi.tuna.tsinghua.edu.cn/simple')
    ap.add_argument('--no-cron', action='store_true', help='只装依赖不配 cron')
    args = ap.parse_args()

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(args.host, port=args.port, username=args.user, password=args.password,
              timeout=20, allow_agent=False, look_for_keys=False)

    def run(cmd, timeout=30):
        i, o, e = c.exec_command(cmd, timeout=timeout)
        return o.read().decode('utf-8', 'ignore')

    wd = args.workdir
    libs = f'{wd}/pylibs'
    run(f'mkdir -p {libs} {wd}/logs', timeout=15)

    # 1) 后台装依赖（写脚本文件再执行，避免引号嵌套问题）
    install_sh = f'''#!/bin/bash
cd {wd}
pip3 install --target={libs} -i {args.mirror} \
    oci==2.193.0 paramiko pymysql > {wd}/install.log 2>&1
echo DONE >> {wd}/install.log
'''
    sftp = c.open_sftp()
    with sftp.open(f'{wd}/_install.sh', 'w') as f:
        f.write(install_sh)
    sftp.close()
    run(f'chmod +x {wd}/_install.sh', timeout=10)
    run(f'nohup {wd}/_install.sh > /dev/null 2>&1 & echo started', timeout=10)
    print('[OK] 依赖安装已在后台启动（日志:', f'{wd}/install.log', ')')
    print('     请等待完成后再检查：tail -5', f'{wd}/install.log')

    # 2) 配 cron（幂等：先删旧的含 node_auto_swap 的行）
    if not args.no_cron:
        cron_line = (f'*/{args.interval} * * * * cd {wd} && '
                     f'PYTHONPATH={libs} /usr/bin/python3 {wd}/node_auto_swap.py run '
                     f'>> {wd}/logs/cron.log 2>&1')
        script = f'''import os
wd = "{wd}"
line = "{cron_line}"
out = os.popen("crontab -l 2>/dev/null").read()
lines = [l for l in out.splitlines() if "node_auto_swap" not in l]
lines.append(line)
open("/tmp/_newcron", "w").write("\\n".join(lines) + "\\n")
os.system("crontab /tmp/_newcron")
print("cron 已配置")
'''
        sftp = c.open_sftp()
        with sftp.open(f'{wd}/_setcron.py', 'w') as f:
            f.write(script)
        sftp.close()
        print(run(f'python3 {wd}/_setcron.py 2>&1', 20))
        print('=== 当前 cron ===')
        print(run('crontab -l 2>/dev/null | grep node_auto_swap', 15))

    # 3) 自检（依赖是否可用）
    print('=== 依赖自检 ===')
    chk = '''import oci, paramiko, pymysql
print("OK oci", oci.__version__, "paramiko", paramiko.__version__, "pymysql", pymysql.__version__)
'''
    sftp = c.open_sftp()
    with sftp.open(f'{wd}/_chk.py', 'w') as f:
        f.write(chk)
    sftp.close()
    print(run(f'cd {wd} && PYTHONPATH={libs} python3 _chk.py 2>&1', 30))
    # 清理临时脚本
    run(f'rm -f {wd}/_chk.py {wd}/_setcron.py', timeout=10)

    c.close()
    print('\n完成。注意：依赖安装是后台执行，若自检报 ModuleNotFoundError 请等安装完再重试。')


if __name__ == '__main__':
    main()
