# -*- coding: utf-8 -*-
"""
迅雷云盘分享转存模块 —— 模仿 quark_transfer.py 的原理与接口约定

原理（与夸克模块一致：不下载文件，全程在网页端操作、持久化登录态）：
    打开分享链接 → (提取码) → 勾选文件 → 「转存到云盘」→ 确认目标目录
    → 递归删除广告文件 → 选中转存内容 → 「分享 / 创建链接」→ 取回新链接

与夸克模块的差异点（已按迅雷云盘实际形态适配）：
    1. 登录态目录独立：~/.xunlei_to_pan/xunlei_user_data（不与夸克共用）
    2. 迅雷分享页必须先【勾选文件】才能点转存，夸克是一键保存整个分享
    3. 迅雷分享链接格式 https://pan.xunlei.com/s/<share_id>?pwd=<提取码>
    4. 迅雷 Web 是 Vue + CSS Modules（类名带哈希，如 Share__xxx--wT3Lf），
       不能写死 class，故全部用「文本 + 类名前缀 + 结构」多重兜底定位
    5. 附加一层【接口嗅探】：自动记录页面发出的 api-pan.xunlei.com 请求头
       与 /drive/v1/share 响应，用于读取分享标题、诊断选择器、供 probe() 输出。
       写操作一律走 UI 点击，不硬编码未经验证的转存 API 端点。

已实测的只读接口（2026-11-10 探针）：
    GET https://api-pan.xunlei.com/drive/v1/share?share_id=<id>&pass_code=<pwd>&limit=30&...
    GET https://api-pan.xunlei.com/drive/v1/share/detail          （分页列分享内文件）
    GET https://api-pan.xunlei.com/drive/v1/files?parent_id=&usage=DISPLAY&limit=50
    迅雷与 PikPak 同源；转存动作官方对应 ShareRestore（RESTORE_START），
    但本模块不直接调用，避免签名/校验头猜错造成误操作。

对外接口与 QuarkTransfer 完全一致，可直接在流水线里替换：
    from xunlei_transfer import XunleiTransfer
    x = XunleiTransfer(); x.start(headless=True)
    x.check_login()
    ok, name, msg   = x.transfer(url, password, manual_name)
    ok, n, msg      = x.clean_ads(name)
    ok, new_url, msg= x.create_share(name)
    ok, new_url, msg= x.process_link(url)      # 一条龙

未验证项（需要一次真实登录 + 一条有效分享链接）：
    转存/分享弹窗内的确切按钮文案与 DOM、广告删除的确认弹窗。
    这些全部做成「候选文案 + 轮询 + 日志」结构，跑一次 probe() 即可按实际页面补齐。
"""
import json
import os
import re
import time
import urllib.parse

from playwright.sync_api import sync_playwright

# ---------------- 常量 ----------------
PAN_HOME = "https://pan.xunlei.com/"
API_BASE = "https://api-pan.xunlei.com"

# 供流水线复用的链接正则（与 daily_auto.py 里 QUARK_LINK_RE 同角色）
SHARE_LINK_RE = r'https?://pan\.xunlei\.com/s/[A-Za-z0-9_-]+(?:\?[^\s，。；、"\'<>（）()]*)?'
XUNLEI_LINK_RE = SHARE_LINK_RE

USER_DATA_DIR = os.path.join(os.path.expanduser("~"), ".xunlei_to_pan", "xunlei_user_data")

# 与夸克模块同口径的广告文件扩展名
AD_EXTENSIONS = {'.url', '.txt', '.jpg', '.jpeg', '.doc', '.docx', '.lnk', '.html'}

# 转存按钮候选（迅雷官方/帮助中心/各版本客户端文案）
SAVE_TEXTS = ['转存到云盘', '保存到我的云盘', '保存到云盘', '保存至云盘',
              '转存', '保存', '秒存']
# 路径选择弹窗确认按钮候选
# 注意：不要放宽泛的「保存」，否则没有弹窗时会把分享页的「保存到云盘」再点一次，
# 造成同一条分享被转存两遍（生成 xxx(1)）。
CONFIRM_TEXTS = ['确定保存', '确认保存', '保存到此处', '保存到这个位置',
                 '立即转存', '确定']
# 提取码确认按钮候选
PASS_TEXTS = ['提取文件', '解锁', '确认', '确定', '提交']
# 创建分享按钮候选
SHARE_TEXTS = ['分享', '创建链接', '生成链接', '复制链接']
CREATE_TEXTS = ['创建链接', '生成链接', '创建分享', '确定', '立即创建']

# 文件行选择器候选（CSS Modules 类名带哈希，只能用前缀/结构匹配）
ROW_SELECTORS = [
    # 实测分享页：Share__fileList 下的 SourceListItem__item--<hash>
    '[class*="SourceListItem__item"]', '[class*="SourceListItem__root"]',
    '[class*="FileList__row"]', '[class*="fileList__row"]',
    '[class*="ListItem__root"]', '[class*="list-item"]',
    '[class*="FileItem__"]', '[class*="file-item"]',
    '[role="row"]', 'tbody tr',
]
TABLE_HEADER_WORDS = ('文件名', '名称', '大小', '修改时间', '创建时间', '全选')
HEADER_PREFIXES = ('文件名', '修改时间', '创建时间', '大小')

ERROR_WORDS = ('网络异常', '分享已失效', '链接已失效', '分享不存在', '文件不存在',
               '已取消分享', '分享已被删除', '该分享已过期', '内容违规')

NAME_BAD_WORDS = ('登录', '注册', '分享', '提取码', '迅雷云盘', '客户端下载',
                  '开通会员', '我的文件', '全部文件', '转存', '保存', '下载',
                  '重试', '网络异常')


class XunleiTransfer:
    """迅雷云盘分享转存器（Playwright 版，持久化登录）"""

    # 与 QuarkTransfer 同款：进程内复用同一个 persistent context，避开 profile 锁
    _XL_CTX = None
    _HOOKED_PAGES = set()

    def __init__(self):
        self.playwright = None
        self.context = None
        self.page = None
        self._own_pw = False
        self._stop_flag = False
        self._api_headers = {}
        self._api_log = []          # 嗅探到的接口请求
        self._share_responses = []  # /drive/v1/share 响应体

    def stop(self):
        self._stop_flag = True

    # ---------------- 启动 / 登录 ----------------

    def start(self, headless=False):
        """
        启动浏览器（持久化用户目录，复用登录态）
        :param headless: True=后台运行（已登录时用）；False=弹出窗口（首次登录时用）
        """
        self._stop_flag = False
        if XunleiTransfer._XL_CTX is not None:
            try:
                self.context = XunleiTransfer._XL_CTX
                self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
                self._attach_hooks()
                return self
            except Exception:
                XunleiTransfer._XL_CTX = None

        # 优先复用流水线里的 playwright 单例（与 quark/baidu/caiyun 模块共存）
        try:
            from playwright_shared import get_pw
            self.playwright = get_pw()
            self._own_pw = False
        except Exception:
            self.playwright = sync_playwright().start()
            self._own_pw = True

        os.makedirs(USER_DATA_DIR, exist_ok=True)
        ua = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36')
        for kwargs in (
            dict(channel="msedge", user_agent=ua),
            dict(channel="chrome", user_agent=ua),
            dict(user_agent=ua),
        ):
            try:
                self.context = self.playwright.chromium.launch_persistent_context(
                    USER_DATA_DIR, headless=headless, accept_downloads=True, **kwargs)
                break
            except Exception:
                continue
        if self.context is None:
            raise RuntimeError("无法启动浏览器：msedge / chrome / 内置 chromium 均失败")

        XunleiTransfer._XL_CTX = self.context
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        try:
            self.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=PAN_HOME)
        except Exception:
            pass
        self._attach_hooks()
        return self

    def _attach_hooks(self):
        """挂网络嗅探：记录 api-pan.xunlei.com 的请求头与分享接口响应"""
        key = id(self.page)
        if key in XunleiTransfer._HOOKED_PAGES:
            return
        XunleiTransfer._HOOKED_PAGES.add(key)
        try:
            self.page.on("request", self._on_request)
            self.page.on("response", self._on_response)
        except Exception:
            pass

    def _on_request(self, req):
        try:
            if API_BASE not in req.url:
                return
            h = dict(req.headers)
            # 这些头由 context.request 自己生成，不能回填
            for k in ("host", "content-length", "connection", "accept-encoding"):
                h.pop(k, None)
            # 未登录时没有 authorization，但 x-device-id / x-client-id 等头仍然有效，
            # 且 /drive/v1/share 这类只读接口未登录也可访问，所以无条件学习；
            # 一旦捕获到带 authorization 的版本就覆盖（登录后权限更全）。
            if h.get("authorization") or not self._api_headers:
                self._api_headers = h
            self._api_log.append({
                "method": req.method, "url": req.url,
                "post": (req.post_data or "")[:300],
            })
        except Exception:
            pass

    def _on_response(self, resp):
        try:
            if "/drive/v1/share" not in resp.url or resp.request.method != "GET":
                return
            body = resp.text()[:20000]
            self._share_responses.append({"url": resp.url, "status": resp.status, "body": body})
        except Exception:
            pass

    def _api_get(self, path, params=None):
        """复用页面嗅探到的请求头做只读 GET；无头信息时静默返回 None"""
        if not self._api_headers or not self.context:
            return None
        url = API_BASE + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        try:
            r = self.context.request.get(url, headers=self._api_headers, timeout=15000)
            return r.json()
        except Exception:
            return None

    def check_login(self, navigate=True):
        """
        检查登录状态：迅雷未登录会把首页重定向到 /login/（登录框在 iframe 内）
        :param navigate: 是否主动导航到首页。等待用户登录期间必须传 False，
                         否则反复 goto 会打断 iframe 里正在进行的扫码/验证码输入。
        """
        try:
            if navigate:
                self.page.goto(PAN_HOME, wait_until="domcontentloaded", timeout=20000)
                self.page.wait_for_timeout(3000)
            u = self.page.url
            if "/login" in u or "passport" in u or "i.xunlei.com" in u:
                return False
            try:
                text = self.page.locator("body").inner_text(timeout=5000)
            except Exception:
                text = ""
            # 登录页 iframe 内容抓不到时，用「顶栏有登录/注册且没有文件区」兜底
            if ("登录" in text and ("注册" in text)
                    and not any(k in text for k in ("我的文件", "全部文件", "我的资源", "新建"))):
                return False
            return True
        except Exception:
            return False

    def _has_session_cookie(self):
        """兜底：登录组件在 iframe 内完成时主页面可能不跳转，用会话 cookie 判断"""
        try:
            names = {c.get("name", "").lower() for c in self.context.cookies()}
            return any(k in n for n in names
                       for k in ("token", "session", "auth", "login", "userid", "user_id"))
        except Exception:
            return False

    def wait_for_login(self, max_wait=180, progress_callback=None):
        """
        等待用户在弹出的浏览器窗口里完成登录（手机验证码 / 扫码 / 账号密码）。
        等待期间绝不导航页面，只观察 URL 与会话 cookie；确认已登录时才做一次带导航的复核。
        """
        login_hosts = ("/login", "passport", "i.xunlei.com")
        for i in range(max_wait):
            if self._stop_flag:
                return False
            try:
                u = self.page.url or ""
            except Exception:
                return False
            left_login_page = (u.startswith("https://pan.xunlei.com")
                               and not any(k in u for k in login_hosts))
            if left_login_page:
                # 主页面已跳走，稍等渲染后做「不导航」的复核
                self.page.wait_for_timeout(1500)
                if self.check_login(navigate=False):
                    return True
            elif i > 0 and i % 20 == 0 and self._has_session_cookie():
                # iframe 内登录可能不改主页面 URL：每 20 秒用会话 cookie 兜底复核一次
                if self.check_login(navigate=True):
                    return True
            if progress_callback and i % 15 == 0:
                progress_callback(f"等待迅雷云盘登录中... 已等待 {i} 秒（请在弹出的窗口里操作）")
            time.sleep(1)
        return False

    # ---------------- 步骤1：转存 ----------------

    @staticmethod
    def parse_share(url, password=""):
        """解析 share_id 与提取码：/s/<id>?pwd=xxx（也兼容 ?code=）"""
        m = re.search(r'pan\.xunlei\.com/s/([A-Za-z0-9_-]+)', url or "")
        if not m:
            return "", ""
        sid = m.group(1)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        pwd = password or (qs.get("pwd") or qs.get("code") or [""])[0]
        return sid, pwd

    def transfer(self, share_url, password='', manual_name='',
                 progress_callback=None, log_callback=None):
        """
        打开分享链接，勾选文件并转存到自己的云盘
        :return: (success, transferred_name, message)
        """
        def log(msg):
            if log_callback:
                log_callback(msg)

        try:
            sid, pwd = self.parse_share(share_url, password)
            if not sid:
                return False, '', '不是合法的迅雷云盘分享链接（应为 pan.xunlei.com/s/...）'
            if progress_callback:
                progress_callback(5, 100)

            # 1. 打开分享页
            log(f"打开迅雷分享链接（share_id={sid}）...")
            # 每条链接都是独立的，清掉上一条的分享响应，避免误把旧名字当成本次内容
            self._share_responses.clear()
            try:
                self.page.goto(share_url, wait_until="domcontentloaded", timeout=30000)
            except Exception as e:
                return False, '', f'打开分享页失败: {str(e)[:80]}'
            self.page.wait_for_timeout(4500)

            # 2. 提取码
            if pwd:
                if self._share_pass_code_ok(sid):
                    log(f"提取码 {pwd} 已随链接生效，分享接口直接返回文件列表，无需手动输入")
                else:
                    log(f"检测到提取码 {pwd}，正在提取文件...")
                    self._fill_pass_code(pwd, log)
            if progress_callback:
                progress_callback(20, 100)

            # 3. 分享有效性检查（假链接会显示「网络异常，请稍后重试」）
            if self._is_share_error():
                return False, '', '分享无效：页面提示失效/过期/网络异常，请检查链接与提取码'

            # 4. 识别转存内容名
            content_name = manual_name.strip() if manual_name else ''
            if content_name:
                log(f"使用手动填写的内容名称：{content_name}")
            else:
                content_name = self._detect_content_name()
                log(f"识别到分享内容：{content_name}" if content_name
                    else "⚠ 未自动识别内容名，稍后用列表定位（也可手动填写）")

            # 5. 勾选文件（迅雷特有：不勾选则转存按钮为灰）
            selected = self._select_all(log)
            if not selected:
                log("⚠ 未找到可勾选的文件行，尝试直接点击转存按钮")
            if progress_callback:
                progress_callback(35, 100)

            # 6. 点击转存
            log("点击「转存到云盘 / 保存到我的云盘」...")
            if not (self._click_save_button(log)
                    or self._click_by_texts(SAVE_TEXTS, log, rounds=10)):
                return False, '', ('未找到「转存到云盘」按钮：可能未登录、未勾选文件、'
                                   '或分享已失效')
            # 7. 确认目标目录弹窗（迅雷有的版本直接保存，有的弹路径选择）
            log("确认转存目标目录...")
            has_dialog = False
            for _ in range(8):
                if self._dialog_exists():
                    has_dialog = True
                    break
                self.page.wait_for_timeout(1000)
            if has_dialog:
                log("检测到路径选择弹窗，点击确认保存")
                if not self._click_by_texts(CONFIRM_TEXTS, log, rounds=8):
                    log("⚠ 弹窗存在但未找到确定按钮（可能已自动保存）")
            else:
                log("未出现路径弹窗，视为点击后已直接保存（不重复点击转存按钮）")
            if progress_callback:
                progress_callback(60, 100)

            # 8. 等待转存完成（迅雷是异步 restore 任务），轮询只读接口 + 文件列表
            log("等待转存完成（异步任务，最多 30 秒）...")
            recent, confirmed = '', False
            for k in range(15):
                if self._stop_flag:
                    return False, '', "已终止"
                time.sleep(2)
                st = self._restore_state(sid)
                if isinstance(st, dict) and st.get("has_restored"):
                    if not confirmed:
                        log("✓ 接口确认该分享已转存")
                    confirmed = True
                if k % 2 == 0:
                    recent = self._read_recent_first_name() or recent
                if confirmed and (recent or content_name):
                    break
            if recent and not manual_name:
                content_name = recent
                log(f"✓ 从文件列表读取到转存名称：{content_name}")
            self._goto_root()
            if progress_callback:
                progress_callback(100, 100)
            tip = '' if confirmed else '（接口未确认转存状态，建议人工核对云盘）'
            return True, content_name, f'转存成功：{content_name or "内容已保存到云盘"}{tip}'

        except Exception as e:
            return False, '', f'转存异常: {str(e)}'

    # ---------------- 步骤2：清理广告 ----------------

    def clean_ads(self, item_name, log_callback=None):
        """
        递归删除转存内容里的广告文件；单文件直接跳过
        :return: (success, deleted_count, message)
        """
        def log(msg):
            if log_callback:
                log_callback(msg)

        try:
            log("开始清理转存内容中的广告文件...")
            row = self._locate_item_row(item_name, log)
            if not row:
                return False, 0, f'未找到转存内容：{item_name or "未知"}'
            row_name = self._row_name(row)
            before_url = self.page.url
            try:
                (row.query_selector('[class*="name"]') or row).dblclick()
                self.page.wait_for_timeout(3000)
            except Exception:
                pass
            if self.page.url == before_url and not self._rows():
                log("转存的是单个文件，无需清理广告（压缩包内部广告无法清除）")
                return True, 0, '单文件无需清理'

            deleted = self._clean_folder_recursive(depth=0, log=log)
            self._goto_root()
            return True, deleted, f'清理完成，删除 {deleted} 个广告文件'
        except Exception as e:
            return False, 0, f'清理广告异常: {str(e)}'

    def _clean_folder_recursive(self, depth, log, max_depth=5):
        if depth > max_depth or self._stop_flag:
            return 0
        total = 0
        rows = self._rows()
        # 当前层广告
        ads = [r for r in rows
               if os.path.splitext(self._row_name(r))[1].lower() in AD_EXTENSIONS]
        if ads:
            for r in ads:
                self._check_row(r)
            self.page.wait_for_timeout(400)
            if self._click_by_texts(['删除'], log, rounds=4):
                self._click_by_texts(['确定', '删除', '确认'], log, rounds=4)
                self.page.wait_for_timeout(1800)
                total += len(ads)
        # 递归子文件夹
        folders = []
        for r in self._rows():
            name = self._row_name(r)
            if not name or os.path.splitext(name)[1]:
                continue
            if os.path.splitext(name)[1].lower() in AD_EXTENSIONS:
                continue
            folders.append((r, name))
        for r, name in folders[:30]:
            back_url = self.page.url
            try:
                (r.query_selector('[class*="name"]') or r).dblclick()
                self.page.wait_for_timeout(2200)
                if self.page.url != back_url or self._rows():
                    total += self._clean_folder_recursive(depth + 1, log, max_depth)
                    self.page.go_back()
                    self.page.wait_for_timeout(1500)
            except Exception:
                continue
        return total

    # ---------------- 步骤3：创建分享 ----------------

    def create_share(self, item_name, progress_callback=None, log_callback=None):
        """
        对转存后的内容创建自己的分享链接
        :return: (success, share_url, message)
        """
        def log(msg):
            if log_callback:
                log_callback(msg)

        try:
            if self._stop_flag:
                return False, '', "已终止"
            if progress_callback:
                progress_callback(85, 100)

            last_err = '未知错误'
            for attempt in range(3):
                row = self._locate_item_row(item_name, log)
                if not row:
                    return False, '', f'未找到转存内容：{item_name or "未知"}'
                log(f"定位到转存内容：{self._row_name(row)}")
                try:
                    self._check_row(row)
                    # 有些版本用右键菜单
                    try:
                        row.click(button="right")
                        self.page.wait_for_timeout(600)
                    except Exception:
                        pass
                    if not self._click_by_texts(SHARE_TEXTS, log, rounds=6):
                        last_err = '未找到「分享」入口'
                        self._close_dialog()
                        continue
                    # 有效期 / 免提取码：能勾就勾，勾不到按默认
                    self._click_by_texts(['永久有效', '永久', '不过期'], log, rounds=2, quiet=True)
                    self._click_by_texts(['分享链接快速访问'], log, rounds=2, quiet=True)
                    self._click_by_texts(CREATE_TEXTS, log, rounds=6)
                    url = self._extract_share_url(log)
                    if url:
                        if progress_callback:
                            progress_callback(100, 100)
                        return True, url, '分享创建成功'
                    last_err = '未取到分享链接（弹窗可能未出现）'
                    self._close_dialog()
                except Exception as e:
                    last_err = str(e)[:120]
                    self._close_dialog()
            return False, '', f'创建分享失败：{last_err}'
        except Exception as e:
            return False, '', f'创建分享异常: {str(e)}'

    def process_link(self, url, password='', manual_name='',
                     log_callback=None, progress_callback=None):
        """一条龙：转存 → 清理广告 → 创建分享。返回 (success, new_share_url, message)"""
        def log(msg):
            if log_callback:
                log_callback(msg)

        try:
            ok, name, msg = self.transfer(url, password, manual_name,
                                          log_callback=log)
            if not ok:
                return False, '', f'转存失败：{msg}'
            log(f"✓ {msg}")
            clean_ok, deleted, cmsg = self.clean_ads(name, log_callback=log)
            log(f"✓ {cmsg}" if clean_ok else f"⚠ 广告清理未成功：{cmsg}")
            ok3, share_url, msg3 = self.create_share(name, log_callback=log)
            if not ok3:
                return False, '', f'创建分享失败：{msg3}'
            log(f"✓ 新分享链接：{share_url}")
            return True, share_url, ''
        except Exception as e:
            return False, '', f'处理异常: {str(e)}'

    # ---------------- 探针（给真实链接跑一次，用于补齐选择器） ----------------

    def probe(self, url, out_path=None):
        """只读探测：DOM 文案/按钮/输入框 + 接口请求与响应，输出 JSON"""
        if not self.page:
            self.start(headless=True)
        self.page.goto(url, wait_until="domcontentloaded", timeout=30000)
        self.page.wait_for_timeout(6000)
        try:
            body = self.page.locator("body").inner_text(timeout=8000)
        except Exception:
            body = ""
        dom = self.page.evaluate("""() => {
          const c = [], i = [], seen = new Set();
          document.querySelectorAll('button,[role="button"],a,[class*="btn"],[class*="Btn"]')
            .forEach(el => {
              const t = (el.innerText || '').trim().slice(0, 40);
              const r = el.getBoundingClientRect();
              if (!t || r.width === 0 || seen.has(t)) return;
              seen.add(t);
              c.push({tag: el.tagName, cls: (el.className||'').toString().slice(0,100), text: t});
            });
          document.querySelectorAll('input').forEach(el =>
            i.push({type: el.type, placeholder: el.placeholder, readonly: el.readOnly}));
          return {clickable: c.slice(0, 100), inputs: i.slice(0, 40)};
        }""")
        report = {
            "url": url, "final_url": self.page.url, "title": self.page.title(),
            "body_text_head": body[:2000],
            "clickable": dom["clickable"], "inputs": dom["inputs"],
            "api_requests": self._api_log[-40:],
            "share_responses": self._share_responses[-5:],
            "learned_header_keys": sorted(self._api_headers.keys()),
        }
        if out_path:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
        return report

    # ---------------- 通用 DOM 辅助 ----------------

    def _share_pass_code_ok(self, sid):
        """分享接口已直接返回文件列表 => URL 里的提取码已生效，无需再手动输入"""
        for item in reversed(self._share_responses):
            if "/drive/v1/share?" not in item["url"] or sid not in item["url"]:
                continue
            try:
                d = json.loads(item["body"])
                if d.get("share_status") == "OK" and (d.get("files") or d.get("file_num")):
                    return True
            except Exception:
                pass
        return False

    def _already_all_selected(self):
        """实测：迅雷分享页默认已全选（header 与行 checkbox 都带 is-checked）"""
        try:
            return self.page.evaluate("""() => {
              const isOn = el => !!el && (
                el.checked === true ||
                (el.className || '').toString().includes('is-checked') ||
                el.getAttribute('aria-checked') === 'true');
              const head = document.querySelector('[class*="listHeaderCheckbox"]');
              if (head && (isOn(head.querySelector('input[type="checkbox"]')) ||
                           isOn(head.querySelector('[class*="checkbox"]')))) return true;
              const rows = document.querySelectorAll('[class*="SourceListItem__item"]');
              if (!rows.length) return false;
              return Array.from(rows).every(r =>
                isOn(r.querySelector('input[type="checkbox"]')) ||
                isOn(r.querySelector('[class*="checkbox"]')) ||
                r.getAttribute('aria-selected') === 'true');
            }""")
        except Exception:
            return False

    def _click_save_button(self, log):
        """实测转存按钮：button.td-button.save.saveToCloud（CSS Modules 下类名稳定）"""
        for sel in ('button.saveToCloud', '[class*="saveToCloud"]',
                    'button.save', '[class*="Share__btn--"]'):
            try:
                for el in self.page.query_selector_all(sel)[:3]:
                    if not el.is_visible() or el.is_disabled():
                        continue
                    t = (el.inner_text() or "").strip()
                    if t and not any(k in t for k in ("保存", "转存", "秒存")):
                        continue
                    el.click()
                    log(f"  点击按钮：{t}（{sel}）")
                    self.page.wait_for_timeout(1200)
                    return True
            except Exception:
                continue
        return False

    def _restore_state(self, sid):
        """只读：查询该分享是否已转存/订阅（转存任务为异步，用来辅助判定完成）"""
        d = self._api_get("/drive/v1/share/restore/get_subscribe_info",
                          {"space": "", "share_id": sid})
        return d if isinstance(d, dict) else None

    def _is_share_error(self):
        try:
            text = self.page.locator("body").inner_text(timeout=5000)
        except Exception:
            text = ""
        return any(w in text for w in ERROR_WORDS)

    def _fill_pass_code(self, pwd, log):
        for i in range(6):
            inp = None
            # 注意：分享页还有「搜索分享中的文件」输入框，绝不能把它当提取码框填，
            # 否则会把提取码灌进搜索框、把文件列表过滤空，导致转存按钮失效。
            for sel in ('input[placeholder*="提取码"]', 'input[placeholder*="访问码"]',
                        'input[placeholder*="密码"]', 'input[type="password"]',
                        'input[maxlength="4"]', '[class*="passCode"] input',
                        '[class*="pass_code"] input'):
                try:
                    els = self.page.query_selector_all(sel)
                    for el in els:
                        ph = (el.get_attribute("placeholder") or "").lower()
                        if "搜索" in ph or "search" in ph:
                            continue
                        if el.is_visible():
                            inp = el
                            break
                except Exception:
                    continue
                if inp:
                    break
            if not inp:
                self.page.wait_for_timeout(1000)
                continue
            try:
                inp.fill(pwd)
                self.page.wait_for_timeout(400)
                self._click_by_texts(PASS_TEXTS, log, rounds=4, quiet=True)
                self.page.wait_for_timeout(3500)
                return True
            except Exception:
                pass
        log("⚠ 未找到提取码输入框（若分享无需提取码可忽略）")
        return False

    def _detect_content_name(self):
        # 方式1：嗅探到的 /drive/v1/share 响应（最可靠）
        for item in reversed(self._share_responses):
            try:
                data = json.loads(item["body"])
                for key in ("title", "share_title", "name", "share_name"):
                    v = self._dig(data, key)
                    if isinstance(v, str) and 0 < len(v) < 100:
                        return v.strip()
            except Exception:
                continue
        # 方式2：页面标题
        try:
            t = self.page.title().replace("迅雷云盘", "").replace("-", "").strip()
            if t and len(t) < 100 and not any(k in t for k in NAME_BAD_WORDS):
                return t
        except Exception:
            pass
        # 方式3：分享页标题元素（CSS Modules 前缀匹配）
        for sel in ('[class*="Share__"] [class*="title"]', '[class*="Share__"] [class*="name"]',
                    '[class*="shareTitle"]', '[class*="fileName"]', 'h1', 'h2', 'h3'):
            try:
                for el in self.page.query_selector_all(sel):
                    t = el.inner_text().strip()
                    if t and len(t) < 100 and not any(k in t for k in NAME_BAD_WORDS):
                        return t
            except Exception:
                continue
        # 方式4：文件列表第一行
        rows = self._rows()
        if rows:
            n = self._row_name(rows[0])
            if n and not any(k in n for k in NAME_BAD_WORDS):
                return n
        return ''

    @staticmethod
    def _dig(obj, key, depth=0):
        if depth > 6:
            return None
        if isinstance(obj, dict):
            if key in obj and obj[key]:
                return obj[key]
            for v in obj.values():
                r = XunleiTransfer._dig(v, key, depth + 1)
                if r:
                    return r
        elif isinstance(obj, list):
            for v in obj[:20]:
                r = XunleiTransfer._dig(v, key, depth + 1)
                if r:
                    return r
        return None

    def _rows(self):
        out, seen = [], set()
        for sel in ROW_SELECTORS:
            try:
                for el in self.page.query_selector_all(sel):
                    k = id(el)
                    if k in seen:
                        continue
                    seen.add(k)
                    try:
                        t = el.inner_text().strip()
                        if not t or (t in TABLE_HEADER_WORDS):
                            continue
                        if any(t.startswith(w) for w in HEADER_PREFIXES):
                            continue
                        if el.bounding_box() is None:
                            continue
                        out.append(el)
                    except Exception:
                        continue
            except Exception:
                continue
            if out:
                return out
        return out

    def _row_name(self, row):
        try:
            el = (row.query_selector('[class*="name"]') or
                  row.query_selector('[class*="Name"]') or
                  row.query_selector('[title]'))
            if el:
                t = (el.get_attribute("title") or el.inner_text() or "").strip()
                if t:
                    return t.split("\n")[0]
            return row.inner_text().strip().split("\n")[0]
        except Exception:
            return ''

    def _check_row(self, row):
        """勾选一行：优先可视 checkbox 容器，必要时用原生事件强制触发"""
        cb = None
        for sel in ('input[type="checkbox"]', '[class*="checkbox"]', '[class*="Checkbox"]',
                    '[role="checkbox"]'):
            try:
                cb = row.query_selector(sel)
            except Exception:
                cb = None
            if cb:
                break
        try:
            if cb is None:
                row.click(position={"x": 12, "y": 12})
                return
            if hasattr(cb, "is_checked") and cb.is_checked():
                return
            cb.evaluate("""el => {
                const w = el.closest('label') || el.closest('[class*="checkbox"]');
                if (w && w !== el) { w.click(); return; }
                el.click();
            }""")
            self.page.wait_for_timeout(250)
            if hasattr(cb, "is_checked") and not cb.is_checked():
                cb.evaluate("""el => {
                    if (el.tagName === 'INPUT') {
                        const s = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'checked').set;
                        s.call(el, true);
                        el.dispatchEvent(new Event('change', {bubbles:true}));
                    } else {
                        el.setAttribute('aria-checked','true');
                    }
                }""")
        except Exception:
            try:
                cb.click(force=True) if cb else row.click()
            except Exception:
                pass

    def _select_all(self, log):
        """分享页全选：已默认全选时绝不能再点（会取消勾选，令转存按钮变灰）"""
        if self._already_all_selected():
            log("分享页已默认勾选全部文件，跳过点击「全选」")
            return True
        for sel in ('text=全选', '[class*="selectAll"]', '[class*="SelectAll"]'):
            try:
                for el in self.page.query_selector_all(sel)[:3]:
                    if el.is_visible():
                        el.click()
                        self.page.wait_for_timeout(600)
                        if self._has_checked_row():
                            log("已点击「全选」并确认选中")
                            return True
            except Exception:
                continue
        rows = self._rows()
        if not rows:
            return False
        for r in rows[:50]:
            self._check_row(r)
        log(f"已逐行勾选 {min(len(rows), 50)} 行")
        return True

    def _has_checked_row(self):
        try:
            for r in self._rows()[:10]:
                cb = (r.query_selector('input[type="checkbox"]') or
                      r.query_selector('[aria-checked="true"]'))
                if cb is None:
                    continue
                if hasattr(cb, "is_checked"):
                    if cb.is_checked():
                        return True
                elif cb.get_attribute("aria-checked") == "true":
                    return True
        except Exception:
            pass
        return False

    def _click_by_texts(self, texts, log, rounds=6, quiet=False):
        """轮询点击候选文案按钮；兼容 text= 语法失效的情况"""
        for _ in range(rounds):
            if self._stop_flag:
                return False
            for t in texts:
                candidates = []
                try:
                    candidates += self.page.query_selector_all(f'text="{t}"')
                except Exception:
                    pass
                try:
                    candidates += self.page.get_by_role("button", name=t, exact=True).all()
                except Exception:
                    pass
                for el in candidates:
                    try:
                        if not el.is_visible():
                            continue
                        txt = (el.inner_text() or "").strip()
                        if txt and txt != t and t not in txt:
                            continue
                        el.click()
                        if not quiet:
                            log(f"  点击按钮：{t}")
                        self.page.wait_for_timeout(1200)
                        return True
                    except Exception:
                        continue
            # 兜底：遍历所有按钮/可点元素按包含关系匹配
            try:
                for el in self.page.query_selector_all('button,[role="button"],[class*="btn"]')[:200]:
                    txt = (el.inner_text() or "").strip()
                    if not txt or len(txt) > 20 or not el.is_visible():
                        continue
                    if any(t in txt for t in texts):
                        el.click()
                        if not quiet:
                            log(f"  点击按钮：{txt}")
                        self.page.wait_for_timeout(1200)
                        return True
            except Exception:
                pass
            self.page.wait_for_timeout(900)
        return False

    def _dialog_exists(self):
        """检测可见弹窗（路径选择 / 确认框）：没有弹窗时绝不能去点确认类按钮"""
        try:
            return self.page.evaluate("""() => {
              const sels = ['[role="dialog"]', '[class*="td-dialog"]', '[class*="Dialog__"]',
                            '[class*="td-modal"]', '[class*="modal"]', '[class*="Modal"]',
                            '[class*="td-drawer"]'];
              return sels.some(s => Array.from(document.querySelectorAll(s)).some(el => {
                const r = el.getBoundingClientRect();
                return r.width > 120 && r.height > 80 && el.offsetParent !== null;
              }));
            }""")
        except Exception:
            return False

    def _close_dialog(self):
        try:
            self.page.keyboard.press("Escape")
            self.page.wait_for_timeout(600)
        except Exception:
            pass

    def _share_pass_code(self, share_id):
        """只读：从「我的分享」列表接口查该分享的提取码"""
        d = self._api_get("/drive/v1/share/list", {
            "space": "", "limit": "100",
            "withCaptcha": "true", "withCredentials": "true",
        })
        try:
            for item in (d.get("data") or []):
                if item.get("share_id") == share_id and item.get("pass_code"):
                    return item["pass_code"]
        except Exception:
            pass
        return ""

    def _ensure_pass_code(self, url, log=None):
        """
        迅雷创建分享默认带提取码，页面/剪贴板里常只给出不带 ?pwd= 的裸链接。
        实测：直接把裸链接发给别人会显示「给您分享了加密文件，请输入提取码」。
        这里从只读接口补齐提取码，保证发出的链接可直接访问。
        """
        if not url or "pwd=" in url or "pass_code=" in url:
            return url
        sid, _ = self.parse_share(url)
        if not sid:
            return url
        code = self._share_pass_code(sid)
        if code:
            full = url + ("&" if "?" in url else "?") + "pwd=" + code
            if log:
                log(f"链接补齐提取码 {code}：{full}")
            return full
        return url

    def _extract_share_url(self, log):
        pat = re.compile(r'https?://pan\.xunlei\.com/s/[A-Za-z0-9_-]+(?:\?pwd=[A-Za-z0-9]+)?')
        for _ in range(10):
            # 1. 只读输入框
            try:
                for inp in self.page.query_selector_all('input'):
                    v = inp.input_value() or ""
                    m = pat.search(v)
                    if m:
                        return self._ensure_pass_code(m.group(0), log)
            except Exception:
                pass
            # 2. 页面源码 / 可见文本
            try:
                m = pat.search(self.page.content())
                if m:
                    return self._ensure_pass_code(m.group(0), log)
            except Exception:
                pass
            # 3. 剪贴板（点了「复制链接」时）
            try:
                v = self.page.evaluate("() => navigator.clipboard.readText()")
                if v:
                    m = pat.search(v)
                    if m:
                        return self._ensure_pass_code(m.group(0), log)
            except Exception:
                pass
            # 4. 接口响应里出现 share_id 时自行拼接
            try:
                for item in reversed(self._share_responses[-5:]):
                    d = json.loads(item["body"])
                    sid = self._dig(d, "share_id")
                    if isinstance(sid, str) and sid:
                        return self._ensure_pass_code(
                            f"https://pan.xunlei.com/s/{sid}", log)
            except Exception:
                pass
            self.page.wait_for_timeout(1000)
        return None

    def _goto_root(self):
        try:
            self.page.goto(PAN_HOME, wait_until="domcontentloaded", timeout=20000)
            self.page.wait_for_timeout(3000)
        except Exception:
            pass

    def _locate_item_row(self, item_name, log):
        """
        定位转存内容：直接在「全部文件」列表按名匹配。
        实测教训：不要把搜索框当首选——迅雷全局搜索有索引延迟，刚转存完立刻搜会跳到
        「相关搜索结果 / 共 0 个文件(夹)」，导致误判为未找到，还会把后续点击落在搜索页。
        """
        if not item_name:
            log("⚠ 没有内容名称，无法定位；请在「内容名称」框手动填写")
            return None
        self._goto_root()
        base = re.sub(r"\(.*?\)|（.*?）", "", item_name).strip()

        def match(rows):
            for r in rows:
                if self._row_name(r) == item_name:
                    return r
            for r in rows:
                rn = self._row_name(r)
                if rn and (item_name in rn or rn in item_name):
                    return r
            if base and base != item_name:
                for r in rows:
                    if base in self._row_name(r):
                        return r
            if len(rows) == 1:
                return rows[0]
            return None

        rows = self._rows()
        hit = match(rows)
        if hit is not None:
            log(f"在文件列表定位到「{item_name}」")
            return hit

        # 兜底：全局搜索（文件不在首页、需要翻页时才用）
        log("根目录列表未命中，尝试搜索（索引可能有延迟）...")
        try:
            box = (self.page.query_selector('input[placeholder*="搜索"]') or
                   self.page.query_selector('input[type="search"]'))
            if box:
                box.fill(item_name)
                self.page.keyboard.press("Enter")
                self.page.wait_for_timeout(4000)
                hit = match(self._rows())
                if hit is not None:
                    log(f"在搜索结果定位到「{item_name}」")
                    return hit
        except Exception:
            pass
        # 搜索页 0 结果时必须退回根目录，否则后续点击都落在错误页面
        self._goto_root()
        rows = self._rows()
        hit = match(rows)
        if hit is not None:
            return hit
        log(f"⚠ 未定位到「{item_name}」（根目录列表 {len(rows)} 行）")
        return None

    def _read_recent_first_name(self):
        """转存完成后读回名称：优先接口列表，其次 UI 列表首行"""
        data = self._api_get("/drive/v1/files", {
            "parent_id": "", "usage": "DISPLAY", "limit": "50",
            "thumbnail_size": "SIZE_SMALL",
        })
        try:
            files = data.get("files") or data.get("list") or []
            if files:
                keyed = [f for f in files if f.get("created_time") or f.get("create_time")]
                keyed.sort(key=lambda f: f.get("created_time") or f.get("create_time") or "",
                           reverse=True)
                if keyed and keyed[0].get("name"):
                    return keyed[0]["name"]
                if files[0].get("name"):
                    return files[0]["name"]
        except Exception:
            pass
        self._goto_root()
        rows = self._rows()
        if rows:
            n = self._row_name(rows[0])
            if n and not any(w in n for w in NAME_BAD_WORDS):
                return n
        return ''

    def close(self):
        try:
            if self.context:
                self.context.close()
                XunleiTransfer._XL_CTX = None
        except Exception:
            pass
        try:
            if self._own_pw and self.playwright:
                self.playwright.stop()
        except Exception:
            pass


# 便于流水线按名字取类
TRANSFER_CLASS = XunleiTransfer
