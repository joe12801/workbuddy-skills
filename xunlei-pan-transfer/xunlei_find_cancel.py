# -*- coding: utf-8 -*-
"""只读：点开分享文件名看是否有管理弹窗；并从前端 JS 提取 share 相关 API 端点。"""
import json
import os
import re

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_cancel_api.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {"endpoints": [], "js_files": [], "dialog": {}}
    try:
        print("登录态:", x.check_login(navigate=True), flush=True)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)

        # 1. 点开文件名（只读），看弹窗/新页面
        try:
            x.page.locator("li.table-content-data-item").first.locator(
                "span.table-content-data-item-filename").click(timeout=8000)
            x.page.wait_for_timeout(3000)
            rep["dialog"]["url"] = x.page.url
            rep["dialog"]["body"] = x.page.locator("body").inner_text()[-1800:]
            rep["dialog"]["buttons"] = x.page.evaluate("""() => Array.from(
                document.querySelectorAll('button,a,[role="button"]'))
                .filter(e => (e.offsetWidth||e.offsetHeight))
                .map(e => (e.innerText||'').trim()).filter(Boolean).slice(0,60)""")
            print("点击文件名后 URL:", x.page.url, flush=True)
            print("按钮:", rep["dialog"]["buttons"][:35], flush=True)
            print("文本尾部:", rep["dialog"]["body"][-500:].replace("\n", " | "), flush=True)
        except Exception as e:
            print("点击文件名异常:", e, flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_share_detail.png"))

        # 2. 从已加载 JS 资源里找 share 端点
        js_urls = x.page.evaluate("""() => performance.getEntriesByType('resource')
            .map(e => e.name).filter(u => u.endsWith('.js') || u.includes('.js?'))""")
        rep["js_files"] = js_urls[:40]
        print("JS 文件数:", len(js_urls), flush=True)
        pat = re.compile(r"[\"'`]([^\"'`]{0,60}drive/v1/share[^\"'`]{0,80})[\"'`]")
        pat2 = re.compile(r"[\"'`](/drive/v1/[a-zA-Z0-9_/{}.$-]{2,80})[\"'`]")
        for u in js_urls:
            try:
                r = x.page.request.get(u, timeout=15000)
                if r.status != 200:
                    continue
                body = r.text()
                for m in pat.findall(body):
                    rep["endpoints"].append({"file": u.split("/")[-1][:60], "s": m})
                if "share" in body and ("delete" in body.lower() or "cancel" in body.lower()):
                    for m in pat2.findall(body):
                        if "share" in m:
                            rep["endpoints"].append({"file": u.split("/")[-1][:60], "s": m})
            except Exception:
                continue
        uniq = []
        for e in rep["endpoints"]:
            if e["s"] not in [q["s"] for q in uniq]:
                uniq.append(e)
        rep["endpoints"] = uniq[:80]
        print("\n=== 提取到的 share 端点 ===", flush=True)
        for e in rep["endpoints"]:
            print(" ", e["s"], "<-", e["file"], flush=True)
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    main()
