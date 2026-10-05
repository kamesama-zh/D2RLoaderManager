# -*- coding: utf-8 -*-
"""生成 D2RLoader管理器 的图标（暗黑2 风格「符文石」+ 工具齿轮小标）。

用法：`.venv/Scripts/python.exe tools/make_icon.py`
产物：`assets/icon.ico`（多尺寸：256/128/64/48/32/24/16）

为什么要脚本而不是直接塞一个 .ico：图标要能改、能重生成、能复核。
纯图形产物一旦只留二进制，以后想调颜色就只能重画。
"""
import os

from PIL import Image, ImageDraw

S = 1024                     # 超采样画布，最后再缩到各尺寸（保证小图标不糊）
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_ICO = os.path.join(ROOT, "assets", "icon.ico")
OUT_PNG = os.path.join(ROOT, "assets", "icon.png")

# 暗黑2 的基调：焦黑 + 余烬橙红
BG_TOP = (58, 22, 13)
BG_BOT = (13, 9, 9)
EMBER_HI = (247, 122, 44)
EMBER_LO = (132, 22, 10)
INNER = (34, 11, 7)
CRACK = (255, 216, 168)
STEEL_HI = (176, 186, 200)
STEEL_LO = (104, 114, 130)
STEEL_LINE = (32, 36, 44)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def gradient(size, top, bot):
    img = Image.new("RGBA", (size, size))
    d = ImageDraw.Draw(img)
    for y in range(size):
        d.line([(0, y), (size, y)], fill=lerp(top, bot, y / max(1, size - 1)))
    return img


def hexagon(cx, cy, r, rot=0.0):
    import math
    return [(cx + r * math.cos(math.radians(rot + 60 * i)),
             cy + r * math.sin(math.radians(rot + 60 * i))) for i in range(6)]


def gear(cx, cy, r_out, r_body, r_hole, teeth=8):
    """齿轮：一圈凸四边形齿 + 圆盘 + 中心孔。用多边形拼，不依赖字体。

    每个齿必须画成**凸**四边形（齿根宽、齿顶窄），否则多边形自交会画成爆炸状的
    尖刺 —— 第一版就是这么崩的，所以这里显式收窄齿顶。
    """
    import math
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    half = 360 / teeth / 2
    w_root, w_tip = half * 0.80, half * 0.46
    for i in range(teeth):
        a = i * 360 / teeth
        quad = [(a - w_root, r_body), (a - w_tip, r_out),
                (a + w_tip, r_out), (a + w_root, r_body)]
        d.polygon([(cx + rad * math.cos(math.radians(ang)),
                    cy + rad * math.sin(math.radians(ang))) for ang, rad in quad],
                  fill=STEEL_LO)
    # 盘体：深色描边 + 亮面，让齿轮在暗背景上不糊成一团
    d.ellipse([cx - r_body, cy - r_body, cx + r_body, cy + r_body],
              fill=STEEL_LINE)
    d.ellipse([cx - r_body * 0.86, cy - r_body * 0.86,
               cx + r_body * 0.86, cy + r_body * 0.86], fill=STEEL_HI)
    d.ellipse([cx - r_body * 0.70, cy - r_body * 0.70,
               cx + r_body * 0.70, cy + r_body * 0.70], fill=STEEL_LO)
    d.ellipse([cx - r_hole, cy - r_hole, cx + r_hole, cy + r_hole],
              fill=(22, 24, 30))
    return layer


def build():
    base = gradient(S, BG_TOP, BG_BOT)
    # 圆角方形裁切
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1],
                                          radius=int(S * 0.21), fill=255)
    base.putalpha(mask)

    d = ImageDraw.Draw(base)
    # 外描边（余烬色，暗黑风格的关键细节）
    d.rounded_rectangle([int(S * 0.012)] * 2 + [S - int(S * 0.012)] * 2,
                        radius=int(S * 0.20), outline=EMBER_LO, width=int(S * 0.022))

    # 中心符文石（六边形），上下渐变的余烬色
    hex_layer = gradient(S, EMBER_HI, EMBER_LO)
    hm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(hm).polygon(hexagon(S * 0.5, S * 0.485, S * 0.335), fill=255)
    base.paste(hex_layer, (0, 0), hm)

    dm = Image.new("L", (S, S), 0)
    ImageDraw.Draw(dm).polygon(hexagon(S * 0.5, S * 0.485, S * 0.255), fill=255)
    base.paste(Image.new("RGBA", (S, S), INNER + (255,)), (0, 0), dm)

    # 中央裂纹：暗黑2 灵魂石的那种斜劈感
    cx, cy, r = S * 0.5, S * 0.485, S * 0.235
    d.line([(cx + r * 0.10, cy - r * 0.98),
            (cx - r * 0.16, cy - r * 0.28),
            (cx + r * 0.14, cy + r * 0.02),
            (cx - r * 0.10, cy + r * 0.99)],
           fill=CRACK, width=int(S * 0.030), joint="curve")
    d.line([(cx - r * 0.10, cy - r * 0.42), (cx + r * 0.52, cy - r * 0.20)],
           fill=CRACK, width=int(S * 0.018))

    # 右下工具齿轮小标
    base.alpha_composite(gear(S * 0.775, S * 0.775, S * 0.195, S * 0.152, S * 0.060))

    os.makedirs(os.path.dirname(OUT_ICO), exist_ok=True)
    base.save(OUT_PNG)
    base.save(OUT_ICO, format="ICO",
              sizes=[(256, 256), (128, 128), (64, 64),
                     (48, 48), (32, 32), (24, 24), (16, 16)])
    return OUT_ICO, OUT_PNG


if __name__ == "__main__":
    ico, png = build()
    print("图标已生成：")
    print("  ", ico, os.path.getsize(ico), "字节")
    print("  ", png, os.path.getsize(png), "字节")
