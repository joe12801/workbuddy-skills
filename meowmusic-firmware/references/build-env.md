# 编译环境与产物

## 工具链

| 项 | 值 |
|---|---|
| 芯片 | ESP32-S3，Flash 16MB，`dio` 80MHz |
| ESP-IDF | v5.5.4，`E:\Espressif\frameworks\esp-idf-v5.5.4` |
| Python 环境 | `E:\Espressif\python_env\idf5.5_py3.11_env\Scripts`（3.11） |
| 工程 | `E:\dev\xiaozhi-music`（tag `v1.6.6`，HEAD `ccc1f8d`） |
| 产物 | `build/xiaozhi.bin`，2606320 字节 |

`idf.py` 只能在 PowerShell 里跑，且**必须用绝对路径**：`python "$env:IDF_PATH\tools\idf.py" build`。直接敲 `idf.py` 会 `command not found`，因为它不在工程目录也不在 PATH 里。

## 分区与烧录偏移

来自 `build/flasher_args.json`（权威来源，改分区表后自动变化）：

| 偏移 | 文件 | 说明 |
|---|---|---|
| `0x0` | `build/bootloader/bootloader.bin` | 二级引导 |
| `0x8000` | `build/partition_table/partition-table.bin` | 分区表 |
| `0xd000` | `build/ota_data_initial.bin` | OTA 数据 |
| `0x20000` | `build/xiaozhi.bin` | 应用（app-only 只刷这个） |
| `0x800000` | `build/generated_assets.bin` | 打包后的资源分区 |

app-only 保留 NVS：WiFi 账号密码、设备 token、音量等设置都还在，所以换服务器时**不需要重新配网**。

## 串口

CH340，波特率 460800 烧录 / 115200 看日志。COM 号会随插拔变化，历史上出现过 COM22 → COM23。机器上常驻多条"Unknown"状态的旧 CH340 记录，因此探测要按 `Status -eq OK` 过滤，否则会选到不存在的口。

## 留档

按目标服务器留存 app 包，换设备时可直接复用：

- `E:\dev\xiaozhi-music\xiaozhi_music_app_0x20000_srv221.bin` — 指向 `192.168.2.221:2233`

固件发布走 `joe12801/xiaozhi-esp32-music` 仓库的 tag + Release，附 app-only 与整包两个文件。
