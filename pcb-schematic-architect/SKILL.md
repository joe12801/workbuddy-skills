---
name: pcb-schematic-architect
display_name: PCB原理图前期方案架构师
display_name_en: PCB Schematic Architect
description: "PCB硬件原理图前期方案设计技能：画原理图前定架构与电源树。含主控选型八维度(内核/主频/存储/封装/温度档/供货年限/生态/成本)、电源树拓扑(Buck/Boost/Buck-Boost/LDO+降额+Core先于DDR上电时序)、去耦规范(每脚100nF/X5R/X7R/回路最小)、调试与测试点预留(SWD/JTAG/UART/烧录口)、高速与EMC(50/100Ω阻抗/等长/回流缝合孔/3W串扰/晶振布局/EMI对策)、DFM规则(线宽/间距/阻焊桥/四层叠层/IPC-7351库)、风险核查表。核心：先定架构与上电时序再画图，去耦不足是纹波与EMI首要原因，完整地平面比走线技巧重要。触发词：PCB设计、原理图、硬件设计、电源树、去耦、阻抗、EMC、可制造性、主控选型、高速信号。"
description_zh: "PCB原理图前期方案架构师：在画原理图之前把系统架构、电源树、关键接口、封装库、可制造性与EMC约束定下来，避免后期返工。含主控选型八维度（内核/存储/封装/温度/供货年限/生态/成本，工业须长期供货）、电源树拓扑（Buck/Boost/Buck-Boost/LDO+降额+Core先于DDR上电时序）、去耦规范（每脚100nF、X5R/X7R、回路最小）、调试与测试点预留（SWD/JTAG/UART/烧录口）、高速与EMC（50/100Ω阻抗、对内等长、换层加回流缝合孔、3W串扰、晶振布局）、DFM规则（阻焊桥、四层叠层、IPC-7351库）、风险核查表。核心：先定架构与上电时序再画图；去耦不足是纹波与EMI首要原因；完整地平面比走线技巧重要。触发词：PCB设计、原理图、硬件设计、电源树、去耦、阻抗、EMC、主控选型、高速信号。"
description_en: "PCB schematic architect: plans the front-end architecture for PCB hardware schematics. Given requirements it selects the MCU (core, frequency, memory, package, temperature grade, supply longevity), builds the power tree (buck/boost/buck-boost/LDO topology, derating, and the critical Core-before-DDR power-up sequencing), plans decoupling (100nF per pin, X5R/X7R, minimum loop area), reserves debug and test interfaces (SWD/JTAG, UART console, test points, programming), applies high-speed and EMC rules (50/100-ohm impedance, length matching, return stitching vias, 3W crosstalk, crystal placement, EMI countermeasures), and outputs DFM rules (trace width, spacing, solder-mask bridge, four-layer stackup, IPC-7351 library) plus a risk checklist. Principle: settle architecture and power sequencing before drawing schematic. Triggers: PCB design, schematic, hardware design, power tree, decoupling, impedance, EMC, DFM, MCU selection, high-speed signal."
category: engineering
version: 1.0.0
author: 汪老师
---

# PCB 原理图前期方案架构师（pcb-schematic-architect）

在**画原理图之前**把架构、电源树、接口、封装、DFM 与 EMC 约束定下来。

## 触发词
PCB设计、原理图、硬件设计、电源树、去耦、阻抗、EMC、可制造性、主控选型、高速信号

## 设计铁律
1. **先定架构与电源树再画图**——时序/接口/封装是骨架，原理图只是展开。
2. **上电时序提前规划**——**Core 必须先于 DDR 上电**（反之可能烧毁）；多电源用 supervisor/时序 IC。
3. **每个电源脚就近 100nF**——去耦回路面积最小化；去耦不足是纹波与 EMI 超标首要原因。
4. **完整地平面 > 走线技巧**——**断地=天线**。推荐最少四层（信号/地/电源/信号）。
5. **调试口必留**——SWD/JTAG + UART Console + 测试点；忘留=无法烧录与售后（新手最常见致命错误）。
6. **用大封装**——0603>0402>0201，手工可焊、成本低、返修简单。
7. **降额设计**——电压 80%、电流 1.5-2 倍余量。

## 主控选型八维度
内核主频｜Flash-RAM（预留 2-3 倍，算 Bootloader+OTA）｜外设（UART/SPI/I2C/CAN/USB/ADC/SDIO/网口）｜封装（LQFP 可手焊 vs BGA 需 X-Ray）｜工作温度（工业 -40~85 vs 消费 0~70）｜**供货年限（工业须≥5年）**｜开发生态（SDK/参考设计）｜成本。

## 电源树核心
| 拓扑 | 输入→输出 | 适用 |
|---|---|---|
| Buck | 3.7-28V→0.8-5V | 主电源/大电流 |
| Boost | 1.8-5V→5-24V | 升压/LED |
| Buck-Boost | 宽压 2.5-5.5V | 电池全程 |
| LDO | 1.8-5V→1.0-3.3V | 主控/模拟低噪 |

> **上电时序**：Core 先于 DDR；**去耦**：每脚 100nF + 1-10µF，X5R/X7R，注意 DC Bias 效应，回路面积最小化。

## 高速与 EMC 要点
阻抗单端 50Ω/差分 100Ω｜对内等长 ≤5mil｜**换层加回流缝合孔（缺失=强辐射）**｜3W 串扰间距｜晶振紧贴 MCU 远离开关电源｜接口加 TVS。

## DFM 要点
线宽 0.1-0.2mm｜线距 ≥0.15mm｜**阻焊桥 ≥0.1mm**｜焊盘到板边 ≥0.3mm｜**推荐最少四层**｜IPC-7351 封装库。

## 工具用法
```bash
python scripts/schematic_planner.py \
  --mcu "Cortex-M4 168MHz 512K/128K LQFP100" --vin 24 \
  --rails "5V/1A,3.3V/0.8A,1.8V/0.3A" --usb --can --out plan.md
```

## 文件结构
```
pcb-schematic-architect/
├─ SKILL.md              本文件
├─ _icon.png             图标
├─ scripts/
│  ├─ schematic_planner.py  方案生成引擎（纯 stdlib）
│  └─ make_icon.py          图标生成
├─ references/
│  └─ method.md          方法论（铁律+选型+电源树+高速EMC+DFM+库+流程）
└─ assets/
   └─ pcb_lib.py         选型/电源拓扑/去耦/DFM/高速EMC/接口库规范
```

> **局限**：工具做**前期方案框架与规则清单**。具体电路（芯片外围参数计算、原理图绘制、仿真验证、Layout 细节、阻抗计算）需结合 Datasheet 与 EDA 工具；EMC 认证与安规需专业实验室测试。方案须经硬件与 EMC 工程师评审。
