#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把技能打成 WorkBuddy 可直接上传的 .zip 包。

用法:
    python scripts/pack_skill.py oci-tenant-lookup
    python scripts/pack_skill.py --all
    python scripts/pack_skill.py --all --out dist/

为什么是 .zip 而不是 .skill
---------------------------
直接从 WorkBuddy 客户端 (app.asar) 的导入实现里读到的硬约束：

    if (!u.toLowerCase().endsWith(`.zip`)) {
        error = "仅支持 .zip 文件或文件夹"
    }

上传入口只收 .zip（或整个文件夹），`.skill` 会被前端直接拒掉，连请求都发不出去。
所以本脚本输出 `.zip`。

同时对齐的其它校验（来自客户端 assertSkillUploadFrontmatterValid /
SkillUploadZipPolicyError）：

  - 必须能找到一个 SKILL.md（路径匹配 /(^|\\/)SKILL\\.md$/i，大小写不敏感）
  - frontmatter 用 yaml.parseDocument 严格解析，值里有半角 ": " 而没加引号会抛
    SkillMdFrontmatterError（"请用英文双引号包裹整个值"）
  - 平台只从**顶层**取 name / description / description_zh / description_en，
    放进 metadata 里读不到 → 本脚本强制这些字段在顶层
  - 包 ≤ 50MB、条目 ≤ 500、单条目解压 ≤ 20MB、总解压 ≤ 20MB、压缩比 ≤ 1200

打包前还会做安全校验，任何一项不过直接退出（不带病出包）：
  1. 必须有 SKILL.md，frontmatter 带 name 与 description；
  2. name 必须与目录名一致（WorkBuddy 靠目录名定位技能）；
  3. 不能出现 assets/config.json（真实凭据，只提交 example）；
  4. 不能出现敏感信息：token、密码、私钥、云厂商 AccessKey；
  5. 不能出现硬编码的本机绝对路径（C:/Users/xxx、/home/xxx）；
  6. python 文件必须能通过语法编译。

退出码: 0=成功 1=校验失败 2=参数错误
"""
import argparse
import os
import re
import sys
import zipfile

try:
    import yaml
except ImportError:  # pragma: no cover
    sys.exit("需要 pyyaml: python -m pip install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SKILLS_DIR = REPO          # 本仓库里技能目录直接位于仓库根

# 客户端 SkillUploadZipPolicyError 的限值，照抄
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_ENTRIES = 500
MAX_ENTRY_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_COMPRESSION_RATIO = 1200
COMPRESSION_RATIO_MIN_BYTES = 1024 * 1024

# 平台前端用的 frontmatter 正则（Q_ 与 yPe 一致）
FM_RE = re.compile(r'^---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)')

# 平台只从顶层读这几个字段（pickDescription 的实现）
TOP_LEVEL_READ_FIELDS = ('name', 'description', 'description_zh', 'description_en')

# 敏感信息模式：命中即拒绝打包（宁严不松）
SECRET_PATTERNS = [
    (r'ghp_[A-Za-z0-9]{30,}', 'GitHub PAT'),
    (r'gho_[A-Za-z0-9]{30,}', 'GitHub OAuth'),
    (r'github_pat_[A-Za-z0-9_]{40,}', 'GitHub fine-grained PAT'),
    (r'cfut_[A-Za-z0-9]{20,}', 'Cloudflare API Token'),
    (r'sk-[A-Za-z0-9]{32,}', 'OpenAI/通用 API Key'),
    (r'AKIA[0-9A-Z]{16}', 'AWS Access Key'),
    (r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----', '私钥'),
]
# 硬编码的本机路径
LOCAL_PATH_PATTERNS = [
    # 只认真正的用户名，通用占位符（user/name/xxx/your/*）不算
    r'[A-Za-z]:[/\\]Users[/\\](?!(?:xxx|user|name|username|your|test|example|Administrator\\AppData)[/\\])[A-Za-z0-9_.-]+',
    r'/home/(?!(?:user|xxx|your|name|username|test|example)/)[A-Za-z0-9_.-]+/',
]
# 代码文件（不可移植，直接失败）与文档（举例说明，只警告）分开判定
CODE_EXT = {'.py', '.sh', '.js', '.ts', '.json', '.yaml', '.yml'}

TEXT_EXT = {'.md', '.py', '.sh', '.json', '.txt', '.yaml', '.yml', '.js', '.ts'}


def read_frontmatter(path):
    """按平台同样的方式解析 frontmatter：先正则切块，再严格 YAML 解析。

    这里不能用"逐行 partition(':')"的宽松解析。平台用 yaml.parseDocument 严格解析，
    description 未加引号而正文里出现半角 ": "（如"触发词: 查IP"）时会抛
    SkillMdFrontmatterError，上传直接被判 invalid。打包器必须复现这个严格性，
    否则会打出"本地看着没问题、上传必然失败"的包。
    """
    with open(path, encoding='utf-8') as fh:
        text = fh.read()
    m = FM_RE.match(text)
    if not m:
        raise ValueError('SKILL.md 开头不是 --- 包裹的 frontmatter')
    meta = yaml.safe_load(m.group(1))
    if not isinstance(meta, dict):
        raise ValueError('frontmatter 不是 YAML 字典')
    out = {}
    for k, v in meta.items():
        if isinstance(v, dict):
            out[k] = {kk: ('' if vv is None else str(vv)) for kk, vv in v.items()}
        else:
            out[k] = '' if v is None else str(v)
    return out


def collect_files(skill_dir):
    """收集要打包的文件，跳过缓存与真实凭据。"""
    out = []
    for root, dirs, files in os.walk(skill_dir):
        dirs[:] = [d for d in dirs if d not in ('__pycache__', '.git', 'node_modules', 'dist')]
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, skill_dir).replace('\\', '/')
            if f.endswith(('.pyc', '.pyo', '.log', '.part')):
                continue
            if rel == 'assets/config.json':
                continue          # 真实凭据，绝不入包
            out.append((full, rel))
    return sorted(out, key=lambda x: x[1])


def validate(skill_name):
    """返回 (ok, errors, warnings)。"""
    errs, warns = [], []
    skill_dir = os.path.join(SKILLS_DIR, skill_name)

    if not os.path.isdir(skill_dir):
        return False, ['技能目录不存在: %s' % skill_dir], warns

    skill_md = os.path.join(skill_dir, 'SKILL.md')
    if not os.path.isfile(skill_md):
        return False, ['缺少 SKILL.md'], warns

    try:
        meta = read_frontmatter(skill_md)
    except Exception as e:
        hint = ''
        if 'mapping values' in str(e) or 'expected' in str(e):
            hint = ('（最常见原因：description 等长字段没加引号，值里又出现半角 ": "，'
                    '比如"触发词: 查IP"。平台会报「请用英文双引号包裹整个值」，'
                    '把整行值用双引号包起来即可）')
        return False, ['frontmatter 不是合法 YAML: %s%s' % (e, hint)], warns

    if not meta.get('name'):
        errs.append('SKILL.md frontmatter 缺 name')
    else:
        # 从技能市场安装的技能，客户端会在目录名后加 __skillhub 后缀并保留原 name，
        # 这属于正常情况（改目录名会破坏本地安装），不算不一致。
        expect = skill_name[:-len('__skillhub')] if skill_name.endswith('__skillhub') else skill_name
        if meta['name'] != expect:
            errs.append('frontmatter name=%r 与目录名 %r 不一致' % (meta['name'], expect))
    if not meta.get('description'):
        errs.append('SKILL.md frontmatter 缺 description')
    elif len(meta['description']) < 30:
        warns.append('description 偏短（%d 字），助手可能判断不准何时该用' % len(meta['description']))

    # 平台只读顶层，放 metadata 下等于没有 —— 这条必须硬拦
    md = meta.get('metadata') if isinstance(meta.get('metadata'), dict) else {}
    for field in ('description_zh', 'description_en'):
        if not meta.get(field) and md.get(field):
            errs.append('%s 放在了 metadata 下，平台只读顶层 → 会被忽略。移到顶层。' % field)
    if not meta.get('description_zh'):
        warns.append('缺顶层 description_zh（中文详情页简介，建议补）')
    if not meta.get('description_en'):
        warns.append('缺顶层 description_en（英文详情页简介，建议补）')

    # CRLF 会让 frontmatter 正则与实际不符，SKILL.md 必须 LF
    with open(skill_md, 'rb') as fh:
        raw = fh.read()
    if b'\r\n' in raw:
        errs.append('SKILL.md 含 CRLF 换行，frontmatter 会解析失败，转成 LF 再打包')

    files = collect_files(skill_dir)
    if not files:
        errs.append('没有可打包的文件')

    if os.path.exists(os.path.join(skill_dir, 'assets', 'config.json')):
        warns.append('检测到 assets/config.json（真实凭据），已自动排除，不会打进包')

    # SKILL.md 必须在包根或唯一一级目录下，否则平台找不到
    if not any(rel == 'SKILL.md' for _, rel in files):
        errs.append('SKILL.md 必须在技能目录根部')

    total = 0
    for full, rel in files:
        size = os.path.getsize(full)
        total += size
        if size > MAX_ENTRY_BYTES:
            errs.append('%s 单文件 %.1fMB 超过平台 20MB 单条目上限' % (rel, size / 1048576))

        ext = os.path.splitext(rel)[1].lower()
        if ext not in TEXT_EXT:
            continue
        try:
            with open(full, encoding='utf-8') as fh:
                content = fh.read()
        except Exception as e:
            warns.append('无法以 utf-8 读取 %s: %s' % (rel, e))
            continue

        for pat, label in SECRET_PATTERNS:
            m = re.search(pat, content)
            if m:
                errs.append('%s 含疑似凭据（%s）: %s' % (rel, label, m.group(0)[:24] + '...'))

        for pat in LOCAL_PATH_PATTERNS:
            m = re.search(pat, content)
            if m:
                # 代码里的本机路径在别人机器上必然跑不通，直接失败；
                # 文档里常拿它举例说明"别这么写"，只警告不拦。
                if ext in CODE_EXT:
                    errs.append('%s 含硬编码本机路径: %s' % (rel, m.group(0)))
                else:
                    warns.append('%s 提到本机路径（文档举例可忽略）: %s' % (rel, m.group(0)))

        if ext == '.py':
            try:
                compile(content, full, 'exec')
            except SyntaxError as e:
                errs.append('%s 语法错误 line %s: %s' % (rel, e.lineno, e.msg))

    if len(files) > MAX_ENTRIES:
        errs.append('文件数 %d 超过平台 500 条目上限' % len(files))
    if total > MAX_TOTAL_BYTES:
        errs.append('解压后总计 %.1fMB 超过平台 20MB 上限' % (total / 1048576))

    return (not errs), errs, warns


def pack(skill_name, out_dir):
    ok, errs, warns = validate(skill_name)
    for w in warns:
        print('  ! ' + w)
    if not ok:
        print('')
        for e in errs:
            print('  ✘ ' + e)
        return 1

    skill_dir = os.path.join(SKILLS_DIR, skill_name)
    os.makedirs(out_dir, exist_ok=True)
    files = collect_files(skill_dir)

    # 输出 .zip：客户端上传入口只认 .zip，写 .skill 会被前端直接拦
    out_path = os.path.join(out_dir, '%s.zip' % skill_name)

    # 包内以 <skill-name>/ 为根，解压即得完整目录
    with zipfile.ZipFile(out_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for full, rel in files:
            zf.write(full, '%s/%s' % (skill_name, rel))

    size = os.path.getsize(out_path)
    total = sum(os.path.getsize(f) for f, _ in files)
    ratio = total / max(1, size)
    print('✔ 打包完成: %s' % out_path)
    print('  %d 个文件 | 压缩 %.1f KB / 解压 %.1f KB | 压缩比 %.1f' %
          (len(files), size / 1024, total / 1024, ratio))
    for _, rel in files:
        print('    ' + rel)

    if ratio > MAX_COMPRESSION_RATIO and total >= COMPRESSION_RATIO_MIN_BYTES:
        print('  ✘ 压缩比 %.0f 超过平台上限 %d，会被判 SKILL_PACKAGE_TOO_LARGE'
              % (ratio, MAX_COMPRESSION_RATIO))
        return 1
    return 0


def main():
    ap = argparse.ArgumentParser(description='把技能打成 WorkBuddy 可上传的 .zip 包')
    ap.add_argument('name', nargs='?', help='技能目录名')
    ap.add_argument('--all', action='store_true', help='打包全部技能')
    ap.add_argument('--out', default=os.path.join(REPO, 'dist'), help='输出目录（默认 dist/）')
    args = ap.parse_args()

    if args.all:
        names = sorted(d for d in os.listdir(SKILLS_DIR)
                       if os.path.isdir(os.path.join(SKILLS_DIR, d))
                       and not d.startswith(('.', 'dingtalk-', 'dist', 'tools'))
                       and os.path.isfile(os.path.join(SKILLS_DIR, d, 'SKILL.md')))
        failed = []
        for n in names:
            print('=' * 60)
            print('打包 %s' % n)
            if pack(n, args.out) != 0:
                failed.append(n)
        print('=' * 60)
        if failed:
            print('✘ %d 个技能校验失败: %s' % (len(failed), ', '.join(failed)))
            return 1
        print('✔ 全部 %d 个技能打包完成 → %s' % (len(names), args.out))
        return 0

    if not args.name:
        ap.print_help()
        return 2
    return pack(args.name, args.out)


if __name__ == '__main__':
    sys.exit(main())
