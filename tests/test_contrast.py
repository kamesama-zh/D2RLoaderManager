# -*- coding: utf-8 -*-
"""对比度断言（UI 报告 P0/P1：浅色次要文字、暗色次要文字、亮色状态色小字）。

WCAG 正文要求 ≥ 4.5:1。覆盖：
  · 亮色次要文字（修前实测最差 4.09:1 / 2.22:1）
  · 暗色次要文字（报告实测 `--text-muted` 只有 3.36:1）
  · 状态色当**文字色**用（亮色 `--yellow` 3.25:1、`--orange` 3.74:1）
    —— 状态色常被当文字（`.chip.warn` / 补丁类型标签），所以要拿
      **叠色后的实际底色**去比，不是拿纯白。

⚠️ 解析前**必须剥掉 CSS 注释**：注释里写了「旧值 → 新值」的对照，
   不剥会把注释里的示例当成变量声明（2026-10-10 实测踩过）。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CSS = os.path.join(os.path.dirname(HERE), "web", "static", "css", "style.css")

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _hex2rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgb2hex(rgb):
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def lum(color):
    r, g, b = (c / 255 for c in _hex2rgb(color))

    def f(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(fg, bg):
    a, b = lum(fg), lum(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def over(fg_hex, bg_hex, alpha):
    """半透明前景叠到底色上 = **实际**看到的底色。"""
    f = _hex2rgb(fg_hex)
    b = _hex2rgb(bg_hex)
    return _rgb2hex([alpha * f[i] + (1 - alpha) * b[i] for i in range(3)])


def parse_block(src, header):
    m = re.search(re.escape(header) + r"\s*\{(.*?)\}", src, re.S)
    if not m:
        return None
    return {k: v.strip() for k, v in
            re.findall(r"--([a-z0-9-]+):\s*([^;]+);", m.group(1))}


src = re.sub(r"/\*.*?\*/", "", io.open(CSS, encoding="utf-8").read(), flags=re.S)
dark = parse_block(src, ":root")
light = parse_block(src, '[data-theme="light"]')

check("能解析暗色（:root）变量块", bool(dark))
check("能解析亮色（light）变量块", bool(light))
if not (dark and light):
    print("解析失败")
    sys.exit(1)

BGS = ["bg-base", "bg-content", "bg-card", "bg-sidebar"]

for theme_name, vals in (("亮色", light), ("暗色", dark)):
    for fg_name in ("text-secondary", "text-muted", "text-dim"):
        fg = vals.get(fg_name)
        check("%s主题 %s 有值" % (theme_name, fg_name),
              bool(fg and fg.startswith("#")), str(fg))
        if not (fg and fg.startswith("#")):
            continue
        worst = None
        for bn in BGS:
            bg = vals.get(bn)
            if not (bg and bg.startswith("#")):
                continue
            r = ratio(fg, bg)
            if worst is None or r < worst[1]:
                worst = (bn, r)
            check("★ %s主题 %s 在 %s 上 ≥ 4.5:1" % (theme_name, fg_name, bn),
                  r >= 4.5, "%.2f:1（%s on %s）" % (r, fg, bg))
        if worst:
            print("  · %s主题 %-14s 最差 %s = %.2f:1"
                  % (theme_name, fg_name, worst[0], worst[1]))

for theme_name, vals in (("亮色", light), ("暗色", dark)):
    page_bg = vals.get("bg-content") or vals.get("bg-base")
    for name in ("yellow", "orange"):
        fg = vals.get(name)
        tint = vals.get(name + "-bg")
        check("%s主题 %s 有值" % (theme_name, name),
              bool(fg and fg.startswith("#")), str(fg))
        if not (fg and fg.startswith("#")):
            continue
        m = re.match(r"rgba\([^,]+,[^,]+,[^,]+,\s*([\d.]+)\)", tint or "")
        alpha = float(m.group(1)) if m else 0.15
        real_bg = over(fg, page_bg, alpha)
        r = ratio(fg, real_bg)
        check("★ %s主题 %s 作文字色 ≥ 4.5:1（叠在 %s 上）"
              % (theme_name, name, real_bg), r >= 4.5,
              "%.2f:1（%s on %s）" % (r, fg, real_bg))
        print("  · %s主题 %-8s %s 叠在 %s 上 = %.2f:1"
              % (theme_name, name, fg, real_bg, r))

#主按钮前景（Token 草案 S2）：以前借用 --bg-sidebar，语义不相干。
# 现在是独立的 --on-accent，两个主题 × 两个状态都要 ≥ 4.5:1。
for theme_name, vals in (("亮色", light), ("暗色", dark)):
    fg = vals.get("on-accent")
    check("%s主题 --on-accent 有值" % theme_name,
          bool(fg and fg.startswith("#")), str(fg))
    for state in ("accent", "accent-hover"):
        bg = vals.get(state)
        if not (fg and fg.startswith("#") and bg and bg.startswith("#")):
            continue
        r = ratio(fg, bg)
        check("★ %s主题主按钮 %s 前景 ≥ 4.5:1" % (theme_name, state), r >= 4.5,
              "%.2f:1（%s on %s）" % (r, fg, bg))
        print("  · %s主题主按钮 %-13s %.2f:1" % (theme_name, state, r))

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    if not ok:
        print("  FAIL %s%s" % (name, ("  -> " + detail) if detail else ""))
print("对比度断言：%d 项，通过 %d，失败 %d"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)