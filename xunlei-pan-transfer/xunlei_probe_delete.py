# -*- coding: utf-8 -*-
"""只读：探测迅雷「我的分享」取消分享 与 根目录删除 的触发方式（不点确认）。"""
import json
import os

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_delete_probe.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"
TARGET = "AI短剧入门教程"


def visible_buttons(page):
    return page.evaluate("""() => Array.from(
        document.querySelectorAll('button,[role="button"],a,[class*="MenuItem"],[class*="menu-item"]'))
        .filter(e => e.offsetWidth || e.offsetHeight)
        .map(e => ({tag:e.tagName, cls:(e.className||'').toString().slice(0,90),
                    text:(e.innerText||'').trim().slice(0,25)}))
        .filter(o => o.text).slice(0,80)""")


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {"share": {}, "root": {}}
    try:
        print("登录态:", x.check_login(navigate=True), flush=True)

        # ---------- 分享页 ----------
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)
        rep["share"]["buttons_initial"] = visible_buttons(x.page)
        row = x.page.evaluate("""(name) => {
          const els = Array.from(document.querySelectorAll('[class*="SourceListItem__item"],li,tr,[class*="item"]'));
          const hit = els.filter(e => (e.innerText||'').includes(name) &&
                                     (e.innerText||'').length < 300);
          return hit.length ? {count:hit.length, html:hit[hit.length-1].outerHTML.slice(0,5000),
                               text:(hit[hit.length-1].innerText||'').slice(0,200)} : null;
        }""", TARGET)
        rep["share"]["row"] = row
        print("分享行:", None if not row else repr(row["text"][:120]), flush=True)

        # hover 目标行，看操作按钮
        try:
            loc = x.page.get_by_text(TARGET, exact=False).first
            loc.hover(timeout=6000)
            x.page.wait_for_timeout(1200)
            rep["share"]["buttons_after_hover"] = visible_buttons(x.page)
            print("hover 后按钮:", [b["text"] for b in rep["share"]["buttons_after_hover"]][:30], flush=True)
        except Exception as e:
            print("hover 异常:", e, flush=True)

        # 右键目标行，看上下文菜单（不下发删除）
        try:
            loc.click(button="right", timeout=6000)
            x.page.wait_for_timeout(1200)
            rep["share"]["buttons_after_rightclick"] = visible_buttons(x.page)
            print("右键后按钮:", [b["text"] for b in rep["share"]["buttons_after_rightclick"]][:30], flush=True)
            rep["share"]["menu_html"] = x.page.evaluate("""() => Array.from(
                document.querySelectorAll('[class*="menu"],[class*="Menu"]'))
                .filter(e => e.offsetWidth||e.offsetHeight)
                .map(e => e.outerHTML.slice(0,1200)).slice(0,6)""")
        except Exception as e:
            print("右键异常:", e, flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_share_menu.png"))
        x.page.keyboard.press("Escape")

        # ---------- 根目录 ----------
        x._goto_root()
        x.page.wait_for_timeout(3500)
        rows = [r for r in x._rows() if x._row_name(r) == TARGET]
        rep["root"]["row_count"] = len(rows)
        if rows:
            x._check_row(rows[0])
            x.page.wait_for_timeout(1200)
            rep["root"]["buttons_after_check"] = visible_buttons(x.page)
            print("勾选后按钮:", [b["text"] for b in rep["root"]["buttons_after_check"]][:40], flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_root_checked.png"))
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    main()
