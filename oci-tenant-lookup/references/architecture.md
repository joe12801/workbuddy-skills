# 架构与数据源

## 为什么要四层

单个 IP 反查租户，理论上只需要「拿所有租户凭证跑一遍 list_instances」。但实际环境里：

- 租户数 61 个，每个租户都要建 client、列 compartment、列实例、逐个查 VNIC → 全量一次约 2-3 分钟
- 凭证可能缺失/过期，全量扫会掺进大量失败
- 频繁全量扫容易触发 OCI 限流（429）

所以做成漏斗：前三层用本地数据把 61 个租户缩到 1-2 个，第四层只对候选租户实连。正常情况 5 秒出结果；只有本地完全没有记录时才 `--deep` 扫全场。

## 四个数据源

### 1. `_tenants.json` — 租户凭证清单

```json
{
  "username": "tenant-a",      // 内部标识（可能带中文后缀，如 alyciatuong10升级号）
  "tenant_name": "tenant-a",   // OCI 侧租户名
  "tenancy": "ocid1.tenancy.oc1..aaaa...",  // 根 compartment
  "user": "ocid1.user.oc1..aaaa...",
  "fp": "61:fb:45:67:...",              // API key 指纹
  "region": "ap-singapore-2",           // home region
  "key": ".../keys/xxx.pem",            // 本地私钥路径 ★ 必校验存在
  "frozen": "0", "restricted": "0"
}
```

`key` 是绝对路径，换机器/清临时目录就会失效，必须校验（脚本标 `MISSING_KEY`）。

### 2. `tenant_instances.json` — 实例快照

由 `enumerate_tenant_instances.py` 生成，结构：

```json
[{
  "username": "...", "home_region": "...", "regions": ["..."],
  "instances": [{
     "instance_id": "ocid1.instance...", "name": "oci-worker-A",
     "state": "RUNNING", "shape": "VM.Standard.A1.Flex",
     "region": "ap-singapore-2", "ad": "dkQt:AP-SINGAPORE-2-AD-1",
     "public_ips": ["203.0.113.10"], "private_ips": ["10.0.0.155"],
     "vnic_state": ["AVAILABLE"]
  }],
  "errors": []
}]
```

**这是快照，会过期。** 实例删了、IP 回收了，这里不会自动更新。所以它只能当"候选线索"。

### 3. `_all_nodes.json` — 面板节点表

从 sspanel `node` 表导出（`type=1 AND sort=14` 是 Trojan 节点）。关键字段：

- `node_ip` — 面板认为的机器 IP（**可能是脏数据**，见过写成 `"ec-256"` 的）
- `server` — 客户端连的域名，可能带 `;port=xxx#xxx` 后缀，取域名要切
- `custom_config` — JSON，端口优先序 `trojan_port` > `offset_port_user` > `offset_port_node`

命中这一层说明"已接入面板"；不命中说明"机器在，但没接面板"——这是很常见的状态，别当成异常。

### 4. `oci-worker-dump.sql` — worker 库备份

mysqldump 文本。两张表：

- `oci_user`：`('32位id', '用户名', ...)` → user_id 到 username 的映射
- `oci_create_task`：`created_instances` 字段是 JSON，里面有 `"publicIp"`

解析策略是逐行扫 `INSERT INTO`，用正则抠 32 位 hex id 和 `"publicIp":"x.x.x.x"`。**只做历史佐证**：dump 是某时刻备份，能证明"曾经属于"，不能证明"现在属于"。

## 前缀索引

`prefix_key()` 取 IP 前两段（`198.51`），从快照统计「前缀 → 区域集合」。

实际数据里同一前缀横跨多区域的不少：

| 前缀 | 区域 |
|---|---|
| `198.51` | ap-chuncheon-1, ap-hyderabad-1, ap-singapore-2, ap-tokyo-1 |
| `138.2` | ap-osaka-1, ap-singapore-1, ap-tokyo-1, us-ashburn-1 |
| `132.226` | ap-seoul-1, sa-saopaulo-1, us-phoenix-1 |
| `203.0` | sa-saopaulo-1, uk-london-1, us-ashburn-1 |

所以前缀**只用来决定"要不要顺手多查几个区域"，绝不能当结论**。

## 实连搜索的取舍

### deep=False（默认）

候选租户（快照/历史命中的）+ 各租户 home region + 前缀提示的区域（仅限该租户已订阅的）。

**为什么要先查订阅区域**：拿 home region 的凭证去打一个未订阅的区域，OCI 返回 `401 NotAuthenticated`。如果不过滤，报告里会冒出一堆假失败，让人误判成"查询出错所以没找到"。

实测 61 个租户全部只订阅 1 个区域（home region），所以 deep 和默认其实任务数一样（61 个租户×区域），区别只在默认会先按候选过滤租户。

### deep=True

所有租户 × 所有订阅区域。61 任务、约 140 台实例、10 秒左右出结果（并发 8）。

### 并发与限流

`--workers 8` 是实测稳定值。调到 16 以上偶发 429。脚本里 client 自带 `RetryStrategy`（4 次、最长 90 秒），429 会被自动重试掉，但那会拖慢整体。

## coverage 字段

```python
{
  'tenants': 61,           # 参与扫描的租户数
  'tenant_regions': 61,    # 任务数（租户×区域）
  'ok': 61,                # 成功
  'failed': 0,             # 失败（含权限/网络异常）
  'skipped_no_key': 0,     # 缺凭证跳过
  'instances_seen': 140,   # 实际遍历的实例总数
}
```

**这个字段是"未命中"结论的唯一支撑。** 没有它，"未找到"只是"我没查到"的同义词。

## 结论的置信度定义

| confidence | 触发条件 | 能否用于追责/决策 |
|---|---|---|
| `high` | OCI 实连命中 | 可以 |
| `medium` | 仅本地快照命中 | 只能当线索 |
| `low` | 仅 worker 历史命中 | 只能当线索 |
| `none` | 全未命中 | 需看 coverage 才能下"不在本平台"的结论 |
