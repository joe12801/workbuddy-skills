# -*- coding: utf-8 -*-
"""只读：找出迅雷「我的分享」目标行的祖先链与操作控件（图标/title/checkbox）。"""
import json
import os

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_share_row.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"
TARGET = "AI短剧入门教程"


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {}
    try:
        print("登录态:", x.check_login(navigate=True), flush=True)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)

        rep["chain"] = x.page.evaluate("""(name) => {
          const all = Array.from(document.querySelectorAll('span,div,a'));
          const hit = all.find(e => (e.innerText||'').trim() === name.trim());
          if (!hit) return null;
          const out = [];
          let el = hit;
          for (let i = 0; i < 7 && el; i++, el = el.parentElement) {
            const vis = !!(el.offsetWidth || el.offsetHeight);
            out.push({level:i, tag:el.tagName,
                      cls:(el.className||'').toString().slice(0,140),
                      text:(el.innerText||'').trim().replace(/\\s+/g,' ').slice(0,180),
                      html:el.outerHTML.slice(0,2500),
                      visible:vis});
          }
          return out;
        }""", TARGET)
        if rep["chain"]:
            for c in rep["chain"]:
                print("链", c["level"], c["tag"], c["cls"][:70], repr(c["text"][:90]), flush=True)

        rep["titled"] = x.page.evaluate("""() => Array.from(document.querySelectorAll('*'))
          .filter(e => (e.getAttribute('title')||e.getAttribute('aria-label')||
                        e.getAttribute('data-title')) && (e.offsetWidth||e.offsetHeight))
          .map(e => ({tag:e.tagName, cls:(e.className||'').toString().slice(0,90),
                      title:e.getAttribute('title')||'',
                      aria:e.getAttribute('aria-label')||'',
                      text:(e.innerText||'').trim().slice(0,25)}))
          .slice(0,60)""")
        print("\n带 title/aria 控件:", flush=True)
        for t in rep["titled"][:40]:
            print(" ", t, flush=True)

        rep["checkboxes"] = x.page.evaluate("""() => Array.from(document.querySelectorAll(
            'input[type="checkbox"],label[class*="checkbox"],[class*="Checkbox"],[class*="check"]'))
            .filter(e => e.offsetWidth||e.offsetHeight)
            .map(e => ({tag:e.tagName, cls:(e.className||'').toString().slice(0,90),
                        html:e.outerHTML.slice(0,300)})).slice(0,30)""")
        print("\n复选框数:", len(rep["checkboxes"]), flush=True)
        for c in rep["checkboxes"][:12]:
            print(" ", c, flush=True)
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    main()
