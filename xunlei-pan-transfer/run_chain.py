# -*- coding: utf-8 -*-
"""实跑完整链路：转存 → 清理广告 → 创建分享（真实写入用户云盘），全程留痕"""
import json
import os
import sys
import time

from xunlei_transfer import XunleiTransfer, PAN_HOME

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://pan.xunlei.com/s/VP5yoz4D1ZqaNx9lVoz2d2QNA1?pwd=59nb"
# 转存已成功时用 --resume 只重跑清理+分享，避免生成「AI短剧入门教程(1)」重复副本
RESUME = "--resume" in sys.argv
PREFIX = "r" if RESUME else ""
NAME_FALLBACK = "AI短剧入门教程"
OUT = os.path.join(HERE, "xunlei_chain_resume.json" if RESUME else "xunlei_chain.json")


def api_files(x, parent_id=""):
    """只读：列出云盘某目录下的文件（附带 id / 类型 / 大小）"""
    d = x._api_get("/drive/v1/files", {
        "parent_id": parent_id, "usage": "DISPLAY", "limit": "200",
        "thumbnail_size": "SIZE_SMALL",
        "filters": json.dumps({"phase": {"eq": "PHASE_TYPE_COMPLETE"},
                               "trashed": {"eq": False}}),
    })
    if not isinstance(d, dict):
        return [], "接口无返回"
    files = [{"id": f.get("id"), "name": f.get("name"),
              "kind": f.get("kind"), "size": f.get("size")}
             for f in (d.get("files") or [])]
    return files, d.get("error")


def snapshot(x, tag):
    """当前页面截图 + 可见按钮 + 正文摘要（诊断用）"""
    png = os.path.join(HERE, "chain_%s.png" % tag)
    try:
        x.page.screenshot(path=png, full_page=False)
    except Exception as e:
        png = "截图失败: %s" % e
    try:
        btns = x.page.evaluate("""() => Array.from(
            document.querySelectorAll('button,[role="button"],a'))
          .map(el => (el.innerText || '').trim())
          .filter(t => t && t.length <= 30).slice(0, 60)""")
    except Exception:
        btns = []
    try:
        body = x.page.locator("body").inner_text(timeout=5000)[:900]
    except Exception:
        body = ""
    try:
        url = x.page.url
    except Exception:
        url = ""
    return {"screenshot": png, "url": url, "buttons": btns, "body_head": body}


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    logged = x.check_login(navigate=True)
    print("登录态:", logged, flush=True)
    if not logged:
        print("未登录，终止")
        return 1

    logs = []

    def log(m):
        line = time.strftime("%H:%M:%S") + "  " + str(m)
        print("   " + line, flush=True)
        logs.append({"time": line[:8], "msg": str(m)})

    report = {"url": URL, "logged_in": logged,
              "start": time.strftime("%Y-%m-%d %H:%M:%S"),
              "logs": logs, "steps": {}, "snapshots": {}}

    def save():
        report["end"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print("报告:", OUT, flush=True)

    root_before, err0 = api_files(x)
    report["root_before"] = root_before
    print("转存前根目录 %d 项" % len(root_before), flush=True)

    # ---------- 1. 转存 ----------
    if RESUME:
        print("\n== 1/3 转存（跳过：上一轮已成功，避免生成重复副本）==", flush=True)
        ok, name, msg = True, NAME_FALLBACK, "复用上一轮已转存的文件夹"
        report["steps"]["transfer"] = {"skipped": True, "ok": True, "name": name, "msg": msg}
    else:
        print("\n== 1/3 转存 ==", flush=True)
        ok, name, msg = x.transfer(URL, log_callback=log)
        report["steps"]["transfer"] = {"ok": ok, "name": name, "msg": msg}
        report["snapshots"]["after_transfer"] = snapshot(x, PREFIX + "1_transfer")
        print("转存结果: ok=%s name=%r msg=%s" % (ok, name, msg), flush=True)
    if not ok:
        save()
        x.close()
        return 1

    # ---------- 1.5 删除前清单（只读） ----------
    root_mid, err1 = api_files(x)
    report["root_after_transfer"] = root_mid
    folder = next((f for f in root_mid
                   if f["name"] == name and "folder" in (f["kind"] or "")), None)
    if folder:
        children, err2 = api_files(x, folder["id"])
        report["before_clean"] = {"folder": folder, "children": children,
                                  "api_error": err2}
        print("\n转存文件夹「%s」内容（清理前，共 %d 项）：" % (name, len(children)), flush=True)
        for c in children[:30]:
            print("    - %s | %s | %s" % (c["name"], c["kind"], c["size"]), flush=True)
    else:
        report["before_clean"] = {"found": False,
                                  "note": "根目录未找到同名文件夹（可能转存到「我的转存」）"}
        print("未在根目录找到同名文件夹（可能转存到了「我的转存」目录）", flush=True)

    # ---------- 2. 清理广告 ----------
    print("\n== 2/3 清理广告 ==", flush=True)
    cok, deleted, cmsg = x.clean_ads(name, log_callback=log)
    report["steps"]["clean_ads"] = {"ok": cok, "deleted": deleted, "msg": cmsg}
    report["snapshots"]["after_clean"] = snapshot(x, PREFIX + "2_clean")
    print("清理结果: ok=%s deleted=%s msg=%s" % (cok, deleted, cmsg), flush=True)
    if folder:
        after_children, err3 = api_files(x, folder["id"])
        report["after_clean"] = {"children": after_children, "api_error": err3}
        print("清理后剩余 %d 项：" % len(after_children), flush=True)
        for c in after_children[:30]:
            print("    - %s" % c["name"], flush=True)

    # ---------- 3. 创建分享 ----------
    print("\n== 3/3 创建分享 ==", flush=True)
    sok, share_url, smsg = x.create_share(name, log_callback=log)
    report["steps"]["create_share"] = {"ok": sok, "share_url": share_url, "msg": smsg}
    report["snapshots"]["after_share"] = snapshot(x, PREFIX + "3_share")
    print("分享结果: ok=%s url=%s msg=%s" % (sok, share_url, smsg), flush=True)

    root_after, err4 = api_files(x)
    report["root_after"] = root_after
    report["success"] = bool(ok and sok)
    save()
    x.close()
    print("\n== 全链路 %s ==" % ("完成" if report["success"] else "未完全走通"), flush=True)
    print("新分享链接:", share_url or "(未生成)", flush=True)
    return 0 if report["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
