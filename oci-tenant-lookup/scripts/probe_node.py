#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""节点可用性探活：TLS 握手 → 证书 → Trojan 隧道 204。

为什么不用裸 TCP：如果走 SOCKS/本地代理，对已关闭端口也会回"连接成功"（假阳性）；
即使直连，TCP 三次握手成功也不代表 TLS 能协商、更不代表 Trojan 能出网。
所以最低标准是**拿到 ServerHello 并完成 Trojan 隧道拿到 204**。

用法:
    python probe_node.py --ip 203.0.113.10 --port 10063 --sni node1.example.com
    python probe_node.py --ip 1.2.3.4 --port 443 --sni x.com --socks 127.0.0.1:10808
    python probe_node.py --ip 1.2.3.4 --port 443 --sni x.com --uuid <trojan-uuid>

退出码: 0 可用(204) / 1 TLS 不通 / 2 TLS 通但隧道不通 / 3 参数错误
"""
import argparse
import datetime
import hashlib
import socket
import ssl
import sys
import tempfile
import os

DEFAULT_TEST_HOST = 'www.gstatic.com'


def tcp_connect(ip, port, timeout=10, socks=None):
    if socks:
        host, _, sport = socks.partition(':')
        return _socks5(host, int(sport or 1080), ip, port, timeout)
    return socket.create_connection((ip, port), timeout=timeout)


def _socks5(phost, pport, host, port, timeout):
    """最小 SOCKS5 客户端（无认证），只为了探测时能走本地代理。"""
    import struct
    s = socket.create_connection((phost, pport), timeout=timeout)
    s.settimeout(timeout)
    s.sendall(b'\x05\x01\x00')
    if s.recv(2) != b'\x05\x00':
        s.close()
        raise OSError('socks auth method rejected')
    hb = host.encode()
    s.sendall(b'\x05\x01\x00\x03' + bytes([len(hb)]) + hb + struct.pack('>H', port))
    rep = s.recv(4)
    if len(rep) < 4 or rep[1] != 0:
        s.close()
        raise OSError('socks connect failed code=%s' % (rep[1] if len(rep) > 1 else None))
    atyp = rep[3]
    if atyp == 1:
        s.recv(6)
    elif atyp == 3:
        n = s.recv(1)[0]
        s.recv(n + 2)
    elif atyp == 4:
        s.recv(18)
    s.settimeout(None)
    return s


def decode_cert(der):
    pem = ssl.DER_cert_to_PEM_cert(der)
    fd, path = tempfile.mkstemp(suffix='.pem')
    try:
        with os.fdopen(fd, 'w') as fh:
            fh.write(pem)
        return ssl._ssl._test_decode_cert(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def probe(ip, port, sni, uuid=None, socks=None, timeout=12):
    out = {'ip': ip, 'port': port, 'sni': sni, 'tls': False, 'cn': None,
           'exp': None, 'days': None, 'tunnel': None, 'err': None}
    try:
        raw = tcp_connect(ip, port, timeout=timeout, socks=socks)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        s = ctx.wrap_socket(raw, server_hostname=sni)
        out['tls'] = True
        der = s.getpeercert(binary_form=True)
        info = decode_cert(der)
        subj = dict(x[0] for x in info.get('subject', ()))
        out['cn'] = subj.get('commonName')
        out['exp'] = info.get('notAfter')
        if info.get('notAfter'):
            dt = datetime.datetime.strptime(info['notAfter'], '%b %d %H:%M:%S %Y %Z')
            out['days'] = (dt - datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)).days
    except Exception as e:
        out['err'] = 'TLS: %s %s' % (type(e).__name__, str(e)[:80])
        return out

    if not uuid:
        out['tunnel'] = '(跳过：未给 --uuid)'
        try:
            s.close()
        except Exception:
            pass
        return out

    try:
        h = DEFAULT_TEST_HOST
        req = (hashlib.sha224(uuid.encode()).hexdigest().encode() + b'\r\n'
               + b'\x01\x03' + bytes([len(h)]) + h.encode() + (80).to_bytes(2, 'big'))
        s.sendall(req)
        s.sendall(('GET /generate_204 HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n' % h).encode())
        d = b''
        s.settimeout(10)
        while len(d) < 512:
            try:
                b = s.recv(512)
            except socket.timeout:
                break
            if not b:
                break
            d += b
        out['tunnel'] = d.split(b'\r\n')[0].decode('utf8', 'replace') or '(空)'
    except Exception as e:
        out['tunnel'] = 'ERR %s %s' % (type(e).__name__, str(e)[:60])
    finally:
        try:
            s.close()
        except Exception:
            pass
    return out


def main():
    ap = argparse.ArgumentParser(description='节点 TLS + Trojan 隧道探活')
    ap.add_argument('--ip', required=True)
    ap.add_argument('--port', type=int, default=443)
    ap.add_argument('--sni', required=True, help='TLS SNI / 证书域名')
    ap.add_argument('--uuid', help='Trojan 用户 uuid；给了才会测隧道')
    ap.add_argument('--socks', help='走代理，形如 127.0.0.1:10808')
    ap.add_argument('--timeout', type=int, default=12)
    args = ap.parse_args()

    r = probe(args.ip, args.port, args.sni, args.uuid, args.socks, args.timeout)
    if not r['tls']:
        print('✘ TLS 不通: %s' % r['err'])
        print('  说明: 端口没监听 / 防火墙拦了 / 证书服务挂了。别当成"IP 归属错了"。')
        return 1

    print('✔ TLS 握手成功  证书 CN=%s  到期=%s (%s 天)' % (r['cn'], r['exp'], r['days']))
    if r['cn'] and r['cn'] != args.sni:
        print('  ! 证书 CN 与 SNI 不一致，客户端可能校验失败')
    if r['days'] is not None and r['days'] < 0:
        print('  ✘ 证书已过期')
    elif r['days'] is not None and r['days'] < 20:
        print('  ! 证书仅剩 %d 天，尽快续期' % r['days'])

    if not args.uuid:
        print('· 未提供 --uuid，隧道未测（只能说明 TLS 活着，不能说明能出网）')
        return 0

    print('· 隧道: %s' % r['tunnel'])
    if r['tunnel'] and '204' in str(r['tunnel']):
        print('✔ 节点可用（Trojan 隧道拿到 204）')
        return 0
    print('✘ TLS 通但隧道不通：uuid 错 / 面板用户不在线 / 后端 XrayR 没注册上 / 出口被封')
    return 2


if __name__ == '__main__':
    sys.exit(main())
