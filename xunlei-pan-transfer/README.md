# 迅雷云盘转存模块（分享版）

基于 Playwright 的迅雷云盘（pan.xunlei.com）网页端自动化模块：**不下载文件，全程网页端操作、持久化登录态**，实现「打开分享链接 → 提取码 → 勾选文件 → 转存到云盘 → 递归清理广告文件 → 创建分享 → 取回新链接」的完整链路，并附带残留清理与只读探针工具。

## 功能特性

- 模仿 quark_transfer.py 的原理与接口约定，已按迅雷云盘实际形态适配
- 迅雷分享页必须先勾选文件才能转存（区别于夸克一键保存），已做多重兜底定位
- 迅雷 Web 为 Vue + CSS Modules（类名带哈希），全部采用「文本 + 类名前缀 + 结构」定位，不写死 class
- 附加接口嗅探层：自动记录 api-pan.xunlei.com 请求头与 /drive/v1/share 响应，用于诊断与输出
- 写操作一律走 UI 点击，不硬编码未经验证的转存 API 端点
- 登录态独立目录：`~/.xunlei_to_pan/xunlei_user_data`（不与其他网盘工具共用）

## 环境要求

```bash
pip install -r requirements.txt
playwright install chromium
```

依赖：Python 3.8+、Playwright（Chromium 内核）。

## 快速开始

```bash
# 1. 首次登录（弹出浏览器，扫码/验证码登录一次，登录态自动持久化）
python xunlei_try.py --login

# 2. 自检（不写任何线上数据）
python xunlei_try.py

# 3. 对真实分享链接做只读探测
python xunlei_try.py --probe "https://pan.xunlei.com/s/xxxx"

# 4. 全链路实跑：转存 → 清理广告 → 创建分享（真实写入云盘，全程留痕）
python run_chain.py
```

核心用法（在自己的代码中调用模块）：

```python
from xunlei_transfer import XunleiTransfer

xt = XunleiTransfer()
xt.login_if_needed()
result = xt.transfer("https://pan.xunlei.com/s/xxxx?pwd=xxxx")  # 转存+清广告
```

## 文件清单

### 核心模块

| 文件 | 说明 |
|---|---|
| `xunlei_transfer.py` | 核心模块：登录、转存、清理广告、创建分享，`XunleiTransfer` 类 |
| `xunlei_try.py` | 登录 / 自检 / 探针 CLI |
| `run_chain.py` | 全链路实跑：转存 → 清理广告 → 创建分享（真实写入，全程留痕） |

### 云盘管理（含写操作，谨慎使用）

| 文件 | 说明 |
|---|---|
| `xunlei_cleanup.py` | 清理本次测试残留：取消分享 + 删除转存文件夹 |
| `xunlei_cancel_via_api.py` | 对指定分享执行取消（带完整校验）并复查 |
| `xunlei_delete_folder.py` | 删除指定转存文件夹（进回收站，可恢复） |

### 云盘管理（只读探测）

| 文件 | 说明 |
|---|---|
| `xunlei_find_cancel.py` | 只读：探测分享管理弹窗与 share 相关 API 端点 |
| `xunlei_share_actions.py` | 只读：hover/右键分享记录行，定位取消分享入口 |
| `xunlei_share_row.py` | 只读：定位「我的分享」目标行祖先链与操作控件 |
| `xunlei_list_residue.py` | 只读：列出测试残留（分享记录 + 转存文件夹），不做删除 |
| `xunlei_probe_delete.py` | 只读：探测取消分享与根目录删除的触发方式（不点确认） |

### 页面探针与校验（只读）

| 文件 | 说明 |
|---|---|
| `probe_xunlei.py` | 首页/分享页 DOM 与接口探测，输出 probe_report.json |
| `probe_dom.py` | 登录态复用验证 + 文件行/勾选框/转存按钮结构探测 |
| `probe_mydrive.py` | 「我的云盘」列表页按钮文案 / 文件行类名 / 搜索框探测 |
| `probe_myshares.py` | 「我的分享」页探测，提取 pass_code 与完整链接 |
| `preview_ads.py` | 只读预演：列出会被清理的广告文件，不做删除 |
| `verify_locators.py` | 验证模块对真实分享页的定位逻辑（绝不点击写操作） |
| `verify_share.py` | 验证新分享链接未登录可打开、提取码是否补齐 |
| `verify_fixed_link.py` | 验证提取码补齐修复后的链接可用性 |

## 注意事项

- 所有「写操作」脚本均作用于**登录账号自己的迅雷云盘**，请确认目标文件夹后再执行
- 删除操作走云盘回收站机制，可恢复；但请勿对重要目录执行
- 本模块仅供个人学习与效率工具用途，请遵守迅雷云盘服务条款
