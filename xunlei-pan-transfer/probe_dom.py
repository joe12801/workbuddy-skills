# -*- coding: utf-8 -*-
"""登录后只读 DOM 结构探测：验证登录态可复用 + 抓真实文件行/勾选框/转存按钮结构"""
import json
import os

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://pan.xunlei.com/s/VP5yoz4D1ZqaNx9lVoz2d2QNA1?pwd=59nb"
OUT = os.path.join(HERE, "xunlei_dom.json")

JS = r"""() => {
  const out = {};
  const clean = s => (s || '').toString().slice(0, 160);
  const cls = el => clean(el && el.className);

  // 1. 含资源名的元素及其祖先链（用来定位文件行）
  const nameEls = [];
  document.querySelectorAll('a,span,div,[class*="SourceListItem"]').forEach(el => {
    const t = (el.innerText || '').trim();
    if (t === 'AI短剧入门教程' || (t.includes('AI短剧入门教程') && t.length < 60)) {
      const chain = [];
      let p = el;
      for (let i = 0; i < 5 && p; i++) {
        chain.push({tag: p.tagName, cls: cls(p), role: p.getAttribute && p.getAttribute('role')});
        p = p.parentElement;
      }
      nameEls.push({tag: el.tagName, cls: cls(el), text: t.slice(0, 60),
                    html: (el.outerHTML || '').slice(0, 300), chain: chain});
    }
  });
  out.name_elements = nameEls.slice(0, 8);

  // 2. 所有 checkbox 及其父链
  out.checkboxes = [];
  document.querySelectorAll('input[type="checkbox"],[role="checkbox"],[class*="checkbox"],[class*="Checkbox"]')
    .forEach(el => {
      const chain = [];
      let p = el;
      for (let i = 0; i < 4 && p; i++) { chain.push({tag: p.tagName, cls: cls(p)}); p = p.parentElement; }
      out.checkboxes.push({tag: el.tagName, cls: cls(el), type: el.type || '',
                           checked: !!el.checked, aria: el.getAttribute && el.getAttribute('aria-checked'),
                           html: (el.outerHTML || '').slice(0, 220), chain: chain});
    });
  out.checkboxes = out.checkboxes.slice(0, 12);

  // 3. 转存按钮
  out.save_buttons = [];
  document.querySelectorAll('button,[role="button"],a').forEach(el => {
    const t = (el.innerText || '').trim();
    if (t && ['保存到云盘','转存','保存','全选','确定','创建链接'].some(k => t.includes(k))) {
      out.save_buttons.push({tag: el.tagName, cls: cls(el), text: t.slice(0, 40),
                             disabled: !!el.disabled, html: (el.outerHTML || '').slice(0, 320)});
    }
  });
  out.save_buttons = out.save_buttons.slice(0, 15);

  // 4. 所有 SourceListItem__ 类名（CSS Modules 前缀）
  const cs = new Set();
  document.querySelectorAll('[class*="SourceListItem"],[class*="Share__"],[class*="FileList"]')
    .forEach(el => (el.className || '').toString().split(/\s+/).forEach(c => { if (c) cs.add(c); }));
  out.css_modules = Array.from(cs).slice(0, 60);

  // 5. 表格/列表容器候选
  out.list_containers = [];
  document.querySelectorAll('[role="table"],[role="row"],[class*="list"],[class*="List"]')
    .forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width > 200 && r.height > 20)
        out.list_containers.push({tag: el.tagName, cls: cls(el), role: el.getAttribute('role'),
                                  w: Math.round(r.width), h: Math.round(r.height)});
    });
  out.list_containers = out.list_containers.slice(0, 25);
  return out;
}"""


def main():
    x = XunleiTransfer()
    x.start(headless=True)   # 复用刚登录持久化的 profile
    logged = x.check_login(navigate=True)
    print("headless 复用登录态:", logged)
    print("url:", x.page.url)

    x.page.goto(URL, wait_until="domcontentloaded", timeout=30000)
    x.page.wait_for_timeout(6000)
    print("final_url:", x.page.url)
    print("has_authorization:", bool(x._api_headers.get("authorization")))
    print("header_keys:", sorted(x._api_headers.keys()))
    print("share_responses:", len(x._share_responses))

    dom = x.page.evaluate(JS)
    rep = {
        "logged_in": logged,
        "final_url": x.page.url,
        "has_authorization": bool(x._api_headers.get("authorization")),
        "header_keys": sorted(x._api_headers.keys()),
        "api_requests": [r["url"] for r in x._api_log],
        "share_responses": [{"url": r["url"], "status": r["status"]}
                            for r in x._share_responses],
        "dom": dom,
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    print("\n--- 资源名元素 ---")
    for e in dom["name_elements"][:3]:
        print(" ", e["tag"], e["cls"], "|", e["text"])
        print("   chain:", [c["cls"][:60] for c in e["chain"]])
    print("\n--- checkboxes ---", len(dom["checkboxes"]))
    for c in dom["checkboxes"][:6]:
        print(" ", c["tag"], c["cls"], "checked=", c["checked"], "| chain:",
              [p["cls"][:45] for p in c["chain"][:3]])
    print("\n--- 保存/全选按钮 ---")
    for b in dom["save_buttons"]:
        print(" ", b["tag"], b["cls"], "|", b["text"], "disabled=", b["disabled"])
    print("\n--- CSS Modules 类名 ---")
    print(" ", ", ".join(dom["css_modules"][:40]))
    print("\n报告:", OUT)
    x.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
