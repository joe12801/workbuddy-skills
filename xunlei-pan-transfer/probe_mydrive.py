# -*- coding: utf-8 -*-
"""只读探测「我的云盘」文件列表页 DOM：按钮文案 / 文件行类名 / 搜索框 / 勾选框"""
import json
import os

from xunlei_transfer import XunleiTransfer, PAN_HOME

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_mydrive.json")

JS = r"""() => {
  const cls = el => (el && el.className || '').toString().slice(0, 140);
  const out = {};
  out.body_head = (document.body.innerText || '').slice(0, 1200);
  out.buttons = [];
  document.querySelectorAll('button,[role="button"],a,[class*="btn"],[class*="Btn"]')
    .forEach(el => {
      const t = (el.innerText || '').trim();
      const r = el.getBoundingClientRect();
      if (!t || t.length > 30 || r.width === 0) return;
      out.buttons.push({tag: el.tagName, cls: cls(el), text: t.slice(0, 30)});
    });
  out.buttons = out.buttons.slice(0, 80);
  out.inputs = [];
  document.querySelectorAll('input').forEach(el =>
    out.inputs.push({type: el.type, placeholder: el.placeholder, cls: cls(el)}));
  const cs = new Set();
  document.querySelectorAll('[class*="__"]').forEach(el =>
    el.className.toString().split(/\s+/).forEach(c => {
      if (/^(File|List|Row|Item|Source|Share|Tool)/.test(c)) cs.add(c);
    }));
  out.css_modules = Array.from(cs).slice(0, 80);
  out.checkbox_like = [];
  document.querySelectorAll('input[type="checkbox"],[class*="checkbox"],[class*="Checkbox"]')
    .forEach(el => out.checkbox_like.push({tag: el.tagName, cls: cls(el)}));
  out.checkbox_like = out.checkbox_like.slice(0, 12);
  out.row_candidates = [];
  ['[class*="SourceListItem__item"]','[class*="FileList__row"]','[role="row"]',
   '[class*="ListItem__root"]','tbody tr'].forEach(sel => {
    const n = document.querySelectorAll(sel).length;
    if (n) out.row_candidates.push({sel, count: n,
      sample: cls(document.querySelector(sel))});
  });
  return out;
}"""


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    logged = x.check_login(navigate=True)
    x.page.goto(PAN_HOME, wait_until="domcontentloaded", timeout=30000)
    x.page.wait_for_timeout(6000)
    dom = x.page.evaluate(JS)
    # 只读接口列一下根目录文件（用于确认账号里的现状）
    data = x._api_get("/drive/v1/files", {
        "parent_id": "", "usage": "DISPLAY", "limit": "200",
        "thumbnail_size": "SIZE_SMALL",
        "filters": json.dumps({"phase": {"eq": "PHASE_TYPE_COMPLETE"},
                               "trashed": {"eq": False}}),
    })
    files = []
    if isinstance(data, dict):
        for f in (data.get("files") or []):
            files.append({"id": f.get("id"), "name": f.get("name"),
                          "kind": f.get("kind"), "size": f.get("size")})
    rep = {"logged_in": logged, "url": x.page.url, "dom": dom,
           "root_files": files[:30], "root_file_count": len(files),
           "api_error": data.get("error") if isinstance(data, dict) else None}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    print("logged:", logged, "| url:", x.page.url)
    print("\n--- body ---\n", dom["body_head"][:600])
    print("\n--- 按钮 ---")
    for b in dom["buttons"][:40]:
        print(" ", b["tag"], b["cls"][:70], "|", b["text"])
    print("\n--- 输入框 ---", dom["inputs"][:8])
    print("\n--- 行候选 ---", dom["row_candidates"])
    print("\n--- 根目录文件数 ---", len(files), "| api_error:", rep["api_error"])
    for f in files[:15]:
        print("  ", f["name"], f["kind"], f["size"])
    print("\n报告:", OUT)
    x.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
