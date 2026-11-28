#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 IP 反查 OCI 租户（四层取证：本地快照 / 面板节点 / worker 历史 / OCI 实连）。

用法:
    python ip_tenant_lookup.py --ip 203.0.113.10
    python ip_tenant_lookup.py --ip 203.0.113.10 --offline        # 不实连，只看本地
    python ip_tenant_lookup.py --ip 203.0.113.10 --deep           # 全租户全区域实扫（慢）
    python ip_tenant_lookup.py --ip 203.0.113.10 --json out.json
    python ip_tenant_lookup.py --ip 1.2.3.4 --cf-token xxx --cf-zone yyy   # 附带 CF 反查域名

退出码: 0=找到(实连确认) 2=仅本地命中 3=未找到 4=凭证/参数错误
"""
import argparse
import concurrent.futures as cf
import ipaddress
import json
import os
import re
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
DEFAULT_CONFIG = os.path.join(SKILL_ROOT, 'assets', 'config.json')
EXAMPLE_CONFIG = os.path.join(SKILL_ROOT, 'assets', 'config.example.json')


# ---------------------------------------------------------------- 基础工具

def log(msg):
    print(msg, flush=True)


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except Exception as e:
        log('[warn] 读取失败 %s: %s' % (path, e))
        return None


def load_config(args):
    """配置文件优先级：--config > assets/config.json > assets/config.example.json"""
    cfg = {}
    for path in (args.config, DEFAULT_CONFIG, EXAMPLE_CONFIG):
        d = load_json(path)
        if d:
            cfg.update(d)
            break
    # 命令行覆盖
    if args.tenants:
        cfg['tenants'] = args.tenants
    if args.snapshot:
        cfg['snapshot'] = args.snapshot
    if args.nodes:
        cfg['nodes'] = args.nodes
    if args.worker_dump:
        cfg['worker_dump'] = args.worker_dump
    if args.sdk_path:
        cfg['sdk_path'] = args.sdk_path
    if args.cf_token:
        cfg['cf_token'] = args.cf_token
    if args.cf_zone:
        cfg['cf_zone'] = args.cf_zone
    return cfg


def resolve_path(p):
    """相对路径按技能根目录解析，绝对路径原样返回。"""
    if not p:
        return None
    p = os.path.expanduser(str(p).replace('/', os.sep))
    if os.path.isabs(p):
        return p
    return os.path.normpath(os.path.join(SKILL_ROOT, p))


def import_oci(sdk_path=None):
    """优先用已安装的 oci；否则挂上 sdk_path / OCI_SDK_PATH 指向的目录。"""
    try:
        import oci  # noqa: F401
        return oci
    except ImportError:
        pass
    for cand in (sdk_path, os.environ.get('OCI_SDK_PATH')):
        if cand and os.path.isdir(cand):
            sys.path.insert(0, cand)
            try:
                import oci  # noqa: F811
                return oci
            except ImportError:
                continue
    return None


def is_private_ip(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def valid_ip(ip):
    try:
        ipaddress.ip_address(ip)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------- 第 0 层: 前缀推断

def prefix_key(ip):
    parts = ip.split('.')
    return '.'.join(parts[:2]) if len(parts) >= 2 else ip


def build_prefix_index(snapshot):
    """从快照统计 前缀 -> 区域集合，用于缩小实连范围。"""
    idx = {}
    for t in snapshot or []:
        for ins in t.get('instances') or []:
            for ip in ins.get('public_ips') or []:
                idx.setdefault(prefix_key(ip), set()).add(ins.get('region') or '?')
    return {k: sorted(v) for k, v in idx.items()}


# ---------------------------------------------------------------- 第 1 层: 本地快照

def match_snapshot(ip, snapshot):
    hits = []
    for t in snapshot or []:
        for ins in t.get('instances') or []:
            pub = ins.get('public_ips') or []
            prv = ins.get('private_ips') or []
            field = None
            if ip in pub:
                field = 'public'
            elif ip in prv:
                field = 'private'
            if not field:
                continue
            hits.append({
                'tenant': t.get('username'),
                'tenant_name': t.get('tenant_name'),
                'tenancy': t.get('tenancy'),
                'home_region': t.get('home_region'),
                'region': ins.get('region'),
                'instance_name': ins.get('name'),
                'state': ins.get('state'),
                'shape': ins.get('shape'),
                'ad': ins.get('ad'),
                'public_ips': pub,
                'private_ips': prv,
                'instance_id': ins.get('instance_id'),
                'ip_field': field,
                'stale': bool(ins.get('stale')),
                'source': 'snapshot',
            })
    return hits


# ---------------------------------------------------------------- 第 2 层: 面板节点表

def sni_of(server):
    s = (server or '').strip().strip('"')
    return s.split(';')[0].split('#')[0].strip().strip('"')


def match_panel(ip, nodes):
    hits = []
    for n in nodes or []:
        nip = str(n.get('node_ip') or '')
        srv = sni_of(n.get('server'))
        if ip == nip or ip == srv:
            hits.append({
                'node_id': n.get('id'),
                'node_name': n.get('name'),
                'server': n.get('server'),
                'node_ip': n.get('node_ip'),
                'node_class': n.get('node_class'),
                'status': n.get('status'),
                'custom_config': n.get('custom_config'),
                'source': 'panel',
            })
    return hits


def panel_port(node):
    try:
        cc = json.loads(node.get('custom_config') or '{}')
    except Exception:
        cc = {}
    for k in ('trojan_port', 'offset_port_user', 'offset_port_node'):
        if cc.get(k):
            try:
                return int(cc[k])
            except Exception:
                pass
    return 443


# ---------------------------------------------------------------- 第 3 层: worker 历史库

RE_USER_ROW = re.compile(r"\('([0-9a-f]{32})',\s*'([^']*)'")
RE_TASK_USER = re.compile(r"VALUES\s*\(\s*'[^']*',\s*'([0-9a-f]{32})'")


def parse_worker_dump(path):
    """从 oci worker 的 mysqldump 里抽出 user_id->username 与 IP->任务记录。

    只做历史佐证：dump 是快照时点的备份，证明"曾经属于"，不证明"现在属于"。
    """
    users, ip_map = {}, {}
    if not path or not os.path.exists(path):
        return users, ip_map
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            for line in fh:
                if not line.startswith('INSERT INTO'):
                    continue
                if '`oci_user`' in line:
                    for uid, uname in RE_USER_ROW.findall(line):
                        users.setdefault(uid, uname)
                elif '`oci_create_task`' in line and '"publicIp"' in line:
                    m = RE_TASK_USER.search(line)
                    if not m:
                        continue
                    uid = m.group(1)
                    for im in re.finditer(r'"publicIp"\s*:\s*"([^"]+)"', line):
                        ip_map.setdefault(im.group(1), []).append({
                            'user_id': uid,
                            'username': users.get(uid) or ('(未在dump中找到,%s)' % uid[:8]),
                            'region': (re.search(r"VALUES\s*\(\s*'[^']*',\s*'[^']*',\s*'([^']*)'", line) or [None, None])[1],
                            'source': 'worker-dump',
                        })
    except Exception as e:
        log('[warn] 解析 worker dump 失败: %s' % e)
    return users, ip_map


# ---------------------------------------------------------------- Cloudflare 反查

def cf_lookup(ip, token, zone):
    """列出 zone 内 A 记录，找 content==ip 的域名，用来把 IP 和节点域名/面板节点对上。"""
    if not token or not zone:
        return []
    import urllib.request
    url = 'https://api.cloudflare.com/client/v4/zones/%s/dns_records?type=A&per_page=200&content=%s' % (zone, ip)
    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.load(r)
    except Exception as e:
        log('[warn] Cloudflare 查询失败: %s' % e)
        return []
    return [{'domain': x.get('name'), 'proxied': x.get('proxied'),
             'record_id': x.get('id'), 'source': 'cloudflare'} for x in d.get('result') or []]


# ---------------------------------------------------------------- 第 4 层: OCI 实连

def mk_cfg(tenant, region):
    return {
        'user': tenant['user'],
        'tenancy': tenant['tenancy'],
        'fingerprint': tenant['fp'],
        'key_file': tenant['key'],
        'region': region,
        'connection_timeout': 20,
        'read_timeout': 40,
    }


def make_clients(oci, tenant, region):
    cfg = mk_cfg(tenant, region)
    retry = oci.retry.RetryStrategyBuilder(
        max_attempts=4, max_sleep_between_attempts=6,
        max_wait_seconds=90, retry_max_interval=3).get_retry_strategy()
    return (oci.core.ComputeClient(cfg, retry_strategy=retry),
            oci.core.VirtualNetworkClient(cfg, retry_strategy=retry),
            oci.identity.IdentityClient(cfg, retry_strategy=retry))


def compartments(oci, ident, tenancy):
    comps = [tenancy]
    try:
        for c in ident.list_compartments(tenancy, compartment_id_in_subtree=True,
                                         access_level='ACCESSIBLE').data:
            if c.lifecycle_state == 'ACTIVE':
                comps.append(c.id)
    except Exception:
        pass
    return comps


def scan_tenant_region(oci, tenant, region, want_ip, deep_compartments=True):
    """在 某租户 x 某区域 里找 want_ip 对应的实例，顺带返回该租户该区域的所有实例概览。"""
    out = {'tenant': tenant.get('username'), 'region': region,
           'hits': [], 'instances': 0, 'error': None}
    try:
        comp, net, ident = make_clients(oci, tenant, region)
    except Exception as e:
        out['error'] = 'client: %s %s' % (type(e).__name__, str(e)[:90])
        return out

    comps = compartments(oci, ident, tenant['tenancy']) if deep_compartments else [tenant['tenancy']]
    seen = set()
    for cid in comps:
        try:
            insts = comp.list_instances(cid).data
        except Exception as e:
            msg = str(e)[:110]
            if 'NotAuthorized' not in msg and 'NotFound' not in msg:
                out['error'] = out['error'] or ('list@%s: %s' % (cid[-8:], msg))
            continue
        for ins in insts:
            if ins.id in seen:
                continue
            seen.add(ins.id)
            out['instances'] += 1
            try:
                atts = comp.list_vnic_attachments(ins.compartment_id, instance_id=ins.id).data
            except Exception:
                atts = []
            for at in atts:
                try:
                    v = net.get_vnic(at.vnic_id).data
                except Exception:
                    continue
                if want_ip in (v.public_ip, v.private_ip):
                    out['hits'].append({
                        'tenant': tenant.get('username'),
                        'tenancy': tenant.get('tenancy'),
                        'region': region,
                        'instance_name': ins.display_name,
                        'state': ins.lifecycle_state,
                        'shape': ins.shape,
                        'ad': ins.availability_domain,
                        'public_ip': v.public_ip,
                        'private_ip': v.private_ip,
                        'instance_id': ins.id,
                        'ip_field': 'public' if want_ip == v.public_ip else 'private',
                        'created': str(ins.time_created),
                        'source': 'oci-live',
                    })
    return out


def subscriptions(oci, tenant, _cache={}):
    """取租户订阅的区域列表；失败则退回 home region。

    必须做这一步：拿 home region 的凭证去打未订阅的区域会返回 401 NotAuthenticated，
    那不是"没找到 IP"，而是"这个租户根本没开那个区域"，当成错误会污染结论。
    """
    key = tenant.get('tenancy')
    if key in _cache:
        return _cache[key]
    try:
        _, _, ident = make_clients(oci, tenant, tenant['region'])
        subs = ident.list_region_subscriptions(tenant['tenancy']).data
        names = [s.region_name for s in subs
                 if getattr(s, 'status', 'READY') in ('READY', 'READY_FOR_USE')]
        names = names or [tenant['region']]
    except Exception:
        names = [tenant['region']]
    _cache[key] = names
    return names


def live_search(oci, ip, tenants, region_hint=None, deep=False, max_workers=8):
    """实连搜索。默认只查各租户「已订阅」的 region；deep=True 查全部订阅区域。"""
    jobs, not_subscribed = [], []
    for t in tenants:
        if not os.path.exists(t.get('key') or ''):
            jobs.append((t, None, 'MISSING_KEY'))   # 凭证缺失要单独报，不能当成"没有"
            continue
        subs = subscriptions(oci, t)
        if deep:
            for r in subs:
                jobs.append((t, r, None))
            continue
        wanted = set(subs)
        for r in region_hint or []:
            if r and r not in wanted:
                not_subscribed.append('%s@%s' % (t['username'], r))
        regions = [t['region']] + [r for r in (region_hint or []) if r in wanted and r != t['region']]
        for r in regions:
            jobs.append((t, r, None))

    results, cred_errors = [], []
    def work(job):
        t, region, err = job
        if err:
            return {'tenant': t.get('username'), 'region': None, 'hits': [],
                    'error': 'MISSING_KEY: ' + str(t.get('key')), 'skipped': True}
        return scan_tenant_region(oci, t, region, ip)

    with cf.ThreadPoolExecutor(max_workers=max_workers) as ex:
        for r in ex.map(work, jobs):
            results.append(r)
            if r.get('error') and not r.get('skipped'):
                cred_errors.append(r)

    hits = [h for r in results for h in r['hits']]
    errs = [r for r in results if r.get('error')]
    coverage = {
        'tenants': len({t.get('username') for t, _, _ in jobs}),
        'tenant_regions': len(jobs),
        'ok': sum(1 for r in results if not r.get('error')),
        'failed': len(errs),
        'skipped_no_key': sum(1 for r in results if r.get('skipped')),
        'instances_seen': sum(r.get('instances') or 0 for r in results),
    }
    return hits, errs, results, not_subscribed, coverage


# ---------------------------------------------------------------- 输出

def print_report(ip, prefix_regions, snapshot_hits, panel_hits, worker_hits, cf_hits,
                 live_hits, live_errs, deep, skipped_regions=None, coverage=None):
    line = '=' * 78
    log(line)
    log('IP 反查租户: %s' % ip)
    if is_private_ip(ip):
        log('  ! 这是私网地址(10/172.16-31/192.168)。私网 IP 在多个租户里会重复，')
        log('    必须配合区域/公网 IP 才能定论，下面的命中可能有多条。')
    log(line)

    log('\n[0] 前缀推断')
    if prefix_regions:
        log('    %s.* 出现过的区域: %s' % (prefix_key(ip), ', '.join(prefix_regions)))
        log('    注意: 同一前缀可能横跨多个区域，前缀只能缩小范围，不能当作结论。')
    else:
        log('    %s.* 在本地快照中无记录（快照未覆盖该网段，或 IP 已易主）' % prefix_key(ip))
        if not deep:
            log('    → 未命中时建议加 --deep 全量实扫')

    log('\n[1] 本地快照 (tenant_instances.json)')
    if snapshot_hits:
        for h in snapshot_hits:
            log('    命中: 租户=%s | 区域=%s | 实例=%s | 状态=%s | %s=%s%s' % (
                h['tenant'], h['region'], h['instance_name'], h['state'],
                '公网' if h['ip_field'] == 'public' else '私网', ip,
                ' | [记录已过期]' if h['stale'] else ''))
    else:
        log('    未命中')

    log('\n[2] 面板节点表 (_all_nodes.json)')
    if panel_hits:
        for h in panel_hits:
            log('    命中: node id=%s 名称=%s 域名=%s 端口=%s 等级=%s' % (
                h['node_id'], h['node_name'], sni_of(h['server']), panel_port(h),
                h.get('node_class')))
    else:
        log('    未命中（说明这台机器没接入面板，或面板里 node_ip 是脏数据）')

    log('\n[3] worker 历史库 (oci-worker-dump.sql)')
    if worker_hits:
        seen = set()
        for h in worker_hits:
            k = (h['username'], h['region'])
            if k in seen:
                continue
            seen.add(k)
            log('    历史记录: 租户=%s | 创建区域=%s  (仅证明曾经属于，需实连复核)' % (h['username'], h['region']))
    else:
        log('    未命中')

    if cf_hits is not None:
        log('\n[+] Cloudflare 反查')
        if cf_hits:
            for h in cf_hits:
                log('    %s -> %s%s' % (h['domain'], ip, ' (proxied)' if h['proxied'] else ''))
        else:
            log('    zone 内没有 A 记录指向该 IP')

    log('\n[4] OCI 实连复核 %s' % ('(deep: 全租户全区域)' if deep else '(各租户 home region + 命中区域)'))
    if coverage:
        log('    覆盖: %d 个租户 / %d 个租户x区域 | 成功 %d, 失败 %d, 缺凭证跳过 %d | 实际看过 %d 台实例' % (
            coverage['tenants'], coverage['tenant_regions'], coverage['ok'],
            coverage['failed'], coverage['skipped_no_key'], coverage['instances_seen']))
    if live_hits:
        for h in live_hits:
            log('    ✔ 命中: 租户=%s | 区域=%s | 实例=%s | %s | %s | 私网=%s' % (
                h['tenant'], h['region'], h['instance_name'], h['state'],
                h['shape'], h['private_ip']))
            log('       instance_id: %s' % h['instance_id'])
    else:
        log('    ✘ 实连未命中')
        if coverage and coverage['failed']:
            log('      ! 但有 %d 个租户查询失败，未覆盖的部分不能排除' % coverage['failed'])
    if skipped_regions:
        log('    · 已跳过（该租户未订阅这些区域，不是错误）: %s' % ', '.join(sorted(set(skipped_regions))))
    if live_errs:
        log('    ! 以下租户/区域查询失败（不等于没有该 IP，凭证或权限问题需先修）:')
        for e in live_errs[:15]:
            log('      - %s @ %s : %s' % (e['tenant'], e['region'], e.get('error')))
        if len(live_errs) > 15:
            log('      ... 共 %d 条' % len(live_errs))

    # 结论
    log('\n' + line)
    live_tenants = sorted({h['tenant'] for h in live_hits})
    snap_tenants = sorted({h['tenant'] for h in snapshot_hits})
    if live_tenants:
        log('结论: %s 属于租户 %s  (实连确认，置信度高)' % (ip, ', '.join(live_tenants)))
    elif snap_tenants:
        log('结论: %s 本地记录指向租户 %s  (未实连确认，可能已易主)' % (ip, ', '.join(snap_tenants)))
    elif worker_hits:
        log('结论: %s 只在 worker 历史库里出现过（租户 %s），当前已不在任何在管实例上' % (
            ip, ', '.join(sorted({h['username'] for h in worker_hits}))))
    else:
        log('结论: 未在任何在管租户中找到 %s' % ip)
        log('      可能是: ①该 IP 不属于本平台 ②实例已删除 ③IP 已易主给别的账号')
        log('      下一步: whois / 反查 PTR / 确认该 IP 是否属于本平台')
        if not deep:
            log('              本地已有记录的话加 --deep 可全租户全区域实扫')
    log(line)


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description='按 IP 反查 OCI 租户')
    ap.add_argument('--ip', required=False, help='要查的 IP')
    ap.add_argument('--config', help='配置文件路径')
    ap.add_argument('--tenants', help='租户凭据 json (_tenants.json)')
    ap.add_argument('--snapshot', help='实例快照 json (tenant_instances.json)')
    ap.add_argument('--nodes', help='面板节点 json (_all_nodes.json)')
    ap.add_argument('--worker-dump', dest='worker_dump', help='oci worker mysqldump 路径')
    ap.add_argument('--sdk-path', dest='sdk_path', help='oci python sdk 目录')
    ap.add_argument('--cf-token', dest='cf_token', help='Cloudflare API Token（可选）')
    ap.add_argument('--cf-zone', dest='cf_zone', help='Cloudflare Zone ID（可选）')
    ap.add_argument('--deep', action='store_true', help='全租户全订阅区域实扫（慢）')
    ap.add_argument('--offline', action='store_true', help='不实连，只用本地数据')
    ap.add_argument('--workers', type=int, default=8, help='实连并发数')
    ap.add_argument('--json', dest='json_out', help='把结果写成 json')
    args = ap.parse_args()

    if not args.ip or not valid_ip(args.ip):
        log('用法: python ip_tenant_lookup.py --ip <IPv4> [--offline|--deep] [--json out.json]')
        return 4
    ip = args.ip

    cfg = load_config(args)
    tenants = load_json(resolve_path(cfg.get('tenants'))) or []
    snapshot = load_json(resolve_path(cfg.get('snapshot'))) or []
    nodes = load_json(resolve_path(cfg.get('nodes'))) or []
    dump_path = resolve_path(cfg.get('worker_dump'))

    # 未配置守卫：一份数据都没有时，"未找到"是没有意义的说法，必须先说清楚
    if not (tenants or snapshot or nodes or (dump_path and os.path.exists(dump_path))):
        log('✘ 尚未配置任何数据源，无法查询。')
        log('')
        log('这个技能靠四层本地数据 + OCI 实连定论，必须先指向你自己的数据：')
        log('  1) 复制模板: cp assets/config.example.json assets/config.json')
        log('  2) 编辑 config.json，填下面任意几项（填几层就查几层，全空等于没配）:')
        log('       tenants     OCI 租户凭据清单 _tenants.json（实连定论必需）')
        log('       snapshot    实例快照 tenant_instances.json（最快，但会过期）')
        log('       nodes       面板节点 _all_nodes.json（查是否已接入面板）')
        log('       worker_dump oci-worker mysqldump .sql（历史归属）')
        log('       sdk_path    oci python sdk 目录（未 pip install oci 时指定）')
        log('  3) 也可以完全不建配置文件，直接用命令行传:')
        log('       python ip_tenant_lookup.py --ip <IP> --snapshot /path/to/tenant_instances.json')
        log('')
        log('不知道这些文件长什么样？看 references/architecture.md 里的数据结构说明。')
        return 4

    if not tenants:
        log('[warn] 没读到租户凭据清单，实连复核会跳过（检查 --tenants 或 assets/config.json）')
        log('       注意：没有实连就只能给「仅本地记录」级别的结论，无法确认 IP 当前归属。')

    prefix_idx = build_prefix_index(snapshot)
    prefix_regions = prefix_idx.get(prefix_key(ip), [])

    snap_hits = match_snapshot(ip, snapshot)
    panel_hits = match_panel(ip, nodes)
    _, ip_map = parse_worker_dump(dump_path)
    worker_hits = ip_map.get(ip, [])

    cf_hits = None
    cf_token = (cfg.get('cf_token') or '').strip()
    cf_zone = (cfg.get('cf_zone') or '').strip()
    if cf_token and cf_zone:
        cf_hits = cf_lookup(ip, cf_token, cf_zone)

    live_hits, live_errs, skipped, coverage = [], [], [], None
    if not args.offline and tenants:
        oci = import_oci(cfg.get('sdk_path'))
        if not oci:
            log('[warn] 找不到 oci python sdk，跳过实连（用 --sdk-path 指定，或 pip install oci）')
        else:
            # 优先实连: 快照命中的租户 + 前缀区域对应的租户
            cand = {h['tenant'] for h in snap_hits}
            cand |= {h['username'] for h in worker_hits}
            if args.deep or not cand:
                targets = tenants
            else:
                targets = [t for t in tenants if t['username'] in cand] or tenants
            try:
                live_hits, live_errs, _, skipped, coverage = live_search(
                    oci, ip, targets, region_hint=prefix_regions,
                    deep=args.deep, max_workers=args.workers)
            except Exception:
                log('[warn] 实连异常:\n' + traceback.format_exc()[:800])

    print_report(ip, prefix_regions, snap_hits, panel_hits, worker_hits,
                 cf_hits, live_hits, live_errs, args.deep, skipped, coverage)

    if args.json_out:
        payload = {
            'ip': ip,
            'prefix_key': prefix_key(ip),
            'prefix_regions': prefix_regions,
            'is_private': is_private_ip(ip),
            'snapshot_hits': snap_hits,
            'panel_hits': panel_hits,
            'worker_hits': worker_hits,
            'cf_hits': cf_hits,
            'live_hits': live_hits,
            'live_errors': live_errs,
            'deep': args.deep,
            'offline': args.offline,
            'conclusion': (
                {'confidence': 'high', 'tenants': sorted({h['tenant'] for h in live_hits})}
                if live_hits else
                {'confidence': 'medium', 'tenants': sorted({h['tenant'] for h in snap_hits})}
                if snap_hits else
                {'confidence': 'none', 'tenants': []}
            ),
        }
        with open(args.json_out, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        log('→ %s' % args.json_out)

    if live_hits:
        return 0
    if snap_hits:
        return 2
    return 3


if __name__ == '__main__':
    sys.exit(main())
