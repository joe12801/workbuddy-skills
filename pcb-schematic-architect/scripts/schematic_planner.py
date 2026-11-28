# -*- coding: utf-8 -*-
"""
schematic_planner.py —— PCB 硬件原理图前期方案生成器。
生成：系统架构 + 电源树 + 关键接口预留 + 关键设计规则清单 + 风险点。
纯标准库，零依赖。

用法：
  python schematic_planner.py --mcu "Cortex-M4 168MHz 512K/128K LQFP100" \
      --vin 24 --rails "5V/1A,3.3V/0.8A,1.8V/0.3A" --usb yes --ethernet yes --out plan.md
"""
import os
import sys
import argparse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets"))
from pcb_lib import (MCU_SELECT, POWER_TOPOLOGY, DECOUPLING, DFM_RULES,  # noqa: E402
                     HIGH_SPEED, INTERFACE, LIBRARY)


def plan_rails(rails):
    """由电源需求推拓扑建议。"""
    out = []
    for r in rails:
        parts = r.replace("V", "").replace("A", "").split("/")
        volt = float(parts[0])
        curr = float(parts[1]) if len(parts) > 1 else 0.5
        if volt <= 1.8 and curr > 0.3:
            topo, why = "LDO", "低压大电流→LDO 压差小效率高(注意发热)"
        elif volt <= 5.0 and curr > 0.5:
            topo, why = "Buck", "5V以下大电流→Buck 高效率"
        elif curr < 0.3:
            topo, why = "LDO", "小电流低噪→LDO(PSRR好)"
        else:
            topo, why = "Buck", "中等功率→Buck"
        out.append((r, topo, why, round(volt * curr, 2)))
    return out


def render(mcu, vin, rails, usb, eth, can, sdio):
    L = []
    L.append("# PCB 硬件原理图前期方案书")
    L.append("")
    L.append("## 一、系统架构")
    L.append("")
    L.append("| 项 | 方案 |")
    L.append("|---|---|")
    L.append(f"| 主控(MCU/SoC) | {mcu} |")
    L.append(f"| 输入电源 VIN | {vin} V |")
    L.append(f"| 电源域 | {', '.join(rails) if rails else '待定'} |")
    L.append("| 关键接口 | " + "、".join(x for x in [
        "USB" if usb else "", "以太网" if eth else "", "CAN" if can else "", "SDIO" if sdio else ""] if x) + " |")
    L.append("")
    L.append("**主控选型评估维度**：")
    for d in MCU_SELECT["select_dims"]:
        L.append(f"- {d}")
    L.append("")
    L.append(f"> {MCU_SELECT['note']}")
    L.append("")

    # 电源树
    L.append("## 二、电源树与拓扑")
    L.append("")
    L.append("| 电源域 | 建议拓扑 | 选型理由 | 功率(W) |")
    L.append("|---|---|---|---|")
    for (r, topo, why, p) in plan_rails(rails):
        L.append(f'| {r} | {topo} | {why} | {p} |')
    L.append("")
    L.append("**上电时序(关键)**：Core 必须先于 DDR 上电(反之可能烧毁)；用 supervisor 或专用时序 IC 控制。")
    L.append("")

    # 去耦
    L.append("## 三、去耦与电源完整性")
    L.append("")
    for k, v in DECOUPLING.items():
        if k == "note":
            continue
        L.append(f"- **{k}**：{v}")
    L.append("")
    L.append(f"> ⚠ {DECOUPLING['note']}")
    L.append("")

    # 接口与调试
    L.append("## 四、关键接口与调试预留（必检）")
    L.append("")
    L.append("| 项 | 要求 |")
    L.append("|---|---|")
    for k, v in INTERFACE.items():
        L.append(f'| {k} | {v["rule"] if "rule" in v else v["note"]} |')
    L.append("")
    L.append("> **必留调试口(SWD/JTAG + UART Console)与量产烧录接口**，否则无法烧录、无法售后诊断。")
    L.append("")

    # 高速/EMC
    L.append("## 五、高速信号与 EMC")
    L.append("")
    for k, v in HIGH_SPEED.items():
        if k == "emi_countermeasure":
            continue
        desc = v.get("rule") or v.get("use") or ""
        L.append(f'- **{k}**：{desc}（{v.get("note","")}）')
    L.append("")
    L.append("**EMI 对策清单**：")
    for c in HIGH_SPEED["emi_countermeasure"]:
        L.append(f"- {c}")
    L.append("")

    # DFM
    L.append("## 六、可制造性(DFM)规则")
    L.append("")
    L.append("| 项 | 规则 |")
    L.append("|---|---|")
    for k, v in DFM_RULES.items():
        desc = v.get("rule") or v.get("use") or ""
        note = v.get("note", "")
        L.append(f'| {k} | {desc}{"（" + note + "）" if note else ""} |')
    L.append("")

    # 库
    L.append("## 七、元件库与选型规范")
    L.append("")
    for c in LIBRARY["package_check"]:
        L.append(f"- {c}")
    for g in LIBRARY["generic_principles"]:
        L.append(f"- {g}")
    L.append("")

    # 风险
    L.append("## 八、方案风险点与核查")
    L.append("")
    L.append("| 风险 | 影响 | 对策 |")
    L.append("|---|---|---|")
    L.append("| 电源时序错误(反之烧DDR) | 板子损坏 | 方案阶段规划上电时序，必要时用 supervisor IC |")
    L.append("| 去耦不足/回路过大 | 纹波超标、EMI | 每个电源脚就近 100nF，回路面积最小化 |")
    L.append("| 晶振布局不当 | 死机、辐射 | 晶振紧贴 MCU，远离开关电源，无过孔 |")
    L.append("| 高速不控阻抗/无回流过孔 | 误触发、辐射 | 控阻抗、换层加缝合孔、3W间距 |")
    L.append("| 忘了留调试/烧录口 | 无法量产/售后 | 方案阶段强制评审预留 |")
    L.append("| 器件单一来源/停产 | 断供 | 关键件多供应商备选，记录替代料 |")
    L.append("| 封装库与实物不符 | 贴装失败/无法焊接 | 用 IPC-7351 标准库，首件核对 |")
    L.append("| 降压设计不足(耐压/电流) | 击穿/过热 | 电压降额 80%，电流留 1.5-2 倍余量 |")
    L.append("")

    # 交付
    L.append("## 九、方案交付物")
    L.append("")
    for x in ["系统架构框图", "电源树(拓扑+选型+时序)", "原理图(分模块)",
              "PCB Layout 约束(阻抗/线宽/间距)", "BOM(可替代标注)", "库文件与封装核对表",
              "ERC/DRC 检查报告", "风险评估与对策表"]:
        L.append(f"- {x}")
    L.append("")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="PCB 原理图前期方案生成")
    ap.add_argument("--mcu", default="Cortex-M4 168MHz 512K/128K LQFP100")
    ap.add_argument("--vin", default=24, help="输入电压 V")
    ap.add_argument("--rails", default="5V/1A,3.3V/0.8A,1.8V/0.3A", help="电源域列表")
    ap.add_argument("--usb", action="store_true")
    ap.add_argument("--ethernet", action="store_true")
    ap.add_argument("--can", action="store_true")
    ap.add_argument("--sdio", action="store_true")
    ap.add_argument("--out", default="", help="输出 md")
    args = ap.parse_args()
    rails = [x.strip() for x in args.rails.split(",") if x.strip()]
    md = render(args.mcu, args.vin, rails, args.usb, args.ethernet, args.can, args.sdio)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(md)
        print("plan written:", os.path.abspath(args.out))
    else:
        print(md)


if __name__ == "__main__":
    main()
