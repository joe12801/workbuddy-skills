#!/usr/bin/env node
/**
 * EasyEDA API Skill — 资源自动下载脚本
 *
 * 最小发行包只包含 SKILL.md + scripts/ + package.json。
 * API 参考文档（references/）、格式文档（format/）、指南（guide/、user-guide/）、README
 * 在首次运行时自动从官方仓库下载补齐：
 *   https://github.com/easyeda/easyeda-api-skill
 *
 * 固定 commit 下载，保证文档内容与技能版本对应、可复现。
 *
 * 幂等：资源已存在时跳过，不做任何改动。
 *
 * 用法：
 *   node scripts/fetch-assets.mjs          # 检测并补齐缺失资源
 *
 * 输出：JSON 结果（stdout），exit 0 = 成功/已齐备，exit 1 = 下载失败。
 */

import { execFileSync } from 'node:child_process';
import {
  existsSync, mkdirSync, rmSync, cpSync, readdirSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

// 固定 commit：与技能文档基线一致（官方仓库 easyeda/easyeda-api-skill）
const PINNED_COMMIT = 'ed922cd6a4baf217eb554edef8b6c017f6b22114';
const TARBALL_URL = `https://codeload.github.com/easyeda/easyeda-api-skill/tar.gz/${PINNED_COMMIT}`;

// 从仓库补齐的资源（相对 skill 根目录）
const ASSETS = [
  'references',
  'format',
  'guide',
  'user-guide',
  'README.md',
  'README.zh-Hans.md',
];

// 每个目录的"存在性探针"文件（目录大，探一个代表文件即可）
const PROBE = {
  references: 'references/_index.md',
  format: 'format/index.md',
  guide: 'guide/index.md',
  user_guide: 'user-guide/using-extension.md',
};

const SKILL_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

const run = (cmd, args, opts = {}) => execFileSync(cmd, args, { encoding: 'utf8', ...opts });

/** 返回缺失的资源列表 */
export function missingAssets() {
  const missing = [];
  if (!existsSync(path.join(SKILL_DIR, PROBE.references))) missing.push('references');
  if (!existsSync(path.join(SKILL_DIR, PROBE.format))) missing.push('format');
  if (!existsSync(path.join(SKILL_DIR, PROBE.guide))) missing.push('guide');
  if (!existsSync(path.join(SKILL_DIR, PROBE.user_guide))) missing.push('user-guide');
  if (!existsSync(path.join(SKILL_DIR, 'README.md'))) missing.push('README.md');
  if (!existsSync(path.join(SKILL_DIR, 'README.zh-Hans.md'))) missing.push('README.zh-Hans.md');
  return missing;
}

/** 下载并补齐全部缺失资源。返回 { ok, downloaded, detail } */
export async function ensureAssets() {
  const missing = missingAssets();
  if (missing.length === 0) {
    return { ok: true, downloaded: [], detail: '文档资源已齐备，无需下载' };
  }

  const tmp = path.join(tmpdir(), `easyeda-skill-assets-${Date.now()}`);
  try {
    mkdirSync(tmp, { recursive: true });
    const tarPath = path.join(tmp, 'repo.tar.gz');

    // 1. 下载（curl：macOS/Linux/Windows 10+ 系统自带；--fail 让 4xx/5xx 返回非零）
    run('curl', ['-L', '--fail', '--silent', '--show-error',
      '--connect-timeout', '15', '--max-time', '300',
      '-o', tarPath, TARBALL_URL]);

    // 2. 解压到 tmp/extract
    const extractDir = path.join(tmp, 'extract');
    mkdirSync(extractDir, { recursive: true });
    run('tar', ['-xzf', tarPath, '-C', extractDir]);

    // 3. 定位仓库根（tarball 顶层目录 easyeda-api-skill-<hash>）
    const top = readdirSync(extractDir).filter((f) => !f.startsWith('.'))[0];
    if (!top) throw new Error('tarball 内容为空');
    const repoRoot = path.join(extractDir, top);

    // 4. 逐项拷贝缺失资源
    for (const asset of missing) {
      const src = path.join(repoRoot, asset);
      if (!existsSync(src)) throw new Error(`仓库中不存在资源: ${asset}`);
      cpSync(src, path.join(SKILL_DIR, asset), { recursive: true });
    }

    // 5. 校验
    const still = missingAssets();
    if (still.length > 0) throw new Error(`下载后仍缺失: ${still.join(', ')}`);

    return { ok: true, downloaded: missing, detail: `已从官方仓库下载 ${missing.length} 项资源` };
  } catch (err) {
    return {
      ok: false,
      downloaded: [],
      detail: `资源下载失败: ${err.message}`,
      hint: `请检查网络后重试 node scripts/fetch-assets.mjs；或手动下载 ${TARBALL_URL} 解压，把 ${missing.join(', ')} 拷贝到 skill 根目录`,
    };
  } finally {
    try { rmSync(tmp, { recursive: true, force: true }); } catch { /* 清理失败不影响结果 */ }
  }
}

// ---------- 直接执行 ----------
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const result = await ensureAssets();
  console.log(JSON.stringify({ ...result, pinnedCommit: PINNED_COMMIT }));
  process.exit(result.ok ? 0 : 1);
}
