# Cloudflare DNS 与面板数据库同步

## Cloudflare A 记录更新

换 IP 后必须更新域名 A 记录，否则域名还指向旧 IP。

```python
# 1) 查 zone 下的 A 记录（注意 zone_id ≠ 记录 id）
GET /client/v4/zones/{zone_id}/dns_records?name=<domain>&type=A
# 返回 result[0].id = 记录 ID，result[0].ttl, result[0].proxied

# 2) 更新（PUT，保留原 ttl/proxied）
PUT /client/v4/zones/{zone_id}/dns_records/{record_id}
body = {"type":"A","name":<domain>,"content":<new_ip>,
        "ttl":<原ttl>,"proxied":<原proxied>}
header = {"Authorization": "Bearer <token>"}
```

**要点**：
- `zone_id` 是域名的 Zone ID；A 记录有自己的 `id`。别搞混（曾把记录 ID 当 zone ID）。
- 更新时保留原 `ttl` 和 `proxied`，避免把 DNS-only 误改成代理模式或改掉 TTL。
- 频繁切换建议用低 TTL（如 1），加快全球生效。
- 本机 DNS 缓存可能滞后：验证连通性时用**新 IP 直连**，不要只信 `nslookup`/域名解析。
- 请求要绕过代理环境变量（探测节点若开了代理，curl/urllib 会走海外出口导致结果异常）。

## 面板数据库 node 表同步

节点面板（如 sql_panel）通常把节点的用户连接端口存在 `node.custom_config` 的 JSON 里。

**表结构关键字段**（`node` 表）：
| 字段 | 含义 |
|---|---|
| `id` | 节点 ID |
| `name` | 显示名 |
| `server` | 节点域名（用于定位记录） |
| `custom_config` | JSON，含 `offset_port_user`（用户端口）、`offset_port_node`（本地端口） |
| `node_ip` | 节点 IP |
| `status` / `online` / `gfw_block` | 状态 |

**同步逻辑**（脚本 `sync_panel_db`）：
```python
cur.execute('SELECT id, custom_config FROM node WHERE server=%s', (node_server,))
j = json.loads(custom_config)
j['offset_port_user'] = str(new_port)          # 只改用户端口
cur.execute('UPDATE node SET custom_config=%s, node_ip=%s WHERE id=%s',
            (json.dumps(j,...), new_ip, nid))
conn.commit()
```

**要点**：
- 按 `server` 字段定位节点，而不是写死 id（脚本通用性）。
- `offset_port_node` 是节点本地代理端口（如 1234），**不要动**。
- DB 同步失败只告警、不阻断节点切换本身（切换以服务器为准）。
- 依赖 `pymysql`，装到探测节点 pylibs。
- 客户端若是"从面板订阅配置"模式，DB 更新后拉配置即可；写死端口的静态客户端仍需手动改。
