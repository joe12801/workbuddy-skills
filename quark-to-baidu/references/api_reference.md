# 夸克 / 百度 两侧接口与约束速查

## 一、夸克侧（网页端抓包 API）

鉴权全靠 Cookie，无签名。返回统一 `{"code":0,"message":"ok","data":{...}}`。
通用查询串 `?pr=ucpro&fr=pc&uc_param_str=`。

### 目录

| 用途 | 请求 |
|---|---|
| 列目录 | `GET /1/clouddrive/file/sort?pdir_fid=<fid>&_page=1&_size=200&_fetch_total=1&_sort=file_type:asc,file_name:asc` |
| 文件信息 | `GET /1/clouddrive/file/info?fid=<fid>` （返回 `file_name`/`dir`/`size`） |
| 新建目录 | `POST /1/clouddrive/file` `{pdir_fid, file_name, dir_path:"", dir_init_lock:false}` → `data.fid` |
| 容量 | `GET /1/clouddrive/member?pr=ucpro&fr=pc&uc_param_str=&_ch=home&fetch_share=true` → `total_capacity`/`use_capacity`/`member.file_save_to_remains` |

`file/sort` 返回的 `data._metadata.total` 是总数，翻页依据它判断是否结束。

### 下载（本技能核心）

```
POST /1/clouddrive/file/download
body: {"fids": ["<fid>", ...]}
```
`data[]` 每项含 `fid` 与 `download_url`。注意：

- 直链带签名和时效，拿到后要立刻开始下载。
- 一次传多个 fid 时，受限文件可能不返回该项，需要按 fid 比对缺项。
- 常见报错 `23018`/`41010` 或文案含"会员" → 下载受限，非 Cookie 问题。
- 下载请求本身也要带 Cookie 和 `referer: https://pan.quark.cn/`，否则可能 403。

断点续传：直链支持 `Range: bytes=<start>-`，本技能按 `.part` 文件累积字节，大小不符则整文件重下。

### 分享转存

```
POST /1/clouddrive/share/sharepage/token   {pwd_id, passcode}   → data.stoken
POST https://drive-h.quark.cn/1/clouddrive/share/sharepage/save   ← 注意域名 drive-h
  {pwd_id, stoken, pdir_fid:"0", to_pdir_fid:"<目标>", pdir_save_all:true, scene:"link"} → data.task_id
GET  /1/clouddrive/task?task_id=<id>&retry_index=<n>
```
- `data.status`: 2 成功 / 3 终态失败（死链，重试无意义）/ <0 失败 / 其他进行中。
- save 偶发被风控拒绝（41008 等），带 `bx-ua` / `bx-umidtoken` / `bx_et` 三个请求头重试通常能过。
- 不能转存自己的分享（41017）。
- 每日转存次数 `file_save_to_remains` 默认 200。
- 同目录重复转存生成 `(1)` 后缀副本。

### 预览分享（不转存）

```
GET /1/clouddrive/share/sharepage/detail?pwd_id=<id>&pdir_fid=0&stoken=<urlencode>
```
先把 stoken 做 URL 编码；用 POST 会 405。逐层进子目录就换 `pdir_fid`。

---

## 二、百度侧（bdpan CLI，Skill 3.9+）

作用域铁律：所有路径相对 `/apps/bdpan/`（展示给用户时写「我的应用数据/bdpan」）。`..` 穿越会被拒绝。

### 认证

```
bash <baidu-drive skill>/scripts/login.sh     # 唯一允许的授权入口
bdpan whoami --json                           # authenticated && has_valid_token 才算可复用
```
禁止直接调 `bdpan login`。

### 上传

```
bdpan upload <local> <remote> [--overwrite] --json --no-check-update
```
- `<remote>` 相对 `/apps/bdpan/`，单文件必须 `目录/文件名`，**不能以 `/` 结尾**。
- 默认同名不同内容自动改名（生成副本），同名同内容复用不产生副本；`--overwrite` 才覆盖（仅单文件）。
- 结果 `data.action` ∈ `created|renamed|overwritten|unchanged`；`saved_path` 是真实落点（被改名时以它为准）。
- **失败也可能退出码 0**：成功判定 = `code == 0` 且 `data.saved_path` 非空。
- `verification=metadata` 只校验路径与大小，`content_verified=false`，不宣称内容已校验。

### 其他常用

| 命令 | 说明 |
|---|---|
| `bdpan ls [path] --limit N --start M [--folder]` | JSON 顶层直接是数组（注意与 `{code,data}` 信封不同） |
| `bdpan mkdir <path>` | 不支持 `-p`，多级要逐级创建 |
| `bdpan quota --json` | `data.total_bytes/used_bytes/free_bytes/usage_percent/...` |
| `bdpan transfer <分享链接> [-p 码] [-d 目录]` | 转存百度分享，`-d` 相对 `/apps/bdpan/` |
| `bdpan download <remote> <local>` | 从百度下载到本地 |
| `bdpan search / cp / mv / rename / rm / share` | 其余文件操作，`rm` 本技能不使用 |

### 常见错误

| 报错 | 含义 |
|---|---|
| `请先执行 bdpan login 命令` | 未登录或 Token 失效，走 login.sh |
| `Path not allowed` | 路径越出 `/apps/bdpan/` |
| `errno=13045` | 转存的是自己的分享链接 |
| `13070/13071` | 任务查不到 / 已有转存任务在跑，稍后再试 |
| `13998/13080/13081` | 权益/权限限制，任务可能已提交但查不到状态 |

---

## 三、为什么必须落地本地

- 百度没有"给一个外链帮我拉进来"的公开 API（MCP 里的 `file_upload_by_url` 走的是另一套服务端通道，且要求 URL 可公开直连；夸克直链带 Cookie 鉴权和时效签名，服务器端拉不动）。
- 夸克没有"推送到第三方"的能力。
- 所以链路只能是：夸克 → 本地磁盘 → 百度。峰值磁盘占用 ≈ `并发数 × 单文件大小`（流式删），不是总量。

## 四、并发与限流经验

| 环节 | 建议 |
|---|---|
| 夸克换直链 | 单文件、串行；批量预取容易过期 |
| 夸克下载 | 2~3 并发稳定 |
| 百度上传 | 2~3 并发；再高易出现超时/限流 |
| 失败重试 | 下载 3 次（指数退避），上传不自动重试（避免重复文件），交给 `retry` |
