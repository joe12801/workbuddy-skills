#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全量节点被封自动检测与切换调度器（部署在国内 NAS 上定时执行）。

策略（与单节点 skill 一致，扩展到全量节点）：
  1. 每轮从国内并发 TCP 探测全部节点的 当前IP:当前端口
  2. 连续 fail_threshold 次不通判定为被封
  3. 被封节点先 SSH：
     - SSH 通 -> 读 nginx 真实端口；真实端口通说明库端口过时，校准即可
     - 真实端口也不通 -> 换端口（当前+1），国内验证，同步面板库
     - SSH 不通 -> 整机被封；有 OCI 凭证则换 EPHEMERAL IP + CF DNS + 国内验证 + DB
                  无凭证则标注需人工
  4. 新 IP 国内验证仍不通 -> 继续换（每个节点累计最多 max_ip_swaps 次）
  5. 全部状态写入 state.json，报告写 reports/latest.md

命令：
  check            只探测一次，输出摘要，不修改任何东西
  run              cron 每轮调用（带文件锁，避免重叠）
  status           打印每个节点的当前状态
  report           生成 markdown 报告
  reset <label>    重置某节点 fail_count 与人工标记
  force <label>    忽略阈值，强制走一次切换决策
"""
import os, sys, json, time, fcntl, socket, re, urllib.request, ssl
from concurrent.futures import ThreadPoolExecutor

BASE = os.path.dirname(os.path.abspath(__file__))
PYLIBS = os.path.join(BASE, 'pylibs')
if os.path.isdir(PYLIBS):
    sys.path.insert(0, PYLIBS)

import oci
import paramiko

CFG_PATH = os.path.join(BASE, 'fleet_config.json')
STATE_PATH = os.path.join(BASE, 'state.json')
LOCK_PATH = os.path.join(BASE, '.fleet.lock')
LOG_DIR = os.path.join(BASE, 'logs')
REPORT_DIR = os.path.join(BASE, 'reports')
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(REPORT_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, 'fleet.log')

CFG = json.load(open(CFG_PATH, encoding='utf-8'))
if isinstance(CFG, dict):
    NODES = CFG.get('nodes', [])
    OPTS = {k: v for k, v in CFG.items() if k != 'nodes'}
else:
    NODES = CFG
    OPTS = {}

FAIL_THRESHOLD = int(OPTS.get('fail_threshold', 3))
MAX_ACTIONS = int(OPTS.get('max_actions_per_run', 6))
MAX_IP_SWAPS = int(OPTS.get('max_ip_swaps', 5))
PORT_END = int(OPTS.get('port_end', 65535))
POOL_START = int(OPTS.get('port_start', 10030))
PROBE_TIMEOUT = int(OPTS.get('probe_timeout', 5))
PROBE_WORKERS = int(OPTS.get('probe_workers', 20))
SSH_TIMEOUT = int(OPTS.get('ssh_timeout', 8))
OCI_PROXY = OPTS.get('oci_proxy') or None
DB_CONF = OPTS.get('database', {})
CF_TOKEN = OPTS.get('cf_token', '')
CF_ZONE = OPTS.get('cf_zone', '')

# 切换失败后的冷却轮数：搞不定的节点先跳过，别一直占用每轮名额
COOLDOWN_ROUNDS = OPTS.get('cooldown_rounds') or {
    'blocked': 3, 'error': 3, 'partial': 2, 'manual': 999, 'manual_skip': 999,
}


def log(msg):
    line = '[%s] %s' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg)
    print(line, flush=True)
    with open(LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def default_state():
    return {'nodes': {}, 'last_run': '', 'history': []}


def load_state():
    st = default_state()
    if os.path.isfile(STATE_PATH):
        try:
            st.update(json.load(open(STATE_PATH, encoding='utf-8')))
        except Exception:
            pass
    for n in NODES:
        label = n['label']
        ns = st['nodes'].setdefault(label, {})
        ns.setdefault('fail_count', 0)
        ns.setdefault('ip', n['ip'])
        ns.setdefault('port', int(n['port']))
        ns.setdefault('real_port', int(n['port']))
        ns.setdefault('status', 'ok')
        ns.setdefault('note', '')
        ns.setdefault('last_action', '')
        ns.setdefault('last_swap', '')
        ns.setdefault('total_port_changes', 0)
        ns.setdefault('total_ip_changes', 0)
        ns.setdefault('consecutive_ip_swaps', 0)
        ns.setdefault('skip_rounds', 0)   # 搞不定跳过的累计轮数
        ns.setdefault('cooldown', 0)      # 冷却轮数，>0 时本轮不尝试切换
    return st


def save_state(st):
    tmp = STATE_PATH + '.tmp'
    json.dump(st, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_PATH)


def tcp_probe(ip, port, timeout=None):
    if not ip or not port:
        return False
    try:
        s = socket.create_connection((ip, int(port)), timeout=timeout or PROBE_TIMEOUT)
        s.close()
        return True
    except Exception:
        return False


def http_req(url, headers=None, data=None, method=None, timeout=20):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=ctx))
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with opener.open(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def ssh_connect(ip, password, timeout=None):
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(ip, port=22, username='root', password=password,
              timeout=timeout or SSH_TIMEOUT, allow_agent=False, look_for_keys=False)
    return c


def read_nginx_port(c):
    try:
        i, o, e = c.exec_command('cat /etc/nginx/nginx.conf 2>/dev/null', timeout=12)
        conf = o.read().decode('utf-8', 'ignore')
    except Exception:
        return None
    m = re.search(r'listen\s+(\d+)\s+ssl', conf)
    if m:
        return int(m.group(1))
    ports = [int(x) for x in re.findall(r'listen\s+(\d+)', conf)]
    ports = [p for p in ports if p not in (80, 443)]
    return ports[0] if ports else None


def change_nginx_port(c, new_port):
    i, o, e = c.exec_command('cat /etc/nginx/nginx.conf', timeout=15)
    conf = o.read().decode('utf-8', 'ignore')
    m = re.search(r'listen\s+(\d+)\s+ssl', conf)
    if not m:
        raise RuntimeError('nginx.conf 未找到 listen N ssl')
    old_port = int(m.group(1))
    if old_port == new_port:
        return old_port, new_port
    new_conf = conf.replace('listen %d ssl' % old_port, 'listen %d ssl' % new_port, 1)
    sftp = c.open_sftp()
    backup = '/etc/nginx/nginx.conf.bak.%s' % time.strftime('%Y%m%d%H%M%S')
    with sftp.open(backup, 'w') as f:
        f.write(conf)
    with sftp.open('/etc/nginx/nginx.conf', 'w') as f:
        f.write(new_conf)
    sftp.close()
    i, o, e = c.exec_command('nginx -t 2>&1', timeout=15)
    out = o.read().decode('utf-8', 'ignore') + e.read().decode('utf-8', 'ignore')
    if 'successful' not in out:
        c.exec_command('cp %s /etc/nginx/nginx.conf' % backup, timeout=10)
        raise RuntimeError('nginx -t 失败已回滚: %s' % out[:200])
    i, o, e = c.exec_command('systemctl reload nginx && echo RELOADED', timeout=15)
    res = o.read().decode('utf-8', 'ignore')
    if 'RELOADED' not in res:
        raise RuntimeError('nginx reload 失败: %s' % res[:200])
    return old_port, new_port


def oci_clients(oci_cfg):
    config = {'user': oci_cfg['user'], 'tenancy': oci_cfg['tenancy'],
              'fingerprint': oci_cfg['fingerprint'], 'key_file': oci_cfg['key_file'],
              'region': oci_cfg['region']}
    kw = {'timeout': 60}
    if OCI_PROXY:
        kw['proxy'] = OCI_PROXY
    return (oci.core.ComputeClient(config, **kw),
            oci.core.VirtualNetworkClient(config, **kw))


def oci_swap_ip(n):
    """换 EPHEMERAL IP，返回 (old_ip, new_ip, private_ip_id)"""
    ocfg = n['oci']
    compute, vnet = oci_clients(ocfg)
    try:
        atts = compute.list_vnic_attachments(
            compartment_id=ocfg['compartment_id'], instance_id=ocfg['instance_id']).data
        if not atts:
            raise RuntimeError('无 VNIC attachment')
        vnic = vnet.get_vnic(atts[0].vnic_id).data
        privs = vnet.list_private_ips(vnic_id=vnic.id).data
        if not privs:
            raise RuntimeError('无 private IP')
        priv = privs[0].id
        det = oci.core.models.GetPublicIpByPrivateIpIdDetails(private_ip_id=priv)
        pub = vnet.get_public_ip_by_private_ip_id(det).data
        if 'RESERVED' in str(getattr(pub, 'lifetime', '')).upper():
            raise RuntimeError('当前是 RESERVED IP，不能自动换')
        old_ip = pub.ip_address
        vnet.delete_public_ip(public_ip_id=pub.id)
        time.sleep(2)
        d = oci.core.models.CreatePublicIpDetails(
            compartment_id=ocfg['compartment_id'],
            lifetime=oci.core.models.PublicIp.LIFETIME_EPHEMERAL,
            display_name='%s-swap-%s' % (n['label'], time.strftime('%m%d%H%M%S')),
            private_ip_id=priv)
        new = vnet.create_public_ip(create_public_ip_details=d).data
        return old_ip, new.ip_address, priv
    finally:
        for cl in (compute, vnet):
            try:
                cl.close()
            except Exception:
                pass


def update_cf(n, new_ip):
    cf = n.get('cf')
    if not cf or not cf.get('record_id'):
        return False
    zone = cf.get('zone_id') or CF_ZONE
    token = cf.get('token') or CF_TOKEN
    if not zone or not token:
        return False
    url = 'https://api.cloudflare.com/client/v4/zones/%s/dns_records/%s' % (zone, cf['record_id'])
    body = json.dumps({'type': 'A', 'name': cf['name'], 'content': new_ip,
                       'ttl': 1, 'proxied': False}).encode('utf-8')
    res = json.loads(http_req(url, headers={'Authorization': 'Bearer ' + token,
                                            'Content-Type': 'application/json'},
                              data=body, method='PUT'))
    if not res.get('success'):
        raise RuntimeError('CF 更新失败: %s' % res.get('errors'))
    return True


def sync_db(n, ip, port):
    """按 server 匹配（可能多条）同步 node 表 node_ip 与 offset_port_user"""
    if not DB_CONF.get('enabled'):
        return 0
    import pymysql
    conn = pymysql.connect(host=DB_CONF['host'], port=int(DB_CONF.get('port', 3306)),
                           user=DB_CONF['user'], password=DB_CONF['password'],
                           database=DB_CONF['database'], charset='utf8mb4',
                           connect_timeout=15)
    try:
        cur = conn.cursor()
        cur.execute('SELECT id,custom_config FROM node WHERE server=%s', (n['server'],))
        rows = cur.fetchall()
        cnt = 0
        for nid, cc in rows:
            try:
                j = json.loads(cc) if cc else {}
            except Exception:
                j = {}
            j['offset_port_user'] = str(port)
            cur.execute('UPDATE node SET custom_config=%s,node_ip=%s WHERE id=%s',
                        (json.dumps(j, ensure_ascii=False, separators=(',', ':')), ip, nid))
            cnt += 1
        conn.commit()
        return cnt
    finally:
        conn.close()


def handle_node(n, ns):
    """对被封节点执行切换决策，返回 (success, action_desc)"""
    label = n['label']
    ip, port = ns['ip'], int(ns['port'])
    password = n['ssh']['password']

    # ---- 先试 SSH（端口被封但整机可达的情况）----
    c = None
    try:
        c = ssh_connect(ip, password)
    except Exception as ex:
        log('  %s SSH 不通 (%s)' % (label, type(ex).__name__))

    if c is not None:
        try:
            real = read_nginx_port(c)
            if real and real != port:
                log('  %s 库端口 %s 与实际 %s 不符，按实际端口复测' % (label, port, real))
                ns['real_port'] = real
                if tcp_probe(ip, real):
                    ns['fail_count'] = 0
                    ns['status'] = 'ok'
                    ns['note'] = '库端口过时，已校准'
                    sync_db(n, ip, real)
                    ns['port'] = real
                    log('  %s 实际端口通，仅校准端口 %s->%s' % (label, port, real))
                    return True, 'calibrate %s->%s' % (port, real)
            new_port = (real or port) + 1
            if new_port > PORT_END:
                log('  %s 端口已用尽，转换 IP' % label)
                c.close()
                return handle_ip_swap(n, ns)
            log('  %s 策略A 换端口 %s -> %s' % (label, real or port, new_port))
            op, np = change_nginx_port(c, new_port)
            c.close()
            time.sleep(2)
            ok = tcp_probe(ip, new_port, timeout=10)
            ns['port'] = new_port
            ns['real_port'] = new_port
            ns['total_port_changes'] += 1
            ns['last_swap'] = time.strftime('%Y-%m-%d %H:%M:%S')
            if ok:
                ns['fail_count'] = 0
                ns['status'] = 'ok'
                ns['note'] = ''
                try:
                    cnt = sync_db(n, ip, new_port)
                    log('  %s 面板库同步 %s 条' % (label, cnt))
                except Exception as ex:
                    log('  %s 面板库同步失败: %s' % (label, ex))
                return True, 'port %s->%s' % (op, np)
            ns['status'] = 'partial'
            ns['note'] = '换端口后国内仍不通'
            return False, 'port %s->%s but unreachable' % (op, np)
        except Exception as ex:
            log('  %s 换端口失败: %s' % (label, ex))
            try:
                c.close()
            except Exception:
                pass
            # 端口操作失败，若有凭证则尝试换 IP
            if n.get('can_ip'):
                return handle_ip_swap(n, ns)
            ns['status'] = 'manual'
            ns['note'] = '换端口失败且无 OCI 凭证: %s' % ex
            return False, 'manual'
    # ---- SSH 不通：整机被封，换 IP ----
    if not n.get('can_ip'):
        ns['status'] = 'manual'
        ns['note'] = '整机不通且无 OCI 凭证，需人工'
        log('  %s 无 OCI 凭证，标注人工' % label)
        return False, 'manual'
    return handle_ip_swap(n, ns)


def handle_ip_swap(n, ns):
    label = n['label']
    if ns['consecutive_ip_swaps'] >= MAX_IP_SWAPS:
        ns['status'] = 'manual'
        ns['note'] = '连续 %s 次换 IP 仍不通，停止自动更换' % MAX_IP_SWAPS
        log('  %s %s' % (label, ns['note']))
        return False, 'manual'
    port = int(ns.get('real_port') or ns['port'])
    try:
        old_ip, new_ip, _ = oci_swap_ip(n)
    except Exception as ex:
        ns['status'] = 'error'
        ns['note'] = '换 IP 失败: %s' % ex
        log('  %s 换 IP 失败: %s' % (label, ex))
        return False, 'oci error'
    log('  %s IP %s -> %s' % (label, old_ip, new_ip))
    try:
        update_cf(n, new_ip)
        log('  %s CF DNS 已更新' % label)
    except Exception as ex:
        log('  %s CF DNS 更新失败: %s' % (label, ex))
    ns['ip'] = new_ip
    ns['total_ip_changes'] += 1
    ns['consecutive_ip_swaps'] += 1
    ns['last_swap'] = time.strftime('%Y-%m-%d %H:%M:%S')
    ns['last_action'] = 'ip %s->%s' % (old_ip, new_ip)

    # 新 IP 上校准端口（DNS 缓存，直连新 IP）
    new_port = port
    try:
        c = ssh_connect(new_ip, n['ssh']['password'], timeout=12)
        rp = read_nginx_port(c)
        if rp:
            new_port = rp
        c.close()
    except Exception:
        pass
    time.sleep(3)
    ok = tcp_probe(new_ip, new_port, timeout=12)
    log('  %s 新 IP 国内验证 %s:%s -> %s' % (label, new_ip, new_port, '通' if ok else '不通'))
    ns['port'] = new_port
    ns['real_port'] = new_port
    try:
        cnt = sync_db(n, new_ip, new_port)
        log('  %s 面板库同步 %s 条' % (label, cnt))
    except Exception as ex:
        log('  %s 面板库同步失败: %s' % (label, ex))
    if ok:
        ns['fail_count'] = 0
        ns['status'] = 'ok'
        ns['note'] = ''
        ns['consecutive_ip_swaps'] = 0
        return True, 'ip %s->%s port %s' % (old_ip, new_ip, new_port)
    ns['status'] = 'blocked'
    ns['note'] = '新 IP 国内仍不通，下轮继续换'
    return False, 'new ip blocked'


def do_check():
    st = load_state()
    targets = []
    for n in NODES:
        ns = st['nodes'][n['label']]
        targets.append((n['label'], ns['ip'], int(ns['port'])))
    def probe(t):
        label, ip, port = t
        return label, tcp_probe(ip, port)
    with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
        results = dict(ex.map(probe, targets))
    ok = [k for k, v in results.items() if v]
    bad = [k for k, v in results.items() if not v]
    print(json.dumps({'total': len(targets), 'ok': len(ok), 'blocked': len(bad),
                      'blocked_nodes': sorted(bad)}, ensure_ascii=False, indent=1))
    return results


def do_run():
    lock = open(LOCK_PATH, 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        log('上一轮仍在运行，跳过本轮')
        return
    try:
        st = load_state()
        targets = [(n['label'], st['nodes'][n['label']]['ip'],
                    int(st['nodes'][n['label']]['port'])) for n in NODES]
        def probe(t):
            label, ip, port = t
            return label, tcp_probe(ip, port)
        with ThreadPoolExecutor(max_workers=PROBE_WORKERS) as ex:
            results = dict(ex.map(probe, targets))
        blocked = [k for k, v in results.items() if not v]
        log('探测 %s 节点: 通 %s, 不通 %s' % (len(NODES), len(NODES) - len(blocked), len(blocked)))

        # 冷却计数每轮递减（搞不定的节点先跳过，不占用名额）
        for label, ns in st['nodes'].items():
            if ns.get('cooldown', 0) > 0:
                ns['cooldown'] -= 1

        # 更新 fail_count；恢复可达的节点清除失败/异常/冷却标记
        for label in blocked:
            st['nodes'][label]['fail_count'] += 1
        for label, reachable in results.items():
            if reachable:
                ns = st['nodes'][label]
                if ns['fail_count'] or ns['status'] != 'ok':
                    log('  %s 恢复可达，清除异常标记' % label)
                ns['fail_count'] = 0
                ns['cooldown'] = 0
                ns['consecutive_ip_swaps'] = 0
                ns['skip_rounds'] = 0
                if ns['status'] != 'ok' or ns['note']:
                    ns['status'] = 'ok'
                    ns['note'] = ''

        # 达到阈值、且不在冷却期的节点才参与本轮切换
        pending = [l for l in blocked
                   if st['nodes'][l]['fail_count'] >= FAIL_THRESHOLD
                   and st['nodes'][l].get('cooldown', 0) <= 0]
        cooling = [l for l in blocked if st['nodes'][l].get('cooldown', 0) > 0]
        log('达到阈值待切换: %s (本轮最多处理 %s)；冷却跳过: %s' %
            (len(pending), MAX_ACTIONS, len(cooling)))
        node_by_label = {n['label']: n for n in NODES}
        # 排序：优先折腾少的节点，反复失败的往后排，避免少数节点一直占名额
        pending.sort(key=lambda l: (
            st['nodes'][l].get('consecutive_ip_swaps', 0) +
            st['nodes'][l].get('skip_rounds', 0),
            not node_by_label[l].get('can_ip'), l))
        actions = []
        for label in pending[:MAX_ACTIONS]:
            n = node_by_label[label]
            ns = st['nodes'][label]
            log('--- 处理 %s fail=%s ip=%s port=%s ---' %
                (label, ns['fail_count'], ns['ip'], ns['port']))
            # 单节点异常隔离：任何异常都只跳过该节点，不影响后续节点
            try:
                ok, act = handle_node(n, ns)
            except Exception as ex:
                ok, act = False, 'exception'
                ns['status'] = 'error'
                ns['note'] = '切换异常: %s' % type(ex).__name__
                log('  %s 切换异常，跳过: %s' % (label, type(ex).__name__))
            # 失败即冷却；成功清标记
            if ok:
                ns['cooldown'] = 0
                ns['skip_rounds'] = 0
                if ns['status'] in ('blocked', 'partial', 'error'):
                    ns['status'] = 'ok'
            else:
                ns['skip_rounds'] = ns.get('skip_rounds', 0) + 1
                cd = int(COOLDOWN_ROUNDS.get(ns.get('status'), 3))
                ns['cooldown'] = cd
                ns['fail_count'] = 0  # 冷却后重新累积，避免一出冷却立刻又切
                log('  %s 本轮未搞定，跳过并冷却 %s 轮' % (label, cd))
            actions.append({'label': label, 'success': ok, 'action': act,
                            'ip': ns['ip'], 'port': ns['port'],
                            'status': ns['status'], 'note': ns['note']})
            log('  结果: %s / %s' % (act, 'OK' if ok else 'FAIL'))

        st['last_run'] = time.strftime('%Y-%m-%d %H:%M:%S')
        st.setdefault('history', []).append({'time': st['last_run'],
                                             'probe_ok': len(NODES) - len(blocked),
                                             'probe_blocked': len(blocked),
                                             'actions': actions})
        st['history'] = st['history'][-50:]
        save_state(st)
        write_report(st)
        log('本轮完成')
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def write_report(st):
    lines = ['# 全量节点自动切换状态', '',
             '更新时间: %s' % st.get('last_run', '-'), '',
             '| 节点 | IP | 端口 | 状态 | 失败计数 | 冷却 | 跳过次数 | 最后动作 | 备注 |',
             '|---|---|---|---|---|---|---|---|---|']
    for n in sorted(NODES, key=lambda x: x['label']):
        ns = st['nodes'][n['label']]
        lines.append('| %s | %s | %s | %s | %s | %s | %s | %s | %s |' % (
            n['label'], ns['ip'], ns['port'], ns['status'], ns['fail_count'],
            ns.get('cooldown', 0), ns.get('skip_rounds', 0),
            ns['last_action'] or '-', ns['note'] or '-'))
    lines += ['', '## 最近一轮动作', '']
    hist = st.get('history', [])
    if hist:
        h = hist[-1]
        lines += ['- 时间: %s' % h['time'],
                  '- 探测: 通 %s / 不通 %s' % (h['probe_ok'], h['probe_blocked']),
                  '- 切换: %s' % (len(h.get('actions', [])) or '无')]
        for a in h.get('actions', []):
            lines.append('  - %s: %s (%s)' % (a['label'], a['action'],
                                              'OK' if a['success'] else 'FAIL'))
    open(os.path.join(REPORT_DIR, 'latest.md'), 'w', encoding='utf-8').write('\n'.join(lines))


def cmd_status():
    st = load_state()
    for n in sorted(NODES, key=lambda x: x['label']):
        ns = st['nodes'][n['label']]
        print('%-10s %-18s %-7s %-9s fail=%-2s %s %s' % (
            n['label'], ns['ip'], ns['port'], ns['status'],
            ns['fail_count'], ns['last_action'] or '', ns['note'] or ''))


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'check':
        do_check()
    elif cmd == 'run':
        do_run()
    elif cmd == 'status':
        cmd_status()
    elif cmd == 'report':
        write_report(load_state())
        print('report ->', os.path.join(REPORT_DIR, 'latest.md'))
    elif cmd == 'reset' and len(sys.argv) > 2:
        st = load_state()
        ns = st['nodes'].get(sys.argv[2])
        if ns:
            ns.update(fail_count=0, status='ok', note='', consecutive_ip_swaps=0,
                      cooldown=0, skip_rounds=0)
            save_state(st)
            log('%s 已重置' % sys.argv[2])
        else:
            print('unknown node', sys.argv[2])
    elif cmd == 'force' and len(sys.argv) > 2:
        st = load_state()
        label = sys.argv[2]
        n = next((x for x in NODES if x['label'] == label), None)
        if not n:
            print('unknown node', label)
            return
        try:
            ok, act = handle_node(n, st['nodes'][label])
        except Exception as ex:
            ok, act = False, 'exception'
            st['nodes'][label]['status'] = 'error'
            st['nodes'][label]['note'] = '强制切换异常: %s' % type(ex).__name__
            log('force %s 异常，跳过: %s' % (label, type(ex).__name__))
        save_state(st)
        write_report(st)
        log('force %s -> %s / %s' % (label, act, 'OK' if ok else 'FAIL'))
    else:
        print(__doc__)


if __name__ == '__main__':
    main()
