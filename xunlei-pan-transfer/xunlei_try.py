# -*- coding: utf-8 -*-
"""
迅雷云盘转存模块 —— 登录 / 自检 / 探针 CLI

用法：
    python xunlei_try.py                     # 自检（不写任何线上数据）
    python xunlei_try.py --login            # 弹出浏览器，扫码/验证码登录一次
    python xunlei_try.py --probe <分享链接>  # 对真实分享链接抓 DOM 与接口，输出 xunlei_probe.json
    python xunlei_try.py --try-transfer     # 用一条无效链接走一遍转存失败分支
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BAD_SHARE = "https://pan.xunlei.com/s/VOY0000000000invalidshare"
REPORT = os.path.join(HERE, "xunlei_selftest.json")
PROBE_OUT = os.path.join(HERE, "xunlei_probe.json")

from xunlei_transfer import XunleiTransfer, SHARE_LINK_RE  # noqa: E402


def cmd_login(share_url=None, wait=300):
    x = XunleiTransfer()
    print("正在打开浏览器，请在窗口里完成迅雷云盘登录（手机验证码 / 账号密码 / 扫码）...",
          flush=True)
    x.start(headless=False)
    already = x.check_login()
    if already:
        print("已登录（登录态已持久化，下次可直接 headless 运行）", flush=True)
        logged = True
    else:
        print(f"等待登录（最多 {wait} 秒）...", flush=True)
        logged = x.wait_for_login(wait, progress_callback=lambda m: print(m, flush=True))
        print("登录成功" if logged else "登录超时", flush=True)

    # 登录态诊断：URL / 是否拿到 authorization / 会话 cookie 概况
    diag = {"logged_in": logged, "url": "", "has_authorization": False,
            "cookie_names": [], "header_keys": []}
    try:
        diag["url"] = x.page.url
        diag["has_authorization"] = bool(x._api_headers.get("authorization"))
        diag["header_keys"] = sorted(x._api_headers.keys())
        diag["cookie_names"] = sorted({c.get("name", "") for c in x.context.cookies()})
    except Exception as e:
        diag["error"] = str(e)
    print("登录态诊断:", json.dumps({k: v for k, v in diag.items()
                                   if k != "cookie_names"}, ensure_ascii=False), flush=True)

    if logged and share_url:
        print(f"登录后只读探测分享页：{share_url}", flush=True)
        try:
            rep = x.probe(share_url, PROBE_OUT)
            print("  final_url :", rep["final_url"], flush=True)
            print("  title     :", rep["title"], flush=True)
            print("  api_req   :", len(rep["api_requests"]), flush=True)
            print("  share_resp:", len(rep["share_responses"]), flush=True)
            print("  buttons   :", [b["text"] for b in rep["clickable"][:30]], flush=True)
            print("  报告      :", PROBE_OUT, flush=True)
            diag["probe"] = {
                "final_url": rep["final_url"], "title": rep["title"],
                "api_requests": len(rep["api_requests"]),
                "share_responses": len(rep["share_responses"]),
                "learned_header_keys": rep["learned_header_keys"],
                "buttons": [b["text"] for b in rep["clickable"][:40]],
                "body_head": rep["body_text_head"][:600],
            }
        except Exception as e:
            print("  探测失败:", e, flush=True)
            diag["probe_error"] = str(e)

    with open(os.path.join(HERE, "xunlei_login.json"), "w", encoding="utf-8") as f:
        json.dump(diag, f, ensure_ascii=False, indent=2)
    x.close()
    print("浏览器已关闭，登录态已写入持久化目录", flush=True)
    return 0 if logged else 1


def cmd_probe(url):
    x = XunleiTransfer()
    x.start(headless=True)
    rep = x.probe(url, PROBE_OUT)
    print("final_url :", rep["final_url"])
    print("title     :", rep["title"])
    print("api_req   :", len(rep["api_requests"]))
    print("share_resp:", len(rep["share_responses"]))
    print("headers   :", rep["learned_header_keys"])
    print("buttons   :", [b["text"] for b in rep["clickable"][:25]])
    print("报告:", PROBE_OUT)
    x.close()
    return 0


def cmd_selftest(try_transfer=False):
    import re
    result = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "checks": []}

    def check(name, ok, detail=""):
        result["checks"].append({"name": name, "ok": bool(ok), "detail": str(detail)})
        print(("  [OK]  " if ok else "  [FAIL]") + f" {name}" + (f" — {detail}" if detail else ""))

    print("== 1. 模块接口对齐检查 ==")
    methods = ["start", "check_login", "wait_for_login", "transfer", "clean_ads",
               "create_share", "process_link", "probe", "close"]
    missing = [m for m in methods if not callable(getattr(XunleiTransfer, m, None))]
    check("与 QuarkTransfer 同名方法齐全", not missing, f"缺失: {missing}" if missing else f"{len(methods)} 个")

    print("== 2. 分享链接解析 ==")
    cases = [
        ("https://pan.xunlei.com/s/VOYabc123", ("VOYabc123", "")),
        ("https://pan.xunlei.com/s/VOYabc123?pwd=x9Kd", ("VOYabc123", "x9Kd")),
        ("https://pan.xunlei.com/s/VOYabc123?code=abcd&path=/x", ("VOYabc123", "abcd")),
        ("https://pan.quark.cn/s/abc", ("", "")),
    ]
    for url, want in cases:
        got = XunleiTransfer.parse_share(url)
        check(f"parse_share {url[:52]}", got == want, f"得到 {got}")
    check("链接正则可匹配", bool(re.match(SHARE_LINK_RE + "$", "https://pan.xunlei.com/s/VOYabc123?pwd=x9Kd")))

    print("== 3. 浏览器启动 / 登录态 ==")
    x = XunleiTransfer()
    try:
        x.start(headless=True)
        check("persistent context 启动", x.context is not None)
        logged = x.check_login()
        check("check_login 可判定", isinstance(logged, bool), f"当前登录态 = {logged}")
        result["logged_in"] = logged
    except Exception as e:
        check("浏览器启动", False, str(e))
        x = None

    if x:
        print("== 4. 无效分享页只读探针 ==")
        try:
            rep = x.probe(BAD_SHARE, PROBE_OUT)
            urls = [r["url"] for r in rep["api_requests"]]
            check("捕获到 /drive/v1/share 接口",
                  any("/drive/v1/share" in u for u in urls),
                  urls[-1][:110] if urls else "无接口")
            check("分享失效文案可识别", "网络异常" in rep["body_text_head"]
                  or "重试" in rep["body_text_head"], rep["body_text_head"][:60].replace("\n", " "))
            check("嗅探到接口请求头", len(rep["learned_header_keys"]) > 0,
                  ",".join(rep["learned_header_keys"][:8]))
            try:
                d = x._api_get("/drive/v1/share", {
                    "share_id": "VOY0000000000invalidshare", "pass_code": "",
                    "limit": "30", "scene": "NORMAL",
                })
                check("只读接口快通道连通", isinstance(d, dict),
                      f"返回 {str(d)[:90]}")
            except Exception as e:
                check("只读接口快通道连通", False, str(e))
            result["probe"] = {
                "final_url": rep["final_url"],
                "api_requests": len(rep["api_requests"]),
                "header_keys": rep["learned_header_keys"],
                "clickable": [b["text"] for b in rep["clickable"][:20]],
            }
        except Exception as e:
            check("探针", False, str(e))

        if try_transfer:
            print("== 5. 转存失败分支（无效链接，不触发写操作）==")
            t0 = time.time()
            ok, name, msg = x.transfer(BAD_SHARE, "", "", log_callback=lambda m: print("   ", m))
            check("正确拒绝无效分享", not ok, f"{msg}（{time.time()-t0:.1f}s）")
            result["transfer_dry"] = {"ok": ok, "message": msg}

        x.close()

    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    passed = sum(1 for c in result["checks"] if c["ok"])
    print(f"\n== 自检结果：{passed}/{len(result['checks'])} 通过 ==")
    print("报告:", REPORT)
    return 0 if passed == len(result["checks"]) else 1


def main():
    args = sys.argv[1:]
    if "--login" in args:
        i = args.index("--login")
        url = args[i + 1] if i + 1 < len(args) and args[i + 1].startswith("http") else None
        return cmd_login(url)
    if "--probe" in args:
        i = args.index("--probe")
        if i + 1 >= len(args):
            print("请提供分享链接")
            return 2
        return cmd_probe(args[i + 1])
    return cmd_selftest(try_transfer="--try-transfer" in args)


if __name__ == "__main__":
    sys.exit(main())
