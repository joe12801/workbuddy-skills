# -*- coding: utf-8 -*-
"""零依赖生成 skill 图标 _icon.png（256x256，透明底）。
隐喻：绿色PCB板(走线+焊盘) + 中央芯片 + 元件。仅用标准库 zlib/struct。"""
import os
import zlib
import struct

W = H = 256
buf = bytearray(W * H * 4)


def setpx(x, y, r, g, b, a=255):
    if 0 <= x < W and 0 <= y < H:
        i = (y * W + x) * 4
        ba = buf[i + 3] / 255.0
        fa = a / 255.0
        na = fa + ba * (1 - fa)
        if na <= 0:
            return
        nr = (r * fa + buf[i] * ba * (1 - fa)) / na
        ng = (g * fa + buf[i + 1] * ba * (1 - fa)) / na
        nb = (b * fa + buf[i + 2] * ba * (1 - fa)) / na
        buf[i] = int(nr); buf[i + 1] = int(ng); buf[i + 2] = int(nb)
        buf[i + 3] = int(na * 255)


def fill_circle(cx, cy, r, col):
    for y in range(int(cy - r) - 1, int(cy + r) + 2):
        for x in range(int(cx - r) - 1, int(cx + r) + 2):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r * r:
                setpx(x, y, *col)


def fill_rect(x0, y0, x1, y1, col):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            setpx(x, y, *col)


def write_png(path, width, height, pixels):
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(pixels[y * width * 4:(y + 1) * width * 4])
    comp = zlib.compress(bytes(raw), 9)

    def chunk(typ, data):
        return (struct.pack(">I", len(data)) + typ + data +
                struct.pack(">I", zlib.crc32(typ + data) & 0xffffffff))

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", comp)
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out = os.path.join(here, "..", "_icon.png")
    # 背景圆（深色技术底）
    fill_circle(128, 128, 124, (6, 26, 46, 255))
    fill_circle(128, 128, 114, (10, 40, 66, 255))

    pcb = (16, 92, 62, 255)        # PCB 深绿
    pcb_lite = (22, 130, 88, 255)  # PCB 亮边
    gold = (250, 204, 21, 255)     # 焊盘/引脚
    chip = (30, 41, 59, 255)       # 芯片体
    chip_lite = (71, 85, 105, 255) # 芯片高光
    copper = (250, 204, 21, 255)   # 走线
    silver = (226, 232, 240, 255)  # 元件

    # PCB 板（圆角矩形）
    fill_rect(48, 58, 208, 198, pcb)
    fill_rect(48, 58, 208, 62, pcb_lite)
    fill_rect(48, 194, 208, 198, pcb_lite)

    # 走线（铜箔，橙色）
    routes = [
        [(60, 78), (60, 100), (92, 100)],
        [(60, 118), (76, 118), (76, 150), (92, 150)],
        [(92, 180), (128, 180)],
        [(164, 78), (196, 78), (196, 108)],
        [(164, 132), (186, 132), (186, 176), (150, 176)],
        [(120, 78), (120, 96)],
    ]
    for rts in routes:
        for i in range(len(rts) - 1):
            (x0, y0), (x1, y1) = rts[i], rts[i + 1]
            steps = max(abs(x1 - x0), abs(y1 - y0))
            for s in range(steps + 1):
                t = s / max(1, steps)
                x = int(x0 + (x1 - x0) * t)
                y = int(y0 + (y1 - y0) * t)
                fill_rect(x - 1, y - 1, x + 1, y + 1, copper)

    # 中央芯片（方形 + 引脚）
    fill_rect(92, 100, 164, 160, chip)
    fill_rect(92, 100, 164, 104, chip_lite)
    fill_rect(92, 156, 164, 160, chip_lite)
    # 引脚（金色，四个边）
    for x in range(98, 162, 10):
        fill_rect(x, 94, x + 5, 100, gold)      # 上
        fill_rect(x, 160, x + 5, 166, gold)      # 下
    for y in range(106, 158, 10):
        fill_rect(86, y, 92, y + 5, gold)        # 左
        fill_rect(164, y, 170, y + 5, gold)      # 右
    # 芯片中心标记
    fill_circle(128, 130, 8, (100, 116, 139, 255))

    # 周围元件（0603 电阻电容：银色小方块 + 两端焊盘）
    comps = [(60, 172), (76, 172), (188, 96), (188, 120), (68, 66), (84, 66)]
    for (cx, cy) in comps:
        fill_rect(cx - 7, cy - 4, cx + 7, cy + 4, silver)
        fill_rect(cx - 10, cy - 5, cx - 7, cy + 5, gold)
        fill_rect(cx + 7, cy - 5, cx + 10, cy + 5, gold)

    # 一个小电容（黄色钽/MLCC）
    fill_rect(170, 188, 184, 200, (250, 204, 21, 255))
    fill_rect(170, 188, 184, 192, (253, 230, 138, 255))

    write_png(out, W, H, buf)
    print("icon written:", os.path.abspath(out))


if __name__ == "__main__":
    main()
