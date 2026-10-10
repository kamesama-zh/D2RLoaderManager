# -*- coding: utf-8 -*-
"""图标系统守卫（Token 草案 M5，2026-10-10）。

三条：
1. **不许有 U+FE0F 变体选择符** —— 它会把 ⚠★ 强制成彩色 emoji，
   Windows 上五彩斑斓，跟全站 2px 线框不是一套语言。
2. **行内操作图标不许再用 Emoji** —— `.btn-icon` 里只准是 `.ico`（SVG）。
   空态大图标（`.empty-state .icon` / `.dz-icon`）不在此列，草案也允许。
3. `icons.js` 里定义的图标**至少被用掉一次** —— 否则说明注册表和实际
   界面脱节了（改了名会静默变成空图标，而空图标看不出来）。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JS = os.path.join(ROOT, "web", "static", "js")
HTML = os.path.join(ROOT, "web", "static", "index.html")

bad, ok = [], []

def emoji_in(text):
    """挑出「真正的彩色 emoji」：排除 ★ ⚠ ✓ ✗ 这类默认可文本呈现的符号。"""
    found = []
    for ch in text:
        o = ord(ch)
        if o == 0xFE0F:
            found.append("U+FE0F")
            continue
        if 0x1F300 <= o <= 0x1FAFF or 0x2B00 <= o <= 0x2BFF:
            found.append("U+%04X" % o)
    return found

# ---- ① 全站不许有 FE0F ----
hits = []
for d in (JS, HTML):
    files = ([HTML] if d == HTML
             else [os.path.join(d, f) for f in sorted(os.listdir(d))
                   if f.endswith(".js")])
    for p in files:
        s = io.open(p, encoding="utf-8").read()
        n = s.count("\ufe0f")
        if n:
            hits.append("%s(%d)" % (os.path.basename(p), n))
if hits:
    # 补充定位：这一条**每轮都会咬人**（实测连咬 3 次，全是新写注释里的
    # `⚠️` / `★️`（码点写法））。所以把文件名 + 出现次数之外，再告诉它是哪一行 ——
    # 否则只能全文件 grep 一遍才发现「又是个注释」。
    bad.append("还有 U+FE0F（会渲染成彩色 emoji）：%s" % "、".join(hits))
    for _p in files:
        try:
            for _i, _ln in enumerate(
                    io.open(_p, encoding="utf-8").read().split("\n"), 1):
                if "️" in _ln:   # 用码点，别在抓它的代码里再写一个字面量
                    bad.append("    %s:%d  ← 多半是**注释**里的警告符/星号，"
                               "去掉 FE0F 即可（写成 \"注意：\" / \"★\"）"
                               % (os.path.basename(_p), _i))
        except OSError:
            pass
else:
    ok.append("全站没有 U+FE0F（⚠ ★ 等按单色字形渲染）")

# ---- ② .btn-icon 里不许有 Emoji ----
btn_bad = []
for fn in sorted(os.listdir(JS)):
    if not fn.endswith(".js"):
        continue
    s = io.open(os.path.join(JS, fn), encoding="utf-8").read()
    for m in re.finditer(r'class="btn-icon[^"]*"[^>]*>([^<]{0,40})', s):
        seg = m.group(1)
        found = [e for e in emoji_in(seg)]
        if found:
            btn_bad.append("%s: %s" % (fn, seg.strip()[:30]))
if btn_bad:
    bad.append(".btn-icon 里还有 Emoji：%s" % "；".join(btn_bad))
else:
    ok.append("`.btn-icon` 里没有 Emoji（全部是线框 SVG）")

# ---- ③ 注册表里的图标都要被用到 ----
icons_src = io.open(os.path.join(JS, "icons.js"), encoding="utf-8").read()
block = re.search(r"const ICONS = \{(.*?)\n\};", icons_src, re.S)
keys = re.findall(r"^\s{2}([a-zA-Z]+):\s*'", block.group(1), re.M) if block else []
alljs = "".join(io.open(os.path.join(JS, f), encoding="utf-8").read()
                for f in sorted(os.listdir(JS)) if f.endswith(".js"))
html = io.open(HTML, encoding="utf-8").read()
def used(k):
    if ('icon("%s")' % k) in alljs or ("icon('%s')" % k) in alljs:
        return True
    # index.html 不是模板，icon() 用不了 → 那里是**直接把路径内联**进去的。
    # 所以再比对该图标的特征 path 片段在 HTML 里有没有。
    m = re.search(r"^\s{2}%s:\s*'(.*?)',?$" % re.escape(k), block.group(1), re.M | re.S)
    if not m:
        return True                      # 取不到定义就当用过（不误报）
    frag = re.search(r'<(?:path|circle)[^>]*d="([^"]{6,40})', m.group(1))
    return bool(frag) and frag.group(1) in html
unused = [k for k in keys if not used(k)]
if unused:
    bad.append("icons.js 定义了却没用到：%s（改了名会静默变空图标）"
               % "、".join(unused))
else:
    ok.append("icons.js 的 %d 个图标全部有对应使用" % len(keys))

for line in ok:
    print("  PASS " + line)
for line in bad:
    print("  FAIL " + line)
print("\n图标守卫：%d 项通过，%d 项失败" % (len(ok), len(bad)))
sys.exit(1 if bad else 0)