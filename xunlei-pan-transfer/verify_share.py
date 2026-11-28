# -*- coding: utf-8 -*-
"""只读验证新生成的分享链接：未登录能否直接打开、是否缺提取码"""
import json
import os
import re

from playwright.sync_api import sync_playwright

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
NEW_URL = "https://pan.xunlei.com/s/VP62qRCUyIWl7vuirWmxRcVjA1"
OUT = os.path.join(HERE, "xunlei_share_verify.json")


def main():
    rep = {"new_url": NEW_URL}

    # 1) 未登录浏览器直接打开（最贴近「别人拿到链接」的场景）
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
        api = []

        def on_req(req):
            if "api-pan.xunlei.com/drive/v1/share" in req.url:
                api.append(req.url)

        page.on("request", on_req)
        page.goto(NEW_URL, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(7000)
        try:
            body = page.locator("body").inner_text(timeout=8000)
        except Exception:
            body = ""
        rep["guest"] = {
            "final_url": page.url,
            "body_head": body[:1200],
            "share_api_requests": api[:8],
            "asks_for_pass_code": any(w in body for w in
                                      ("提取码", "请输入密码", "输入提取码", "访问码")),
            "looks_broken": any(w in body for w in
                                ("网络异常", "分享已失效", "链接已失效", "分享不存在")),
            "has_content_name": "AI短剧入门教程" in body,
        }
        ctx.close()
        browser.close()

    # 2) 已登录侧：从「我的分享」页找这条分享，看是否显示提取码
    try:
        x = XunleiTransfer()
        x.start(headless=True)
        x.check_login(navigate=True)
        page = x.page
        try:
            link = page.query_selector('text=我的分享')
            if link:
                link.click()
                page.wait_for_timeout(4000)
        except Exception:
            pass
        try:
            txt = page.locator("body").inner_text(timeout=6000)
        except Exception:
            txt = ""
        codes = re.findall(r"提取码[:：\s]*([A-Za-z0-9]{4})", txt)
        rep["my_shares"] = {"url": page.url, "body_head": txt[:900],
                            "pass_code_candidates": codes[:5],
                            "mentions_target": "AI短剧入门教程" in txt}
        x.close()
    except Exception as e:
        rep["my_shares"] = {"error": str(e)}

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    g = rep["guest"]
    print("未登录打开 final_url:", g["final_url"])
    print("  要求提取码:", g["asks_for_pass_code"])
    print("  页面异常:", g["looks_broken"])
    print("  能看到内容名:", g["has_content_name"])
    print("  BODY:", g["body_head"][:500].replace("\n", " | "))
    print("\n接口请求:", g["share_api_requests"])
    print("\n我的分享:", json.dumps(rep.get("my_shares", {}), ensure_ascii=False)[:600])
    print("\n报告:", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
