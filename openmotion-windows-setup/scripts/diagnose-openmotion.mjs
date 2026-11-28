#!/usr/bin/env node
/**
 * diagnose-openmotion.mjs — OpenMotion on Windows 安装体检
 *
 * 只读检查，不修改任何配置、不启动后端、不下载组件。
 *
 * 用法：
 *   node diagnose-openmotion.mjs                # 人类可读报告
 *   node diagnose-openmotion.mjs --json         # 机器可读 JSON
 *   node diagnose-openmotion.mjs --probe        # 额外做 MCP 握手，验证 tools/list
 *   node diagnose-openmotion.mjs --home D:\om   # 指定非默认安装目录
 *
 * 退出码：0 全部通过或仅有 warning；1 有 error。
 */

import { readFileSync, readdirSync, existsSync, statSync } from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { spawnSync } from 'node:child_process';

const argv = process.argv.slice(2);
const asJson = argv.includes('--json');
const doProbe = argv.includes('--probe');
const homeFlag = argv.indexOf('--home');
const STATIC_ONLY = argv.includes('--no-run');

const EXPOSED_TOOL_COUNT = 11;
const EXPECTED_TOOLS = [
  'openmotion_list_templates',
  'openmotion_get_template',
  'openmotion_create_project',
  'openmotion_open_preview',
  'openmotion_import_assets',
  'openmotion_get_project',
  'openmotion_edit_project',
  'openmotion_export_request',
  'openmotion_list_versions',
  'openmotion_restore_version',
  'openmotion_export_cancel',
];

const checks = [];
const add = (level, id, title, detail, fix) => checks.push({ level, id, title, detail, fix });

const expand = p => (p ? p.replace(/%([^%]+)%/g, (_, k) => process.env[k] ?? `%${k}%`) : p);

function readJson(file) {
  try {
    return JSON.parse(readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
}

function run(file, args) {
  const r = spawnSync(file, args, { encoding: 'utf8', timeout: 15000, windowsHide: true });
  if (r.error) return { ok: false, output: r.error.message };
  const text = `${r.stdout || ''}${r.stderr || ''}`.trim();
  return { ok: r.status === 0, output: text.split('\n')[0] || '' };
}

// ---------- 1. 宿主机与 Node ----------

const nodeMajor = Number(process.versions.node.split('.')[0]);
const nodeMinor = Number(process.versions.node.split('.')[1]);
if (nodeMajor > 22 || (nodeMajor === 22 && nodeMinor >= 18)) {
  add('ok', 'node', 'Node.js 版本满足要求', `v${process.versions.node}`);
} else {
  add('error', 'node', 'Node.js 版本过低', `v${process.versions.node}，要求 >= 22.18.0`,
    '升级 Node.js 到 22.18+ 或更高版本后重跑 setup。');
}

if (process.platform !== 'win32') {
  add('warn', 'platform', '当前不是 Windows', `${process.platform} ${process.arch}，本 skill 的路径与命令按 Windows 编写`);
}

const release = os.release().split('.').map(Number);
const buildNumber = release[2] ?? 0;
if (buildNumber >= 22000) {
  add('ok', 'os', 'Windows 版本满足内置运行时要求', `Build ${buildNumber}`);
} else {
  add('warn', 'os', 'Windows 版本低于内置运行时要求', `Build ${buildNumber}，内置锁定运行时要求 Windows 11 (Build >= 22000)`,
    '这不是死路：用外部 FFmpeg 与 Chrome 覆盖 HYPERFRAMES_* 三个环境变量即可正常渲染和导出。见 references/windows-10-override.md。');
}

// ---------- 2. 安装目录 ----------

const defaultHome = path.join(process.env.LOCALAPPDATA || os.homedir(), 'openmotion');
const home = path.resolve(homeFlag > -1 ? argv[homeFlag + 1] : defaultHome);
const installFile = path.join(home, 'install.json');

let state = null;
if (!existsSync(installFile)) {
  add('error', 'install', '未找到 install.json', installFile,
    '尚未安装或安装到了别的目录。执行 npx --yes --package @openmotion/app -- openmotion setup --host workbuddy');
} else {
  state = readJson(installFile);
  if (!state) {
    add('error', 'install', 'install.json 无法解析', installFile, '删除该文件后重新执行 setup。');
  } else if (state.managedBy !== '@openmotion/installer') {
    add('error', 'install', '安装目录归属异常', `managedBy=${state.managedBy}`,
      '该目录不属于 OpenMotion 安装器，换一个空目录用 --home 重新安装。');
  } else {
    add('ok', 'install', '安装记录存在', `v${state.version} · ${state.templateEnvironment} · ${home}`);
  }
}

if (state?.appRoot) {
  if (existsSync(path.join(state.appRoot, 'mcp.ts'))) {
    add('ok', 'appRoot', '运行时目录完整', state.appRoot);
  } else {
    add('error', 'appRoot', '运行时目录缺失 mcp.ts', state.appRoot,
      '应用目录被移动或删除。不要手工搬运，直接重跑 setup（同版本会重新解包）。');
  }
}

if (state?.launcher) {
  if (existsSync(state.launcher)) {
    add('ok', 'launcher', '启动器存在', state.launcher);
  } else {
    add('error', 'launcher', '启动器缺失', state.launcher, '重跑 setup 重新生成启动器。');
  }
}

if (state?.dataDirectory) {
  if (existsSync(state.dataDirectory)) {
    add('ok', 'data', '数据目录存在', state.dataDirectory);
  } else {
    add('warn', 'data', '数据目录尚未创建', state.dataDirectory, '首次调用工具时会自动创建，通常无需处理。');
  }
}

// ---------- 3. WorkBuddy MCP 注册 ----------

const cfgs = [
  path.join(process.env.WORKBUDDY_CONFIG_DIR || path.join(os.homedir(), '.workbuddy'), 'mcp.json'),
];
let entry = null;
let entryFile = null;
for (const f of cfgs) {
  const j = readJson(f);
  if (j?.mcpServers?.openmotion) {
    entry = j.mcpServers.openmotion;
    entryFile = f;
    break;
  }
}

if (!entry) {
  add('error', 'mcp', 'WorkBuddy 未注册 openmotion MCP', cfgs[0],
    '重跑 setup --host workbuddy；或手工把 references/mcp-json-template.md 的条目合并进 mcpServers。');
} else {
  add('ok', 'mcp', '已注册 openmotion MCP', `${entryFile} → ${entry.command}`);
  if (entry.type !== 'stdio') {
    add('error', 'mcp-type', 'MCP 传输类型不正确', `type=${entry.type}`, '必须是 "stdio"。');
  }
  const entryArgs = entry.args || [];
  const pointsToLauncher = state?.launcher && entryArgs.some(a => path.resolve(a) === path.resolve(state.launcher));
  if (!pointsToLauncher) {
    add('warn', 'mcp-launcher', 'MCP 未指向当前安装的启动器',
      `args=${JSON.stringify(entryArgs)}`,
      `应指向 ${state?.launcher}。旧版本残留会指向 apps/<旧版本>/mcp.ts，导致工具契约版本错配。改 args 或重跑 setup。`);
  }
  const env = entry.env || {};
  for (const k of ['HYPERFRAMES_FFMPEG_PATH', 'HYPERFRAMES_FFPROBE_PATH', 'HYPERFRAMES_BROWSER_PATH']) {
    if (!env[k]) add('warn', `env-${k}`, `${k} 未设置`, '将回退到内置锁定运行时',
      'Windows 10 上内置运行时不可用，必须显式设置该变量。');
  }
}

// ---------- 4. 外部媒体工具 ----------

const envFromMcp = entry?.env || {};
const toolChecks = [
  ['ffmpeg', 'HYPERFRAMES_FFMPEG_PATH', ['-version'], process.env.HYPERFRAMES_FFMPEG_PATH],
  ['ffprobe', 'HYPERFRAMES_FFPROBE_PATH', ['-version'], process.env.HYPERFRAMES_FFPROBE_PATH],
  ['chrome', 'HYPERFRAMES_BROWSER_PATH', ['--version'], process.env.HYPERFRAMES_BROWSER_PATH],
];

for (const [name, key, args, shellEnv] of toolChecks) {
  const resolved = expand(envFromMcp[key] || shellEnv);
  if (!resolved) {
    add('warn', `tool-${name}`, `${name} 未配置`, '没有外部路径，依赖内置组件',
      '设置 env.' + key + ' 指向可执行文件的绝对路径。');
    continue;
  }
  if (!existsSync(resolved)) {
    add('error', `tool-${name}`, `${name} 路径不存在`, resolved, '修正路径，注意 Windows 反斜杠需在 JSON 中双写。');
    continue;
  }
  if (STATIC_ONLY) {
    add('ok', `tool-${name}`, `${name} 文件存在`, resolved);
    continue;
  }
  const r = run(resolved, args);
  if (r.ok) {
    add('ok', `tool-${name}`, `${name} 可执行`, `${resolved} → ${r.output.slice(0, 90)}`);
  } else {
    add('error', `tool-${name}`, `${name} 无法执行`, r.output.slice(0, 200),
      '检查是否为有效可执行文件、是否被安全软件拦截、路径是否含未转义字符。');
  }
}

// ---------- 5. 内置原生组件状态 ----------

if (state?.cacheDirectory || state?.appRoot) {
  const cacheRoot = state.cacheDirectory || path.join(home, 'cache');
  const nativeDir = path.join(cacheRoot, 'native');
  if (existsSync(nativeDir)) {
    const statuses = [];
    const walk = dir => {
      for (const item of readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, item.name);
        if (item.isDirectory()) walk(p);
        else if (item.name.endsWith('.status.json')) statuses.push(p);
      }
    };
    walk(nativeDir);
    for (const f of statuses) {
      const s = readJson(f) || {};
      const comp = path.basename(f).split('-')[0];
      const overridden = comp === 'browser'
        ? !!envFromMcp.HYPERFRAMES_BROWSER_PATH
        : !!envFromMcp.HYPERFRAMES_FFMPEG_PATH && !!envFromMcp.HYPERFRAMES_FFPROBE_PATH;
      if (s.stage === 'failed' && overridden) {
        add('info', `native-${comp}`, `内置 ${comp} 下载失败，但已被外部路径覆盖`,
          `${s.errorCode}: ${s.error}`, '可忽略。若想清干净，删除 cache/native 下对应 *.status.json。');
      } else if (s.stage === 'failed') {
        add('error', `native-${comp}`, `内置 ${comp} 不可用`, `${s.errorCode}: ${s.error}`, 
          s.errorCode === 'platform'
            ? 'Windows 10 无法使用内置运行时。改为配置 HYPERFRAMES_* 三个外部路径。'
            : '在 Studio 中重试准备，或设置外部路径覆盖。');
      } else if (s.stage === 'ready') {
        add('ok', `native-${comp}`, `内置 ${comp} 就绪`, path.dirname(f));
      }
    }
    if (!statuses.length) {
      add('info', 'native', '未发现内置组件状态文件', nativeDir, '首次渲染时才下载，属正常。');
    }
  }
}

// ---------- 6. Skills ----------

const skillsDir = process.env.WORKBUDDY_CONFIG_DIR
  ? path.join(process.env.WORKBUDDY_CONFIG_DIR, 'skills')
  : path.join(os.homedir(), '.workbuddy', 'skills');

if (existsSync(skillsDir)) {
  const expected = [
    'openmotion-director',
    'openmotion-production',
    'openmotion-recreate',
    'openmotion-template-to-video',
    'openmotion-video-to-template',
  ];
  const missing = expected.filter(n => !existsSync(path.join(skillsDir, n)));
  const owned = expected.filter(n => {
    const scope = readJson(path.join(skillsDir, n, 'openmotion-install.json'));
    return scope?.managedBy === '@openmotion/installer';
  });
  if (!missing.length) {
    add('ok', 'skills', '五个 openmotion Skill 齐全', `${skillsDir}（${owned.length} 个由安装器托管）`);
  } else {
    add('warn', 'skills', 'Skill 不完整', `缺少：${missing.join(', ')}`,
      '重跑 setup --host workbuddy 会补齐并写入 openmotion-install.json 归属文件。');
  }
  const legacy = ['motion-director', 'motion-production', 'motion-recreate',
    'motion-template-to-video', 'motion-video-to-template'];
  const staleLegacy = legacy.filter(n => existsSync(path.join(skillsDir, n)));
  if (staleLegacy.length) {
    add('info', 'skills-legacy', '存在旧命名 Skill 别名', staleLegacy.join(', '),
      '旧别名指向新 Skill，可保留。若与新版本冲突再清理。');
  }
}

// ---------- 7. 预览服务残留 ----------

if (state?.dataDirectory) {
  const previewFile = path.join(state.dataDirectory, 'preview.json');
  if (existsSync(previewFile)) {
    const p = readJson(previewFile);
    if (p?.pid) {
      let alive = false;
      if (process.platform === 'win32') {
        const r = spawnSync('tasklist', ['/FI', `PID eq ${p.pid}`, '/NH'], { encoding: 'utf8', windowsHide: true });
        alive = (r.stdout || '').includes(String(p.pid));
      } else {
        try { process.kill(p.pid, 0); alive = true; } catch { alive = false; }
      }
      if (alive) {
        add('ok', 'preview', '预览服务进程存活', `pid ${p.pid} · 端口 ${p.port}`);
      } else {
        add('warn', 'preview', 'preview.json 指向已退出的进程', `pid ${p.pid} · 端口 ${p.port}`,
          '这是典型的僵尸状态：工具调用会挂起等待一个不存在的服务。删除 preview.json 后重试。');
      }
    }
  } else {
    add('info', 'preview', '无预览服务记录', previewFile, '首次调用预览工具时创建，属正常。');
  }
}

// ---------- 8. 可选 MCP 握手 ----------

if (doProbe && state?.launcher && existsSync(state.launcher)) {
  const messages = [
    { jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'diagnose', version: '1' } } },
    { jsonrpc: '2.0', method: 'notifications/initialized' },
    { jsonrpc: '2.0', id: 2, method: 'tools/list' },
  ];
  const r = spawnSync(process.execPath, [state.launcher], {
    input: messages.map(m => JSON.stringify(m)).join('\n') + '\n',
    encoding: 'utf8', timeout: 45000, windowsHide: true, maxBuffer: 8 * 1024 * 1024,
    env: { ...process.env, ...(entry?.env || {}) },
  });
  const lines = (r.stdout || '').trim().split('\n').filter(Boolean);
  const init = lines.map(l => { try { return JSON.parse(l); } catch { return null; } }).find(j => j?.id === 1);
  const list = lines.map(l => { try { return JSON.parse(l); } catch { return null; } }).find(j => j?.id === 2);
  if (!init?.result?.serverInfo) {
    add('error', 'probe-init', 'MCP 初始化失败', (r.stderr || r.error?.message || '无响应').slice(0, 300),
      '启动器无法拉起服务。检查 state.appRoot 是否完整、Node 是否可执行。');
  } else {
    add('ok', 'probe-init', 'MCP 初始化成功',
      `${init.result.serverInfo.name} v${init.result.serverInfo.version}`);
    const tools = list?.result?.tools || [];
    if (tools.length === EXPOSED_TOOL_COUNT && EXPECTED_TOOLS.every(n => tools.some(t => t.name === n))) {
      add('ok', 'probe-tools', `工具契约完整 (${tools.length}/${EXPOSED_TOOL_COUNT})`, 'phase1 档，与官方文档一致');
    } else {
      add('error', 'probe-tools', '工具契约不匹配',
        `实际 ${tools.length} 个：${tools.map(t => t.name).join(', ') || '无'}`,
        `期望 ${EXPOSED_TOOL_COUNT} 个 phase1 工具。多半是 mcp.json 指向了旧版本的 apps/<旧版本>/mcp.ts。`);
    }
    if (r.error?.code === 'ETIMEDOUT') {
      add('warn', 'probe-timeout', '握手超时', '可能是残留后端进程占锁',
        '结束多余 node 进程后重试。');
    }
  }
}

// ---------- 输出 ----------

const rank = { error: 0, warn: 1, info: 2, ok: 3 };
const errors = checks.filter(c => c.level === 'error');
const warns = checks.filter(c => c.level === 'warn');

if (asJson) {
  console.log(JSON.stringify({
    platform: `${process.platform}-${process.arch}`,
    osBuild: buildNumber,
    node: process.versions.node,
    home,
    version: state?.version ?? null,
    summary: { error: errors.length, warn: warns.length, ok: checks.filter(c => c.level === 'ok').length },
    checks: checks.sort((a, b) => rank[a.level] - rank[b.level]),
  }, null, 2));
} else {
  const icon = { error: '✗', warn: '!', info: '·', ok: '✓' };
  console.log(`OpenMotion 体检 · ${process.platform}-${process.arch} · Build ${buildNumber} · Node ${process.versions.node}`);
  console.log(`安装目录 ${home}${state ? ` · v${state.version}` : ''}`);
  console.log('');
  for (const c of checks.sort((a, b) => rank[a.level] - rank[b.level])) {
    console.log(`${icon[c.level]} [${c.id}] ${c.title}`);
    if (c.detail) console.log(`    ${c.detail}`);
    if (c.fix && c.level !== 'ok') console.log(`    → ${c.fix}`);
  }
  console.log('');
  console.log(`结果：${errors.length} 个错误，${warns.length} 个警告，${checks.filter(c => c.level === 'ok').length} 项通过`);
  if (errors.length) console.log('存在错误项，按上述 → 提示逐条处理。');
  else if (warns.length) console.log('无致命错误，警告项按需处理。');
  else console.log('安装健康。');
}

process.exit(errors.length ? 1 : 0);