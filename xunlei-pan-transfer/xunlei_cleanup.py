# -*- coding: utf-8 -*-
"""清理迅雷云盘本次测试残留：取消分享 + 删除转存文件夹。

默认 dry-run 只勾选并列出可用按钮，不下发任何删除；加 --apply 才真正执行。
严格校验：分享记录必须是 2026-11-10 的「AI短剧入门教程」，
根目录文件夹必须恰好 1 个且内部 3 个子目录，否则中止。
"""
import json
import os
import sys

from xunlei_transfer import XunleiTransfer

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "xunlei_cleanup.json")
SHARES_URL = "https://pan.xunlei.com/share/?filter=shared&path=%2Fshare%2F"
TARGET = "AI短剧入门教程"
TODAY = "2026-11-10"


def visible_texts(page):
    return page.evaluate("""() => Array.from(
        document.querySelectorAll('button,[role="button"],a,span,div,li'))
        .filter(e => (e.offsetWidth||e.offsetHeight))
        .map(e => (e.innerText||'').trim())
        .filter(t => t && t.length <= 12).slice(0,120)""")


def click_text(page, text):
    return page.evaluate("""(text) => {
      const vis = e => (e.offsetWidth||e.offsetHeight);
      const all = Array.from(document.querySelectorAll('button,a,span,div,li'))
        .filter(e => (e.innerText||'').trim() === text && vis(e));
      const btn = all.filter(e => e.tagName === 'BUTTON' || e.getAttribute('role') === 'button');
      const t = btn.length ? btn[btn.length-1] : all[all.length-1];
      if (!t) return false;
      t.click();
      return true;
    }""", text)


def main():
    apply_mode = "--apply" in sys.argv
    x = XunleiTransfer()
    x.start(headless=True)
    rep = {"mode": "apply" if apply_mode else "dry-run", "share": {}, "folder": {},
           "api": []}
    try:
        def on_resp(r):
            try:
                u = r.url
                if "api-pan.xunlei.com" in u and r.request.method in ("DELETE", "POST", "PATCH"):
                    rep["api"].append({"method": r.request.method, "url": u[:220],
                                       "status": r.status, "body": r.text()[:800]})
            except Exception:
                pass

        x.page.on("response", on_resp)
        print("登录态:", x.check_login(navigate=True), flush=True)

        # ================= A. 取消分享 =================
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(7000)
        shares = x.page.evaluate("""() => Array.from(
            document.querySelectorAll('li.table-content-data-item'))
            .map(e => (e.innerText||'').trim().replace(/\\s+/g,' '))""")
        rep["share"]["all"] = shares
        print("分享记录数:", len(shares), flush=True)
        for i, s in enumerate(shares):
            print("  ", i, repr(s[:110]), flush=True)
        target_idx = [i for i, s in enumerate(shares) if TARGET in s and TODAY in s]
        rep["share"]["target_idx"] = target_idx
        if len(target_idx) != 1:
            print("!! 目标分享校验失败（要求恰好 1 条今日记录），中止", flush=True)
            return 2
        other = [s for i, s in enumerate(shares) if i not in target_idx]
        rep["share"]["others_kept"] = other
        print("保留的非目标分享:", other, flush=True)

        picked = x.page.evaluate("""(idx) => {
          const li = Array.from(document.querySelectorAll('li.table-content-data-item'))[idx];
          if (!li) return {ok:false};
          const cb = li.querySelector('label[class*="FileCheckBox"]') ||
                     li.querySelector('input[type="checkbox"]');
          if (!cb) return {ok:false, html:li.outerHTML.slice(0,600)};
          cb.click();
          return {ok:true, text:(li.innerText||'').trim().slice(0,120)};
        }""", target_idx[0])
        x.page.wait_for_timeout(1500)
        rep["share"]["picked"] = picked
        texts = visible_texts(x.page)
        rep["share"]["buttons_after_check"] = texts
        print("勾选分享:", picked, flush=True)
        print("勾选后可见文案:", texts[:45], flush=True)
        cancel_words = [w for w in ("取消分享", "删除分享", "移除分享", "取消", "删除")
                        if w in texts]
        rep["share"]["candidate_words"] = cancel_words
        print("取消分享候选:", cancel_words, flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_share_checked.png"))

        if not apply_mode:
            print("DRY-RUN：未下发任何删除", flush=True)
            return 0

        # ================= B. 删除转存文件夹 =================
        x._goto_root()
        x.page.wait_for_timeout(3500)
        rows = [r for r in x._rows() if x._row_name(r) == TARGET]
        rep["folder"]["root_hits"] = len(rows)
        print("\n根目录目标文件夹数:", len(rows), flush=True)
        if len(rows) != 1:
            print("!! 根目录目标文件夹数不为 1，中止（不下发删除）", flush=True)
            return 3
        x._check_row(rows[0])
        x.page.wait_for_timeout(1200)
        texts2 = visible_texts(x.page)
        rep["folder"]["buttons_after_check"] = texts2
        print("勾选文件夹后按钮:", [t for t in texts2 if t in
                                ("删除", "分享", "下载", "更多", "确定", "取消")][:20], flush=True)
        if "删除" not in texts2:
            print("!! 未出现删除按钮，中止", flush=True)
            return 4

        # 先执行取消分享（回到分享页），再删文件夹
        print("\n== 执行 1/2 取消分享 ==", flush=True)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(6000)
        shares2 = x.page.evaluate("""() => Array.from(
            document.querySelectorAll('li.table-content-data-item'))
            .map(e => (e.innerText||'').trim().replace(/\\s+/g,' '))""")
        idx2 = [i for i, s in enumerate(shares2) if TARGET in s and TODAY in s]
        if len(idx2) != 1:
            print("!! 重新校验分享失败，中止", flush=True)
            return 5
        x.page.evaluate("""(idx) => {
          const li = Array.from(document.querySelectorAll('li.table-content-data-item'))[idx];
          const cb = li.querySelector('label[class*="FileCheckBox"]') ||
                     li.querySelector('input[type="checkbox"]');
          if (cb) cb.click();
        }""", idx2[0])
        x.page.wait_for_timeout(1500)
        word = "取消分享" if "取消分享" in visible_texts(x.page) else (
               "删除分享" if "删除分享" in visible_texts(x.page) else None)
        rep["share"]["clicked_word"] = word
        print("点击:", word, flush=True)
        if not word:
            print("!! 找不到取消分享按钮，跳过这一步（不下发不确定操作）", flush=True)
        else:
            click_text(x.page, word)
            x.page.wait_for_timeout(1800)
            rep["share"]["dialog"] = x.page.locator("body").inner_text()[-900:]
            if "确定" in visible_texts(x.page):
                click_text(x.page, "确定")
                print("已确认取消分享", flush=True)
            x.page.wait_for_timeout(3500)
        x.page.goto(SHARES_URL, wait_until="domcontentloaded", timeout=30000)
        x.page.wait_for_timeout(6000)
        left = x.page.evaluate("""() => Array.from(
            document.querySelectorAll('li.table-content-data-item'))
            .map(e => (e.innerText||'').trim().replace(/\\s+/g,' '))""")
        rep["share"]["after"] = left
        rep["share"]["success"] = not any(TARGET in s and TODAY in s for s in left)
        print("取消分享复查:", "成功" if rep["share"]["success"] else "仍有残留",
              "剩余记录:", left, flush=True)

        print("\n== 执行 2/2 删除转存文件夹 ==", flush=True)
        x._goto_root()
        x.page.wait_for_timeout(3500)
        rows2 = [r for r in x._rows() if x._row_name(r) == TARGET]
        if len(rows2) != 1:
            print("!! 删除前校验失败，中止", flush=True)
            return 6
        x._check_row(rows2[0])
        x.page.wait_for_timeout(1000)
        rep["folder"]["delete_clicked"] = click_text(x.page, "删除")
        x.page.wait_for_timeout(1800)
        rep["folder"]["dialog"] = x.page.locator("body").inner_text()[-900:]
        print("删除弹窗片段:", rep["folder"]["dialog"][-300:].replace("\n", " | "), flush=True)
        if "确定" in visible_texts(x.page):
            rep["folder"]["confirm_clicked"] = click_text(x.page, "确定")
            print("已确认删除", flush=True)
        x.page.wait_for_timeout(4500)
        x._goto_root()
        x.page.wait_for_timeout(3500)
        after_names = [x._row_name(r) for r in x._rows()]
        rep["folder"]["after"] = after_names
        rep["folder"]["success"] = TARGET not in after_names
        print("删除复查:", "成功" if rep["folder"]["success"] else "仍有残留",
              "根目录行数:", len(after_names), flush=True)
        x.page.screenshot(path=os.path.join(HERE, "xunlei_cleanup_after.png"))
        return 0 if (rep["share"]["success"] and rep["folder"]["success"]) else 7
    finally:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
        print("已保存:", OUT, flush=True)
        x.close()


if __name__ == "__main__":
    sys.exit(main())
