#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
夸克扫码登录：截出二维码给用户扫，扫完自动抓 Cookie 落盘。

原理：起一个带 CDP 调试端口的 headless Chrome，打开 pan.quark.cn，
截取登录二维码区域，然后轮询页面是否进入网盘主界面；登录成功后
通过 CDP 的 Network.getAllCookies 拉 Cookie，再调 member 接口验证，写入 cookie.txt。

用法:
  python quark_qr_login.py                 # 出二维码 → 等扫码 → 写 cookie.txt
  python quark_qr_login.py --timeout 600   # 延长等待（秒）
  python quark_qr_login.py --check         # 只检查现有 Cookie 是否有效
  python quark_qr_login.py --shot-only     # 只截图二维码，不等待（用于对外展示）

依赖: 本机 Chrome/Edge + websocket-client（pip install websocket-client）
"""
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
COOKIE_FILE = os.path.join(HERE, "cookie.txt")
PAN_URL = "https://pan.quark.cn/"
PORT = 9333

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]


def find_browser():
    for p in CHROME_CANDIDATES:
        if os.path.exists(p):
            return p
    for name in ("chrome", "chromium", "msedge", "google-chrome"):
        p = shutil.which(name)
        if p:
            return p
    raise RuntimeError("找不到 Chrome/Edge。请安装其中之一，或用 --check 手动填 cookie.txt。")


class CDP:
    """极简 Chrome DevTools Protocol 客户端。"""

    def __init__(self, port=PORT, timeout=20):
        self.port = port
        self.timeout = timeout
        self.ws = None
        self.seq = 0
        self._wait_ready()

    def _wait_ready(self, seconds=25):
        deadline = time.time() + seconds
        last = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version",
                                            timeout=2) as r:
                    info = json.loads(r.read().decode())
                return info
            except Exception as e:
                last = e
                time.sleep(0.4)
        raise RuntimeError(f"Chrome 调试端口未就绪: {last}")

    def tabs(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=5) as r:
            return json.loads(r.read().decode())

    def connect(self, url_match=None):
        import websocket
        tabs = [t for t in self.tabs() if t.get("type") == "page"]
        if url_match:
            picked = [t for t in tabs if url_match in (t.get("url") or "")]
            tabs = picked or tabs
        if not tabs:
            raise RuntimeError("没有可用的页面标签")
        self.ws = websocket.create_connection(
            tabs[0]["webSocketDebuggerUrl"],
            timeout=self.timeout,
            max_size=64 * 1024 * 1024,
            enable_multithread=True,
        )
        return tabs[0]

    def send(self, method, **params):
        self.seq += 1
        mid = self.seq
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} 失败: {msg['error']}")
                return msg.get("result") or {}

    def js(self, expr):
        r = self.send("Runtime.evaluate", expression=expr, returnByValue=True,
                      awaitPromise=True)
        res = r.get("result") or {}
        if res.get("subtype") == "error":
            raise RuntimeError(res.get("description") or "JS 执行失败")
        return res.get("value")

    def goto(self, url, wait=3.5):
        self.send("Page.enable")
        self.send("Page.navigate", url=url)
        time.sleep(wait)

    def shot(self, clip=None, full=False):
        kw = {"format": "png", "captureBeyondViewport": full}
        if clip:
            kw["clip"] = {"x": clip[0], "y": clip[1], "width": clip[2],
                          "height": clip[3], "scale": 2}
        r = self.send("Page.captureScreenshot", **kw)
        return base64.b64decode(r["data"])

    def cookies(self):
        r = self.send("Network.getAllCookies")
        return r.get("cookies") or []

    def close(self):
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass


def launch_browser(binary, profile, headless=True):
    args = [
        binary,
        f"--remote-debugging-port={PORT}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--window-size=1280,1000",
        PAN_URL,
    ]
    if headless:
        args.insert(1, "--headless=new")
        args.insert(2, "--disable-gpu")
        args.insert(3, "--hide-scrollbars")
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008  # DETACHED_PROCESS
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, **kwargs)
    return proc


def find_qr_box(cdp):
    """在页面里定位二维码 canvas/img 的屏幕位置。"""
    expr = r"""
    (() => {
      const cands = [...document.querySelectorAll('canvas, img, .qrcode, [class*=qr]')];
      let best = null;
      for (const el of cands) {
        const r = el.getBoundingClientRect();
        if (r.width < 100 || r.height < 100) continue;
        if (Math.abs(r.width - r.height) > 40) continue;
        if (!best || r.width * r.height > best.w * best.h) {
          best = {x: r.left, y: r.top, w: r.width, h: r.height,
                  tag: el.tagName, cls: el.className};
        }
      }
      return best;
    })()
    """
    return cdp.js(expr)


def page_state(cdp):
    txt = cdp.js("document.body ? document.body.innerText.slice(0,3000) : ''") or ""
    url = cdp.js("location.href") or ""
    logged = ("全部文件" in txt) or ("传输列表" in txt and "回收站" in txt)
    need_scan = ("扫码登录" in txt) or ("夸克网盘APP" in txt.upper()) or ("请使用" in txt and "扫码" in txt)
    return {"logged": logged, "need_scan": need_scan, "url": url, "text": txt[:400]}


def verify(cookie):
    url = ("https://drive-pc.quark.cn/1/clouddrive/member?pr=ucpro&fr=pc"
           "&uc_param_str=&_ch=home&fetch_share=true")
    req = urllib.request.Request(url, headers={
        "accept": "application/json, text/plain, */*",
        "user-agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/151.0.0.0 Safari/537.36"),
        "cookie": cookie,
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        if d.get("code") == 0:
            data = d.get("data") or {}
            t = data.get("total_capacity") or 0
            u = data.get("use_capacity") or 0
            return True, {"total_gb": round(t / 1024**3, 2),
                          "used_gb": round(u / 1024**3, 2)}
        return False, d.get("message") or f"code={d.get('code')}"
    except Exception as e:
        return False, str(e)


def check_existing():
    if not os.path.exists(COOKIE_FILE):
        print("未有 cookie.txt")
        return False
    ck = open(COOKIE_FILE, encoding="utf-8").read().strip()
    ok, info = verify(ck)
    print("Cookie 校验:", "✅ 有效" if ok else f"❌ 无效（{info}）")
    if ok:
        print("  容量:", info)
    return ok


def usage():
    print(__doc__.strip())


def main():
    args = sys.argv[1:]
    if not args:
        pass
    elif "--help" in args or "-h" in args:
        usage()
        return 0
    elif "--check" in args:
        return 0 if check_existing() else 1
    timeout = 420
    if "--timeout" in args:
        timeout = int(args[args.index("--timeout") + 1])
    shot_only = "--shot-only" in args
    headless = "--headed" not in args

    binary = find_browser()
    suffix = args[args.index("--profile-suffix") + 1] if "--profile-suffix" in args else ""
    profile = os.path.join(tempfile.gettempdir(),
                           f"quark_qr_profile{('_' + suffix) if suffix else ''}")
    print(f"浏览器: {binary}")
    proc = launch_browser(binary, profile, headless=headless)
    cdp = None
    try:
        cdp = CDP()
        cdp.connect(PAN_URL.rstrip("/"))
        cdp.goto(PAN_URL, wait=5.0)

        st = page_state(cdp)
        print("页面状态:", "已登录" if st["logged"] else
              ("需要扫码" if st["need_scan"] else "未知"))
        if st["logged"]:
            print("浏览器里已有登录态，直接抓 Cookie")

        qr_path = os.path.join(tempfile.gettempdir(), "quark_login_qr.png")
        if not st["logged"]:
            box = find_qr_box(cdp)
            if box:
                pad = 12
                clip = (max(0, box["x"] - pad), max(0, box["y"] - pad),
                        box["w"] + pad * 2, box["h"] + pad * 2)
                png = cdp.shot(clip=clip)
                with open(qr_path, "wb") as f:
                    f.write(png)
                print(f"QR_IMAGE={qr_path}")
            else:
                png = cdp.shot(full=False)
                with open(qr_path, "wb") as f:
                    f.write(png)
                print(f"QR_IMAGE={qr_path}  (未精确定位二维码，已截整屏)")

        if shot_only:
            print("仅截图模式，浏览器保持运行中（端口 %d）" % PORT)
            return 0

        print(f"等待扫码登录，最多 {timeout} 秒 ...")
        deadline = time.time() + timeout
        last_beat = 0
        while time.time() < deadline:
            time.sleep(3)
            try:
                st = page_state(cdp)
            except Exception:
                continue
            if st["logged"]:
                print("✅ 检测到登录成功")
                break
            if time.time() - last_beat > 15:
                left = int(deadline - time.time())
                print(f"   等待中... 剩余 {left}s", flush=True)
                last_beat = time.time()
        else:
            print("❌ 等待扫码超时")
            return 1

        time.sleep(1.5)
        ck = cdp.cookies()
        quark = [c for c in ck if "quark" in (c.get("domain") or "")]
        pairs, seen = [], set()
        for c in sorted(quark, key=lambda x: len(x.get("domain") or ""), reverse=True):
            n = c.get("name")
            if n in seen:
                continue
            seen.add(n)
            pairs.append(f"{n}={c.get('value')}")
        cookie = "; ".join(pairs)
        print(f"抓到 {len(pairs)} 个字段")

        key_ok = all(f"{k}=" in cookie for k in ("__pus", "__puus", "__kp", "__kps"))
        if not key_ok:
            print("⚠️ 缺少 __pus/__puus/__kp/__kps，登录态可能不完整")
        ok, info = verify(cookie)
        if not ok:
            print(f"❌ member 接口校验失败: {info}")
            return 1
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            f.write(cookie)
        print(f"✅ Cookie 有效并已写入 {COOKIE_FILE}")
        print(f"   容量: {info}")
        return 0
    finally:
        if cdp:
            cdp.close()
        try:
            proc.terminate()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
