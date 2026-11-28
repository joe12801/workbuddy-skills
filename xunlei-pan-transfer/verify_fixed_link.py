# -*- coding: utf-8 -*-
"""验证提取码补齐修复：补齐后的链接在未登录浏览器能直接打开"""
import json
import os

from playwright.sync_api import sync_playwright

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
BARE = "https://pan.xunlei.com/s/VP62qRCUyIWl7vuirWmxRcVjA1"
OUT = os.path.join(HERE, "xunlei_link_fixed.json")


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    x.check_login(navigate=True)
    logs = []
    full = x._ensure_pass_code(BARE, log=lambda m: logs.append(m))
    x.close()
    print("裸链接:", BARE)
    print("补齐后:", full)
    for m in logs:
        print("  ", m)
    if full == BARE:
        print("!! 未补齐，检查接口")
        return 1

    with sync_playwright() as p:
        browser = None
        for kwargs in (dict(channel="msedge"), dict(channel="chrome"), dict()):
            try:
                browser = p.chromium.launch(headless=True, **kwargs)
                break
            except Exception:
                continue
        ctx = browser.new_context()
        page = ctx.new_page()
        page.goto(full, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(7000)
        try:
            body = page.locator("body").inner_text(timeout=8000)
        except Exception:
            body = ""
        guest = {
            "final_url": page.url,
            "body_head": body[:900],
            "asks_for_pass_code": any(w in body for w in ("请输入提取码", "加密文件")),
            "has_content_name": "AI短剧入门教程" in body,
            "has_save_button": "保存到云盘" in body,
        }
        ctx.close()
        browser.close()

    rep = {"bare": BARE, "fixed": full, "logs": logs, "guest": guest,
           "pass": guest["has_content_name"] and not guest["asks_for_pass_code"]}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)
    print("\n未登录打开结果:")
    print("  要求提取码:", guest["asks_for_pass_code"])
    print("  能看到内容名:", guest["has_content_name"])
    print("  有保存到云盘按钮:", guest["has_save_button"])
    print("  BODY:", guest["body_head"][:400].replace("\n", " | "))
    print("\n== 修复验证", "通过 ==" if rep["pass"] else "未通过 ==")
    print("报告:", OUT)
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
