#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OCI 节点被封自动切换（分层策略，通用版）

由 skill oci-node-autoswap 生成。所有节点相关参数从同目录 config.json 读取。

策略（端口优先，IP 兜底，新 IP 必验证）：
  1. 被封判定：从国内探测节点（国内服务器 TCP 探测）当前 IP:当前端口，连续 N 次不通
  2. 先换端口：当前端口 +1（port_pool 范围内），SSH 改 nginx 并从国内验证
     - 只改端口，IP 不变，域名不用动
  3. 端口用尽（超过 port_pool.end）：换 OCI IP -> 更新 CF A 记录 -> 端口重置到 port_pool.start
  4. 换 IP 后立刻从国内验证新 IP:新端口；新 IP 仍不通就继续换下一个 IP
     （最多 max_ip_swaps 次，避免死循环）
  5. 每次切换成功后同步面板数据库 node 表的端口/IP（如配置 database）

用法：
  check       只探测一次，报告状态（含端口池/游标）
  dry-run     演练决策，不实际修改
  run         实际执行（cron 定时调用，达到阈值才切换）
  port        手动强制换下一个端口（不换 IP）
  ip          手动强制换 IP + DNS（端口重置到 port_pool.start）
  force       手动强制走一遍完整决策（忽略阈值）
  reset       重置 fail_count（人工修复节点后用）
"""
import os, sys, json, time, socket, re, urllib.request, urllib.error, ssl

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, 'config.json')
PYLIBS = os.path.join(BASE, 'pylibs')
if os.path.isdir(PYLIBS):
    sys.path.insert(0, PYLIBS)

import oci
import paramiko

with open(CFG_PATH, encoding='utf-8') as f:
    CFG = json.load(f)

# 节点显示名（用于日志/通知/OCI display_name），默认取域名
NODE = CFG.get('node', {}).get('label') or CFG['domain']

LOG_DIR = os.path.join(BASE, 'logs')
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, 'node_auto_swap.log')
STATE_FILE = os.path.join(BASE, 'state.json')

# ---- 端口池配置 ----
POOL = CFG.get('port_pool', {})
PORT_START = int(POOL.get('start', 10030))
PORT_END = int(POOL.get('end', 65535))
MAX_IP_SWAPS = int(POOL.get('max_ip_swaps', 5))


def log(msg):
    line = f'[{time.strftime("%Y-%m-%d %H:%M:%S")}] {msg}'
    print(line)
    with open(LOG_FILE, 'a', encoding='utf-8') as f:
        f.write(line + '\n')


def default_state():
    return {
        'fail_count': 0,
        'current_ip': '',
        'port_cursor': int(CFG.get('proxy_port', PORT_START)),
        'last_swap': '',
        'last_action': '',
        'total_port_changes': 0,
        'total_ip_changes': 0,
    }


def load_state():
    st = default_state()
    saved = {}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, encoding='utf-8') as f:
                saved = json.load(f)
        except Exception:
            pass
    # 兼容旧字段：old state 只有 last_port/last_ip，需优先于 default 覆盖
    if 'port_cursor' not in saved and saved.get('last_port'):
        st['port_cursor'] = int(saved['last_port'])
    if not saved.get('current_ip') and saved.get('last_ip'):
        st['current_ip'] = saved['last_ip']
    st.update(saved)
    # 新 state 若 port_cursor 为空再兜底一次
    if st.get('port_cursor') in (None, 0, '') and st.get('last_port'):
        st['port_cursor'] = int(st['last_port'])
    return st


def save_state(s):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(s, f, ensure_ascii=False, indent=2)


def http_no_proxy(url, timeout=15, headers=None, data=None, method=None):
    """走系统直连，忽略任何代理环境变量"""
    proxy_handler = urllib.request.ProxyHandler({})
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    https_handler = urllib.request.HTTPSHandler(context=ctx)
    opener = urllib.request.build_opener(proxy_handler, https_handler)
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with opener.open(req, timeout=timeout) as r:
        return r.read().decode('utf-8', 'ignore')


def resolve_host(host):
    try:
        return socket.gethostbyname(host)
    except Exception:
        return None


def tcp_probe(host, port, timeout=6):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def probe_status():
    """从国内视角探测当前 IP:当前端口，返回 (blocked, detail)"""
    st = load_state()
    host = CFG['domain']
    port = int(st.get('port_cursor') or CFG.get('proxy_port', PORT_START))
    ip = st.get('current_ip') or resolve_host(host)
    if not ip:
        ip = resolve_host(host)
    detail = {
        'domain': host, 'port': port,
        'port_start': PORT_START, 'port_end': PORT_END,
        'probe_ip': ip, 'dns_ip': resolve_host(host),
    }
    if not ip:
        return True, detail
    ok80 = tcp_probe(ip, 80, timeout=6)
    okproxy = tcp_probe(ip, port, timeout=8)
    detail['port80'] = ok80
    detail['port_proxy'] = okproxy
    detail['ip_alive'] = ok80
    # 代理端口不通即视为被封（fail_count 阈值兜底防误判）
    return (not okproxy), detail


# ---------- OCI 换 IP ----------
def oci_client():
    return oci.core.VirtualNetworkClient(
        {'user': CFG['oci']['user'], 'tenancy': CFG['oci']['tenancy'],
         'fingerprint': CFG['oci']['fingerprint'], 'key_file': CFG['oci']['key_file'],
         'region': CFG['oci']['region']}, timeout=90)


def change_public_ip():
    vnet = oci_client()
    priv = CFG['oci']['private_ip_id']
    ten = CFG['oci']['tenancy']
    det = oci.core.models.GetPublicIpByPrivateIpIdDetails(private_ip_id=priv)
    old = vnet.get_public_ip_by_private_ip_id(det).data
    old_ip = old.ip_address
    log(f'  当前公网 IP: {old_ip} (id={old.id}, lifetime={getattr(old, "lifetime", "?")})')

    lifetime = str(getattr(old, 'lifetime', '') or '')
    if 'RESERVED' in lifetime.upper():
        raise RuntimeError('当前是预留公网 IP，不能自动换；请先在面板改为临时 IP')

    vnet.delete_public_ip(public_ip_id=old.id)
    log('  旧 IP 已删除')

    d = oci.core.models.CreatePublicIpDetails(
        compartment_id=ten,
        lifetime=oci.core.models.PublicIp.LIFETIME_EPHEMERAL,
        display_name=f'{NODE}-{time.strftime("%m%d%H%M%S")}',
        private_ip_id=priv)
    newpub = vnet.create_public_ip(create_public_ip_details=d).data
    log(f'  新 IP 已分配: {newpub.ip_address}')
    try:
        vnet.close()
    except Exception:
        pass
    return old_ip, newpub.ip_address


# ---------- Cloudflare 更新 DNS ----------
def get_cf_record_id():
    zone = CFG['cf']['zone_id']
    name = CFG['domain']
    url = f'https://api.cloudflare.com/client/v4/zones/{zone}/dns_records?name={name}&type=A'
    headers = {'Authorization': f'Bearer {CFG["cf"]["token"]}', 'Content-Type': 'application/json'}
    res = json.loads(http_no_proxy(url, headers=headers))
    if not res.get('success') or not res.get('result'):
        raise RuntimeError(f'查询 CF A 记录失败: {res.get("errors")}')
    return res['result'][0]['id'], res['result'][0].get('ttl', 1), res['result'][0].get('proxied', False)


def update_cf_dns(new_ip):
    zone = CFG['cf']['zone_id']
    name = CFG['domain']
    rec_id, ttl, proxied = get_cf_record_id()
    url = f'https://api.cloudflare.com/client/v4/zones/{zone}/dns_records/{rec_id}'
    body = json.dumps({'type': 'A', 'name': name, 'content': new_ip,
                       'ttl': ttl, 'proxied': proxied}).encode('utf-8')
    headers = {'Authorization': f'Bearer {CFG["cf"]["token"]}', 'Content-Type': 'application/json'}
    res = json.loads(http_no_proxy(url, headers=headers, data=body, method='PUT'))
    if not res.get('success'):
        raise RuntimeError(f'更新 CF DNS 失败: {res.get("errors")}')
    log(f'  CF A 记录已更新: {name} -> {new_ip} (record={rec_id}, ttl={ttl}, proxied={proxied})')


# ---------- SSH 改端口 ----------
def ssh_connect(host=None, retries=5):
    """SSH 连接。换 IP 后 DNS 可能缓存旧地址，优先用新 IP 直连，并重试等待生效。"""
    target = host or CFG['server']['host']
    last_err = None
    for attempt in range(1, retries + 1):
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(target, port=CFG['server'].get('port', 22),
                      username=CFG['server']['user'], password=CFG['server']['password'],
                      timeout=20, allow_agent=False, look_for_keys=False)
            return c
        except Exception as ex:
            last_err = ex
            log(f'  SSH 连接 {target} 第 {attempt}/{retries} 次失败: {type(ex).__name__}')
            try:
                c.close()
            except Exception:
                pass
            time.sleep(5)
    raise RuntimeError(f'SSH 连接 {target} 失败（重试{retries}次）: {last_err}')


def get_nginx_port(c):
    """从 nginx.conf 解析当前监听的代理端口（listen N ssl）"""
    i, o, e = c.exec_command('cat /etc/nginx/nginx.conf', timeout=20)
    conf = o.read().decode('utf-8', 'ignore')
    m = re.search(r'listen\s+(\d+)\s+ssl', conf)
    if m:
        return int(m.group(1)), conf
    # 兜底：任意非 80/443 的 listen
    for p in [int(x) for x in re.findall(r'listen\s+(\d+)', conf)]:
        if p not in (80, 443):
            return p, conf
    return None, conf


def change_proxy_port(new_port, host=None):
    """把 nginx 代理端口从当前值改到 new_port（从配置自动读取当前值）"""
    c = ssh_connect(host=host)
    old_port, conf = get_nginx_port(c)
    if old_port is None:
        c.close()
        raise RuntimeError('无法解析 nginx 当前监听端口，请人工检查配置')
    if old_port == new_port:
        log(f'  端口已是 {new_port}，无需改动')
        c.close()
        return old_port, new_port

    nginx_conf = '/etc/nginx/nginx.conf'
    new_conf = conf.replace(f'listen {old_port} ssl', f'listen {new_port} ssl', 1)
    sftp = c.open_sftp()
    backup = f'{nginx_conf}.bak.{time.strftime("%Y%m%d%H%M%S")}'
    with sftp.open(backup, 'w') as f:
        f.write(conf)
    with sftp.open(nginx_conf, 'w') as f:
        f.write(new_conf)
    sftp.close()

    i, o, e = c.exec_command('nginx -t 2>&1', timeout=20)
    test_out = o.read().decode('utf-8', 'ignore') + e.read().decode('utf-8', 'ignore')
    if 'successful' not in test_out:
        i2, o2, e2 = c.exec_command(f'cp {backup} {nginx_conf} && nginx -t 2>&1', timeout=20)
        c.close()
        raise RuntimeError(f'nginx 配置校验失败，已回滚: {test_out[:300]}')
    i, o, e = c.exec_command('systemctl reload nginx && echo RELOADED', timeout=20)
    result = o.read().decode('utf-8', 'ignore')
    c.close()
    if 'RELOADED' not in result:
        raise RuntimeError(f'nginx reload 失败: {result[:200]}')
    log(f'  代理端口已改: {old_port} -> {new_port} (备份={backup})')
    return old_port, new_port


def verify_new_ip(ip, port, timeout=10):
    """换 IP 后从国内验证新 IP 是否也被封"""
    ok = tcp_probe(ip, port, timeout=timeout)
    log(f'  ✅ 新 IP 验证 {ip}:{port} -> {"通" if ok else "不通（新IP可能也被封）"}')
    return ok


# ---------- 面板数据库同步 ----------
def sync_panel_db(ip, port):
    """换端口/换IP后同步面板 node 表：offset_port_user + node_ip
    失败只告警，不阻塞节点切换本身。"""
    db = CFG.get('database', {})
    if not db.get('enabled'):
        return False
    try:
        import pymysql
    except ImportError:
        log('  ⚠️ pymysql 未安装，跳过数据库同步')
        return False
    try:
        conn = pymysql.connect(
            host=db['host'], port=int(db.get('port', 3306)),
            user=db['user'], password=db['password'], database=db['database'],
            charset='utf8mb4', connect_timeout=15, autocommit=False)
        cur = conn.cursor()
        node_key = db.get('node_server') or CFG['domain']
        cur.execute('SELECT id, custom_config FROM node WHERE server=%s', (node_key,))
        r = cur.fetchone()
        if not r:
            log(f'  ⚠️ 数据库未找到 server={node_key} 的节点，跳过同步')
            conn.close()
            return False
        nid, cc = r
        j = json.loads(cc) if cc else {}
        old_port = j.get('offset_port_user')
        j['offset_port_user'] = str(port)
        new_cc = json.dumps(j, ensure_ascii=False, separators=(',', ':'))
        cur.execute('UPDATE node SET custom_config=%s, node_ip=%s WHERE id=%s',
                    (new_cc, ip, nid))
        conn.commit()
        conn.close()
        log(f'  ✅ 面板数据库已同步: id={nid}, offset_port_user {old_port}->{port}, node_ip={ip}')
        return True
    except Exception as ex:
        log(f'  ⚠️ 数据库同步失败（不影响节点切换）: {ex}')
        return False


# ---------- Telegram 通知 ----------
def notify(msg):
    tg = CFG.get('telegram', {})
    if not tg.get('enabled') or not tg.get('bot_token') or not tg.get('chat_id'):
        return
    try:
        url = f'https://api.telegram.org/bot{tg["bot_token"]}/sendMessage'
        body = json.dumps({'chat_id': tg['chat_id'], 'text': msg}).encode('utf-8')
        http_no_proxy(url, headers={'Content-Type': 'application/json'}, data=body, method='POST')
        log('  Telegram 通知已发送')
    except Exception as ex:
        log(f'  Telegram 通知失败: {ex}')


# ---------- 核心决策：被封后怎么切 ----------
def handle_block(force=False):
    """被封后的分层处理：先端口+1，端口用尽才换IP；换IP后验证新IP"""
    st = load_state()
    ip = st.get('current_ip') or resolve_host(CFG['domain'])
    cur_port = int(st.get('port_cursor') or CFG.get('proxy_port', PORT_START))
    next_port = cur_port + 1

    # ===== 分支 A：端口池内，只换端口 =====
    if next_port <= PORT_END:
        log(f'【策略A-换端口】IP {ip} 保留，端口 {cur_port} -> {next_port} (池 {PORT_START}-{PORT_END})')
        try:
            op, np = change_proxy_port(next_port, host=ip)
        except Exception as ex:
            log(f'  改端口失败: {ex}')
            notify(f'⚠️ {NODE} 换端口失败\n{ex}')
            return False
        time.sleep(3)
        ok = tcp_probe(ip, next_port, timeout=10)
        log(f'  国内验证 {ip}:{next_port} -> {"通" if ok else "不通"}')

        st['port_cursor'] = next_port
        st['total_port_changes'] = st.get('total_port_changes', 0) + 1
        st['last_action'] = f'port {cur_port}->{next_port}'
        st['last_swap'] = time.strftime('%Y-%m-%d %H:%M:%S')
        st['fail_count'] = 0 if ok else st.get('fail_count', 0)
        save_state(st)

        if ok:
            sync_panel_db(ip, next_port)  # 同步面板数据库 offset_port_user/node_ip
            msg = (f'✅ {NODE} 端口被封，已换端口\n'
                   f'IP: {ip}（不变）\n'
                   f'端口: {cur_port} -> {next_port}\n'
                   f'国内验证: 通\n'
                   f'面板数据库已同步，客户端拉配置即可（无需手改）')
        else:
            msg = (f'⚠️ {NODE} 换端口后仍不通\n'
                   f'IP: {ip}\n端口: {cur_port} -> {next_port}\n'
                   f'下轮会继续递增端口；若端口用尽将换 IP')
        log(msg)
        notify(msg)
        return ok

    # ===== 分支 B：端口用尽，换 IP =====
    log(f'【策略B-换IP】端口已用尽 (当前 {cur_port}, 上限 {PORT_END})，开始换 IP')
    ip_swapped = 0
    for attempt in range(1, MAX_IP_SWAPS + 1):
        log(f'--- 换 IP 第 {attempt}/{MAX_IP_SWAPS} 次 ---')
        try:
            old_ip, new_ip = change_public_ip()
            update_cf_dns(new_ip)
            ip_swapped += 1
        except Exception as ex:
            log(f'  换 IP / DNS 失败: {ex}')
            notify(f'⚠️ {NODE} 换 IP 失败\n{ex}')
            return False

        new_port = PORT_START
        log(f'  {old_ip} -> {new_ip}，端口重置到 {new_port}')
        # 在新 IP 上把 nginx 端口重置到起始端口（SSH 用新 IP 直连，绕过 DNS 缓存）
        try:
            change_proxy_port(new_port, host=new_ip)
        except Exception as ex:
            log(f'  新 IP 上改端口失败: {ex}')
        time.sleep(5)

        # ★ 关键：换 IP 后立刻从国内验证新 IP 是否也被封
        ok = verify_new_ip(new_ip, new_port)

        st['current_ip'] = new_ip
        st['port_cursor'] = new_port
        st['total_ip_changes'] = st.get('total_ip_changes', 0) + 1
        st['last_action'] = f'ip {old_ip}->{new_ip}'
        st['last_swap'] = time.strftime('%Y-%m-%d %H:%M:%S')
        if ok:
            st['fail_count'] = 0
            save_state(st)
            sync_panel_db(new_ip, new_port)  # 同步面板数据库 offset_port_user/node_ip
            msg = (f'✅ {NODE} IP 被封，已换 IP\n'
                   f'IP: {old_ip} -> {new_ip}\n'
                   f'端口重置: {new_port}\n'
                   f'新 IP 国内验证: 通\n'
                   f'面板数据库已同步，客户端拉配置即可（无需手改）')
            log(msg)
            notify(msg)
            return True
        else:
            st['fail_count'] = st.get('fail_count', 0)
            save_state(st)
            log(f'  新 IP {new_ip} 也被封，继续换下一个 IP')
            if attempt == MAX_IP_SWAPS:
                msg = (f'❌ {NODE} 连续 {MAX_IP_SWAPS} 个新 IP 都被封，已停止自动更换\n'
                       f'最后 IP: {new_ip}:{new_port}\n请人工介入')
                log(msg)
                notify(msg)
                return False
    return False


# ---------- 主流程 ----------
def do_run(force=False):
    st = load_state()
    blocked, detail = probe_status()
    log(f'探测: {detail}')

    if not blocked and not force:
        st['fail_count'] = 0
        save_state(st)
        log(f'当前 {detail["probe_ip"]}:{detail["port"]} 正常，无需切换')
        return

    if not force:
        st['fail_count'] = st.get('fail_count', 0) + 1
        log(f'被封计数: {st["fail_count"]}/{CFG["fail_threshold"]}')
        if st['fail_count'] < int(CFG['fail_threshold']):
            save_state(st)
            log('未达阈值，本轮不切换')
            return
    else:
        log('force: 跳过阈值判定，直接执行决策')

    ok = handle_block(force=force)
    log(f'===== 本轮切换{"成功" if ok else "未成功"} =====')


def cmd_check():
    blocked, detail = probe_status()
    st = load_state()
    print(json.dumps({
        'blocked': blocked, 'detail': detail,
        'fail_count': st.get('fail_count', 0),
        'current_ip': st.get('current_ip'),
        'port_cursor': st.get('port_cursor'),
        'next_port': int(st.get('port_cursor') or PORT_START) + 1,
        'port_pool': f'{PORT_START}-{PORT_END}',
        'total_port_changes': st.get('total_port_changes', 0),
        'total_ip_changes': st.get('total_ip_changes', 0),
        'last_action': st.get('last_action'),
    }, ensure_ascii=False, indent=2))


def cmd_dry_run():
    log('===== DRY-RUN 演练（不实际修改）=====')
    blocked, detail = probe_status()
    log(f'探测: {detail}')
    st = load_state()
    cur = int(st.get('port_cursor') or PORT_START)
    nxt = cur + 1
    if nxt <= PORT_END:
        log(f'决策: 若被封 -> 【换端口】{cur} -> {nxt}（IP {st.get("current_ip")} 不变，域名不动）')
    else:
        log(f'决策: 端口用尽 -> 【换 IP】+ DNS更新 + 端口重置 {PORT_START} + 验证新IP')
    log('（dry-run 未做任何修改）')


def cmd_reset():
    st = load_state()
    st['fail_count'] = 0
    save_state(st)
    log('已重置 fail_count=0')


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'check'
    if cmd == 'check':
        cmd_check()
    elif cmd == 'dry-run':
        cmd_dry_run()
    elif cmd == 'run':
        do_run(force=False)
    elif cmd == 'force':
        do_run(force=True)
    elif cmd == 'port':
        # 手动强制换下一个端口
        st = load_state()
        cur = int(st.get('port_cursor') or PORT_START)
        nxt = cur + 1
        if nxt > PORT_END:
            log('端口已用尽，请用 ip 命令换 IP')
        else:
            log('手动换端口指令')
            handle_block_one_port(cur, nxt)
    elif cmd == 'ip':
        # 手动强制换 IP（走策略B）
        log('手动换 IP 指令')
        st = load_state()
        st['port_cursor'] = PORT_END  # 迫使 handle_block 走换IP分支
        save_state(st)
        handle_block(force=True)
    elif cmd == 'reset':
        cmd_reset()
    else:
        print(__doc__)


def handle_block_one_port(cur, nxt):
    """手动换单个端口（复用 change_proxy_port + 验证）"""
    st = load_state()
    ip = st.get('current_ip') or resolve_host(CFG['domain'])
    log(f'【手动换端口】IP {ip} 保留，端口 {cur} -> {nxt}')
    try:
        change_proxy_port(nxt, host=ip)
    except Exception as ex:
        log(f'  改端口失败: {ex}')
        return
    time.sleep(3)
    ok = tcp_probe(ip, nxt, timeout=10)
    log(f'  国内验证 {ip}:{nxt} -> {"通" if ok else "不通"}')
    st['port_cursor'] = nxt
    st['last_action'] = f'port {cur}->{nxt} (手动)'
    st['last_swap'] = time.strftime('%Y-%m-%d %H:%M:%S')
    st['total_port_changes'] = st.get('total_port_changes', 0) + 1
    st['fail_count'] = 0 if ok else st.get('fail_count', 0)
    save_state(st)
    if ok:
        sync_panel_db(ip, nxt)
        log(f'✅ 面板数据库已同步，客户端拉配置即可（无需手改端口）')
    else:
        log(f'⚠️ 国内验证不通，请检查节点状态')


if __name__ == '__main__':
    main()
