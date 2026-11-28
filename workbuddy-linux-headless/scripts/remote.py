#!/usr/bin/env python3
"""远程执行/传文件小工具（密码认证 SSH，免 sshpass）。

子命令：
  run     <host[:port]> <user> <pass> "<命令>" [--sudo]     执行命令
  push    <host[:port]> <user> <pass> <本地文件> <远端路径>   上传（自动去 CRLF）
  pull    <host[:port]> <user> <pass> <远端路径> <本地文件>   下载
  deploy  <host[:port]> <user> <pass> <本地脚本> <远端日志>   后台(root)跑脚本并写日志
  log     <host[:port]> <user> <pass> [远端日志]             看 deploy 的进度

用法示例：
  python remote.py run 1.2.3.4 joe pw "uname -a"
  python remote.py run 1.2.3.4:2222 joe pw "systemctl is-active workbuddy-vnc"
  python remote.py deploy 1.2.3.4 joe pw scripts/install-workbuddy-headless.sh /tmp/wbd/install.log
  python remote.py log 1.2.3.4 joe pw /tmp/wbd/install.log

Windows/Git Bash 下调用时务必设置 MSYS2_ARG_CONV_EXCL='*'，否则参数里的 /路径 会被
Git Bash 改写成 Windows 路径。
"""
import sys
import paramiko


def connect(hspec, user, pwd):
    host, _, port = hspec.partition(":")
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    cli.connect(host, port=int(port or 22), username=user, password=pwd,
                timeout=25, banner_timeout=40, auth_timeout=40,
                look_for_keys=False, allow_agent=False)
    cli.get_transport().set_keepalive(20)  # 跨境链路会断，必须保活
    return cli


def q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    mode = sys.argv[1]
    hspec, user, pwd = sys.argv[2], sys.argv[3], sys.argv[4]
    cli = connect(hspec, user, pwd)

    if mode == "run":
        cmd = sys.argv[5]
        use_sudo = "--sudo" in sys.argv[6:]
        if use_sudo:
            cmd = "sudo -S -p '' bash -lc " + q(cmd)
        stdin, stdout, stderr = cli.exec_command(cmd, timeout=3000)
        if use_sudo:
            stdin.write(pwd + "\n")
            stdin.flush()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        rc = stdout.channel.recv_exit_status()
        sys.stdout.write(out)
        if err.strip():
            sys.stderr.write("\n--- STDERR ---\n" + err)
        print("\n--- RC=%d ---" % rc)

    elif mode == "push":
        local, remote = sys.argv[5], sys.argv[6]
        sftp = cli.open_sftp()
        sftp.put(local, remote)
        sftp.close()
        if remote.endswith(".sh"):
            cli.exec_command("sed -i 's/\\r$//' %s" % q(remote))[1].channel.recv_exit_status()
        print("pushed -> %s" % remote)

    elif mode == "pull":
        remote, local = sys.argv[5], sys.argv[6]
        sftp = cli.open_sftp()
        sftp.get(remote, local)
        sftp.close()
        print("saved -> %s" % local)

    elif mode == "deploy":
        local_script = sys.argv[5]
        log = sys.argv[6] if len(sys.argv) > 6 else "/tmp/wbd/deploy.log"
        cli.exec_command("mkdir -p /tmp/wbd")[1].channel.recv_exit_status()
        sftp = cli.open_sftp()
        sftp.put(local_script, "/tmp/wbd/deploy.sh")
        sftp.close()
        cli.exec_command("sed -i 's/\\r$//' /tmp/wbd/deploy.sh")[1].channel.recv_exit_status()
        inner = ("rm -f %s; setsid nohup bash /tmp/wbd/deploy.sh > %s 2>&1 < /dev/null & "
                 "sleep 1; echo STARTED" % (log, log))
        stdin, stdout, stderr = cli.exec_command(
            "sudo -S -p '' bash -c " + q(inner), timeout=60)
        stdin.write(pwd + "\n")
        stdin.flush()
        print(stdout.read().decode("utf-8", "replace").strip())
        e = stderr.read().decode("utf-8", "replace").strip()
        if e:
            print(e)
        print("日志：%s（用 log 子命令查看进度）" % log)

    elif mode == "log":
        log = sys.argv[5] if len(sys.argv) > 5 else "/tmp/wbd/deploy.log"
        cmd = ("pgrep -f '[d]eploy.sh' >/dev/null && echo '(脚本仍在运行)' || echo '(脚本已结束)'; "
               "tail -n 60 %s 2>/dev/null || echo '(无日志)'" % log)
        print(cli.exec_command(cmd, timeout=60)[1].read().decode("utf-8", "replace"))
    else:
        print("未知子命令: %s" % mode)
        sys.exit(2)
    cli.close()


if __name__ == "__main__":
    main()
