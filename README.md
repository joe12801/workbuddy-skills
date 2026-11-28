# WorkBuddy Skills

本机 WorkBuddy 技能备份仓库。用于多设备迁移与版本管理。

## 这个仓库里有什么

| 类型 | 说明 |
|---|---|
| 自建技能 | `meowmusic-*`、`motion-*` / `openmotion-*`、`oci-*`、`easyeda-agent`、`quark-to-baidu`、`workbuddy-linux-*`、`cert-renew-cronfix` 等 |
| 市场技能快照 | 从技能市场 / SkillHub 安装的技能原始文件，便于离线恢复 |

**不含** `dingtalk-*`：那批是指向 `~/.agents/skills/` 的软链，由钉钉连接器自动生成，重连连接器即可恢复。

## 新设备恢复

### 1. 克隆到技能目录

```bash
git clone https://github.com/joe12801/workbuddy-skills.git ~/.workbuddy/skills
```

如果该目录已存在（比如 WorkBuddy 已经建好），改用：

```bash
cd ~/.workbuddy/skills
git init
git remote add origin https://github.com/joe12801/workbuddy-skills.git
git fetch origin
git checkout -f main
```

> Windows 下路径是 `C:/Users/<用户名>/.workbuddy/skills`。
> 注意 `git checkout -f` 会覆盖本地同名技能文件，确认无未保存的本地改动再执行。

### 2. 重启 WorkBuddy

技能在启动时扫描目录，重开应用或新开任务即可识别。

### 3. 恢复钉钉那批技能

重新连接一次钉钉连接器，`dingtalk-*` 软链会自动重建。

### 4. 恢复调用方式配置（可选）

仓库不含 `settings.json`。若需要「仅手动调用」等配置，把下面内容合并进
`~/.workbuddy/settings.json` 的 `skillOverrides` 字段：

```json
{
  "skillOverrides": {
    "meowmusic-deploy": "user-invocable-only",
    "meowmusic-ops": "user-invocable-only",
    "meowmusic-firmware": "user-invocable-only",
    "meowmusic-playback-triage": "user-invocable-only",
    "cert-renew-cronfix": "user-invocable-only",
    "oci-node-autoswap": "user-invocable-only",
    "workbuddy-linux-headless": "user-invocable-only"
  }
}
```

## 打包成可上传的技能包

WorkBuddy 的「添加技能 > 上传技能」**只接受 `.zip` 文件或整个文件夹**，`.skill` 会被前端直接拒绝（报「仅支持 .zip 文件或文件夹」）。用仓库自带的脚本打包：

```bash
cd ~/.workbuddy/skills

python tools/pack_skill.py oci-tenant-lookup   # 打一个 → dist/oci-tenant-lookup.zip
python tools/pack_skill.py --all               # 打全部
```

脚本会按客户端真实的校验规则过一遍，任一条不过就不出包，避免“本地看着没问题、上传被判 invalid”：

| 校验项 | 规则（照抄客户端实现） |
|---|---|
| 扩展名 | 必须 `.zip`，`.skill` 不被接受 |
| SKILL.md | 包内必须存在，路径匹配 `/(^|/)SKILL\.md$/i` |
| frontmatter | 用严格 YAML 解析。值里有半角 `: ` 而没加引号会报「请用英文双引号包裹整个值」 |
| 字段位置 | `name` / `description` / `description_zh` / `description_en` **必须在顶层**，放 `metadata` 下平台读不到 |
| 包体积 | ≤ 50MB；条目 ≤ 500；单条目解压 ≤ 20MB；总解压 ≤ 20MB；压缩比 ≤ 1200 |
| 凭据 | 排除 `config.json`、`.pem`、`.env` 等，并扫描 GitHub PAT / CF Token / 私钥 / AWS Key |
| 可移植性 | 代码里出现 `C:/Users/xxx`、`/home/xxx` 这类本机路径直接失败 |

`dist/` 已在 `.gitignore` 中，打包产物不入库。

## 日常同步

在源机器上改完技能后：

```bash
cd ~/.workbuddy/skills
git add -A
git commit -m "update: <改了什么>"
git push
```

在另一台机器上取最新：

```bash
cd ~/.workbuddy/skills
git pull
```

## 安全提示

- 仓库为 **private**。技能里若有 API key / token，务必保持私有。
- 本仓库已扫描，未发现明文密钥。新增技能后建议复查：
  ```bash
  grep -rniE "(api[_-]?key|secret|token|password)\s*[:=]\s*['\"][A-Za-z0-9_-]{16,}" .
  ```
