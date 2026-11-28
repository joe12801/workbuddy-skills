#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
夸克网盘客户端（网页端抓包 API）：列目录 / 递归遍历 / 取下载直链 / 流式下载 / 转存分享。

只依赖标准库。登录态来源优先级:
  1) 环境变量 QUARK_COOKIE
  2) 本脚本同目录 cookie.txt
  3) quark-drive 技能目录下的 cookie.txt（复用已有登录态）
  Cookie 关键字段: __pus / __puus / __kp / __kps
"""
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))

# 复用 quark-drive 技能的登录态（同一台机器上无需重复抓包）
_REUSE_COOKIE_PATHS = [
    os.path.join(HERE, "cookie.txt"),
    os.path.expanduser("~/.workbuddy/skills/quark-drive/scripts/cookie.txt"),
]

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36")

BASE = "https://drive-pc.quark.cn/1/clouddrive"
COMMON = "pr=ucpro&fr=pc&uc_param_str="

# 风控头（save 接口被拒时自动降级启用）
BX_HEADERS = {
    "bx-ua": "231!ymS35AmUzhG+jm/Bu+7j8y+jUqzVaiibY0fmDp4xx2j8ImTj432OeCgWcOEDl5hjZPgWQVoIVTJ1zmYY2c0geSrCMf/hIBUF3h2JdvoS88JCotHphCjkZIueFARvNWSlznATE5bbstbkae4EhBPKkMW61FUX/7OE0p2pXFLA3kTY4lkSZcnOsxDqIIi3rIyNgTmytTzpNb781v+Zw1wcs8baBEwjZCcGRRobbtMrIzKQcqTtuUafGQlka7A2dqtHS4+r+MMepADqk+I9xGdFhur6DJlCok+++4mWYi++6byOjOIzTIBDj+yt3IUA6nj0K4D/8UygrE9hrKG/807T9RDk3aiDSx9gPM+9jQc3SW3DDC0kGIZNbw493MEoaoJPnO8Iuq3XiCLRqRvNw9piXxo8os2rQN7sOspp+uQ4HH+MYJQFQIfDxURFMJYNdvnuZn4Fc2lZ89Yp1Ql9PmqMfo39jd4aAXepwl68BRO3b6VhYfdYgEfnaZSGCuwvqLQvLeNYYcbBBwKFVSK42jVhfCwPlWkYowYC2ng9OAP+aj/ddWhlbnaFaasIOuU6F7Apz7ukkk6PQ4Z/L5Qb8dNvdfQebXA8NdxO5B7bfFvPX0krjvK9rOA7dJjX+ZDP3kM57hoxQo33PRs1fHcR1A6K69ttBrQ9ckuh8/uuGJyMfADINk0GYBN9Bze1ss9/6OoyTInT/3nJUYl7aLlKnCB/8QF9bjjaeXw62R3SwaSqYdxKAZ5G1i4oNdRkuTn0T50b+qh8Jbs9HeBN+U95O/8hxW4kYW4WmmTbv1FvSjUSK2YrqEzLWPlMk6/435C3EEr8uxgk4qADKQjxzdE+XDwTQlU26Hbdg4eFocaj3BmvHKyvYJAuz4s/PZDubTSdcHKhXHHTsmoEYMD5Kqp+0tOBcxukkBn9OUbuIJvjsjGXs0EN30g5jxRly1nW7YmKhJzJrglQWtJ5xDEc0SxeZ5MHamP/orp1AIxZ0l5/EOn065fcBEEP2w8KMkGLJorPdm/uNmrnLb8KGhyOemfnWkIL2JCgb6qSIDEAJFlHdmGUscrjqHQ9aByi1iJ59BnVHNl5qXu4sZuh5C1jooHThGFAcIez5Fm5IVrnCirpIKpPfDJ2jEmRe87OskV0tx8fZATCxsRvH01Bo0vYC+v2C7Oa1GQ0iwDWvBQn6lRfHDid9qA6JULDD+wmoWiLXNh8JBmUxHfiMa4phwfY09Mi4Iuhr34waK2wIuxgNRdUq149c5w2AY5Cp5hYY1mmevLuXRvGifpF+MR5WVIbcBVJYytOLRCyuEvCfifeQKlsnTmAF2ieSS4KcId4vgLSZPnth3XPZjhqM7cFOTQkY4TFcvB1ASkEOkVTlywYcsYFh0lziwO7lB8d6oZfvhiymraO9ytL58haYL1JGUOzq/SzTsVSH7rSm9CU6NcUp/GanJvfDSSsBSMhYccwO8Z3bMw4hdxskXlf59dhYFO1hTwWsnRp0k0lUKkbcD2aRvicvZfN0kK8Tblxthhc+FLar8ym7rcehNGVQpBcDYXlHp5Z51TXbDU6btwlZ8S=",
}


class QuarkError(RuntimeError):
    pass


class QuarkRestricted(QuarkError):
    """非会员受限：重试无意义，应立即失败并提示用户。

    典型是 23018 download file size limit —— 夸克对 NORMAL 账号限制单文件下载大小，
    换 Cookie、等一会儿、重试都不会好，只能开通会员或改用官方客户端。
    """
    pass
def normalize_cookie(raw):
    """把各种来源的 Cookie 归一化成 'k=v; k=v' 请求头可用格式。
    支持: 浏览器复制整串 / curl Netscape cookie jar / 单行 JSON。"""
    s = (raw or "").strip()
    if not s:
        return ""
    # Netscape cookie jar: 制表符分隔，跳过注释行
    if "\t" in s and ("\n" in s):
        pairs = []
        for line in s.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7:
                pairs.append(f"{parts[5].strip()}={parts[6].strip()}")
            elif len(parts) == 6:
                pairs.append(f"{parts[4].strip()}={parts[5].strip()}")
        if pairs:
            return "; ".join(pairs)
    # JSON {"name":"k","value":"v"} 数组
    if s.startswith("["):
        try:
            arr = json.loads(s)
            pairs = [f"{i.get('name')}={i.get('value')}" for i in arr
                     if i.get("name") and i.get("value") is not None]
            if pairs:
                return "; ".join(pairs)
        except Exception:
            pass
    # 多行 'k=v' 逐行形式
    if "\n" in s and "=" in s and ";" not in s.split("\n")[0]:
        pairs = [ln.strip().rstrip(";") for ln in s.splitlines()
                 if ln.strip() and "=" in ln]
        if pairs:
            return "; ".join(pairs)
    return s.replace("\r", "").replace("\n", "")


class QuarkClient:
    def __init__(self, cookie=None, timeout=60, debug=False):
        self.cookie = normalize_cookie(cookie or self._load_cookie())
        self.timeout = timeout
        self.debug = debug or os.environ.get("DEBUG") == "1"
        self._refresh_at = time.time() + 100 * 60   # __puus 约 3 小时有效，提前刷新
        if not self.cookie:
            raise QuarkError(
                "缺少夸克 Cookie。请先执行 quark-drive 技能的 python get_cookie.py 抓取，"
                "或设置环境变量 QUARK_COOKIE。"
            )

    # ---------- 登录态 ----------
    @staticmethod
    def _load_cookie():
        env = os.environ.get("QUARK_COOKIE")
        if env:
            return env
        for p in _REUSE_COOKIE_PATHS:
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        c = f.read().strip()
                    if c:
                        return c
                except OSError:
                    pass
        return ""

    def cookie_health(self):
        """Cookie 完整性初检（不请求网络）。"""
        need = ["__pus", "__puus", "__kp", "__kps"]
        missing = [k for k in need if k not in self.cookie]
        return (not missing), missing

    # ---------- 底层请求 ----------
    def _headers(self):
        return {
            "accept": "application/json, text/plain, */*",
            "accept-language": "zh-CN,zh;q=0.9",
            "content-type": "application/json",
            "origin": "https://pan.quark.cn",
            "referer": "https://pan.quark.cn/",
            "user-agent": UA,
            "cookie": self.cookie,
        }

    def call(self, url, body=None, extra_headers=None, timeout=None):
        headers = self._headers()
        if extra_headers:
            headers.update(extra_headers)
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if data else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                self._merge_set_cookie(r.headers)
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            try:
                self._merge_set_cookie(e.headers)
                raw = e.read().decode("utf-8", "replace")
            except QuarkError:
                raise
            except Exception:
                raise QuarkError(f"HTTP {e.code} {url.split('?')[0]}")
        except urllib.error.URLError as e:
            raise QuarkError(f"网络错误: {e.reason}")
        if self.debug:
            print(f"[DEBUG] {url.split('?')[0].rsplit('/', 1)[-1]} -> {raw[:300]}", file=sys.stderr)
        try:
            return json.loads(raw)
        except Exception:
            raise QuarkError(f"非 JSON 响应: {raw[:200]}")

    def _merge_set_cookie(self, headers):
        """服务端会下发新的 __puus/__pus，合并进内存 Cookie 延续会话。"""
        if not headers:
            return
        try:
            raw = headers.get_all("Set-Cookie") or []
        except Exception:
            sc = headers.get("Set-Cookie")
            raw = [sc] if sc else []
        if not raw:
            return
        jar = self._cookie_dict()
        changed = False
        for line in raw:
            first = line.split(";", 1)[0]
            if "=" not in first:
                continue
            k, v = first.split("=", 1)
            k, v = k.strip(), v.strip()
            if k in ("__puus", "__pus", "__kp", "__kps") and v:
                if jar.get(k) != v:
                    jar[k] = v
                    changed = True
        if changed:
            self.cookie = "; ".join(f"{k}={v}" for k, v in jar.items())

    def _cookie_dict(self):
        d = {}
        for seg in (self.cookie or "").split(";"):
            if "=" in seg:
                k, v = seg.split("=", 1)
                d[k.strip()] = v.strip()
        return d

    def maybe_refresh(self):
        """__puus 约 3 小时失效；到点发一次不带 __puus 的请求让服务端重新下发。"""
        if time.time() < self._refresh_at:
            return
        self._refresh_at = time.time() + 100 * 60
        jar = self._cookie_dict()
        old = jar.pop("__puus", None)
        if not old:
            return
        stripped = "; ".join(f"{k}={v}" for k, v in jar.items())
        backup = self.cookie
        self.cookie = stripped
        try:
            self.call(f"{BASE}/config?{COMMON}")
        except QuarkError:
            pass
        finally:
            if "__puus" not in self._cookie_dict():
                self.cookie = backup

    def _ok(self, r, what):
        if r.get("code") != 0:
            code = r.get("code")
            msg = r.get("message") or r.get("error") or ""
            if code in (31001, 31023, 401):
                raise QuarkError(f"{what}失败[{code}] {msg}（Cookie 可能已过期，请重新抓取）")
            raise QuarkError(f"{what}失败[{code}] {msg}")
        return r.get("data") or {}

    # ---------- 目录 / 容量 ----------
    def list_dir(self, fid="0", page=1, size=100):
        q = urllib.parse.urlencode({
            "pr": "ucpro", "fr": "pc", "uc_param_str": "", "pdir_fid": fid,
            "_page": str(page), "_size": str(size), "_fetch_total": "1",
            "_sort": "file_type:asc,file_name:asc",
        })
        return self._ok(self.call(f"{BASE}/file/sort?{q}"), "列目录")

    def iter_dir(self, fid="0", size=200):
        page = 1
        while True:
            d = self.list_dir(fid, page=page, size=size)
            items = d.get("list") or []
            for it in items:
                yield it
            total = (d.get("_metadata") or {}).get("total") or 0
            if not items or page * size >= int(total or 0):
                break
            page += 1

    def walk(self, fid="0", prefix="", max_files=0, on_progress=None):
        """递归遍历目录，返回 [{'rel','fid','size','dir'}]（只含文件）。"""
        out = []
        for it in self.iter_dir(fid):
            name = it.get("file_name") or ""
            rel = f"{prefix}/{name}" if prefix else name
            if it.get("dir"):
                out.extend(self.walk(it["fid"], rel, max_files, on_progress))
            else:
                out.append({"rel": rel, "fid": it["fid"],
                            "size": int(it.get("size") or 0), "dir": False})
                if on_progress and len(out) % 50 == 0:
                    on_progress(len(out), rel)
                if max_files and len(out) >= max_files:
                    return out
        return out

    def stat(self, fid):
        """单个文件/目录的元信息。"""
        r = self.call(f"{BASE}/file/info?{COMMON}&fid={fid}")
        d = self._ok(r, "查询文件信息")
        return d if isinstance(d, dict) else {}

    def capacity(self):
        d = self._ok(self.call(
            f"{BASE}/member?{COMMON}&_ch=home&fetch_share=true"), "查询容量")
        t = d.get("total_capacity") or 0
        u = d.get("use_capacity") or 0
        return {"used": u, "total": t,
                "percent": round(u / t * 100, 2) if t else 0,
                "save_remains": (d.get("member") or {}).get("file_save_to_remains")}

    def member_vip(self):
        d = self._ok(self.call(f"{BASE}/member?{COMMON}&_ch=home"), "查询会员")
        m = d.get("member") or {}
        return {"vip_type": m.get("vip_type") or m.get("member_type"),
                "nickname": (d.get("nickname") or ""), "raw": m}

    def mkdir(self, name, pdir_fid="0"):
        r = self.call(f"{BASE}/file?{COMMON}", {
            "pdir_fid": pdir_fid, "file_name": name,
            "dir_path": "", "dir_init_lock": False})
        return self._ok(r, "新建目录").get("fid")

    def delete(self, fids, to_trash=True):
        if isinstance(fids, str):
            fids = [fids]
        r = self.call(f"{BASE}/file/delete?{COMMON}",
                      {"action": 2, "filelist": fids, "to_trash": to_trash})
        d = self._ok(r, "删除")
        tid = d.get("task_id")
        return self.poll_task(tid) if tid else d

    # ---------- 任务轮询 ----------
    def poll_task(self, task_id, max_retry=120, interval=1.5):
        for i in range(max_retry):
            r = self.call(f"{BASE}/task?{COMMON}&task_id={task_id}&retry_index={i}")
            d = r.get("data") or {}
            st = d.get("status")
            if st == 2:
                return d
            if st == 3:
                raise QuarkError(f"任务终态失败: code={r.get('code')} msg={r.get('message')}")
            if st is not None and st < 0:
                raise QuarkError(f"任务失败: {json.dumps(r, ensure_ascii=False)[:200]}")
            time.sleep(interval)
        raise QuarkError("任务轮询超时")

    # ---------- 下载直链 ----------
    def download_urls(self, fids, batch=1, gap=0.3):
        """批量换取下载直链，返回 {fid: url}。
        默认逐个取（batch=1）：夸克一次传太多 fid 会整批报错，且直链有时效。"""
        if isinstance(fids, str):
            fids = [fids]
        out = {}
        for i in range(0, len(fids), max(1, batch)):
            chunk = fids[i:i + max(1, batch)]
            r = self.call(f"{BASE}/file/download?{COMMON}", {"fids": chunk})
            if r.get("code") != 0:
                code, msg = r.get("code"), r.get("message") or ""
                if code in (23018, 41010) or "会员" in msg or "size limit" in msg.lower():
                    raise QuarkRestricted(
                        f"获取下载直链失败[{code}] {msg}\n"
                        f"    → 夸克对非会员限制单个文件的下载大小（本账号 member_type=NORMAL）。\n"
                        f"    → 这不是 Cookie 失效，重试无效；需开通夸克会员，或改用夸克官方客户端手动下载。")
                raise QuarkError(f"获取下载直链失败[{code}] {msg}")
            for item in (r.get("data") or []):
                f = item.get("fid")
                url = item.get("download_url") or item.get("url")
                if f and url:
                    out[f] = url
            if i + max(1, batch) < len(fids):
                time.sleep(gap)
        return out

    # ---------- 下载直链 ----------
    def download_file(self, fid, local_path, size_hint=0, chunk=1 << 20,
                      retries=3, progress=None):
        """流式下载到 local_path（支持断点续传）。返回实际字节数。
        注意：直链签名绑定取链时的 Cookie，下载头必须用同一份快照。"""
        os.makedirs(os.path.dirname(os.path.abspath(local_path)) or ".", exist_ok=True)
        part = local_path + ".part"
        for attempt in range(1, retries + 1):
            try:
                self.maybe_refresh()
                cookie_snapshot = self.cookie
                urls = self.download_urls([fid])
                url = urls.get(fid)
                if not url:
                    raise QuarkError("接口未返回下载直链")
                start = os.path.getsize(part) if os.path.exists(part) else 0
                if size_hint and start >= size_hint:
                    os.replace(part, local_path)
                    return start
                headers = {
                    "user-agent": UA,
                    "referer": "https://pan.quark.cn/",
                    "cookie": cookie_snapshot,
                    "accept": "*/*",
                }
                if start:
                    headers["Range"] = f"bytes={start}-"
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=300) as r, open(part, "ab") as f:
                    done = start
                    last = time.time()
                    while True:
                        buf = r.read(chunk)
                        if not buf:
                            break
                        f.write(buf)
                        done += len(buf)
                        if progress:
                            now = time.time()
                            if now - last > 0.5:
                                progress(done, size_hint)
                                last = now
                        if size_hint and done > size_hint:
                            break
                got = os.path.getsize(part)
                if size_hint and got != size_hint:
                    if attempt < retries:
                        # 大小不符，丢掉重来
                        os.remove(part)
                        time.sleep(2 * attempt)
                        continue
                    raise QuarkError(f"下载大小不符: 期望 {size_hint} 实得 {got}")
                os.replace(part, local_path)
                if progress:
                    progress(got, size_hint or got)
                return got
            except QuarkRestricted:
                # 非会员受限，重试只会白等，直接抛出
                raise
            except (urllib.error.URLError, urllib.error.HTTPError, OSError, QuarkError) as e:
                if attempt >= retries:
                    raise QuarkError(f"下载失败({attempt}次): {e}")
                time.sleep(2 * attempt)
        raise QuarkError("下载失败")

    # ---------- 转存分享 ----------
    def get_stoken(self, pwd_id, passcode=""):
        r = self.call(f"{BASE}/share/sharepage/token?{COMMON}",
                      {"pwd_id": pwd_id, "passcode": passcode})
        return self._ok(r, "获取 stoken").get("stoken")

    def save_share(self, pwd_id, stoken, to_pdir_fid, use_bx=False):
        url = "https://drive-h.quark.cn/1/clouddrive/share/sharepage/save?" + COMMON
        body = {"pwd_id": pwd_id, "stoken": stoken, "pdir_fid": "0",
                "to_pdir_fid": to_pdir_fid, "pdir_save_all": True, "scene": "link"}
        r = self.call(url, body, extra_headers=BX_HEADERS if use_bx else None)
        if r.get("code") != 0:
            return None, r
        return (r.get("data") or {}).get("task_id"), r

    def save_share_all(self, pwd_id, passcode="", to_pdir_fid="0", log=print):
        """把整个分享转存到自己的 to_pdir_fid，返回 task data。"""
        stoken = self.get_stoken(pwd_id, passcode)
        tid, resp = self.save_share(pwd_id, stoken, to_pdir_fid, use_bx=False)
        if tid is None:
            log(f"   无风控头被拒[{resp.get('code')}] {resp.get('message')}，带风控头重试")
            tid, resp = self.save_share(pwd_id, stoken, to_pdir_fid, use_bx=True)
            if tid is None:
                raise QuarkError(f"转存失败[{resp.get('code')}] {resp.get('message')}")
        return self.poll_task(tid)

    def peek_share(self, pwd_id, pdir_fid="0", passcode=""):
        """预览分享（不转存），返回顶层列表。"""
        stoken = self.get_stoken(pwd_id, passcode)
        st = urllib.parse.quote(stoken)
        q = (f"{COMMON}&pwd_id={pwd_id}&pdir_fid={pdir_fid}&stoken={st}"
             f"&_page=1&_size=200")
        r = self.call(f"{BASE}/share/sharepage/detail?{q}")
        return self._ok(r, "预览分享").get("list") or []


def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}TB"


def parse_share(text):
    """从分享链接或纯 pwd_id 中解析 (pwd_id, passcode)。"""
    text = (text or "").strip()
    pwd_id, passcode = "", ""
    m = re.search(r"/s/([0-9a-zA-Z]+)", text)
    if m:
        pwd_id = m.group(1)
    elif re.fullmatch(r"[0-9a-zA-Z]{6,32}", text):
        pwd_id = text
    m2 = re.search(r"[?&]pwd=([0-9a-zA-Z]{4})", text)
    if m2:
        passcode = m2.group(1)
    return pwd_id, passcode
