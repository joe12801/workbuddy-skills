# 给无源码的 Spring Boot JAR 注入 class（真正集成功能到 oci-panel）

## 什么时候用

官方 `OCIworker/OCIworker` 仓库**只有 install.sh + 预编译 JAR，不含源码**（README 明说"本仓库为安装与发布用途，不含应用源码"）。
当我们需要给面板增加功能（如重装系统）且要**真正出现在面板服务里**（而不是独立工具）时，
无法从官方编译，就走"反编译源码归档 → 单独编译新增 class → 注入回 JAR"这条路。

已实测成功：2026-11-26 给 168.110.13.25 的 oci-worker.jar 注入重装功能，接口 `/api/oci/reinstall/*` 正常生效。

## 前提确认（只读探查）

1. 目标是标准 Spring Boot fat jar：
   ```bash
   unzip -p oci-worker.jar META-INF/MANIFEST.MF
   # Start-Class: com.ociworker.OciWorkerApplication
   # Spring-Boot-Classes: BOOT-INF/classes/
   # Spring-Boot-Lib: BOOT-INF/lib/
   ```
2. 主类在根包（`com.ociworker`），新增的 `controller`/`service` 子包会被 `@SpringBootApplication` **自动组件扫描**——这是能只注入 class 就生效的关键。
3. 反编译源码归档在本仓库 `oci-src-analysis/repo`（351 个 java 文件，无 pom.xml，整体不可编译，但新增文件可单独编译）。

## 核心流程

### 1. 准备编译环境（服务器只有 JRE 没有 javac）

在服务器下载带 javac 的 JDK21（ Temurin aarch64，约 200MB），**不要覆盖运行时 JRE**：
```bash
# 下载
curl -fsSL -o /tmp/jdk.tar.gz \
  'https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.12.1%2B1/OpenJDK21U-jdk_aarch64_linux_hotspot_21.0.12.1_1.tar.gz'
sudo -S tar xzf /tmp/jdk.tar.gz -C /opt/jdk21-build
/opt/jdk21-build/jdk-21.0.12.1+1/bin/javac -version   # 验证
```
坑：`/opt` 属主 root，普通用户建目录要先 `sudo mkdir` + `sudo chown`；tar 解压也要 sudo。

### 2. 从 JAR 提取真实 class 作为 classpath

**必须用真实 JAR 里的 class 做 classpath**，否则反编译源码里的方法签名对不上真实编译产物：
```bash
mkdir -p /tmp/rebuild
cd /opt/oci-worker
unzip -oq oci-worker.jar 'BOOT-INF/classes/*' -d /tmp/rebuild/
unzip -oq oci-worker.jar 'BOOT-INF/lib/*'   -d /tmp/rebuild/
# 注意解压保留完整路径：class 在 /tmp/rebuild/BOOT-INF/classes/...，不是 /tmp/rebuild/classes/...
CP='/tmp/rebuild/BOOT-INF/classes:/tmp/rebuild/BOOT-INF/lib/*'
```
先用 `javap -cp "$CP" 类名` 核对依赖方法签名（本次核对了 OciClientService 构造/getComputeClient、
ResponseData.ok、VerifyCodeService.verifyCode、OciUserMapper.selectById、SysUserDTO.OciCfg builder、OciUser getters）。

### 3. 编译新增的 java 文件

把新增源码 sftp 上传到 `/tmp/rebuild/src/...`，只编译新增文件：
```bash
/opt/jdk21-build/jdk-21.0.12.1+1/bin/javac -encoding UTF-8 -cp "$CP" \
  -d /tmp/rebuild/out \
  /tmp/rebuild/src/com/ociworker/controller/ReinstallController.java \
  /tmp/rebuild/src/com/ociworker/service/ReinstallService.java
```
零错误即通过。生成的 class 在 `/tmp/rebuild/out/com/ociworker/...`。

### 4. 注入回 JAR（先备份！）

```bash
sudo systemctl stop oci-worker
sudo cp -p oci-worker.jar oci-worker.jar.bak-reinstall     # 备份
# 构造与 jar 内路径一致的 staging 目录
mkdir -p /tmp/rebuild/stage/BOOT-INF/classes/com/ociworker/{controller,service}
cp /tmp/rebuild/out/com/ociworker/controller/*.class /tmp/rebuild/stage/BOOT-INF/classes/com/ociworker/controller/
cp /tmp/rebuild/out/com/ociworker/service/*.class    /tmp/rebuild/stage/BOOT-INF/classes/com/ociworker/service/
cd /tmp/rebuild/stage
sudo zip -q -u /opt/oci-worker/oci-worker.jar \
  BOOT-INF/classes/com/ociworker/controller/ReinstallController.class \
  'BOOT-INF/classes/com/ociworker/controller/ReinstallController$ReinstallReq.class' \
  BOOT-INF/classes/com/ociworker/service/ReinstallService.class
unzip -l /opt/oci-worker/oci-worker.jar | grep -i reinstall   # 确认注入
sudo systemctl start oci-worker
```
坑：zip 时 staging 目录内路径必须是 `BOOT-INF/classes/...` 完整相对路径；直接在 `/tmp/rebuild/out` 下 zip 会因为路径前缀不符而 `zip error: Nothing to do`。
类名含 `$`（内部类）要加引号，避免 shell 展开。

### 5. 验证

- 服务 active、`curl http://127.0.0.1:6699/` = 200，日志无异常 → 原有功能未受影响。
- **确认新接口注册**：未带 token 请求返回 401（被鉴权拦截，说明在过滤器之后存在）；
  更强证据是带合法 token 请求，返回**业务逻辑错误**（如"缺少租户 ID"）而非 404。

#### 生成合法 token 做接口实测（面板鉴权是 HMAC token）

token 格式 `v3.<issuedAt>.<nonce24>.<sig43>`，payload = `v3:<b64(account)>:<b64(passwordHash)>:<issuedAt>:<nonce>`，sig = base64url(HMAC-SHA256(key, payload))。
材料来源：
- key： `/opt/oci-worker/keys/.panel-token-signing.key`（base64，32 字节）
- account：MySQL `oci_kv` 表 `web_account`
- passwordHash：MySQL `oci_kv` 表 `web_password`（pbkdf2 现代 hash，**整值 87 字符，别截断**）
```python
import base64,hmac,hashlib,time
key=base64.b64decode('<signing.key 内容>')
enc=lambda b: base64.urlsafe_b64encode(b).rstrip(b'=').decode()
issued=int(time.time()*1000); nonce=enc(bytes(range(18)))
payload='v3:'+enc(account.encode())+':'+enc(pw_hash.encode())+':'+str(issued)+':'+nonce
token='v3.'+str(issued)+'.'+nonce+'.'+enc(hmac.new(key,payload.encode(),hashlib.sha256).digest())
```
带 `Authorization: <token>` 请求新接口，返回业务校验错误即证明 Controller 注册成功。
注意：`/api/sys/ready` 被鉴权拦截器直接豁免，不能用它验证 token 有效性；要用真正需要鉴权的接口做基准。

## 回滚

```bash
sudo systemctl stop oci-worker
sudo cp -p oci-worker.jar.bak-reinstall oci-worker.jar
sudo systemctl start oci-worker
```

## 重要边界

- 只适用于**新增独立 class**；要修改已有类的逻辑不能直接注入同名 class（会被原 class 优先加载，需替换整个 class 条目，风险高）。
- 每次官方面板升级（`ociworker update` 换 JAR）会**覆盖注入的 class**，重装功能会消失，需重新注入。
  所以独立 python 工具（`scripts/oci_reinstall.py`）仍要保留，作为升级后的兜底。
