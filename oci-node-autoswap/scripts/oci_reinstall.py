#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
OCI 节点"重装系统"工具 —— 通过官方 API 替换启动卷（Replace Boot Volume）

原理：
    调用 OCI 原生 UpdateInstance(source_details=UpdateInstanceSourceViaImageDetails)
    让云平台自动停实例 → 用官方镜像创建新启动卷并替换 → 开机。
    实例 OCID、公网 IP、VNIC、安全组、DNS 记录全部保持不变，无需改面板/Cloudflare。

硬限制（OCI 官方）：
    1. 只支持 Linux；Windows / Marketplace 镜像不支持
    2. 新镜像必须与当前系统"同发行版"（Ubuntu→Ubuntu，不能 Ubuntu→OracleLinux）
    3. 需要 IAM 权限 INSTANCE_BOOT_VOLUME_REPLACE

重要警告：
    替换启动卷 = 重装系统，机器上的 nginx / 证书 / 代理配置 / 数据 会被清空。
    默认保留旧启动卷（is_preserve_boot_volume_enabled=True）以便回滚。
    官方镜像首次启动用 cloud-init，SSH 登录凭据取决于实例 metadata，和原密码不同。
    官方 Ubuntu 登录用户是 ubuntu，Oracle Linux 是 opc，root 密码登录默认关闭。
    ★ 建议用 --ssh-key 指定一把自己有私钥的公钥，否则重装后可能只能走 VNC 串口登录。

用法：
    # 1) 预览（默认，不改动）
    python oci_reinstall.py --node jd44 dry-run

    # 2) 查看某节点当前镜像 / 可用官方镜像
    python oci_reinstall.py --node jd44 images

    # 3) 真正执行（必须显式确认）
    python oci_reinstall.py --node jd44 execute --yes

    # 4) 指定镜像 OCID + 新 SSH 公钥精确替换
    python oci_reinstall.py --node jd44 execute --image-id ocid1.image.oc1.... \
        --ssh-key /path/to/id_rsa.pub --yes

配置来源：
    fleet_config.json 里的 nodes[].oci（user/tenancy/fingerprint/region/key_file/instance_id/compartment_id）
    PEM 密钥按 key_file 的文件名在下列目录查找：本地备份目录、--keys-dir、/vol1/1000/fleetswap/keys
"""
import os
import sys
import json
import time
import argparse
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# OCI SDK 目录：优先环境变量，其次技能内的 vendor 目录。不要写死本机路径，
# 换台机器就找不到了。
SDK = os.environ.get('OCI_SDK_PATH') or os.path.join(ROOT, 'vendor', 'oci_sdk')
if os.path.isdir(SDK):
    sys.path.insert(0, SDK)

import oci
from oci.core.models import (
    UpdateInstanceDetails,
    UpdateInstanceSourceViaImageDetails,
    UpdateInstanceSourceViaBootVolumeDetails,
)

FLEET_CFG = os.path.join(HERE, 'fleet_config.json')
BACKUP_KEYS = os.path.join(ROOT, 'oci-worker-backup-8', 'keys')
NAS_KEYS = '/vol1/1000/fleetswap/keys'

# 常见官方发行版的匹配关键字（operating_system 字段前缀）
OS_FAMILY = {
    'Canonical Ubuntu': 'Canonical Ubuntu',
    'Oracle Linux': 'Oracle Linux',
    'CentOS': 'CentOS',
    'Rocky Linux': 'Rocky Linux',
    'AlmaLinux': 'AlmaLinux',
    'Debian': 'Debian',
    'Fedora': 'Fedora',
    'Windows': 'Windows',
}


def log(msg):
    print('[%s] %s' % (time.strftime('%H:%M:%S'), msg))


def load_nodes(cfg_path=FLEET_CFG):
    if not os.path.isfile(cfg_path):
        raise SystemExit('配置文件不存在: %s' % cfg_path)
    data = json.load(open(cfg_path, encoding='utf-8'))
    return data['nodes'], data


def find_node(nodes, key):
    """按 label / fqdn / server / IP / 面板 id 匹配节点"""
    key = (key or '').strip().lower()
    for n in nodes:
        if str(n.get('label', '')).lower() == key:
            return n
    for n in nodes:
        if key in (str(n.get('fqdn', '')).lower(), str(n.get('server', '')).lower(),
                   str(n.get('ip', '')).lower(), str(n.get('name', '')).lower()):
            return n
    for n in nodes:
        if str(n.get('id')) == key:
            return n
    return None


def resolve_key(key_file, extra_dir=None):
    """把 key_file（可能是 NAS 路径）解析成本地可读 PEM 路径"""
    name = os.path.basename(key_file or '')
    if not name:
        raise SystemExit('节点未配置 key_file')
    candidates = []
    if key_file and os.path.isfile(key_file) and os.access(key_file, os.R_OK):
        candidates.append(key_file)
    if extra_dir:
        candidates.append(os.path.join(extra_dir, name))
    candidates.append(os.path.join(BACKUP_KEYS, name))
    candidates.append(os.path.join(HERE, 'keys', name))
    if os.path.isfile(os.path.join(NAS_KEYS, name)):
        candidates.append(os.path.join(NAS_KEYS, name))
    for p in candidates:
        if p and os.path.isfile(p):
            return p
    raise SystemExit('找不到 PEM 私钥 %s（尝试过: %s）' % (name, candidates))


def make_clients(node, proxy=None, key_dir=None):
    o = node.get('oci') or {}
    for k in ('user', 'tenancy', 'fingerprint', 'region'):
        if not o.get(k):
            raise SystemExit('节点 %s 缺少 OCI 凭证字段 %s' % (node.get('label'), k))
    if not o.get('instance_id'):
        raise SystemExit('节点 %s 缺少 instance_id' % node.get('label'))
    cfg = {
        'user': o['user'], 'tenancy': o['tenancy'],
        'fingerprint': o['fingerprint'],
        'key_file': resolve_key(o.get('key_file'), key_dir),
        'region': o['region'],
    }
    kw = {'timeout': 45}
    if proxy:
        kw['proxy'] = proxy
    compute = oci.core.ComputeClient(cfg, **kw)
    return compute, cfg


def current_image(compute, instance_id):
    inst = compute.get_instance(instance_id).data
    src = inst.source_details
    info = {
        'instance': inst,
        'source_type': getattr(src, 'source_type', None),
        'image_id': getattr(src, 'image_id', None),
        'boot_volume_id': getattr(src, 'boot_volume_id', None),
        'state': inst.lifecycle_state,
        'shape': inst.shape,
        'ad': inst.availability_domain,
        'compartment_id': inst.compartment_id,
    }
    if info['image_id']:
        try:
            img = compute.get_image(info['image_id']).data
            info['os'] = img.operating_system
            info['os_version'] = img.operating_system_version
            info['image_name'] = img.display_name
        except Exception as e:
            info['image_error'] = str(e)[:200]
    return info


def infer_arch(shape):
    """从实例形状推断 CPU 架构：ARM(A1/A2) -> aarch64，其余 -> x86_64"""
    s = (shape or '').upper()
    if '.A1.' in s or '.A2.' in s or s.startswith('VM.Standard.A'):
        return 'aarch64'
    return 'x86_64'


def is_arch_compatible(image_name, arch):
    """镜像名含 aarch64 即为 ARM 镜像，须与实例架构一致"""
    name = (image_name or '').lower()
    if 'aarch64' in name or 'arm64' in name:
        return arch == 'aarch64'
    return True


def list_official_images(compute, compartment_id, os_name, os_version=None,
                         limit=8, shape=None):
    """列出同发行版、同架构的官方镜像，按创建时间倒序（最新在前）"""
    arch = infer_arch(shape)
    base = (os_name or '').strip()
    # 归一到发行版家族，例如 Canonical Ubuntu 20.04 -> Canonical Ubuntu
    family = None
    for k, v in OS_FAMILY.items():
        if base.startswith(k):
            family = v
            break
    family = family or base

    resp = compute.list_images(
        compartment_id=compartment_id,
        operating_system=family,
        lifecycle_state='AVAILABLE',
        sort_by='TIMECREATED',
        sort_order='DESC',
        limit=200,
    )
    images = resp.data
    if os_version:
        # 优先精确版本，如 20.04
        ver = str(os_version).strip()
        exact = [i for i in images if str(i.operating_system_version).strip() == ver]
        if exact:
            images = exact
    # 架构必须匹配（x86 实例不能刷 ARM 镜像，反之亦然）
    images = [i for i in images if is_arch_compatible(i.display_name, arch)]
    out = []
    for i in images[:limit]:
        out.append({
            'id': i.id,
            'name': i.display_name,
            'os': i.operating_system,
            'version': i.operating_system_version,
            'time': str(getattr(i, 'time_created', '')),
        })
    return out


def wait_instance_state(compute, instance_id, target='RUNNING', timeout=900, interval=15):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            last = compute.get_instance(instance_id).data.lifecycle_state
            if last == target:
                return True, last
        except Exception as e:
            last = 'ERR:%s' % type(e).__name__
        log('  实例状态: %s（等待 %s）' % (last, target))
        time.sleep(interval)
    return False, last


def cmd_images(node, proxy, key_dir):
    compute, _ = make_clients(node, proxy, key_dir)
    label = node['label']
    try:
        info = current_image(compute, node['oci']['instance_id'])
        print('\n=== %s 当前系统 ===' % label)
        print('  实例: %s (%s) | 状态: %s | 形状: %s | AD: %s' % (
            node['oci'].get('instance_name'), node['oci']['instance_id'],
            info['state'], info['shape'], info['ad']))
        print('  镜像: %s (%s)' % (info.get('image_name'), info.get('image_id')))
        print('  系统: %s %s' % (info.get('os'), info.get('os_version')))
        if info.get('source_type') != 'image':
            print('  [警告] 当前实例非 image 来源，替换前请人工确认发行版')
        imgs = list_official_images(compute, info['compartment_id'],
                                    info.get('os') or '', info.get('os_version'),
                                    shape=info.get('shape'))
        print('\n=== 可替换的同发行版/同架构官方镜像（最新 %d 个，架构 %s）===' % (
            len(imgs), infer_arch(info.get('shape'))))
        for i, m in enumerate(imgs):
            print('  %d) %s | %s %s | %s' % (
                i + 1, m['name'], m['os'], m['version'], m['id'][:70] + '...'))
        if not imgs:
            print('  [错误] 未找到同发行版官方镜像，无法替换')
        return imgs
    finally:
        compute = None  # SDK 无 close()


def build_root_userdata(password):
    """生成 cloud-init user_data（shell 脚本）：设置 root 密码并开启密码登录。

    OCI 官方镜像默认禁用 root 密码登录，sshd_config.d 里的 cloud-init drop-in
    还会写 PasswordAuthentication no。这里：改主配置 + 删 drop-in + 重启 ssh。
    """
    return """#!/bin/bash
# OCI replace-boot-volume user_data: enable root password login
exec > /var/log/oci-root-init.log 2>&1
# 1) set root password and unlock account
echo 'root:{pw}' | chpasswd
passwd -u root 2>/dev/null || true
usermod -U root 2>/dev/null || true
# 2) allow root login + password auth in main config
SSHD=/etc/ssh/sshd_config
sed -i -E 's/^[[:space:]]*#?[[:space:]]*PermitRootLogin[[:space:]].*/PermitRootLogin yes/' "$SSHD"
sed -i -E 's/^[[:space:]]*#?[[:space:]]*PasswordAuthentication[[:space:]].*/PasswordAuthentication yes/' "$SSHD"
grep -qE '^[[:space:]]*PermitRootLogin' "$SSHD" || echo 'PermitRootLogin yes' >> "$SSHD"
grep -qE '^[[:space:]]*PasswordAuthentication' "$SSHD" || echo 'PasswordAuthentication yes' >> "$SSHD"
# 3) remove cloud-init drop-ins that force PasswordAuthentication no
rm -f /etc/ssh/sshd_config.d/*.conf 2>/dev/null || true
# 4) restart sshd (systemd first, then sysv)
systemctl restart ssh 2>/dev/null || systemctl restart sshd 2>/dev/null \\
  || /etc/init.d/ssh restart 2>/dev/null || service ssh restart 2>/dev/null || true
echo 'root password login setup done'
""".format(pw=password)


def do_replace(node, args, proxy, key_dir):
    label = node['label']
    compute, _ = make_clients(node, proxy, key_dir)
    inst_id = node['oci']['instance_id']

    info = current_image(compute, inst_id)
    print('\n=== %s 启动卷替换预览 ===' % label)
    print('  实例: %s (%s)' % (node['oci'].get('instance_name'), inst_id))
    print('  当前状态: %s | 当前系统: %s %s' % (
        info['state'], info.get('os'), info.get('os_version')))

    if info['source_type'] != 'image':
        raise SystemExit('  [中止] 当前实例来源不是镜像，无法自动判断发行版；请用 --image-id 指定')
    if not info.get('os'):
        raise SystemExit('  [中止] 无法读取当前系统发行版')
    if 'Windows' in (info.get('os') or ''):
        raise SystemExit('  [中止] OCI 启动卷替换不支持 Windows')

    if args.image_id:
        target_id = args.image_id
        print('  目标镜像(指定): %s' % target_id)
        # 校验指定镜像的发行版与架构
        try:
            ti = compute.get_image(target_id).data
            arch = infer_arch(info.get('shape'))
            ok_arch = is_arch_compatible(ti.display_name, arch)
            print('  指定镜像: %s | %s %s | 架构匹配: %s' % (
                ti.display_name, ti.operating_system, ti.operating_system_version,
                '是' if ok_arch else '否'))
            if not ok_arch:
                raise SystemExit('  [中止] 指定镜像架构与实例（%s）不符' % arch)
            if (ti.operating_system or '').split()[0] != (info.get('os') or '').split()[0]:
                raise SystemExit('  [中止] 指定镜像发行版 %s 与当前 %s 不一致' %
                                 (ti.operating_system, info.get('os')))
        except SystemExit:
            raise
        except Exception as e:
            log('  [警告] 无法校验指定镜像: %s' % str(e)[:120])
    else:
        imgs = list_official_images(compute, info['compartment_id'],
                                    info['os'], info['os_version'], limit=1,
                                    shape=info.get('shape'))
        if not imgs:
            raise SystemExit('  [中止] 未找到同发行版官方镜像')
        target_id = imgs[0]['id']
        print('  目标镜像(自动): %s | %s %s' % (
            imgs[0]['name'], imgs[0]['os'], imgs[0]['version']))

    print('  保留旧启动卷: %s' % ('是' if args.preserve else '否'))
    print('  操作: 云平台将停实例 → 替换启动卷 → 开机（OCID/公网IP不变）')

    if args.action == 'dry-run':
        print('\n[DRY-RUN] 未执行任何改动。要真正执行请加: execute --yes')
        return {'label': label, 'action': 'dry-run', 'target_image': target_id}

    if not args.yes:
        raise SystemExit('\n[中止] 需要显式确认：请加 --yes')

    # 安全检查：实例必须是 RUNNING 或 STOPPED
    if info['state'] not in ('RUNNING', 'STOPPED'):
        raise SystemExit('  [中止] 实例当前状态 %s，不适合替换（需 RUNNING/STOPPED）' % info['state'])

    # 构造 metadata：先保留原有（OCI 传入 metadata 会整体替换），再叠加新值
    metadata = {}
    try:
        cur = compute.get_instance(inst_id).data.metadata or {}
        metadata.update(cur)
    except Exception as e:
        log('  [警告] 读取原 metadata 失败: %s' % str(e)[:120])

    # 指定 root 密码：通过 user_data (base64) 在首次启动时设置密码+开启密码登录
    if getattr(args, 'root_password', None):
        import base64
        ud = build_root_userdata(args.root_password)
        metadata['user_data'] = base64.b64encode(ud.encode('utf-8')).decode('ascii')
        print('  root 密码登录: 已写入 user_data (base64, %d bytes)，首次启动由 cloud-init 执行' % len(ud))

    # 可选：指定新的 SSH 公钥，确保重装后能登录（原 metadata 里的公钥私钥不在我们手里）
    if getattr(args, 'ssh_key', None):
        try:
            pub = open(args.ssh_key, encoding='utf-8').read().strip()
            if not pub.startswith('ssh-'):
                raise SystemExit('  [中止] --ssh-key 文件不是有效的 SSH 公钥（应以 ssh- 开头）')
            metadata['ssh_authorized_keys'] = pub
            print('  新 SSH 公钥: %s (将写入实例 metadata)' % args.ssh_key)
        except SystemExit:
            raise
        except Exception as e:
            raise SystemExit('  [中止] 读取 --ssh-key 失败: %s' % e)
    if not metadata:
        metadata = None

    log('提交启动卷替换请求...')
    src = UpdateInstanceSourceViaImageDetails(
        image_id=target_id,
        is_preserve_boot_volume_enabled=bool(args.preserve),
    )
    kw = {'source_details': src}
    if metadata:
        kw['metadata'] = metadata
    details = UpdateInstanceDetails(**kw)
    compute.update_instance(inst_id, details)

    log('替换请求已提交，等待实例恢复 RUNNING（约 1-3 分钟）...')
    ok, state = wait_instance_state(compute, inst_id, 'RUNNING',
                                    timeout=args.timeout, interval=15)
    if not ok:
        log('[警告] 等待超时/实例未回到 RUNNING，当前状态: %s。请到 OCI 控制台检查（会自动回滚）' % state)
        return {'label': label, 'action': 'replace-submitted', 'target_image': target_id,
                'final_state': state, 'success': False}

    final = current_image(compute, inst_id)
    log('替换完成：实例 RUNNING，当前镜像 %s' % final.get('image_name'))
    return {'label': label, 'action': 'reinstalled', 'target_image': target_id,
            'final_image': final.get('image_name'), 'success': True,
            'ip': node.get('ip')}


def main():
    p = argparse.ArgumentParser(description='OCI 节点启动卷替换重装系统工具')
    p.add_argument('--node', help='节点标识（label/fqdn/IP/id），如 jd44')
    p.add_argument('--all', action='store_true', help='对全部有凭证的节点执行（高危，配合 dry-run）')
    p.add_argument('--config', default=FLEET_CFG, help='fleet_config.json 路径')
    p.add_argument('--proxy', default=os.environ.get('OCI_PROXY', ''),
                   help='OCI API 代理，如 http://127.0.0.1:50896；留空则直连')
    p.add_argument('--keys-dir', help='额外 PEM 密钥目录')
    p.add_argument('--image-id', help='指定目标镜像 OCID（默认自动选同发行版最新官方镜像）')
    p.add_argument('--ssh-key', help='新的 SSH 公钥文件路径（写入 metadata，确保重装后能登录）')
    p.add_argument('--root-password', help='重装后要设置的 root 密码（写入 user_data，cloud-init 首次启动时生效，开启密码登录）')
    p.add_argument('--no-preserve', action='store_true', help='不保留旧启动卷（默认保留以便回滚）')
    p.add_argument('--timeout', type=int, default=900, help='等待实例恢复的秒数（默认 900）')
    p.add_argument('action', nargs='?', default='dry-run',
                   choices=['dry-run', 'images', 'execute'], help='操作：dry-run(默认)/images/execute')
    p.add_argument('--yes', action='store_true', help='execute 的显式确认')
    args = p.parse_args()

    proxy = args.proxy or None
    nodes, _ = load_nodes(args.config)

    if args.all:
        targets = [n for n in nodes if (n.get('oci') or {}).get('instance_id')]
    else:
        if not args.node:
            raise SystemExit('请指定 --node 或 --all')
        n = find_node(nodes, args.node)
        if not n:
            raise SystemExit('未找到节点: %s' % args.node)
        targets = [n]

    if args.action == 'images':
        if len(targets) != 1:
            raise SystemExit('images 只能用于单个节点')
        cmd_images(targets[0], proxy, args.keys_dir)
        return

    args.preserve = not args.no_preserve
    results = []
    for n in targets:
        try:
            if n.get('label') == 'jd33' and args.action == 'execute' and not args.all:
                pass  # 允许显式指定
            r = do_replace(n, args, proxy, args.keys_dir)
            results.append(r)
        except SystemExit as e:
            log('%s 跳过: %s' % (n.get('label'), e))
            results.append({'label': n.get('label'), 'action': 'skipped', 'reason': str(e)})
        except Exception as e:
            log('%s 异常: %s: %s' % (n.get('label'), type(e).__name__, str(e)[:200]))
            results.append({'label': n.get('label'), 'action': 'error',
                            'reason': '%s: %s' % (type(e).__name__, str(e)[:200])})

    ts = time.strftime('%Y%m%d_%H%M%S')
    out = os.path.join(HERE, 'reinstall_result_%s.json' % ts)
    json.dump(results, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('\n结果已保存: %s' % out)
    for r in results:
        print('  %-8s %-18s %s' % (r.get('label'), r.get('action'), r.get('reason') or r.get('final_image') or ''))


if __name__ == '__main__':
    main()
