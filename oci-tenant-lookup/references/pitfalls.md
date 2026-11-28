# 踩坑记录

每一条都是实际跑错过的，不是理论推演。

## 1. 拿 home region 凭证打未订阅区域 → 401 冒充"查询失败"

**现象**：查 `203.0.113.10`，报告里冒出 3 条错误：

```
- tenant-a @ ap-chuncheon-1 : list@6cmb6rya: 401 NotAuthenticated
- tenant-a @ ap-hyderabad-1 : list@6cmb6rya: 401 NotAuthenticated
- tenant-a @ ap-tokyo-1     : list@6cmb6rya: 401 NotAuthenticated
```

**原因**：前缀 `198.51` 在快照里出现在 4 个区域，脚本"聪明"地把这 4 个区域都拿去查，但该租户实际只订阅了 `ap-singapore-2`。

**修法**：先 `list_region_subscriptions` 拿真实订阅列表，未订阅的区域标为「已跳过」而不是「失败」。

```python
subs = subscriptions(oci, tenant)      # 真实订阅区域
wanted = set(subs)
for r in region_hint:
    if r not in wanted:
        not_subscribed.append(...)     # 不是错误
```

**教训**：OCI 的 401 有很多含义，"区域没订阅"和"凭证无效"都报 401。不区分就会把正常的跳过算成故障。

## 2. 凭证 pem 丢失被静默跳过 → 假"查不到"

**现象**：换机器后跑全量，"未找到"的 IP 数量暴涨。

**原因**：`_tenants.json` 里 `key` 是绝对路径（`oci-worker-backup-8/keys/xxx.pem`），备份目录被清理后 `paramiko`/`oci` 直接抛异常，而早期代码是 `continue` 掉了。

**修法**：建 client 前先 `os.path.exists(key)`，缺失的显式记 `MISSING_KEY` 并计入 coverage，报告里单独列一行。

**教训**：**"查不到"和"没查"必须能区分。** 任何 `except: continue` 都是在制造假结论。

## 3. 私网 IP 在多个租户重复

**现象**：查 `10.0.0.155`，一次命中 8 个租户。

**原因**：每个 VCN 都用 `10.0.0.0/16`，私网 IP 天然重复。

**修法**：检测 RFC1918 地址（`ipaddress.ip_address(ip).is_private`），打警告，保留多条命中并要求配合区域/公网 IP 定论。绝不因为"只命中一条"就报结论。

**教训**：私网 IP 不是唯一键。用户给私网 IP 时应该反问"哪个区域/哪台机"。

## 4. SOCKS 代理对关闭端口回"连接成功"

**现象**：探活脚本显示某节点"TCP 连接成功"，但实际完全不可用。

**原因**：本地 SOCKS5 代理（`127.0.0.1:10808`）对目标不可达时，也会先回 `0x05 0x00` 的连接成功，然后才在数据阶段断开。

**修法**：探活最低标准改成 **TLS 握手拿到 ServerHello**。裸 TCP 只做参考，不进结论。

```python
raw = tcp_connect(...)
s = ctx.wrap_socket(raw, server_hostname=sni)   # 到这里才算通
```

**教训**：所有"连通性"判断都要落到应用层协议，TCP 层不可信 —— 尤其经过代理时。

## 5. `CERT_NONE` 下 `getpeercert()` 返回空

**现象**：证书 CN 全是 `None`，无法判断证书对不对。

**原因**：`verify_mode = CERT_NONE` 时 `getpeercert()` 返回 `{}`（空字典），不是返回证书内容。

**修法**：用 `getpeercert(binary_form=True)` 拿 DER，再 `_test_decode_cert` 解码：

```python
der = s.getpeercert(binary_form=True)
info = ssl._ssl._test_decode_cert(pem_path)   # 需要落盘成 pem
```

**教训**：`getpeercert()` 有两种行为，取决于 verify_mode。要拿证书详情必须走 binary_form。

## 6. 面板 `node_ip` 是脏数据

**现象**：某个节点 id 的 `node_ip` 值是 `"ec-256"`。

**原因**：某次批量写库时把 keylength 参数写进了 IP 字段。

**修法**：脚本里 IP 校验用 `ipaddress.ip_address()`，非法值输出 `node_ip 非法: 'ec-256'` 而不是崩溃。发现脏数据要单独报，因为这说明面板数据本身有问题。

## 7. `未实连确认` 里含有 `实连确认` 子串

**现象**：离线模式的 CSV 里 `confidence` 全是 `high`。

**原因**：`if '实连确认' in text` 对 `"本地记录指向 X（未实连确认，可能已易主）"` 也返回 True。

**修法**：先判否定形式：

```python
if '实连确认' in s and '未实连确认' not in s:
    confidence = 'high'
```

**教训**：中文子串匹配没有词边界，否定义一定要先排除。同理还有「不可用」含「可用」、「未过期」含「过期」。

## 8. 实例状态 RUNNING 不代表对外可达

**现象**：`203.0.113.25` 在 OCI 里 `RUNNING`、VNIC `AVAILABLE`、安全列表放行 22，但 22 端口从任何路径都不通，ping 也丢 100%。

**诊断过程**：
1. 安全列表（Security List）入站规则正常：`22 from 0.0.0.0/0`、`all from 0.0.0.0/0`
2. `get_console_history` 返回 404 `NotAuthorizedOrNotFound`（拿不到串口日志）
3. **同一租户另一台机正常**（`145.241.204.206` SSH banner 正常）→ 排除租户级封禁/凭证问题
4. 用原启动卷重建实例 → 新实例在 PROVISIONING 阶段自行 TERMINATED → 判定启动卷损坏

**结论**：实例层面 RUNNING 只是控制面状态，数据面可能完全死掉（启动卷坏、内核 panic、initrd 坏）。判断节点可用性只能靠外部探活。

**教训**：`lifecycle_state == RUNNING` 与"这台机器能用"是两件事，中间隔着一整个数据面。排查要用「排除法 + 对照实验」：同租户另一台机做对照组，是最快的定位手段。

## 9. E2.1.Micro 单 AD 配额只有 1 核

**现象**：终止旧实例后立刻新建，报 `LimitExceeded: standard-e2-micro-core-count`。

**原因**：该租户在 AD-3 的 E2 微实例配额是 `avail 1, used 1, quota 1`（免费额度，每租户 1 核）。旧实例虽然 TERMINATED 但配额释放有延迟；AD-1/AD-2 的 `avail 0`，根本没额度。

**修法**：等配额释放（约 1-2 分钟）后再建；换 AD 前先用 `LimitsClient.get_resource_availability` 查该 AD 是否有额度。

```python
lim.get_resource_availability(service_name='compute',
    limit_name='standard-e2-micro-core-count',
    compartment_id=tenancy, availability_domain=ad)
```

**教训**：免费额度租户的配额是「每可用域」算的，换 AD 不等于有额度。删除实例后立刻重建会撞配额延迟。

## 10. 启动卷 47GB 重建时被拒

**现象**：`boot_volume_size_in_gbs=47` 报 `Requested volume size 47GB is not in the allowed range`。

**原因**：OCI 要求启动卷 **≥ 50GB**（`Boot volume should be greater than or equal to 50GB`）。原实例的 47GB 是历史遗留（老镜像默认值），新建时必须 ≥50。

**修法**：重建时用 50GB。注意这会改变卷大小，如果要保留原盘数据必须走 `InstanceSourceViaBootVolumeDetails`（挂原盘）而不是 `InstanceSourceViaImageDetails`。

**教训**：用原盘重建 vs 用镜像重建是两条路：
- 挂原盘：保留数据，但盘坏了照样起不来（本例就是盘坏了，挂上去还是 PROVISIONING 就死）
- 用镜像：干净系统，但数据全丢，且卷大小要满足当前限制

## 11. cloud-init 的 `user_data` 必须 base64

**现象**：`launch_instance` 报 `user_data must be base64 encoded`。

**修法**：`metadata={'user_data': base64.b64encode(script.encode()).decode()}`。

**教训**：SDK 不会帮你编码，文档里那句"base64-encoded"要当真。
