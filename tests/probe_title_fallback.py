# -*- coding: utf-8 -*-
"""P1「长路径/文件名截断依赖 title 兜底」审计（只读）。

思路：CSS里凡是设了 `text-overflow: ellipsis` 的选择器，都会把长文本截断；
用户想看全值只能靠 `title`。所以**每个截断选择器，在每个渲染它的 JS 位置，
都必须有 title** —— 少一处就等于信息丢了。

做法：把 CSS 里的截断选择器抽出来 → 在 JS 里找用到该class 的模板 →
检查同一处模板附近有没有 `title=`。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CSS = os.path.join(ROOT, "web", "static", "css", "style.css")
JS_DIR = os.path.join(ROOT, "web", "static", "js")

css = re.sub(r"/\*.*?\*/", "", io.open(CSS, encoding="utf-8").read(), flags=re.S)

# 抽选择器：规则块里含 text-overflow: ellipsis 的那个选择器
selectors = []
for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
    body = m.group(2)
    if "text-overflow: ellipsis" not in body:
        continue
    for sel in m.group(1).split(","):
        sel = sel.strip()
        if sel and not sel.startswith("@"):
            selectors.append(sel)

# 只留 class 型选择器（我们要按 class 名去 JS 里找）
classes = set()
for sel in selectors:
    for c in re.findall(r"\.([A-Za-z0-9_-]+)", sel):
        classes.add(c)

print("=== CSS 里会截断的选择器 ===")
for sel in selectors:
    print("   %s" % sel)
print("\n=== 涉及的 class：%d 个 ===" % len(classes))

js_files = {}
for fn in sorted(os.listdir(JS_DIR)):
    if fn.endswith(".js"):
        js_files[fn] = io.open(os.path.join(JS_DIR, fn), encoding="utf-8").read()

problems = []
for cls in sorted(classes):
    hit_sites = 0
    ok_sites = 0
    for fn, src in js_files.items():
        for m in re.finditer(r'class="[^"]*\b%s\b[^"]*"' % re.escape(cls), src):
            hit_sites += 1
            # 取该class 所在标签往后 400 字符，看有没有 title=
            seg = src[m.start(): m.start() + 400]
            # 标签可能跨多行/有插值，粗略看到下一个 < 为止
            seg = seg.split(">", 1)[0] if ">" in seg else seg
            if "title=" in seg or "title=" in src[m.start(): m.start() + 260]:
                ok_sites += 1
            else:
                line = src[:m.start()].count("\n") + 1
                problems.append("%s:%d  <%s> 用了 .%s 但标签附近没有 title="
                                % (fn, line, cls, cls))
    if hit_sites:
        print("  .%-22s 出现 %2d 处，带 title %2d 处" % (cls, hit_sites, ok_sites))

print("\n=== 缺 title 的位置 ===")
if problems:
    for p in problems:
        print("  ⚠️ " + p)
    print("\n共 %d 处缺 title" % len(problems))
    sys.exit(1)
print("  无")