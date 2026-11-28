# -*- coding: utf-8 -*-
"""只读验证：模块对真实分享页的定位逻辑是否对齐（绝不点击转存/分享等写操作）"""
import json
import os

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://pan.xunlei.com/s/VP5yoz4D1ZqaNx9lVoz2d2QNA1?pwd=59nb"
OUT = os.path.join(HERE, "xunlei_locators.json")


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    logged = x.check_login(navigate=True)
    sid, pwd = XunleiTransfer.parse_share(URL)
    x._share_responses.clear()
    x.page.goto(URL, wait_until="domcontentloaded", timeout=30000)
    x.page.wait_for_timeout(6000)

    res = {
        "logged_in": logged,
        "share_id": sid,
        "pass_code": pwd,
        "has_authorization": bool(x._api_headers.get("authorization")),
        "share_pass_code_ok": x._share_pass_code_ok(sid),
        "already_all_selected": x._already_all_selected(),
        "row_count": len(x._rows()),
        "row_names": [x._row_name(r) for r in x._rows()[:5]],
        "detected_content_name": x._detect_content_name(),
        "save_button_found": False,
        "restore_state": x._restore_state(sid),
        "share_is_error": x._is_share_error(),
    }
    try:
        els = x.page.query_selector_all("button.saveToCloud")
        res["save_button_found"] = any(e.is_visible() and not e.is_disabled() for e in els)
        res["save_button_text"] = (els[0].inner_text().strip() if els else "")
    except Exception as e:
        res["save_button_error"] = str(e)

    checks = {
        "无头复用登录态": res["logged_in"] is True,
        "拿到 authorization": res["has_authorization"] is True,
        "识别到随链接生效的提取码": res["share_pass_code_ok"] is True,
        "识别到默认全选": res["already_all_selected"] is True,
        "文件行可定位": res["row_count"] > 0,
        "内容名正确": "AI短剧入门教程" in (res["detected_content_name"] or ""),
        "转存按钮可点击": res["save_button_found"] is True,
        "未误判为失效分享": res["share_is_error"] is False,
    }
    res["checks"] = checks
    res["passed"] = sum(checks.values())
    res["total"] = len(checks)

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    for k, v in checks.items():
        print(("  [OK]  " if v else "  [FAIL]") + " " + k)
    print("\n详情:", json.dumps({k: v for k, v in res.items() if k != "checks"},
                               ensure_ascii=False, indent=2)[:1400])
    print(f"\n== {res['passed']}/{res['total']} 通过 ==  报告: {OUT}")
    x.close()
    return 0 if res["passed"] == res["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
