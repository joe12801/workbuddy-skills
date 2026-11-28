#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量按 IP 反查租户，输出 CSV。

用法:
    python batch_lookup.py --file ips.txt
    python batch_lookup.py --file ips.txt --deep --out result.csv
    echo "1.2.3.4" | python batch_lookup.py --stdin

每行一个 IP，# 开头为注释。内部串行调用 ip_tenant_lookup（实连部分自带并发），
批量时单 IP 走 deep 会很慢，谨慎。
"""
import argparse
import csv
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LOOKUP = os.path.join(HERE, 'ip_tenant_lookup.py')


def read_ips(args):
    ips = []
    if args.file:
        with open(args.file, encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith('#'):
                    ips.append(line)
    if args.stdin:
        for line in sys.stdin:
            line = line.strip()
            if line and not line.startswith('#'):
                ips.append(line)
    if args.ips:
        ips.extend(args.ips)
    # 去重保序
    seen, out = set(), []
    for ip in ips:
        if ip not in seen:
            seen.add(ip)
            out.append(ip)
    return out


def run_one(ip, extra):
    cmd = [sys.executable, LOOKUP, '--ip', ip] + extra
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding='utf-8', errors='replace')
    return proc.returncode, proc.stdout + proc.stderr


def parse_text(text):
    """从文本报告里抠出结论，用于 CSV。抠不到就留空，不要瞎猜。

    注意判断顺序：「未实连确认」里含有「实连确认」子串，必须先判否定形式。
    """
    info = {'conclusion': '', 'confidence': '', 'tenants': '',
            'region': '', 'instance': '', 'coverage': ''}
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('结论:'):
            info['conclusion'] = s[3:].strip()
            if '实连确认' in s and '未实连确认' not in s:
                info['confidence'] = 'high'
            elif '本地记录' in s:
                info['confidence'] = 'medium'
            elif '历史' in s:
                info['confidence'] = 'low'
            else:
                info['confidence'] = 'none'
        elif s.startswith('覆盖:'):
            info['coverage'] = s[3:].strip()
        elif s.startswith('✔ 命中:'):
            body = s[len('✔ 命中:'):].strip()
            for seg in body.split('|'):
                seg = seg.strip()
                if seg.startswith('租户='):
                    info['tenants'] = seg[3:].strip()
                elif seg.startswith('区域='):
                    info['region'] = seg[3:].strip()
                elif seg.startswith('实例='):
                    info['instance'] = seg[3:].strip()
        elif s.startswith('命中:') and not info['tenants']:
            # 离线/快照命中行： 命中: 租户=X | 区域=Y | 实例=Z | ...
            body = s[len('命中:'):].strip()
            for seg in body.split('|'):
                seg = seg.strip()
                if seg.startswith('租户='):
                    info['tenants'] = seg[3:].strip()
                elif seg.startswith('区域='):
                    info['region'] = seg[3:].strip()
                elif seg.startswith('实例='):
                    info['instance'] = seg[3:].strip()
    return info


def main():
    ap = argparse.ArgumentParser(description='批量按 IP 反查租户')
    ap.add_argument('--file', help='IP 列表文件，每行一个')
    ap.add_argument('--stdin', action='store_true', help='从标准输入读 IP')
    ap.add_argument('ips', nargs='*', help='直接给 IP')
    ap.add_argument('--deep', action='store_true', help='每个 IP 都全量实扫（慢）')
    ap.add_argument('--offline', action='store_true', help='不实连')
    ap.add_argument('--out', default='ip_tenant_result.csv', help='输出 CSV')
    ap.add_argument('--save-raw', help='把每个 IP 的完整报告也存下来（目录）')
    args = ap.parse_args()

    ips = read_ips(args)
    if not ips:
        print('没有输入 IP。用 --file / --stdin / 位置参数给 IP。')
        return 4

    extra = []
    if args.deep:
        extra.append('--deep')
    if args.offline:
        extra.append('--offline')

    if args.save_raw:
        os.makedirs(args.save_raw, exist_ok=True)

    rows = []
    for i, ip in enumerate(ips, 1):
        code, text = run_one(ip, extra)
        info = parse_text(text)
        info['ip'] = ip
        info['exit_code'] = code
        info['status'] = {0: '实连确认', 2: '仅本地', 3: '未找到', 4: '参数错误'}.get(code, '异常')
        rows.append(info)
        print('[%d/%d] %-16s %s' % (i, len(ips), ip, info['conclusion'] or info['status']), flush=True)
        if args.save_raw:
            base = ip.replace(':', '_').replace('/', '_')
            with open(os.path.join(args.save_raw, base + '.txt'), 'w', encoding='utf-8') as fh:
                fh.write(text)

    cols = ['ip', 'status', 'confidence', 'tenants', 'region', 'instance', 'conclusion', 'coverage', 'exit_code']
    with open(args.out, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)
    print('\n→ %s  共 %d 条' % (args.out, len(rows)))
    summary = {}
    for r in rows:
        summary[r['status']] = summary.get(r['status'], 0) + 1
    print('汇总: ' + ' | '.join('%s %d' % (k, v) for k, v in sorted(summary.items())))
    return 0


if __name__ == '__main__':
    sys.exit(main())
