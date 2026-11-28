# -*- coding: utf-8 -*-
"""删除迅雷云盘中本次转存的「AI短剧入门教程」文件夹（会进回收站，可恢复）。

默认 dry-run 只校验不下发；加 --apply 才真正删除。
"""
import json
import os
import sys

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_delete_folder.json")
TARGET = "AI短剧入门教程"
EXPECT_CHILDREN = {"01-短剧制作快速入门", "02-AI真人短剧全流程（8节）",
                   "03-传智AI视频创作入门（33节）"}


def visible_texts(page):
    return page.evaluate("""() => Array.from(
        document.querySelectorAll('button,[role="button"],a,span,div,li'))
        .filter(e => (e.offsetWidth||e.offsetHeight))
        .map(e => (e.innerText||'').trim())
        .filter(t => t && t.length <= 12).slice(0,150)""")


def click_text(page, text):
    return page.evaluate("""(text) => {
      const vis = e => (e.offsetWidth||e.offsetHeight);
      const all = Array.from(document.querySelectorAll('button,a,span,div,li'))
        .filter(e => (e.innerText||'').trim() === text && vis(e));
      const btn = all.filter(e => e.tagName === 'BUTTON' || e.getAttribute('role') === 'button');
      const t = btn.length ? btn[btn.length-1] : all[all.length-1];
      if (!t) return false;
      t.click();
      return true;
    }""", text)


def main():
    apply_mode = "--apply" in sys.argv
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {"mode": "apply" if apply_mode else "dry-run", "root_before": [],
           "children": [], "checks": {}, "root_after": [], "api": []}
    try:
        def on_resp(r):
            try:
                if "api-pan.xunlei.com" in r.url and r.request.method in ("POST", "DELETE", "PATCH"):
                    rep["api"].append({"method": r.request.method, "url": r.url[:220],
                                       "status": r.status, "body": r.text()[:500]})
            except Exception:
                pass

        x.page.on("response", on_resp)
        print("登录态:", x.check_login(navigate=True), flush=True)
        x._goto_root()
        x.page.wait_for_timeout(3500)
        rows = x._rows()
        rep["root_before"] = [x._row_name(r) for r in rows]
        hits = [r for r in rows if x._row_name(r) == TARGET]
        rep["checks"]["root_hits"] = len(hits)
        print("根目录行数:", len(rows), "目标命中:", len(hits), flush=True)
        if len(hits) != 1:
            print("!! 目标文件夹不是恰好 1 个，中止", flush=True)
            return 2

        # 进文件夹核对内容，确认是本次转存的那一个
        before_url = x.page.url
        (hits[0].query_selector('[class*="name"]') or hits[0]).dblclick()
        x.page.wait_for_timeout(3500)
        children = [x._row_name(r) for r in x._rows()]
        rep["children"] = children
        rep["checks"]["children_match"] = EXPECT_CHILDREN.issubset(set(children))
        print("子目录:", children, flush=True)
        print("内容核对:", rep["checks"]["children_match"], flush=True)
        if not rep["checks"]["children_match"]:
            print("!! 内容与本次转存不符，中止删除", flush=True)
            return 3
        x._goto_root()
        x.page.wait_for_timeout(3000)

        rows = x._rows()
        hits = [r for r in rows if x._row_name(r) == TARGET]
        if len(hits) != 1:
            print("!! 回到根目录后校验失败，中止", flush=True)
            return 4
        x._check_row(hits[0])
        x.page.wait_for_timeout(1200)
        texts = visible_texts(x.page)
        rep["buttons_after_check"] = texts
        rep["checks"]["delete_visible"] = "删除" in texts
        print("勾选后是否出现删除:", rep["checks"]["delete_visible"], flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_delete_before.png"))

        if not apply_mode:
            print("DRY-RUN：未下发删除", flush=True)
            return 0

        if not rep["checks"]["delete_visible"]:
            print("!! 无删除按钮，中止", flush=True)
            return 5
        rep["delete_clicked"] = click_text(x.page, "删除")
        x.page.wait_for_timeout(2000)
        body_tail = x.page.locator("body").inner_text()[-1000:]
        rep["dialog"] = body_tail
        print("弹窗片段:", body_tail[-350:].replace("\n", " | "), flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_delete_dialog.png"))

        texts2 = visible_texts(x.page)
        rep["confirm_words"] = [w for w in ("确定", "确认", "删除", "确认删除") if w in texts2]
        confirmed = None
        for w in ("确定", "确认删除", "确认", "删除"):
            if w in texts2:
                confirmed = w
                break
        if confirmed:
            rep["confirm_clicked"] = click_text(x.page, confirmed)
            rep["confirm_word"] = confirmed
            print("点击确认:", confirmed, rep["confirm_clicked"], flush=True)
        else:
            print("未找到确认按钮（可能无需二次确认）", flush=True)
        x.page.wait_for_timeout(5000)

        x._goto_root()
        x.page.wait_for_timeout(3500)
        rep["root_after"] = [x._row_name(r) for r in x._rows()]
        rep["success"] = TARGET not in rep["root_after"]
        print("删除结果:", "成功" if rep["success"] else "仍有残留",
              "根目录行数:", len(rep["root_after"]), flush=True)
        print("根目录前几项:", rep["root_after"][:8], flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_delete_after.png"))
        return 0 if rep["success"] else 6
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    sys.exit(main())
