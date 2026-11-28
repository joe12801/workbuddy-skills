# 节点重装系统（替换启动卷）

当节点不是"被封"，而是**系统损坏 / 想恢复干净系统 / 想升级发行版内镜像**时，用 `scripts/oci_reinstall.py`。

## 与"换 IP/端口"的本质区别

| | 换 IP/端口（fleet_auto_swap） | 重装系统（oci_reinstall） |
|---|---|---|
| 改的是什么 | 公网 IP / nginx 端口 | 启动卷（系统盘） |
| 实例 OCID | 不变 | 不变 |
| 公网 IP | 变（EPHEMERAL 重分配） | **不变** |
| 需同步 CF DNS / 面板库 | 需要 | **不需要**（IP 没变） |
| 机器上配置/数据 | 保留 | **全部清空** |
| 中断时长 | 10-20 秒 | 1-3 分钟（停实例+换盘+开机） |

## OCI API 原理

```
compute.update_instance(instance_id,
    UpdateInstanceDetails(
        source_details=UpdateInstanceSourceViaImageDetails(
            image_id=目标镜像OCID,
            is_preserve_boot_volume_enabled=True   # 保留旧盘可回滚
        ),
        metadata={'ssh_authorized_keys': '...'}    # 可选，指定新SSH公钥
    )
)
```

这是 OCI 官方 **Replace Boot Volume** 功能：云平台自动停实例→换盘→开机，失败会自动回滚。

## 硬限制（踩坑点）

1. **只能 Linux**，Windows / Marketplace 镜像不支持
2. **只能同发行版**：Ubuntu→Ubuntu、CentOS→CentOS，不能跨发行版（Ubuntu→OracleLinux 会报错）
3. **架构必须匹配**：x86 实例不能刷 aarch64 镜像。脚本靠 shape 判断（`VM.Standard.A1/A2`=ARM），并按镜像名里的 `aarch64` 过滤
4. **需要 IAM 权限** `INSTANCE_BOOT_VOLUME_REPLACE`，没有会报权限错
5. **镜像版本**：脚本优先取同发行版+同版本号+最新日期的官方镜像（如 Ubuntu 20.04 → 最新的 20.04）

## SSH 登录坑（最重要）

- 面板备份里的 PEM 是 **OCI API 密钥**，不是实例 SSH 登录私钥
- 实例 `metadata.ssh_authorized_keys` 对应的私钥**不在备份里**（已用指纹比对确认）
- 官方镜像重装后：`root` 密码登录默认关闭，登录用户是 `ubuntu`/`opc`
- **两条解决路径（二选一或都用）**：
  1. `--ssh-key /path/id_rsa.pub`：写入 metadata，cloud-init 首次启动注入公钥 → 用自己的私钥登录
  2. `--root-password '你的密码'`（★推荐，无需私钥）：生成 shell 版 user_data（base64），首次启动由 cloud-init 执行：`echo 'root:密码' | chpasswd` + `passwd -u root` + 改 `PermitRootLogin yes`/`PasswordAuthentication yes` + 删 `/etc/ssh/sshd_config.d/*.conf`（cloud-init 会往这里写 `PasswordAuthentication no` 覆盖主配置）+ 重启 ssh
- OCI 传入 `metadata` 会**整体替换**原 metadata：脚本已先读原值再叠加，不会丢原 `ssh_authorized_keys`
- 没有任何凭据时：只能用 OCI 控制台 VNC 串口

## 用法

```bash
# 只读：看当前系统 + 可用官方镜像
python oci_reinstall.py --node jd44 --proxy http://127.0.0.1:50896 images

# 预览（默认，不改）
python oci_reinstall.py --node jd44 --proxy http://127.0.0.1:50896 dry-run

# 执行（必须 --yes；默认同发行版最新 x86 镜像、保留旧盘）
python oci_reinstall.py --node jd44 --proxy http://127.0.0.1:50896 execute --yes

# 指定镜像 + root 密码登录（推荐，无需私钥）
python oci_reinstall.py --node jd44 execute \
    --image-id ocid1.image.oc1.... --root-password '你的密码' --yes

# 指定镜像 + 新 SSH 公钥
python oci_reinstall.py --node jd44 execute \
    --image-id ocid1.image.oc1.... --ssh-key /path/id_rsa.pub --yes
```

### 跨小版本升级（如 Ubuntu 20.04 → 24.04）

`images` 子命令默认只列**同版本号**镜像（当前 20.04 就只列 20.04）。要升到 24.04 需自己查 OCID：

```bash
# 列出所有 Canonical Ubuntu 24.04 x86 官方镜像，取最新 OCID
c.list_images(compartment_id=..., operating_system='Canonical Ubuntu',
    lifecycle_state='AVAILABLE', sort_by='TIMECREATED', sort_order='DESC', limit=200)
# 过滤 operating_system_version == '24.04' 且 display_name 不含 aarch64
```

再用 `execute --image-id <该OCID> --root-password '...' --yes`。脚本的校验只比对发行版首词（Canonical==Canonical）和架构，允许跨小版本。

### ★已知坑：卡在 STOPPING

替换请求提交后实例可能**长时间卡在 `STOPPING`**（OCI 官方 bug，社区普遍反馈）。应对：
- 请求一旦提交就**不可逆**，切勿重复执行（会叠加改动）
- 用只读轮询监控 `get_instance().lifecycle_state`，不要干等脚本里的 wait 超时
- 最终会进入 `STOPPED → 附加新盘 → RUNNING`；若转 `FAULT/TERMINATED` 去控制台看自动回滚
- 本次 jd44 实测：提交后卡 STOPPING 超 4 分钟仍属正常范围

节点标识支持 label / fqdn / IP / 面板 id。`--all` 对全部有凭证的节点操作（高危，先 dry-run）。

## 执行后必做

重装后系统是干净的，节点**不会自动恢复服务**。需要重新：
1. SSH 登录（用 `--ssh-key` 指定过的私钥，或 VNC 串口）
2. 装 nginx + 配监听端口（与面板 `offset_port_user` 一致）
3. 装证书（见 `cert-renew-cronfix` SKILL）
4. 配代理服务
5. 从国内探测验证端口可达

## 回滚

默认保留旧启动卷。出问题去 OCI 控制台 → 实例 → More Actions → Replace Boot Volume → 选保留的旧盘。或再跑一次脚本用 `--image-id` 指定旧盘 OCID（需改用 `UpdateInstanceSourceViaBootVolumeDetails`，当前脚本走的是 image 路径）。
