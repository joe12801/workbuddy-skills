---
name: meowmusic-firmware
description: 编译并烧录小智音箱的 ESP32-S3 固件（xiaozhi-music）：改 MUSIC_SERVER_URL 指向新的音乐服务器、用 PowerShell 加 ESP-IDF 编译、自动探测 CH340 串口、app-only 或整包烧录、串口验证。当用户要求「把音箱换到另一台服务器」「重新编译固件」「刷固件」，或给第二台设备刷同一地址时使用。
agent_created: true
---

# 小智音箱固件（xiaozhi-music）编译与烧录

## 何时使用
- 把音箱指到另一台音乐服务器（最常见）
- 改固件行为后重新出包
- 刷第二台设备、或设备刷坏要用整包救

不适用：服务端任何改动（用 `meowmusic-deploy` / `meowmusic-ops`）；播放异常定位（先跑 `meowmusic-playback-triage`，确认是固件问题再动这里）。

工程目录：`E:\dev\xiaozhi-music`，ESP-IDF v5.5.4 在 `E:\Espressif\frameworks\esp-idf-v5.5.4`。

## 1 改服务器地址（单点）

`main/server_config.h:25` 一行决定全部接口，**不要逐个改 URL**：

```c
#ifndef MUSIC_SERVER_URL
#define MUSIC_SERVER_URL "http://192.168.2.221:2233"
#endif
```

`MUSIC_API_URL`、`DEVICE_BIND_API_URL`、`DEVICE_VERIFY_API_URL`、歌单与收藏接口全部由它拼接。改完确认没有别的地方硬编码旧地址：

```bash
grep -rn "192\.168\." main/ --include=*.h --include=*.cc | grep -v server_config.h
```

也可以不改文件、编译时覆盖：`idf.py -DMUSIC_SERVER_URL=\"http://x.x.x.x:2233\" build`。

## 2 编译（必须 PowerShell，且先置 PATH）

`idf.py` 不在工程目录，要用 IDF 下的绝对路径，否则报 `command not found`：

```powershell
$env:PATH = "E:\Espressif\python_env\idf5.5_py3.11_env\Scripts;" + $env:PATH
$env:IDF_PATH = "E:\Espressif\frameworks\esp-idf-v5.5.4"
$env:IDF_TOOLS_PATH = "E:\Espressif"
& "$env:IDF_PATH\export.ps1"
python "$env:IDF_PATH\tools\idf.py" build
```

产物 `build/xiaozhi.bin`（约 2.6MB）。用脚本一步到位：

```powershell
powershell -File scripts\flash.ps1 -Mode build -ServerUrl "http://192.168.2.221:2233"
```

## 3 串口会变，先探测

CH340 的 COM 号不固定（这台机器上从 COM22 变成过 COM23）。**烧录前必须探测**，不要沿用上次的号：

```powershell
[System.IO.Ports.SerialPort]::GetPortNames()
Get-PnpDevice -Class Ports | Select-Object Status, FriendlyName
```

## 4 烧录

**app-only（默认，保留 WiFi / NVS / 设备绑定）**
```powershell
python -m esptool --chip esp32s3 -p COM23 -b 460800 write_flash 0x20000 build\xiaozhi.bin
```

**整包（换设备、救砖、刷别的板子）**——偏移量以 `build/flasher_args.json` 为准，不要凭记忆：

```powershell
python -m esptool --chip esp32s3 -p COM23 -b 460800 write_flash `
  0x0     build\bootloader\bootloader.bin `
  0x8000  build\partition_table\partition-table.bin `
  0xd000  build\ota_data_initial.bin `
  0x20000 build\xiaozhi.bin `
  0x800000 build\generated_assets.bin
```

一条脚本搞定编译 + 探测 + 烧录：
```powershell
powershell -File scripts\flash.ps1 -Mode app                      # 用当前源码
powershell -File scripts\flash.ps1 -Mode app -ServerUrl "http://192.168.2.221:2233"
powershell -File scripts\flash.ps1 -Mode full -Port COM23
```

## 5 换服务器必须同步的事（否则刷完显示"未绑定"）

设备 token 存在 NVS 里，app-only 烧录不会清；但**新服务器上没有这条绑定记录**就等于未授权：

1. 把旧机 `data/devices.json` 覆盖到新机同名路径（用 `meowmusic-ops` 的 SFTP 方式）
2. 重启容器，日志应出现 `Loaded 1 devices from file`
3. 用该设备 token 验证：`curl -H 'X-Device-Token: <64位token>' http://<server>:2233/api/esp32/verify` → `success:true`

## 6 验证

**串口**（115200，看 15 秒）：
```powershell
powershell -File scripts\flash.ps1 -Mode monitor
```
正常表现：心跳日志里持续打印 `free sram: 13xxxx`，无 panic / reboot 循环。

**服务端**：对应主机的 `docker logs meow-music --tail 20` 出现 `esp32/verify` 或音频请求。若完全没有请求，说明设备还在连旧地址或 DNS/网络不通。

## 7 坑

| 现象 | 原因 | 处理 |
|---|---|---|
| `idf.py: command not found` | 用了相对路径或没 source `export.ps1` | 用 IDF 下的绝对路径调用 |
| `Failed to connect` / 超时 | COM 号错了，或串口被串口助手占用 | 重新探测，关掉占用程序 |
| 刷完还是连旧服务器 | 改的不是 `server_config.h`，或编译没重新链接 | `idf.py fullclean` 后重编 |
| 刷完"未绑定" | 新机 `devices.json` 无此 MAC | 第 5 节 |
| 开机就重启循环 | 只刷了 app 但分区表/资源不匹配 | 改刷整包 |
| 歌单只播前 150 首 | 服务端 `PLAYLIST_SONGS_MAX` 限制 | 调该环境变量，不是固件问题 |

## 参考
- `references/build-env.md` — 完整环境变量、历史编译参数、产物留档位置
- `scripts/flash.ps1` — 编译 / 探测 / 烧录 / 串口监视一体
