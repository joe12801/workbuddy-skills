#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bdpan CLI 封装（百度网盘官方 Skill CLI 3.9+）。

只做三件事：定位可执行文件、探测登录态、上传单个文件并严格判定成功。
成功判定遵循 CLI 契约：--json 输出中 code == 0 且 data.saved_path 非空（失败也可能退出码 0）。
"""
import json
import os
import shutil
import subprocess
import sys

CANDIDATES = [
    os.path.expanduser("~/.local/bin/bdpan"),
    os.path.expanduser("~/bin/bdpan"),
    os.path.expanduser("~/.bdpan/bdpan"),
    "/usr/local/bin/bdpan",
    "/opt/homebrew/bin/bdpan",
    # Windows
    os.path.expandvars(r"%LOCALAPPDATA%\bdpan\bdpan.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\bdpan\bdpan"),
]


class BdpanError(RuntimeError):
    pass


def find_bdpan(explicit=None):
    if explicit:
        if os.path.exists(explicit):
            return explicit
        raise BdpanError(f"指定的 bdpan 不存在: {explicit}")
    p = shutil.which("bdpan")
    if p:
        return p
    for c in CANDIDATES:
        if c and os.path.exists(c):
            return c
    raise BdpanError(
        "未找到 bdpan CLI。请先安装百度网盘 Skill：\n"
        "  npx skills add https://github.com/baidu-netdisk/bdpan-storage/skills --skill baidu-drive\n"
        "安装后执行其 scripts/login.sh 完成授权，或用 --bdpan 指定可执行文件路径。"
    )


class BdpanClient:
    def __init__(self, binary=None, timeout=1800, verbose=False):
        self.bin = find_bdpan(binary)
        self.timeout = timeout
        self.verbose = verbose

    def _argv0(self):
        """支持把 .py 脚本当作 bdpan 入口（用于测试或自定义包装）。"""
        if self.bin.lower().endswith(".py"):
            return [sys.executable, self.bin]
        return [self.bin]

    # ---------- 基础执行 ----------
    def run(self, args, timeout=None, check_json=True):
        cmd = self._argv0() + args + ["--json", "--no-check-update"]
        if self.verbose:
            print(f"[bdpan] {' '.join(args)}", file=sys.stderr)
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout or self.timeout,
                               env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        except subprocess.TimeoutExpired:
            raise BdpanError(f"bdpan 执行超时（{timeout or self.timeout}s）: {' '.join(args)}")
        out = (p.stdout or b"").decode("utf-8", "replace").strip()
        err = (p.stderr or b"").decode("utf-8", "replace").strip()
        if not check_json:
            return {"_raw": out + err, "_rc": p.returncode}
        data = None
        if out:
            try:
                data = json.loads(out)
            except Exception:
                # 有时前面有日志行，取最后一个 { 或 [ 开始的片段
                for ch in ("{", "["):
                    i = out.rfind(ch)
                    if i >= 0:
                        try:
                            data = json.loads(out[i:])
                            break
                        except Exception:
                            data = None
        if data is None:
            data = {"_raw": (out or err)[:500], "_rc": p.returncode, "code": -1}
        if isinstance(data, list):
            # ls 等命令顶层直接是数组，包一层以统一处理
            return {"code": 0, "items": data, "_rc": p.returncode, "_list": True}
        if "code" not in data:
            # bdpan 不同子命令返回风格不一致：mkdir/whoami 用 status:"ok"，
            # upload/ls 用 code:0。这里统一归一化成 code，避免误判。
            st = str(data.get("status") or "").lower()
            if st in ("ok", "success", "succeeded"):
                data["code"] = 0
            elif st in ("error", "failed", "fail"):
                data["code"] = 1
                data.setdefault("error", data.get("message") or st)
        data.setdefault("_rc", p.returncode)
        if err and "code" not in data:
            data["_stderr"] = err[:300]
        return data

    # ---------- 状态 ----------
    def version(self):
        d = self.run(["version"])
        if isinstance(d.get("data"), dict):
            v = d["data"].get("version") or d["data"].get("Version")
            if v:
                return str(v)
        if d.get("version"):
            return str(d["version"])
        raw = d.get("_raw") or ""
        for line in raw.splitlines():
            if "bdpan" in line.lower() and any(c.isdigit() for c in line):
                return line.strip()
        return raw.strip().splitlines()[0] if raw.strip() else "?"

    def whoami(self):
        d = self.run(["whoami"])
        return {"ok": bool(d.get("authenticated")) and bool(d.get("has_valid_token")),
                "raw": d}

    def require_login(self):
        w = self.whoami()
        if not w["ok"]:
            raise BdpanError(
                "百度网盘未登录。请运行百度网盘 Skill 的登录脚本完成授权：\n"
                "  bash <baidu-drive skill>/scripts/login.sh\n"
                "（不要直接执行 bdpan login）"
            )
        return w

    def quota(self):
        d = self.run(["quota"])
        if d.get("code") not in (0, None):
            raise BdpanError(f"容量查询失败: {d.get('error') or d}")
        return d.get("data") or d

    # ---------- 远端操作 ----------
    def mkdir(self, path):
        """path 相对 /apps/bdpan/。已存在时 CLI 一般返回 code 0 或冲突，均视为可用。"""
        d = self.run(["mkdir", path])
        code = d.get("code")
        if code == 0:
            return True
        err = (d.get("error") or d.get("_raw") or "")
        if "已存在" in err or "exist" in err.lower():
            return True
        raise BdpanError(f"创建远端目录失败 {path}: {err}")

    def ensure_dir(self, path):
        """逐级 mkdir -p。"""
        if not path or path in (".", "/"):
            return True
        parts = [p for p in path.strip("/").split("/") if p]
        cur = ""
        for p in parts:
            cur = f"{cur}/{p}" if cur else p
            try:
                self.mkdir(cur)
            except BdpanError as e:
                # 目录已存在或并发创建，继续
                if "exist" in str(e).lower() or "已存在" in str(e):
                    continue
                raise
        return True

    def upload(self, local, remote, overwrite=False, timeout=None):
        """上传单文件。remote 相对 /apps/bdpan/，形如 dir/sub/file.ext（不能以 / 结尾）。
        返回 dict：ok / saved_path / error / raw。"""
        if not os.path.isfile(local):
            raise BdpanError(f"本地文件不存在: {local}")
        if remote.endswith("/"):
            raise BdpanError(f"远端路径不能以 / 结尾: {remote}")
        args = ["upload", local, remote]
        if overwrite:
            args.append("--overwrite")
        d = self.run(args, timeout=timeout)
        ok = d.get("code") == 0 and bool((d.get("data") or {}).get("saved_path"))
        return {
            "ok": ok,
            "saved_path": (d.get("data") or {}).get("saved_path"),
            "error": d.get("error") or (None if ok else d.get("_raw")),
            "raw": d,
        }

    def ls(self, path="", limit=1000, start=0, folder_only=False):
        args = ["ls"]
        if path:
            args.append(path)
        args += ["--limit", str(limit), "--start", str(start)]
        if folder_only:
            args.append("--folder")
        d = self.run(args)
        if d.get("code") not in (0, None):
            raise BdpanError(f"列远端目录失败: {d.get('error') or d.get('_raw') or d}")
        if d.get("_list"):
            return d.get("items") or []
        data = d.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("list") or data.get("items") or []
        if isinstance(d.get("items"), list):
            return d["items"]
        return []
