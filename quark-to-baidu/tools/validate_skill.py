#!/usr/bin/env python3
"""纯标准库实现的技能校验器，规则与 skill-creator/scripts/quick_validate.py 一致。

用法: python validate_skill.py <skill_dir>
"""
import re
import sys
from pathlib import Path

ALLOWED = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}


def parse_frontmatter(text):
    """极简 YAML 顶层键解析：只取顶层 key 与它们的一级子键，够做结构校验。"""
    if not text.startswith("---"):
        return None, "No YAML frontmatter found"
    m = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not m:
        return None, "Invalid frontmatter format"
    body = m.group(1)

    top = {}
    cur_key = None
    cur_indent = None
    for raw in body.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()
        # 顶层键：形如 key: value 或 key:
        if indent == 0 and ":" in line:
            k, _, v = line.partition(":")
            cur_key = k.strip()
            cur_indent = None
            top[cur_key] = v.strip() if v.strip() else None
        elif indent > 0 and cur_key is not None:
            # 记录该顶层键下是否有子键（用于判断 metadata 是否为字典）
            if cur_indent is None:
                cur_indent = indent
    return top, None


def check_multiline_scalar(text):
    """检测 description 是否为 YAML 多行标量（| 或 >），这种情况正则截取会出错。"""
    m = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not m:
        return None
    for raw in m.group(1).splitlines():
        s = raw.strip()
        if s.startswith("description:"):
            v = s[len("description:"):].strip()
            if v in ("|", ">", "|-", ">-", "|+", ">+"):
                return v
    return None


def get_scalar(text, key):
    """取顶层单行标量的值。"""
    m = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not m:
        return None
    for raw in m.group(1).splitlines():
        s = raw.strip()
        if s.startswith(key + ":"):
            return s[len(key) + 1:].strip().strip("'\"")
    return None


def validate(skill_path):
    p = Path(skill_path)
    md = p / "SKILL.md"
    if not md.exists():
        return False, "SKILL.md not found"
    if not md.is_file():
        return False, "SKILL.md is not a file"

    text = md.read_text(encoding="utf-8")

    top, err = parse_frontmatter(text)
    if err:
        return False, err

    ml = check_multiline_scalar(text)
    if ml:
        return False, f"description 使用了 YAML 多行标量({ml})，请改为单行"

    unexpected = set(top.keys()) - ALLOWED
    if unexpected:
        return False, (
            "Unexpected key(s) in SKILL.md frontmatter: "
            + ", ".join(sorted(unexpected))
            + ". Allowed properties are: "
            + ", ".join(sorted(ALLOWED))
        )

    if "name" not in top:
        return False, "Missing 'name' in frontmatter"
    if "description" not in top:
        return False, "Missing 'description' in frontmatter"

    name = get_scalar(text, "name") or ""
    if not name:
        return False, "Name is empty"
    if not re.match(r"^[a-z0-9-]+$", name):
        return False, f"Name '{name}' should be kebab-case (lowercase letters, digits, and hyphens only)"
    if name.startswith("-") or name.endswith("-") or "--" in name:
        return False, f"Name '{name}' cannot start/end with hyphen or contain consecutive hyphens"
    if len(name) > 64:
        return False, f"Name is too long ({len(name)} characters). Maximum is 64 characters."

    desc = get_scalar(text, "description") or ""
    if not desc:
        return False, "Description is empty"
    if "<" in desc or ">" in desc:
        return False, "Description cannot contain angle brackets (< or >)"
    if len(desc) > 1024:
        return False, f"Description is too long ({len(desc)} characters). Maximum is 1024 characters."

    compat = get_scalar(text, "compatibility") or ""
    if compat and len(compat) > 500:
        return False, f"Compatibility is too long ({len(compat)} characters). Maximum is 500 characters."

    return True, f"Skill is valid! (name={name}, description={len(desc)} 字符)"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python validate_skill.py <skill_directory>")
        sys.exit(1)
    ok, msg = validate(sys.argv[1])
    print(msg)
    sys.exit(0 if ok else 1)
