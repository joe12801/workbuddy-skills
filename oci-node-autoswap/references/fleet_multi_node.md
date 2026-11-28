# 全量多节点调度（fleet 版）部署参考

当不止一个节点、需要用一台国内探测节点统一管理几十上百个节点时，用 `scripts/fleet_auto_swap.py`，而不是单节点版 `node_auto_swap.py`。

## 适用场景

- 面板里有 N 个节点（本次生产 133 个），都要定时探测、被封自动切换
- 希望一台国内探测节点（飞牛 NAS / 国内云主机）统一调度
- 节点分两类：**有 OCI 凭证**（整机被封可换 IP）+ **无凭证**（SSH 可达换端口，否则标注人工）

## 配置文件结构（fleet_config.json）

顶层是**一个对象**，选项 + `nodes` 数组：

```json
{
  "fail_threshold": 3,
  "max_actions_per_run": 6,
  "max_ip_swaps": 5,
  "port_start": 10030,
  "port_end": 65535,
  "probe_timeout": 5,
  "probe_workers": 20,
  "ssh_timeout": 8,
  "oci_proxy": null,
  "cf_token": "YOUR_CF_TOKEN",
  "cf_zone": "YOUR_CF_ZONE_ID",
  "database": {"enabled": true, "host": "...", "port": 3306,
               "user": "...", "password": "...", "database": "..."},
  "nodes": [
    {
      "id": 15, "label": "jd8", "server": "jd8.example.com",
      "fqdn": "jd8.example.com", "ip": "1.2.3.4", "port": 10052,
      "can_ip": true,
      "oci": {"user": "ocid1.user...", "tenancy": "ocid1.tenancy...",
              "fingerprint": "...", "region": "ap-xxx-1",
              "key_file": "/abs/path/keys/xxx.pem",
              "compartment_id": "ocid1.compartment...",
              "instance_id": "ocid1.instance..."},
      "cf": {"zone_id": "...", "record_id": "...", "name": "jd8.example.com"},
      "ssh": {"host": "1.2.3.4", "port": 22, "user": "root", "password": "..."}
    }
  ]
}
```

构建方式见源码包 `build_fleet_config.py`：从面板库导出的节点 + OCI 任务清单 CSV + `oci_user` 表 + PEM 密钥目录自动生成，`can_ip` 由凭证是否齐全决定。

## 部署

1. 把 `fleet_auto_swap.py`、`fleet_config.json`、`keys/*.pem` 传到探测节点同一目录
2. `pylibs` 软链到已装依赖的目录（或 `pip --target` 装 oci/paramiko/pymysql）
3. 装 cron（每 5 分钟）：
   ```bash
   */5 * * * * cd <workdir> && PYTHONPATH=<workdir>/pylibs /usr/bin/python3 <workdir>/fleet_auto_swap.py run >> <workdir>/logs/cron.log 2>&1
   ```
4. **注意**：若节点此前由单节点版 cron 管理，先停掉旧 cron，避免两套系统重复切换冲突

## 命令

| 命令 | 作用 |
|---|---|
| `check` | 只并发探测全部节点，输出通/不通数量与清单，不改任何东西 |
| `run` | cron 用：探测 → 阈值判定 → 切换（带文件锁防重入） |
| `status` | 打印每个节点 IP/端口/状态/失败计数 |
| `report` | 生成 `reports/latest.md` |
| `reset <label>` | 人工修好后清除失败计数/冷却/异常标记 |
| `force <label>` | 忽略阈值，强制该节点走一次切换 |

## 异常跳过与冷却（关键设计）

生产教训：**不能让少数反复失败的节点霸占每轮的切换名额**，否则其余节点永远轮不到。

- **单节点异常隔离**：`try/except` 包裹每个节点的 `handle_node`，任何异常只跳过该节点，不中断整轮
- **失败冷却**（`COOLDOWN_ROUNDS`）：
  - `blocked`（新 IP 仍不通）/ `error`（换 IP 出错）→ 冷却 3 轮（约 15 分钟）
  - `manual`（无凭证 / 连续 5 次换 IP 都不通）→ 长期跳过（999 轮），直到人工修复或节点自行恢复
- **失败后 `fail_count` 清零**：避免一出冷却立刻又触发切换
- **排序优先折腾少的**：按 `consecutive_ip_swaps + skip_rounds` 升序，反复失败的排队尾
- **自动恢复**：节点恢复可达 → 清 `fail_count`/`cooldown`/`consecutive_ip_swaps`/`skip_rounds`/异常标记
- `state.json` 每节点含 `cooldown`、`skip_rounds` 字段；报告里有「冷却」「跳过次数」列

## 初次接入已有节点（重要）

`fleet_config.json` 的初始 IP/端口若用的是旧导出数据，与节点实际不符，会导致误判被封。务必：

1. 用 `backfill_fleet_ips.py` 从**面板库当前值**回填 IP/端口
2. 对已知"库端口过时"的节点（nginx 实际监听端口与库不同），用 SSH 读 `nginx.conf` 校准 `real_port`；脚本本身也有校准逻辑（SSH 通时读真实端口，真通就只校准不换）
3. 同名 `label` 的多条 node 记录会共用一个 state（指向同一实例，可接受）

## 关于 GitHub Actions runner

- **托管 runner（境外）无用且有害**：判定"国内是否被封"必须从国内 IP 探测，境外 runner 测出来全是通
- **self-hosted runner 装在国内节点**：有 Web 日志/告警价值，但要把 OCI 私钥、CF token、DB 密码、SSH 密码塞进 GitHub Secrets，多一层依赖；非必需。想要轻量告警可让脚本推 Telegram/企业微信
