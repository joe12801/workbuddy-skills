---
name: quark-to-baidu
description: 把夸克网盘的资源搬运到百度网盘——整目录、单个文件、别人的分享链接三种来源，自动完成「取直链 → 本地暂存 → 上传 → 清本地」，支持断点续跑、同名跳过、失败重试、目录层级与中文文件名完整保留。当用户说「夸克转百度」「网盘搬家」「夸克搬到百度」「夸克资源传到百度网盘」「迁移网盘文件」「把夸克里的某某弄到百度」，或提到夸克网盘、pan.quark.cn、百度网盘、bdpan 且涉及两者之间的文件转移时，都应使用本技能。不适用于方向相反的搬运（百度 → 夸克）、也不适用于没有本地磁盘可暂存的纯云端场景。
description_en: Transfer files from Quark Cloud Drive to Baidu Netdisk — whole folders, single files, or shared links. Automated download-and-upload with resumable state, duplicate skipping, retry and directory structure preservation.
display_name: 夸克转百度网盘
display_name_en: Quark to Baidu Netdisk
license: MIT
compatibility: 需要 Python 3.8+（仅标准库）；需要 bdpan CLI 且已完成百度 OAuth 授权；需要有效的夸克 Cookie（可用本技能自带的扫码脚本获取）。写入位置受限于百度 /apps/bdpan/ 作用域。
description_zh: 把夸克网盘的资源搬运到百度网盘，支持整目录、单文件、分享链接三种来源，自动完成取直链、本地暂存、上传、清理，支持断点续跑与失败重试。
metadata:
  version: 1.0.0
  tags:
    - netdisk
    - quark
    - baidu
    - transfer
    - 网盘
    - 搬家
---

# 夸克网盘 → 百度网盘 搬运

## Overview

把夸克侧的文件经过**本地暂存**搬到百度网盘的 `/apps/bdpan/` 作用域内。技术路线只有一条，必须理解：

```
夸克 Cookie API（列目录/取直链/下载） → 本地暂存 → bdpan CLI upload → 删本地
```

百度网盘没有"从外部 URL 拉取"的公开能力，夸克也没有"推到别家"的能力，所以**必须落地本地再上传**。不要承诺"云端直传""不占本地空间"。

## 能力边界（必须先跟用户讲清）

| 能做到 | 做不到 |
|---|---|
| 夸克任意目录/文件 → 百度 `/apps/bdpan/<子目录>/` | 直接写百度网盘根目录或其他区域（`bdpan` 被限制在 `/apps/bdpan/`） |
| 保留完整目录层级、中文文件名 | 云端点对点直传（必须过本地磁盘） |
| 断点续跑、同名跳过、失败重试 | 搬运百度侧已有文件到夸克（方向相反，另有方案） |
| 别人的夸克分享链接 → 转存 → 搬运 | **非会员下载大文件**（见下方「头号限制」） |

### ⚠️ 头号限制：非会员大文件下载会被拒

夸克对免费账号（`member_type: NORMAL`）限制**单个文件的下载大小**，超限时 `/file/download` 返回 `23018 download file size limit`。

**这不是 Cookie 失效，不是网络问题，重试无效。** 必须直说：只能开会员，或让用户用官方客户端手动下这几个文件再自己传。

实测（10GB 容量免费号）：49.3MB 成功，95.1MB 起全部 23018。阈值随账号等级变化，不要当成固定值承诺给用户。

**给用户报进度时必须区分这两类失败**，不要把受限说成"网络不好，稍后重试"——那是误导。

落地位置用户看到的是「我的应用数据 / bdpan / <子目录>」。若要放进网盘主目录，需用户在百度网盘客户端/网页里手动从该目录拖出来——CLI 无权限直接写主目录，不要承诺。

## 前置条件（首次使用必须检查）

```bash
cd <skill目录>/scripts
python quark2bd.py doctor
```

`doctor` 会一次性检查四项，缺哪项就按提示补：

| 依赖 | 检查方式 | 修复 |
|---|---|---|
| 夸克 Cookie | 能查到容量 | 首选本技能自带的 `python quark_qr_login.py` 扫码（见下节），它会自动写 `scripts/cookie.txt`；也可复用 `quark-drive` 技能的 `get_cookie.py`，或设 `QUARK_COOKIE` 环境变量 |
| bdpan CLI | `bdpan --version` | `npx skills add https://github.com/baidu-netdisk/bdpan-storage/skills --skill baidu-drive` |
| 百度登录态 | `bdpan whoami` 的 `authenticated` 与 `has_valid_token` 均为 true | `bdpan login --qrcode` 扫码授权（需先 `--accept-disclaimer`）；3.8.9 及更早版本无 `login.sh`，直接走 CLI |
| 本地磁盘 | 暂存目录剩余空间 | 改 `--tmpdir` 到空间大的盘 |

### 夸克 Cookie 怎么拿（扫码）

```bash
cd <skill目录>/scripts

python quark_qr_login.py --check           # 先看现有 Cookie 还有效吗
python quark_qr_login.py --timeout 900     # 失效则扫码：出二维码 → 等扫码 → 自动写 cookie.txt
```

脚本用 CDP 驱动本机 Chrome 打开 `pan.quark.cn`，截二维码到 `%TEMP%\quark_login_qr.png`，**进程必须常驻不退出**——截完就关，二维码立刻失效，用户扫了也白扫。

- 把 `QR_IMAGE=` 那行给出的 png 用 `present_files` 展示给用户扫，**不要**用早先截图留下的旧文件。
- `--profile-suffix <随机串>` 避免端口 9333 被上一个残留 Chrome 占用；启动失败先 `netstat -ano | grep 9333` 清进程。
- `--shot-only` 只截图不等扫码，仅用于演示；真登录不能用它。
- headless 模式会被夸克判定为异常环境从而不出码，必要时加 `--headed`。


百度侧的一切写入都被限制在 `/apps/bdpan/`（用户可见为「我的应用数据/bdpan」），`--to` 参数是相对该根的子目录，不要传绝对路径或中文以外的奇怪字符。

**bdpan 版本兼容性**：本技能只依赖 `upload / ls / mkdir / quota / whoami / rm` 这几个基础子命令，实测 **3.8.9 可用**。官方仓库要求 3.9.0+，但 3.9 新增的 `transfer list/select` 等子命令本技能并未使用，因此旧版本不影响搬运功能。

## 三条命令覆盖全部需求

### 1. 整目录搬运（最常用）

```bash
cd <skill目录>/scripts
python quark2bd.py list                    # 先看夸克根目录，拿到目录名
python quark2bd.py list "某剧集"            # 进入子目录确认内容
python quark2bd.py copy "某剧集" --to "影视/某剧集" --dry-run   # 先出计划给用户确认
python quark2bd.py copy "某剧集" --to "影视/某剧集" --big-ok --task ju   # 正式跑
```

- `src` 可以写目录名、`a/b/c` 多级路径，或 `--fid <32位fid>`。目录名有重名或特殊字符时优先用 `--fid`。
- `--fid` **既能传目录也能传单个文件**：内部先用 `stat()` 看 `dir` 字段，是文件就直接构造单条计划，不走目录遍历。
- `--to` 省略时，用夸克目录名作为百度侧子目录名。
- 目录层级会完整保留：夸克 `某剧集/花絮/预告.mp4` → 百度 `影视/某剧集/花絮/预告.mp4`。

### 2. 别人的分享链接（先转存到夸克，再搬）

```bash
python quark2bd.py share-copy "https://pan.quark.cn/s/xxxx" --pwd abcd --to "收藏/xxx" --big-ok
```

流程：`get_stoken → 转存到夸克临时目录 → 递归搬运 → 提示可删临时目录`。临时目录名形如 `q2bd_tmp_<pwd_id>`，在夸克根目录，搬完用 `quark-drive` 的 `delete` 清掉省空间。

注意：夸克转存有每日次数上限（`doctor` 里能看到 `save_remains`），默认 200/天。同目录重复转存会生成 `(1)` 后缀副本。

### 3. 单个大文件 / 断点续跑 / 重试

```bash
python quark2bd.py copy --fid <文件fid> --to "资料"        # 单文件同样走 copy
python quark2bd.py status                                 # 看所有任务进度
python quark2bd.py status 某剧集                            # 看单个任务
python quark2bd.py retry 某剧集                             # 清失败标记
python quark2bd.py copy <同一条命令>                        # 重跑即续传，已完成的自动跳过
python quark2bd.py clean --yes                            # 清本地暂存
python quark2bd.py clean --yes --reset-state              # 连进度记录一起清（下次从头搬）
```

进度存在 `~/.quark2bdpan/state/<任务名>.json`，**文件粒度**记录。中断、断网、关掉进程都不丢进度；重跑同一命令只会处理未完成的文件。`--task` 可自定义任务名，默认为 `default`（建议每次搬不同内容都起个有意义的名字，避免状态混用）。

## 参数速查

| 参数 | 作用 | 默认 |
|---|---|---|
| `--to` | 百度目标子目录（相对 `/apps/bdpan/`） | 夸克源目录名 |
| `--task` | 任务名，用于断点续跑 | `default` |
| `--workers` | 并发数 | 2（建议 ≤3，百度侧并发过高易触发限流） |
| `--exists skip\|overwrite` | 百度已有同名文件的处理 | `skip` |
| `--overwrite` | 传给 bdpan 的覆盖单文件开关 | 关 |
| `--dry-run` | 只列计划不传输 | 关 |
| `--limit / --start-at / --stop-at` | 只处理一段，用于分批或试跑 | 全部 |
| `--big-ok` | 确认 >2GB 的传输 | 关（超过 2GB 且未加会拒绝执行） |
| `--tmpdir` | 本地暂存目录 | `~/.quark2bdpan/tmp` |
| `--keep-local` | 上传后不删本地副本 | 关 |

## 作为库调用

```python
from quark_client import QuarkClient
from bdpan_client import BdpanClient
from transfer import State, Transfer

q = QuarkClient()                 # 自动读 cookie.txt / QUARK_COOKIE
b = BdpanClient(); b.require_login()
st = State(os.path.expanduser("~/.quark2bdpan/state/myjob.json"))
tr = Transfer(q, b, st, workers=2, exists_policy="skip")

items = tr.plan("<夸克目录fid>", "剧名")        # 递归清单
for it in items:
    it["key"] = it["rel"]
tr.run_batch(items, "影视/剧名")                # 下载→上传→删本地，文件粒度续跑

q.download_urls(["<fid>"])        # 只取直链（可用于自定义下载器）
q.download_file("<fid>", "/tmp/a.mkv", size_hint=123456, progress=cb)  # 断点续传
b.upload("/tmp/a.mkv", "影视/剧名/a.mkv")        # 严格判定 code==0 且 saved_path 非空
b.ls("影视/剧名"); b.ensure_dir("a/b/c"); b.quota()
```

`Transfer.__init__` 的实际签名是 `(q, b, state, workers=2, stage_dir=None, overwrite=False, exists_policy="skip", log=None)`。

## 实测踩坑

1. **`bdpan` 各子命令返回结构不统一**：`mkdir` 返回 `{"status":"ok"}`，**没有 `code` 字段**；而 `upload`/`ls` 返回 `{"code":0,"data":{...}}`。只按 `code` 判定会把成功的建目录当成失败。`BdpanClient.run()` 已统一把 `status:"ok"` 归一化成 `code:0`。
2. **`bdpan ls` 的 JSON 顶层直接是数组**，不像其它命令有 `{code,data,error}` 信封，解析要单独兼容。
3. **`--fid` 传单个文件不能走目录遍历**：必须先用 `stat()` 判断 `dir` 字段，否则会扫出"0 个文件"直接结束。同样地，**目录名分支也必须调用 `tr.plan()`**——早期版本只在 `--fid` 分支调，导致 `copy "某目录"` 永远报"源目录没有文件"（这个 bug 真跑才暴露）。
4. **夸克直链有时效且文件多时批量换链会失败**：本实现是**逐个文件换链再下载**，不做大批量预取，避免直链在排队中过期。
5. **直链签名绑定取链时的 Cookie**：下载请求必须带同一份 Cookie 快照，否则 403（Alist 踩过的坑，本实现已按此处理）。
6. **非会员下载受限（23018）**：`/file/download` 返回 `23018 download file size limit` 表示单文件超过免费账号限额。代码里抛 `QuarkRestricted`，**不重试、立即失败**并说明原因。绝不能说成网络问题。实测免费号 49.3MB 可下、95.1MB 被拒。
7. **`bdpan --json` 失败也可能退出码 0**：成功判定必须看 `code == 0` 且 `data.saved_path` 非空，只看退出码会漏报失败。
8. **`bdpan upload` 的远端路径不能以 `/` 结尾**，单文件必须是 `目录/文件名`。
9. **同名文件默认改名而不是覆盖**：CLI 对同名不同内容会生成带后缀副本。要去重就用 `--exists skip`（先查远端清单再跳过），要真覆盖加 `--overwrite`。
10. **文件名清洗**：`<>:"|?*` 和控制字符在百度侧非法，本工具自动替换成 `_`；`..` 路径段会被丢弃防穿越。
11. **夸克 Cookie 过期特征**：所有接口 `code != 0` 或 401/31001。重跑 `quark_qr_login.py` 即可，不要试图用旧 Cookie 反复重试。
12. **不要并发过高**：百度侧 `--workers 2~3` 足够；夸克侧换直链接口也吃频控。
13. **暂存空间**：流式模式是「下一个传一个删一个」，峰值只占一个文件大小；但 `--workers 3` 时峰值是 3 个文件。
14. **扫码会话不能中断**：截完二维码就把浏览器关掉，二维码立即失效。必须让 `quark_qr_login.py` 常驻到扫码完成。
15. **实测速度参考**：35.3MB 文件端到端约 55s（≈660KB/s），瓶颈在夸克下载侧；大文件请预留时间。

## 验证方法

```bash
python scripts/selftest.py     # 离线自测，不联网、不需要账号，全部断言通过
python scripts/quark2bd.py doctor   # 真实环境自检（两侧登录态 + 磁盘）
python scripts/quark_qr_login.py --check   # 单查夸克 Cookie 有效性
```

改代码后至少跑 `selftest.py`。它用假客户端覆盖了「规划 → 下载 → 上传 → 失败 → 续跑 → 同名跳过」以及 bdpan 的 JSON 解析契约（含 `status:ok` 与数组两种返回形态）。

## 安全红线

- 夸克 Cookie、百度 Token 都是账号凭据：不打印、不写进任何对外产物、不放进工作区文件。`doctor` 只报状态不报凭据。
- **`scripts/cookie.txt` 含真实登录凭据，绝不可提交到公开仓库**。本技能目录已附 `.gitignore` 排除它；分发前务必确认它不在版本库里。
- 上传目标固定锁在 `/apps/bdpan/` 之下，不提供写到根目录或其他区域的路径。
- 删除类操作：本技能只删**自己刚下载的本地暂存文件**，绝不调用 `bdpan rm` 或夸克删除接口。
- 大批量搬运（>2GB）必须先 `--dry-run` 给用户看计划并确认，再加 `--big-ok`。
- 涉及他人分享链接时，提醒用户注意版权与内容合规。
