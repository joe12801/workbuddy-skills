# -*- coding: utf-8 -*-
"""只读：列出迅雷云盘本次测试残留（分享记录 + 转存文件夹），不做任何删除。"""
import json
import os

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_residue.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"
TARGET_SID = "VP62qRCUyIWl7vuirWmxRcVjA1"
TARGET_FOLDER = "AI短剧入门教程"


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {"login": False, "shares": {}, "root": [], "folder_check": {}}
    try:
        rep["login"] = x.check_login(navigate=True)
        print("登录态:", rep["login"], flush=True)

        # ---------- 1. 我的分享 ----------
        responses = []

        def on_resp(r):
            try:
                if "api-pan.xunlei.com" in r.url and "share" in r.url:
                    responses.append({"url": r.url[:240], "status": r.status,
                                      "body": r.text()[:10000]})
            except Exception:
                pass

        x.page.on("response", on_resp)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)
        rep["shares"]["url"] = x.page.url
        rep["shares"]["body"] = x.page.locator("body").inner_text()[:2500]
        rep["shares"]["buttons"] = x.page.evaluate("""() => Array.from(
            document.querySelectorAll('button,[role="button"],a'))
            .map(e => (e.innerText||'').trim()).filter(t => t && t.length < 25).slice(0,80)""")
        rep["shares"]["rows"] = x.page.evaluate("""() => Array.from(
            document.querySelectorAll('[class*="SourceListItem__item"],tr[data-id],li[class*="item"]'))
            .map(e => (e.innerText||'').trim().replace(/\\s+/g,' ').slice(0,180))
            .filter(Boolean).slice(0,40)""")
        rep["shares"]["api"] = responses
        rep["shares"]["target_in_body"] = TARGET_SID in json.dumps(rep["shares"], ensure_ascii=False)
        print("分享页:", x.page.url, flush=True)
        print("分享页按钮:", rep["shares"]["buttons"][:35], flush=True)
        print("分享行数:", len(rep["shares"]["rows"]), flush=True)
        for i, r in enumerate(rep["shares"]["rows"][:12]):
            print("  ", i, repr(r[:110]), flush=True)
        print("目标分享ID出现:", rep["shares"]["target_in_body"], flush=True)

        # ---------- 2. 根目录 ----------
        x._goto_root()
        x.page.wait_for_timeout(3500)
        rows = x._rows()
        rep["root"] = [x._row_name(r) for r in rows]
        hits = [r for r in rows if x._row_name(r) == TARGET_FOLDER]
        print("\n根目录行数:", len(rows), "目标文件夹命中:", len(hits), flush=True)
        for i, n in enumerate(rep["root"][:15]):
            print("  ", i, repr(n), flush=True)
        rep["folder_check"] = {"count": len(hits)}

        # 进目标文件夹核对内容（只读）
        if len(hits) == 1:
            before = x.page.url
            try:
                (hits[0].query_selector('[class*="name"]') or hits[0]).dblclick()
                x.page.wait_for_timeout(3500)
                names = [x._row_name(r) for r in x._rows()]
                rep["folder_check"]["children"] = names
                rep["folder_check"]["url"] = x.page.url
                print("文件夹内条目数:", len(names), "前几项:", names[:6], flush=True)
            except Exception as e:
                print("进入文件夹异常:", e, flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_residue.png"))
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    main()
