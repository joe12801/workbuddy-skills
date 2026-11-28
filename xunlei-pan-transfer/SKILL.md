---
name: xunlei-pan-transfer
version: 1.0.0
display_name: "迅雷云盘转存助手"
display_name_en: "Xunlei Pan Transfer"
allowed-tools: Read,Write,Bash
description: >
  迅雷云盘（pan.xunlei.com）网页端自动化转存技能。基于 Playwright，不下载文件、
  全程网页端操作、登录态持久化。核心链路：打开分享链接 → 提取码 → 勾选文件 →
  「转存到云盘」→ 递归删除广告文件 → 选中转存内容 → 「分享/创建链接」→ 取回新链接。
  附带云盘管理能力：清理测试残留（取消分享+删除转存文件夹）、删除文件夹（进回收站可恢复）、
  取消指定分享（带校验）；以及一整套只读探针与校验脚本（DOM 结构探测、广告文件预演、
  分享链接可用性验证），用于页面改版后重新定位选择器。
  技术要点：迅雷 Web 为 Vue + CSS Modules（类名带哈希），选择器全部采用
  「文本 + 类名前缀 + 结构」多重兜底定位，不写死 class；附加接口嗅探层自动记录
  api-pan.xunlei.com 请求与 /drive/v1/share 响应用于诊断；写操作一律走 UI 点击，
  不硬编码未经验证的 API 端点。依赖：Python 3.8+、playwright（chromium）。
  触发词：迅雷网盘、迅雷云盘、迅雷转存、pan.xunlei.com、迅雷分享链接、
  转存到迅雷、迅雷清广告、迅雷分享管理、取消迅雷分享、迅雷残留清理。
description_zh: "迅雷云盘网页端自动化转存助手：分享链接转存（自动清广告）→ 重新分享 → 取回新链接的完整链路，附带残留清理、分享管理与只读探针，基于 Playwright 持久化登录态，全程网页端操作。"
description_en: "Xunlei Pan (pan.xunlei.com) web automation skill: transfer shared links to your drive (auto ad-cleanup), re-share and get the new link, plus residue cleanup, share management and read-only probes. Built on Playwright with persistent login, no file downloads."
author: XiaoXin
---

# 迅雷云盘转存助手

基于 Playwright 的迅雷云盘网页端自动化。**不下载文件，全程网页端操作、持久化登录态**，登录态独立存放于 `~/.xunlei_to_pan/xunlei_user_data`（不与其他网盘工具共用）。

## 环境准备（首次使用必须）

```bash
pip install -r requirements.txt
playwright install chromium
```

## 三分钟主线

**第 1 步 · 登录（仅首次）**

```bash
python xunlei_try.py --login    # 弹出浏览器，扫码/验证码登录一次，登录态自动持久化
```

**第 2 步 · 自检（不写任何线上数据）**

```bash
python xunlei_try.py
```

**第 3 步 · 全链路转存 + 分享**

```bash
python run_chain.py             # 转存 → 清理广告 → 创建分享，真实写入云盘，全程留痕
```

或在代码中调用模块：

```python
from xunlei_transfer import XunleiTransfer

xt = XunleiTransfer()
xt.login_if_needed()
result = xt.transfer("https://pan.xunlei.com/s/xxxx?pwd=xxxx")
```

## 脚本地图

| 场景 | 用哪个脚本 |
|---|---|
| 转存分享链接（核心能力） | `xunlei_transfer.py`（模块）/ `run_chain.py`（CLI 全链路） |
| 登录 / 自检 / 探针 | `xunlei_try.py --login` / `xunlei_try.py` / `xunlei_try.py --probe <链接>` |
| 清理测试残留（取消分享+删文件夹） | `xunlei_cleanup.py` |
| 删除转存文件夹（进回收站可恢复） | `xunlei_delete_folder.py` |
| 取消指定分享（带完整校验） | `xunlei_cancel_via_api.py` |
| 列出残留（只读，不删） | `xunlei_list_residue.py` |
| 页面改版后重新摸选择器 | `probe_xunlei.py`、`probe_dom.py`、`probe_mydrive.py`、`probe_myshares.py` |
| 分享管理入口探测（只读） | `xunlei_find_cancel.py`、`xunlei_share_actions.py`、`xunlei_share_row.py`、`xunlei_probe_delete.py` |
| 广告文件预演（只读，不删） | `preview_ads.py` |
| 分享链接可用性验证 | `verify_share.py`、`verify_fixed_link.py`、`verify_locators.py` |

## 安全约定（Agent 执行时必须遵守）

1. **写操作前先只读**：执行任何删除/取消类脚本前，先跑对应的只读脚本（`xunlei_list_residue.py`、`preview_ads.py`、`xunlei_probe_delete.py`）确认目标，向用户复述将影响的文件清单。
2. **写操作只作用于登录账号自己的云盘**：删除走云盘回收站机制（可恢复），但不要对含重要文件的目录执行。
3. **选择器失败不要瞎猜**：迅雷类名带哈希后缀，页面改版后先跑探针脚本重新抓取真实 DOM，再对齐 `xunlei_transfer.py` 的定位逻辑。
4. **写操作一律走 UI 点击**：不要硬编码未经验证的转存/删除 API 端点。
5. **凭证安全**：authorization 为运行时捕获，不要把任何包含 Cookie/Token 值的 JSON 打包或外发。

## 已实测的接口（2026-11-10 探针）

- 分享页链接格式：`https://pan.xunlei.com/s/<share_id>?pwd=<提取码>`
- 只读接口：`GET https://api-pan.xunlei.com/drive/v1/share?share_id=<id>&pass_code=<pwd>&limit=30&...`
- 迅雷分享页必须先【勾选文件】才能点转存（区别于夸克一键保存整个分享）
