# -*- coding: utf-8 -*-
"""
迅雷云盘 Web 探针（只读，不点击任何写操作按钮）

用途：模仿 quark_transfer.py 之前，先把迅雷云盘页面的真实 DOM / 接口摸清楚。
用法：
    python probe_xunlei.py                       # 探测首页
    python probe_xunlei.py https://pan.xunlei.com/s/xxxx   # 探测某个分享页
输出：
    probe_report.json  结构化报告
    probe_home.png     页面截图
"""
import json
import os
import re
import sys

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
USER_DATA = os.path.join(os.path.expanduser("~"), ".xunlei_to_pan", "xunlei_user_data")
DEFAULT_URL = "https://pan.xunlei.com/"

# 关心的中文文案：用于反推按钮/菜单候选
KEYWORDS = [
    "登录", "扫码", "转存", "保存到", "保存至", "存到", "存入", "我的云盘",
    "分享", "创建分享", "生成链接", "复制链接", "提取码", "删除", "重命名",
    "新建文件夹", "上传到", "全部文件", "确定", "取消",
]


def main():
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    os.makedirs(USER_DATA, exist_ok=True)

    requests = []
    report = {"url": url, "final_url": "", "title": "", "logged_in": None}

    with sync_playwright() as pw:
        try:
            ctx = pw.chromium.launch_persistent_context(
                USER_DATA, headless=True, channel="msedge",
                user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/134.0.0.0 Safari/537.36"),
            )
        except Exception:
            ctx = pw.chromium.launch_persistent_context(USER_DATA, headless=True)

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.on("request", lambda req: requests.append({
            "method": req.method,
            "url": req.url,
            "type": req.resource_type,
            "post": (req.post_data or "")[:300],
        }) if req.resource_type in ("xhr", "fetch") else None)

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as e:
            report["goto_error"] = str(e)
        page.wait_for_timeout(6000)

        report["final_url"] = page.url
        report["title"] = page.title()
        report["logged_in"] = not any(
            k in page.url for k in ("login", "passport", "signin")
        )

        # 可见文本里命中的关键词 + 上下文
        try:
            body_text = page.locator("body").inner_text(timeout=8000)
        except Exception:
            body_text = page.content()
        report["body_text_head"] = body_text[:1500]
        report["keyword_hits"] = sorted({k for k in KEYWORDS if k in body_text})

        # 可点击元素（button / role=button / a）与输入框
        cands = page.evaluate("""() => {
          const out = {clickable: [], inputs: [], links: []};
          const seen = new Set();
          document.querySelectorAll('button,[role="button"],a,[class*="btn"],[class*="Btn"]')
            .forEach(el => {
              const t = (el.innerText || el.textContent || '').trim().slice(0, 40);
              if (!t || seen.has(t)) return;
              seen.add(t);
              const r = el.getBoundingClientRect();
              if (r.width === 0 || r.height === 0) return;
              out.clickable.push({tag: el.tagName, cls: (el.className || '').toString().slice(0, 120),
                                  text: t, title: el.getAttribute('title') || ''});
            });
          document.querySelectorAll('input').forEach(el => {
            out.inputs.push({type: el.type, placeholder: el.placeholder,
                             readonly: el.readOnly, value: (el.value || '').slice(0, 120)});
          });
          document.querySelectorAll('a[href]').forEach(el => {
            out.links.push((el.innerText || '').trim().slice(0, 30) + ' => ' + el.getAttribute('href'));
          });
          return out;
        }""")
        report["clickable"] = cands["clickable"][:80]
        report["inputs"] = cands["inputs"][:30]
        report["links"] = cands["links"][:40]

        # XHR / fetch 接口摘要
        api = [r for r in requests if "xunlei" in r["url"] or r["type"] in ("xhr", "fetch")]
        report["api_calls"] = api[:60]
        report["api_hosts"] = sorted({
            re.sub(r"^https?://([^/]+).*", r"\1", r["url"]) for r in api
        })

        try:
            page.screenshot(path=os.path.join(HERE, "probe_home.png"), full_page=False)
        except Exception as e:
            report["screenshot_error"] = str(e)

        ctx.close()

    out = os.path.join(HERE, "probe_report.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("== 探针完成 ==")
    print("final_url:", report["final_url"])
    print("title    :", report["title"])
    print("keyword_hits:", report["keyword_hits"])
    print("api_hosts   :", report["api_hosts"])
    print("api_calls   :", len(report["api_calls"]))
    print("报告:", out)


if __name__ == "__main__":
    main()
