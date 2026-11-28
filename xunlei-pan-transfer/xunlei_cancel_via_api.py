# -*- coding: utf-8 -*-
"""只对本次测试创建的那一条迅雷分享尝试取消（带完整校验），并复查。

默认 dry-run 只列出将要尝试的端点与校验结果；加 --apply 才发写请求。
"""
import json
import os
import sys

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_cancel_api_result.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"
LIST_API = "https://api-pan.xunlei.com/drive/v1/share/list?space=&limit=100&withCaptcha=true&withCredentials=true"
TARGET_SID = "VP62qRCUyIWl7vuirWmxRcVjA1"
TARGET_TITLE = "AI短剧入门教程"
TARGET_DATE = "2026-11-10T13:06:30"


def main():
    apply_mode = "--apply" in sys.argv
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {"mode": "apply" if apply_mode else "dry-run", "header_keys": [],
           "before": [], "attempts": [], "after": []}
    try:
        print("登录态:", x.check_login(navigate=True), flush=True)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)
        rep["header_keys"] = sorted(list((x._api_headers or {}).keys()))
        print("已学习请求头字段:", rep["header_keys"], flush=True)

        def get_list():
            h = dict(x._api_headers or {})
            h.pop("host", None)
            h.pop("content-length", None)
            r = x.page.request.get(LIST_API, headers=h, timeout=20000)
            try:
                return r.status, json.loads(r.text())
            except Exception:
                return r.status, r.text()[:500]

        st, data = get_list()
        items = data.get("data", []) if isinstance(data, dict) else []
        rep["before"] = [{"share_id": i.get("share_id"), "title": i.get("title"),
                          "create_time": i.get("create_time")} for i in items]
        print("分享列表 status:", st, "条数:", len(items), flush=True)
        target = [i for i in items if i.get("share_id") == TARGET_SID]
        if len(target) != 1 or target[0].get("title") != TARGET_TITLE \
                or not str(target[0].get("create_time", "")).startswith("2026-11-10T13:06"):
            print("!! 目标分享校验不通过，终止（不发任何写请求）", flush=True)
            return 2
        print("目标确认:", target[0]["share_id"], target[0]["title"],
              target[0]["create_time"], flush=True)
        rep["others_kept"] = [i.get("share_id") for i in items
                              if i.get("share_id") != TARGET_SID]

        attempts = [
            ("POST", "https://api-pan.xunlei.com/drive/v1/share/delete",
             {"share_id": TARGET_SID}),
            ("POST", f"https://api-pan.xunlei.com/drive/v1/share/delete?share_id={TARGET_SID}",
             {}),
            ("POST", "https://api-pan.xunlei.com/drive/v1/share/delete",
             {"share_id": TARGET_SID, "space": ""}),
            ("POST", "https://api-pan.xunlei.com/drive/v1/share/delete",
             {"share_ids": [TARGET_SID], "share_id": TARGET_SID}),
        ]
        if not apply_mode:
            rep["attempts"] = [{"method": m, "url": u} for m, u, _ in attempts]
            print("DRY-RUN：将尝试的端点（未发送任何写请求）:", flush=True)
            for m, u, _ in attempts:
                print("  ", m, u, flush=True)
            return 0

        h = dict(x._api_headers or {})
        h.pop("host", None)
        h.pop("content-length", None)
        h["content-type"] = "application/json"
        for m, u, body in attempts:
            try:
                kw = {"headers": h, "timeout": 20000}
                if body is not None:
                    kw["data"] = json.dumps(body)
                r = x.page.request.fetch(u, method=m, **kw)
                txt = r.text()[:600]
                rep["attempts"].append({"method": m, "url": u, "status": r.status,
                                        "body": txt})
                print("尝试", m, u.split("/drive/v1/")[-1], "->", r.status, txt[:200], flush=True)
                st2, data2 = get_list()
                left = [i for i in (data2.get("data", []) if isinstance(data2, dict) else [])
                        if i.get("share_id") == TARGET_SID]
                rep["after"] = [{"share_id": i.get("share_id"), "title": i.get("title")}
                                for i in (data2.get("data", []) if isinstance(data2, dict) else [])]
                if not left:
                    print("✓ 目标分享已取消，停止尝试", flush=True)
                    break
            except Exception as e:
                rep["attempts"].append({"method": m, "url": u, "error": str(e)[:200]})
                print("尝试异常:", e, flush=True)

        rep["success"] = TARGET_SID not in [i.get("share_id") for i in rep["after"]]
        print("最终结果:", "已取消" if rep["success"] else "未取消", flush=True)
        print("保留的分享:", [i["share_id"] for i in rep["after"]], flush=True)
        return 0 if rep["success"] else 5
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    sys.exit(main())
