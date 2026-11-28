#!/usr/bin/env python3
"""把技能目录打包成 .skill（zip）文件，规则与 skill-creator/package_skill.py 一致。

额外强制：凭据类文件（cookie.txt / config.json / *.log / *.part）一律排除，防止误传。

用法: python package_skill.py <skill_dir> [output_dir]
"""
import fnmatch
import sys
import zipfile
from pathlib import Path

EXCLUDE_DIRS = {"__pycache__", "node_modules", ".git", "dist", ".venv", "venv"}
EXCLUDE_GLOBS = {"*.pyc", "*.pyo", "*.skill", "*.part", "*.log"}
EXCLUDE_FILES = {".DS_Store", "Thumbs.db"}
ROOT_EXCLUDE_DIRS = {"evals"}

# 安全红线：这些文件名一律不进包
SECRET_FILES = {"cookie.txt", "config.json", ".env"}


def should_exclude(rel_path: Path) -> bool:
    parts = rel_path.parts
    if any(p in EXCLUDE_DIRS for p in parts):
        return True
    if len(parts) > 1 and parts[1] in ROOT_EXCLUDE_DIRS:
        return True
    name = rel_path.name
    if name in EXCLUDE_FILES or name in SECRET_FILES:
        return True
    return any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE_GLOBS)


def package(skill_dir, out_dir=None):
    src = Path(skill_dir).resolve()
    if not src.is_dir():
        print(f"❌ 技能目录不存在: {src}")
        return None
    if not (src / "SKILL.md").is_file():
        print(f"❌ {src} 下没有 SKILL.md")
        return None

    out = Path(out_dir).resolve() if out_dir else src.parent
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{src.name}.skill"

    included, skipped = [], []
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(src.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(src)
            if should_exclude(rel):
                skipped.append(str(rel).replace("\\", "/"))
                continue
            # 统一用正斜杠，且把技能目录名作为包内根
            arc = f"{src.name}/{str(rel).replace(chr(92), '/')}"
            z.write(p, arc)
            included.append(arc)

    print(f"✅ 已生成: {target}")
    print(f"   体积: {target.stat().st_size / 1024:.1f} KB")
    print(f"   收录 {len(included)} 个文件:")
    for f in included:
        print(f"     + {f}")
    if skipped:
        print(f"   排除 {len(skipped)} 个:")
        for f in skipped:
            print(f"     - {f}")
    return target


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python package_skill.py <skill_dir> [output_dir]")
        sys.exit(1)
    t = package(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    sys.exit(0 if t else 1)
