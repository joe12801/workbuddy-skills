#!/usr/bin/env python3
"""Password-SSH helper for remote Docker hosts (NAS / VPS / mini-PC).

Why this exists: every remote operation in this project is "open SSH with a
password, run a shell command, read stdout". Hand-writing paramiko snippets
for each step wastes turns and drifts. Use this script instead.

Auth
  -p/--password, or env MEOW_SSH_PASS. Key auth works by omitting both.
  Never hardcode credentials into a skill file.

Subcommands
  exec  <host> [opts] -- "<shell command>"     run, print stdout/stderr
  put   <host> <local> <remote> [opts]         upload (SFTP)
  get   <host> <remote> <local> [opts]         download (SFTP)
  probe <host> [opts]                          one-shot health snapshot

Common opts
  --port 22      SSH port (this project's NAS boxes use 2222)
  --user root    login user
  --timeout 120  per-command timeout in seconds

Examples
  python rsh.py probe 192.168.2.221 --port 2222 --user joe1280 -p '***'
  python rsh.py exec 192.168.2.220 --port 2222 --user joe1280 -p '***' \
      -- 'docker logs meow-music --since 10m 2>&1 | tail -30'
  python rsh.py put 192.168.2.221 ./img.tar.gz /vol1/tmp/img.tar.gz ...

Exit code is the remote command's exit status (0 for SFTP success).
"""

import argparse
import os
import posixpath
import sys

try:
    import paramiko
except ImportError:
    sys.exit("paramiko missing: python -m pip install paramiko")


PROBE = r"""
echo "### host";      hostname; uname -m; cat /etc/os-release 2>/dev/null | grep -E '^PRETTY_NAME' 
echo "### uptime";    uptime; cat /proc/loadavg
echo "### memory";    free -m | head -3
echo "### disk";      df -h / /vol1 /opt 2>/dev/null | sort -u
echo "### containers"; docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}' 2>&1 | head -15
echo "### meow-music"; docker inspect meow-music --format 'Restarts={{.RestartCount}} OOM={{.State.OOMKilled}} Image={{.Config.Image}}' 2>&1
echo "### mounts";    docker inspect meow-music --format '{{range .Mounts}}{{.Source}} -> {{.Destination}}{{"\n"}}{{end}}' 2>&1
echo "### env";       docker inspect meow-music --format '{{range .Config.Env}}{{println .}}{{end}}' 2>&1 | grep -E 'PLAYLIST|PREWARM|QISHUI|PORT|MUSIC_' 
echo "### stats";     docker stats --no-stream --format '{{.Name}} CPU={{.CPUPerc}} MEM={{.MemUsage}}' 2>&1 | head -8
echo "### transcode"; docker exec meow-music sh -c 'ps -eo pid,pcpu,etime,comm | grep -E "ffmpeg|MeowMusic" | grep -v grep' 2>&1 | head -6
echo "### recent";    docker logs meow-music --timestamps --tail 25 2>&1 | cut -c1-160
"""


def connect(args):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        args.host,
        port=args.port,
        username=args.user,
        password=args.password or os.environ.get("MEOW_SSH_PASS"),
        timeout=15,
        banner_timeout=25,
        auth_timeout=25,
        look_for_keys=not (args.password or os.environ.get("MEOW_SSH_PASS")),
    )
    return client


def run(client, cmd, timeout):
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    code = stdout.channel.recv_exit_status()
    sys.stdout.write(out)
    if err.strip():
        sys.stdout.write("\n[stderr] " + err)
    return code


def transfer(client, local, remote, upload):
    if upload:
        # NAS 上的运维账号常见没有 home 目录，SFTP 落在 "/"；目标目录也可能刚被清过。
        # 先 mkdir -p，避免 put 直接 ENOENT。
        parent = posixpath.dirname(remote.rstrip("/"))
        if parent:
            _, out, _ = client.exec_command("mkdir -p '%s'" % parent)
            out.channel.recv_exit_status()
    sftp = client.open_sftp()
    try:
        if upload:
            sftp.put(local, remote)
            print("uploaded %s -> %s (%d bytes)" % (local, remote, os.path.getsize(local)))
        else:
            sftp.get(remote, local)
            print("downloaded %s -> %s (%d bytes)" % (remote, local, os.path.getsize(local)))
    finally:
        sftp.close()
    return 0


def main():
    p = argparse.ArgumentParser(add_help=True, description="password SSH helper")
    p.add_argument("action", choices=["exec", "put", "get", "probe"])
    p.add_argument("host")
    p.add_argument("paths", nargs="*", help="exec: [-- cmd]; put: local remote; get: remote local")
    p.add_argument("-p", "--password")
    p.add_argument("--port", type=int, default=22)
    p.add_argument("--user", default="root")
    p.add_argument("--timeout", type=int, default=180)
    args = p.parse_args()

    if args.action == "exec":
        cmd = " ".join(args.paths)
        if cmd.startswith("-- "):
            cmd = cmd[3:]
        if not cmd:
            sys.exit("exec needs a command, e.g. -- 'docker ps'")
    client = connect(args)
    try:
        if args.action == "probe":
            code = run(client, PROBE, args.timeout)
        elif args.action == "exec":
            code = run(client, cmd, args.timeout)
        else:
            if len(args.paths) != 2:
                sys.exit("%s needs two paths" % args.action)
            if args.action == "get":
                # get 的用法是 <remote> <local>，而 transfer() 的签名是 (local, remote)
                code = transfer(client, args.paths[1], args.paths[0], False)
            else:
                code = transfer(client, args.paths[0], args.paths[1], True)
    finally:
        client.close()
    sys.exit(code)


if __name__ == "__main__":
    main()
