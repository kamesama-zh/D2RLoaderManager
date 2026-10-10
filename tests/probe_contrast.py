# -*- coding: utf-8 -*-
"""UI 报告 P0「浅色主题次要文字对比度不足」取证：算 WCAG 对比度（只读）。"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CSS = os.path.join(ROOT, "web", "static", "css", "style.css")


def _lum(hexcolor):
    h = hexcolor.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))

    def f(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(fg, bg):
    a, b = _lum(fg), _lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


src = io.open(CSS, encoding="utf-8").read()
# ⚠️ 必须先**去掉 CSS 注释**再解析变量：注释里写了「旧值 → 新值」的对照，
#    不剥注释会把 `--text-muted: #6b7280 → …` 当成真的变量声明读进去，
#    算出来的还是旧值（实测踩过，差点以为改失败了）。
src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
m = re.search(r'\[data-theme="light"\]\s*\{(.*?)\}', src, re.S)
if not m:
    print("找不到浅色主题变量块")
    sys.exit(1)
block = m.group(1)
vals = dict(re.findall(r"--([a-z0-9-]+):\s*([^;]+);", block))
for k in list(vals):
    vals[k] = vals[k].strip()

print("=== 浅色主题：次要文字 vs 各背景（WCAG 正文需 ≥ 4.5:1）===")
bgs = ["bg-base", "bg-content", "bg-card", "bg-sidebar"]
for fg_name in ("text-muted", "text-dim", "text-secondary"):
    fg = vals.get(fg_name)
    if not fg:
        continue
    line = "  %-16s %s  " % (fg_name, fg)
    for bn in bgs:
        bg = vals.get(bn)
        if not bg or not bg.startswith("#"):
            continue
        r = ratio(fg, bg)
        line += " %s=%.2f%s" % (bn, r, "" if r >= 4.5 else "!")
    print(line)
print("\n（`!` = 低于 4.5:1，不达标）")
