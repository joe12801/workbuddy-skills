#!/usr/bin/env node
/**
 * repair-openmotion.mjs — 清理 OpenMotion 在 Windows 上的残留状态
 *
 * 默认只打印计划（dry-run）。真正执行必须显式加 --yes。
 *
 * 子命令：
 *   --list            列出相关进程与残留文件（默认行为，只读）
 *   --clear-preview   删除指向已死进程的 preview.json（先备份为 .bak）
 *   --kill-orphans    结束多余的 openmotion MCP 进程，只保留最老的一个
 *   --reset-native    删除内置原生组件的 failed 状态文件（不影响外部路径）
 *   --yes             真正执行，否则一律 dry-run
 *
 * 用法：
 *   node repair-openmotion.mjs --list
 *   node repair-openmotion.mjs --clear-preview --yes
 *   node repair-openmotion.mjs --kill-orphans --yes
 */

import { readFileSync, existsSync, renameSync, unlinkSync, readdirSync } from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { spawnSync } from 'node:child_process';

const argv = process.argv.slice(2);
const has = f => argv.includes(f);
const confirmed = has('--yes');

const homeFlag = argv.indexOf('--home');
const home = path.resolve(homeFlag > -1 ? argv[homeFlag + 1] : path.join(process.env.LOCALAPPDATA || os.homedir(), 'openmotion'));
const stateFile = path.join(home, 'install.json');

function readJson(f) {
  try { return JSON.parse(readFileSync(f, 'utf8')); } catch { return null; }
}
const state = readJson(stateFile);

const say = (act, detail) => console.log(`${confirmed ? 'DO  ' : 'PLAN'} ${act}${detail ? ' · ' + detail : ''}`);

// ---------- 进程枚举 ----------

function listOpenmotionProcesses() {
  if (process.platform !== 'win32') {
    const r = spawnSync('ps', ['-eo', 'pid,etime,args'], { encoding: 'utf8' });
    return (r.stdout || '').split('\n')
      .filter(l => /openmotion/.test(l) && /(run-mcp\.mjs|mcp\.ts)/.test(l))
      .map(l => {
        const m = l.trim().match(/^(\d+)\s+(\S+)\s+(.*)$/);
        return m ? { pid: Number(m[1]), elapsed: m[2], cmd: m[3] } : null;
      }).filter(Boolean);
  }
  const ps = spawnSync('powershell', ['-NoProfile', '-NonInteractive', '-Command',
    "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | Where-Object { $_.CommandLine -match 'run-mcp\\.mjs|openmotion.*mcp\\.ts' } | Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress"],
  { encoding: 'utf8', windowsHide: true, timeout: 20000 });
  let rows = [];
  try {
    const parsed = JSON.parse((ps.stdout || '').trim() || '[]');
    rows = Array.isArray(parsed) ? parsed : [parsed];
  } catch { return []; }
  return rows.map(r => ({
    pid: r.ProcessId,
    created: r.CreationDate ? String(r.CreationDate).replace(/\/Date\((\d+)\)\//, '$1') : '',
    cmd: r.CommandLine || '',
  })).sort((a, b) => String(a.created).localeCompare(String(b.created)));
}

function pidAlive(pid) {
  if (!pid) return false;
  if (process.platform === 'win32') {
    const r = spawnSync('tasklist', ['/FI', `PID eq ${pid}`, '/NH'], { encoding: 'utf8', windowsHide: true });
    return (r.stdout || '').includes(String(pid));
  }
  try { process.kill(pid, 0); return true; } catch { return false; }
}

function killPid(pid) {
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(pid), '/T', '/F'], { encoding: 'utf8', windowsHide: true });
  } else {
    try { process.kill(pid, 'SIGTERM'); } catch {}
  }
}

// ---------- 动作 ----------

const doList = has('--list') || !(has('--clear-preview') || has('--kill-orphans') || has('--reset-native'));

if (doList) {
  console.log(`安装目录 ${home}`);
  console.log(`版本 ${state?.version ?? '未知'}\n`);

  const procs = listOpenmotionProcesses();
  console.log(`OpenMotion MCP 进程：${procs.length} 个`);
  for (const p of procs) console.log(`  pid ${p.pid}  ${(p.cmd || '').slice(0, 120)}`);
  if (procs.length > 2) console.log('  注意：正常一两个即可。多个残留会争抢 backend 锁，表现为工具调用挂起。');

  if (state?.dataDirectory) {
    const pf = path.join(state.dataDirectory, 'preview.json');
    if (existsSync(pf)) {
      const p = readJson(pf);
      const alive = pidAlive(p?.pid);
      console.log(`\npreview.json：pid ${p?.pid} 端口 ${p?.port} → ${alive ? '存活' : '已死（僵尸记录）'}`);
    } else {
      console.log('\npreview.json：不存在');
    }

    const nativeDir = path.join(state.cacheDirectory || path.join(home, 'cache'), 'native');
    if (existsSync(nativeDir)) {
      const failed = [];
      const walk = d => {
        for (const it of readdirSync(d, { withFileTypes: true })) {
          const f = path.join(d, it.name);
          if (it.isDirectory()) walk(f);
          else if (it.name.endsWith('.status.json')) {
            const s = readJson(f);
            if (s?.stage === 'failed') failed.push({ file: f, code: s.errorCode, err: s.error });
          }
        }
      };
      walk(nativeDir);
      console.log(`\n内置组件 failed 状态：${failed.length} 个`);
      for (const f of failed) console.log(`  ${path.basename(f.file)} · ${f.code} · ${String(f.err).slice(0, 80)}`);
    }
  }
}

if (has('--clear-preview')) {
  const pf = state?.dataDirectory ? path.join(state.dataDirectory, 'preview.json') : null;
  if (!pf || !existsSync(pf)) {
    console.log('没有 preview.json，无需处理。');
  } else {
    const p = readJson(pf);
    if (pidAlive(p?.pid)) {
      console.log(`pid ${p.pid} 仍存活，不是僵尸记录，跳过。需要重启请先正常停止 Studio。`);
    } else {
      say('备份并删除失效 preview.json', pf);
      if (confirmed) {
        const bak = `${pf}.bak.${Date.now()}`;
        renameSync(pf, bak);
        console.log(`  已备份至 ${bak}`);
      }
    }
  }
}

if (has('--kill-orphans')) {
  const procs = listOpenmotionProcesses();
  if (procs.length <= 1) {
    console.log(`只有 ${procs.length} 个进程，无需清理。`);
  } else {
    // 保留最老的（通常是当前宿主真正在用的），其余视为残留
    const [, ...extra] = procs;
    for (const p of extra) {
      say(`结束残留进程 pid ${p.pid}`, (p.cmd || '').slice(0, 90));
      if (confirmed) killPid(p.pid);
    }
    console.log(`保留 pid ${procs[0].pid}`);
    if (!confirmed) console.log('\n以上为 dry-run，加 --yes 才会真正结束进程。');
  }
}

if (has('--reset-native')) {
  const nativeDir = state?.cacheDirectory ? path.join(state.cacheDirectory, 'native') : null;
  if (!nativeDir || !existsSync(nativeDir)) {
    console.log('没有 native 缓存目录。');
  } else {
    const files = [];
    const walk = d => {
      for (const it of readdirSync(d, { withFileTypes: true })) {
        const f = path.join(d, it.name);
        if (it.isDirectory()) walk(f);
        else if (it.name.endsWith('.status.json')) {
          const s = readJson(f);
          if (s?.stage === 'failed') files.push(f);
        }
      }
    };
    walk(nativeDir);
    for (const f of files) {
      say('删除 failed 状态文件', path.basename(f));
      if (confirmed) { try { unlinkSync(f); } catch (e) { console.log('  失败：' + e.message); } }
    }
    if (!files.length) console.log('没有 failed 状态文件。');
    if (files.length && !confirmed) console.log('\n以上为 dry-run，加 --yes 才会真正删除。');
  }
}