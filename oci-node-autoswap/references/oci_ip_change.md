# OCI 换公网 IP：原理、凭证与坑

## 换 IP 的唯一可行方式（已验证）

Oracle Cloud 的**临时公网 IP（EPHEMERAL）**可以这样换：

```python
det = oci.core.models.GetPublicIpByPrivateIpIdDetails(private_ip_id=PRIV)
old = vnet.get_public_ip_by_private_ip_id(det).data   # 拿到当前 public IP
vnet.delete_public_ip(public_ip_id=old.id)             # 删除旧 IP
d = oci.core.models.CreatePublicIpDetails(
    compartment_id=TEN,
    lifetime=oci.core.models.PublicIp.LIFETIME_EPHEMERAL,
    display_name=f'{NODE}-{timestamp}',
    private_ip_id=PRIV)                                # 关键：必须带 private_ip_id
new = vnet.create_public_ip(create_public_ip_details=d).data
```

**要点**：
- 新建 EPHEMERAL IP 时**必须**传 `private_ip_id`，否则报错。
- `stop`/`start` 实例**不会**换 IP，别用。
- 若当前是 `RESERVED`（预留）IP，不能自动换，必须先到面板改成临时 IP。脚本内已做拒绝判断。

## 配额坑

- `reserved-public-ip-count` 配额常为 0 → 无法创建 RESERVED IP，所以只能用 EPHEMERAL。
- EPHEMERAL IP 删除后可立即新建（可能拿到同一 IP，概率低；脚本换 IP 后会验证，新 IP 不通就再换）。

## 凭证从哪里来

面板备份 `oci-worker-backup*/oci-worker-dump.sql` 的 `oci_user` 表，每个账号一行，字段大致为：
- `user` = ocid1.user.oc1..
- `tenancy` = ocid1.tenancy.oc1..
- `fingerprint`
- `region`（如 ap-tokyo-1）
- `key_path` → 对应 `keys/<hash>.pem` 私钥文件

解析示例：
```python
import re, os
txt = open('oci-worker-dump.sql', encoding='utf-8').read()
for ln in re.findall(r'INSERT INTO `oci_user` \([^)]*\) VALUES \(([^;]*)\);', txt):
    v = re.findall(r"'([^']*)'|NULL", ln)
    if len(v) >= 12:
        user, tenancy, fp, region, key = v[8], v[7], v[9], v[10], v[11]
```

## region 必须匹配（大坑）

OCI SDK 的 identity endpoint **按 region 分区**。如果用固定的 `us-ashburn-1` 去连一个 `ap-tokyo-1` 的账号，会误报"密钥无效"。
- 正确做法：每个账号用它自己的 `region` 初始化 client。
- 曾因此误判"38 个账号密钥都失效"，实际全部有效。

## private_ip_id 怎么找

目标实例 VNIC 的 private IP OCID：
```python
compute = oci.core.ComputeClient(cfg)
vnic = compute.get_vnic(instance_vnic_id).data
print(vnic.private_ip)   # ocid1.privateip...
```
或在面板/OCI 控制台的实例网络详情页查看。

## SDK 版本

用 `oci==2.193.0`（与面板兼容性好）。注意：
- `VirtualNetworkClient` 没有 `close()` 方法，脚本里对 `close()` 做了 try/except 容错。
- 换 IP 是异步的，删除+新建后等几秒再 SSH（脚本内 `time.sleep`）。
