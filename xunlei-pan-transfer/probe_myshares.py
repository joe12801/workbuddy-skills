# -*- coding: utf-8 -*-
"""只读探测「我的分享」页：找出刚创建分享的 pass_code / 完整链接"""
import json
import os
import re

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"
OUT = os.path.join(HERE, "xunlei_myshares.json")
SID = "VP62qRCUyIWl7vuirWmxRcVjA1"


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    x.check_login(navigate=True)
    x._api_log.clear()
    responses = []

    def on_resp(resp):
        try:
            if "api-pan.xunlei.com" in resp.url and resp.request.method == "GET":
                responses.append({"url": resp.url, "status": resp.status,
                                  "body": resp.text()[:8000]})
        except Exception:
            pass

    x.page.on("response", on_resp)
    x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
    x.page.wait_for_timeout(7000)

    dom = x.page.evaluate("""() => {
      const out = {inputs: [], buttons: [], body: (document.body.innerText||'').slice(0,1500)};
      document.querySelectorAll('input').forEach(el =>
        out.inputs.push({type: el.type, value: (el.value||'').slice(0,200),
                         placeholder: el.placeholder, cls: (el.className||'').toString().slice(0,90)}));
      document.querySelectorAll('button,[role="button"],a').forEach(el => {
        const t = (el.innerText||'').trim();
        if (t && t.length < 30) out.buttons.push(t);
      });
      out.buttons = out.buttons.slice(0, 60);
      return out;
    }""")

    codes = set(re.findall(r"(?:pwd|pass_code|提取码)[\"'=:：\s]*([A-Za-z0-9]{4})",
                           json.dumps(responses, ensure_ascii=False)))
    codes |= set(re.findall(r"(?:pwd|pass_code|提取码)[\"'=:：\s]*([A-Za-z0-9]{4})",
                            dom["body"]))

    rep = {"url": x.page.url, "dom": dom, "api_responses": responses,
           "api_requests": [r["url"] for r in x._api_log][:30],
           "pass_code_candidates": sorted(codes)}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    print("url:", x.page.url)
    print("\n--- body ---\n", dom["body"][:700].replace("\n", " | "))
    print("\n--- inputs ---")
    for i in dom["inputs"][:12]:
        print(" ", i)
    print("\n--- api_responses ---", len(responses))
    for r in responses[:12]:
        print(" ", r["status"], r["url"][:150])
        print("    ", r["body"][:350].replace("\n", " "))
    print("\n--- 提取码候选 ---", rep["pass_code_candidates"])
    print("\n报告:", OUT)
    x.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
