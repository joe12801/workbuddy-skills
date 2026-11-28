# -*- coding: utf-8 -*-
"""只读：hover / 右键迅雷分享记录整行，找出取消分享的真实入口。"""
import json
import os

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_share_actions.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"


def snap(page, tag, rep):
    rep[tag] = page.evaluate("""() => {
      const out = {buttons:[], menus:[], icons:[]};
      const vis = e => (e.offsetWidth||e.offsetHeight);
      document.querySelectorAll('button,a,[role="button"]').forEach(e => {
        const t=(e.innerText||'').trim(); const ti=e.getAttribute('title')||'';
        if ((t||ti) && vis(e)) out.buttons.push({t:t.slice(0,20), ti:ti,
          cls:(e.className||'').toString().slice(0,80)});
      });
      document.querySelectorAll('[class*="menu"],[class*="Menu"],[class*="dropdown"],[class*="Dropdown"]')
        .forEach(e => { if (vis(e)) out.menus.push({cls:(e.className||'').toString().slice(0,90),
          text:(e.innerText||'').trim().slice(0,200), html:e.outerHTML.slice(0,900)}); });
      document.querySelectorAll('[class*="icon"],[class*="Icon"],i,svg').forEach(e => {
        if (vis(e)) out.icons.push({tag:e.tagName,
          cls:(e.className||'').toString().slice(0,90), ti:e.getAttribute('title')||''});
      });
      out.icons = out.icons.slice(0,45);
      const li = Array.from(document.querySelectorAll('li.table-content-data-item'))[0];
      out.row_html = li ? li.outerHTML.slice(0,6000) : null;
      return out;
    }""")
    print(tag, "buttons:", [b["t"] or b["ti"] for b in rep[tag]["buttons"]][:35], flush=True)
    print(tag, "menus:", [m["text"][:100] for m in rep[tag]["menus"]][:8], flush=True)


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {}
    try:
        print("登录态:", x.check_login(navigate=True), flush=True)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)
        row = x.page.locator("li.table-content-data-item").first
        print("行文本:", (row.inner_text() or "")[:120].replace("\n", " | "), flush=True)
        snap(x.page, "initial", rep)

        row.hover(timeout=8000)
        x.page.wait_for_timeout(1500)
        snap(x.page, "hover", rep)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_share_hover.png"))

        row.click(button="right", timeout=8000)
        x.page.wait_for_timeout(1500)
        snap(x.page, "rightclick", rep)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_share_rightclick.png"))

        # hover 后行内是否新增操作区
        print("\n=== hover 后行 HTML ===", flush=True)
        print((rep["hover"]["row_html"] or "")[:3000], flush=True)
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    main()
