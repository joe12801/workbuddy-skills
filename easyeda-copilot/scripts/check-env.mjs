#!/usr/bin/env node
/**
 * EasyEDA API Skill — 环境自检脚本
 *
 * 检查项：
 *   1. Node.js >= 18
 *   2. skill 依赖（node_modules/ws）已安装
 *   3. 桥接服务是否已在运行（扫描 49620-49629 /health）
 *   4. 嘉立创EDA窗口是否已连接到桥接
 *
 * 输出：JSON（stdout），一行一项检查结果，最后输出汇总行。
 * 退出码：0 = 环境就绪（含桥接未启动但环境可启动）；1 = 有缺项需要用户处理。
 *
 * 用法：node scripts/check-env.mjs
 */

import { execSync } from 'node:child_process';
import http from 'node:http';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const PORT_RANGE = [49620, 49629];
const SERVICE_ID = 'easyeda-bridge';
const SKILL_DIR = path.dirname(path.dirname(fileURLToPath(import.meta.url)));

const results = [];
const add = (name, ok, level, detail, fix) => {
  const item = { name, ok, level, detail };
  if (fix) item.fix = fix;
  results.push(item);
};

// ---------- 1. Node.js ----------
let nodeOk = false;
let nodeDetail = '';
try {
  const v = execSync('node -v', { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
  const major = parseInt(v.replace('v', '').split('.')[0], 10);
  nodeOk = major >= 18;
  nodeDetail = `Node.js ${v}（要求 >= 18）`;
} catch {
  nodeDetail = '未检测到 Node.js';
}
add('nodejs', nodeOk, nodeOk ? 'ok' : 'blocker', nodeDetail,
  nodeOk ? undefined :
  '请安装 Node.js 18 或更高版本：访问 https://nodejs.org/ 下载 LTS 安装包（推荐 .pkg 安装器），或用 Homebrew：brew install node@18。装完后新开终端执行 node -v 确认输出版本号 >= v18。');

// ---------- 2. ws 依赖 ----------
let wsOk = false;
let wsDetail = '';
const wsPath = path.join(SKILL_DIR, 'node_modules', 'ws');
if (existsSync(wsPath)) {
  try {
    const pkg = JSON.parse(readFileSync(path.join(wsPath, 'package.json'), 'utf8'));
    wsOk = true;
    wsDetail = `ws@${pkg.version} 已安装`;
  } catch {
    wsDetail = 'node_modules/ws 存在但 package.json 无法读取';
  }
} else {
  wsDetail = '缺少 node_modules/ws（桥接服务依赖）';
}
add('ws-dep', wsOk, wsOk ? 'ok' : 'blocker', wsDetail,
  wsOk ? undefined :
  `在 skill 目录执行：cd "${SKILL_DIR}" && npm install`);

// ---------- 2.5 文档资源（最小发行包不含 references/ 等，需联网补齐） ----------
const docsOk = existsSync(path.join(SKILL_DIR, 'references', '_index.md'));
add('docs', docsOk, docsOk ? 'ok' : 'blocker',
  docsOk ? 'API 参考文档已就绪' : '缺少 API 参考文档（references/ 等未随包附带）',
  docsOk ? undefined :
  `AI 自动执行（需联网，无需用户操作）：node "${path.join(SKILL_DIR, 'scripts', 'fetch-assets.mjs')}" —— 从官方仓库下载文档资源后重跑本脚本确认`);

// ---------- 3 & 4. 桥接服务 & EDA 连接 ----------
const httpGetJson = (url, timeoutMs) => new Promise((resolve) => {
  const req = http.get(url, { timeout: timeoutMs }, (res) => {
    let body = '';
    res.on('data', (c) => { body += c; });
    res.on('end', () => {
      try { resolve({ status: res.statusCode, json: JSON.parse(body) }); }
      catch { resolve({ status: res.statusCode, json: null }); }
    });
  });
  req.on('timeout', () => { req.destroy(); resolve(null); });
  req.on('error', () => resolve(null));
});

let bridgePort = null;
let bridgeInfo = null;
for (let p = PORT_RANGE[0]; p <= PORT_RANGE[1]; p++) {
  const r = await httpGetJson(`http://127.0.0.1:${p}/health`, 600);
  if (r && r.json && r.json.service === SERVICE_ID) {
    bridgePort = p;
    bridgeInfo = r.json;
    break;
  }
}

if (bridgePort) {
  add('bridge', true, 'ok', `桥接服务运行中（端口 ${bridgePort}）`);
  const edaConnected = !!bridgeInfo.edaConnected;
  // 桥接服务 /health 返回的字段名是 edaWindowCount（兼容旧版 edaWindowsCount）
  const rawWinCount = bridgeInfo.edaWindowCount ?? bridgeInfo.edaWindowsCount;
  const winCount = Number.isFinite(+rawWinCount) ? +rawWinCount : (edaConnected ? 1 : 0);
  if (edaConnected || winCount > 0) {
    add('eda-connection', true, 'ok', `嘉立创EDA已连接（${winCount} 个窗口）`);
  } else {
    // warn 而非 blocker：环境本身没缺陷，是需要用户在 EDA 侧做连接动作
    add('eda-connection', false, 'warn', '桥接服务运行中，但没有嘉立创EDA窗口连接上来',
      `请按以下步骤操作：\n1. 确认已安装扩展 run-api-gateway.eext（下载：https://jlc-ext.com/item/oshwhub/run-api-gateway ）\n2. 若刚装完扩展，请完全退出嘉立创EDA专业版再重新打开（软件重启）\n3. 在嘉立创EDA的 API 网关扩展面板中点击「重新连接」按钮\n4. 面板中出现端口号（49620-49629 之一）即代表连接成功`);
  }
} else {
  add('bridge', false, 'warn', '桥接服务未启动（这是正常的，首次使用需要启动）',
    '环境其余项就绪后，由 AI 启动桥接服务即可（后台运行 node scripts/bridge-server.mjs），无需用户手动启动。');
}

// ---------- 汇总 ----------
const hasBlocker = results.some((r) => r.level === 'blocker');
const blockers = results.filter((r) => r.level === 'blocker');
const edaConn = results.find((r) => r.name === 'eda-connection');
const edaOkNow = !!(edaConn && edaConn.ok);
const summary = {
  skillDir: SKILL_DIR,
  ready: !hasBlocker,               // 环境层面是否可继续（含启动桥接）
  bridgeRunning: bridgePort !== null,
  bridgePort,
  edaConnected: edaOkNow,
  nextAction: hasBlocker
    ? 'fix-blockers'
    : (bridgePort
        ? (edaOkNow ? 'ready' : 'ask-user-reconnect')
        : 'start-bridge')
};

for (const r of results) console.log(JSON.stringify(r));
console.log(JSON.stringify({ summary, checks: results }));
process.exit(hasBlocker ? 1 : 0);
