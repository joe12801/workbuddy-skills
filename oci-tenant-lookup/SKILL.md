---
name: oci-tenant-lookup
description: "按 IP 反查 Oracle Cloud(OCI) 里的 IP 属于哪个租户/实例，四层取证（本地实例快照 → 面板节点表 → worker 历史 dump → OCI API 实连复核），输出结论并标注置信度。当需要\"这个 IP 是哪个租户的/谁的机器/哪台实例\"、怀疑 IP 被回收易主、要把节点 IP 溯源到租户账号、批量核账各租户实例与面板节点是否对得上、或验证某个 IP 是否还在自己管下时使用。核心做法：先用前缀和本地快照把范围缩到 1-2 个租户，再拿该租户自己的 OCI API 凭证实连 list_instances 逐台比对 VNIC 公/私网 IP，命中即铁证；未命中时用 --deep 全量扫并报告覆盖度（租户数/实例数/失败数），绝不把\"没查到\"说成\"不存在\"。触发词: IP 查租户、这个 IP 是谁的、反查租户、IP 归属、找 IP 对应哪个租户、IP 对应哪个实例、IP 是不是被封了易主、节点 IP 溯源、批量核对 IP 归属、查某台机器属于哪个账号。"
description_zh: 按 IP 反查 Oracle Cloud(OCI) 的租户与实例归属。
description_en: Reverse-lookup which Oracle Cloud (OCI) tenancy and instance a given IPv4 belongs to, using four layers of evidence (local instance snapshot, panel node table, worker history dump, and live OCI API calls comparing VNIC public/private IPs) and reporting a confidence level. Use when asked whose machine an IP is, which tenancy or instance an IP maps to, when an IP may have been reclaimed and reassigned, when tracing node IPs back to tenancy accounts, or when batch-reconciling instance inventories against a panel node table. Never reports not-found without coverage stats, and never treats not-live-confirmed as confirmed.
display_name: OCI 租户反查（IP → 租户/实例）
display_name_en: OCI Tenant Lookup (IP to Tenancy)
license: MIT
metadata:
  version: 1.0.0
  author: joe12801
---

# OCI Tenant Lookup - 按 IP 反查租户

## 用途

给一个 IPv4，回答三个问题：**属于哪个租户、哪台实例、现在还在不在**。

关键点：这不是 whois 查询。whois 只能告诉你 IP 属于 Oracle 的哪个网段，**同一网段下有几十上百个租户**，必须拿每个租户自己的 OCI 凭证进去 `list_instances` + 比对 VNIC IP 才能定论。本技能就是把这件事做成一条命令。

## 快速开始（首次使用必读）

技能本身不含任何数据，**必须指向你自己的四层数据**。一份都不配时脚本会直接报错退出，而不是返回一个假的"未找到"。

```bash
cd ~/.workbuddy/skills/oci-tenant-lookup    # 或你安装到的位置

# 1) 生成配置
cp assets/config.example.json assets/config.json

# 2) 编辑 config.json，填你手上有的那几层（填几层查几层）
#    tenants      OCI 租户凭据清单 _tenants.json   ← 实连定论必需，没有它只能给"仅本地"结论
#    snapshot     实例快照 tenant_instances.json   ← 最快，但会过期
#    nodes        面板节点 _all_nodes.json         ← 查是否已接入面板
#    worker_dump  oci-worker mysqldump .sql        ← 历史归属
#    sdk_path     oci python sdk 目录              ← 没 pip install oci 时指定

# 3) 查
python scripts/ip_tenant_lookup.py --ip 203.0.113.10
```

不想建配置文件也行，直接传命令行参数：

```bash
python scripts/ip_tenant_lookup.py --ip 203.0.113.10 --snapshot /path/to/tenant_instances.json
python scripts/ip_tenant_lookup.py --ip 203.0.113.10 --tenants /path/to/_tenants.json   # 实连
```

**依赖**：Python 3.8+，实连需要 `pip install oci`（或用 `--sdk-path` 指向 SDK 目录）。

**数据结构不清楚？** 见 [references/architecture.md](references/architecture.md)，里面有每一层文件的字段说明与最小样例。

## 何时使用

- 「203.0.113.10 的租户是哪一个」「这个 IP 是谁的机器」
- 节点 IP 要溯源到租户账号（做账、追责、清理闲置）
- 怀疑某 IP 已被回收易主（机器还在面板里，但 IP 事实上已给别人）
- 批量核对「各租户实例清单」与「面板 node 表」是否对得上
- 判断某个 IP 是否还在自己管下（决定要不要换 IP / 删节点）

**不适用**：查某个域名解析到哪（用 dig）；查机场节点是否可用（用 TLS/Trojan 探活）；查 IP 地理位置。

## 铁律

每条后面都是真实踩过的坑。

1. **绝不能只用本地快照下结论。** `tenant_instances.json` 是某时刻的枚举结果，实例会被删、IP 会被回收再分配给别的号。快照命中只能说「曾经是」，必须实连复核。
   - 坑：jd177（原 IP 已易主给 `app.kairaliartscentre.com`）在旧快照里还赫然写着某个租户，直接照抄就错。

2. **未命中时必须报告覆盖度。** 扫了 61 个租户、看了 140 台实例、0 个失败，才能说「不在本平台」；如果有一半租户凭证坏了，只能说「已覆盖部分没找到」。脚本已内置 `coverage` 输出，别绕过它。
   - 坑：早期脚本遇到凭证缺失直接 `continue`，结果「查无此 IP」其实是因为 30 个租户根本没查。

3. **查询失败 ≠ 没有。** OCI 的 `NotAuthorizedOrNotFound` / 401 / 429 都要单独统计并显示，不能吞掉。
   - 坑：拿 home region 的凭证去打未订阅的区域会返回 `401 NotAuthenticated`，一度让报告里冒出 3 条假错误 —— 现在先 `list_region_subscriptions` 拿到真实订阅区域，未订阅的直接标为「已跳过」而不是「失败」。

4. **私网 IP 会重复，必须配合区域/公网一起看。** `10.0.0.155` 在每个租户、每个 VCN 里都可能有。脚本检测到 RFC1918 地址会打警告并保留多条命中。
   - 坑：只按私网 IP 匹配，一次命中 8 个租户，无法定论。

5. **凭证路径必须逐个校验存在性。** 报警对象里 `key` 是本地 pem 路径，换机器/清理临时目录后路径就废了。缺失要显式标 `MISSING_KEY`，不能静默跳过。
   - 坑：`oci-worker-backup-8/keys/*.pem` 被移走后，一整批租户静默变成"查不到"。

6. **前缀推断只用于缩小范围，不能当结论。** 同一个 /16 在 OCI 里横跨多个区域是常态（一个 /16 同时出现在 ap-chuncheon-1 / ap-hyderabad-1 / ap-singapore-2 / ap-tokyo-1 都很正常）。

## 四层取证模型

```
[0] 前缀推断    <prefix>.* → 可能在这些区域  (只缩范围)
      ↓
[1] 本地快照    tenant_instances.json 里有谁  → 候选租户  (可能过期)
      ↓
[2] 面板节点表  _all_nodes.json 的 node_ip   → 是否已接入面板
      ↓
[3] worker 库   oci-worker-dump.sql 的创建任务 → 历史归属  (只证明曾经)
      ↓
[4] OCI 实连    ★ 候选租户 × 已订阅区域，list_instances + VNIC 比对
                命中 = 铁证；未命中 = 报告覆盖度后再说"没找到"
```

第 4 层才是有法律效力的那一层。前三层的作用是**把 61 个租户缩到 1-2 个**，让查询从「扫全场 3 分钟」变成「扫 1 个租户 5 秒」。

## 快速开始

```bash
# 1) 一次性配置（把示例配置里的路径改成自己的）
cp assets/config.example.json assets/config.json

# 2) 查 IP
python scripts/ip_tenant_lookup.py --ip 203.0.113.10

# 3) 只查本地、不联网（离线也能用，快但只是参考）
python scripts/ip_tenant_lookup.py --ip 203.0.113.10 --offline

# 4) 本地完全没记录时，全租户全区域实扫
python scripts/ip_tenant_lookup.py --ip 203.0.113.40 --deep

# 5) 要机器可读结果（含 confidence）
python scripts/ip_tenant_lookup.py --ip 203.0.113.10 --json out.json
```

退出码：`0` 实连确认 / `2` 仅本地命中 / `3` 未找到 / `4` 参数错误。**给自动化用就判这个，不要解析文本。**

## 输出长什么样

```
[1] 本地快照 (tenant_instances.json)
    命中: 租户=tenant-a | 区域=ap-singapore-2 | 实例=oci-worker-A | RUNNING | 公网=203.0.113.10

[2] 面板节点表 (_all_nodes.json)
    未命中（说明这台机器没接入面板，或面板里 node_ip 是脏数据）

[3] worker 历史库 (oci-worker-dump.sql)
    未命中

[4] OCI 实连复核 (各租户 home region + 命中区域)
    覆盖: 1 个租户 / 1 个租户x区域 | 成功 1, 失败 0, 缺凭证跳过 0 | 实际看过 2 台实例
    ✔ 命中: 租户=tenant-a | 区域=ap-singapore-2 | 实例=oci-worker-A | RUNNING | VM.Standard.A1.Flex | 私网=10.0.0.155

结论: 203.0.113.10 属于租户 tenant-a  (实连确认，置信度高)
```

## 结论的四种形态（要如实转述，不要拔高）

| 形态 | 含义 | 该怎么说 |
|---|---|---|
| 实连命中 | 铁证 | 「属于租户 X」，可以直接报 |
| 仅快照命中 | 可能已易主 | 「本地记录指向 X，建议实连确认」 |
| 仅 worker 历史命中 | 曾经属于，现不在任何在管实例 | 「历史上是 X 开的，现在这台已不在册」 |
| 全未命中 + 覆盖完整 | 不在本平台 | 「已扫 61 租户/140 实例/0 失败，确不在本平台」 |
| 全未命中 + 有失败 | 存疑 | 「已覆盖部分没找到，但 N 个租户查询失败，不能排除」 |

**绝对不要**把「仅快照命中」说成「就是 X 的」。

## 常见追问的处理

**「那它现在能用吗 / 接进面板了吗」** —— IP 归属不等于节点可用。查面板节点表命中情况 + 探活：
```bash
python scripts/probe_node.py --ip <IP> --port <端口> --sni <域名>
```
（`probe_node.py` 见本技能 scripts，做 TLS 握手 + Trojan 隧道 204 实测；**不要用裸 TCP 连**，见 references/pitfalls.md）

**「这个 IP 是不是被封了」** —— 归属查询回答不了这个。要按链路探活：TLS 握手 → 证书 → Trojan 隧道 → 目标 204，四步全过才算能用。

**「批量查一批 IP」** —— `--json` 输出后自己循环；或直接用 `scripts/batch_lookup.py --file ips.txt`。

## 依赖

- Python 3.8+
- `oci`（Oracle Cloud Python SDK）—— 可用 `pip install oci`，或把 SDK 目录挂到 `sdk_path`
- 仅用标准库做 HTTP（Cloudflare 反查无需 requests）

## 文件

```
scripts/ip_tenant_lookup.py   # 主脚本，四层取证
scripts/batch_lookup.py       # 批量查 IP 列表 → CSV
scripts/probe_node.py         # 顺带确认节点是否可用（TLS + Trojan 隧道）
assets/config.example.json    # 配置模板
references/architecture.md    # 数据源结构、字段含义、为什么这么设计
references/pitfalls.md        # 踩坑记录（401/429/私网重复/假阳性探活…）
```

## 相关技能

- `oci-node-autoswap` —— 查到租户后要换 IP/换端口/重装，用它
- `sspanel-purchase` —— 面板侧账号与订阅
