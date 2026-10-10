# -*- coding: utf-8 -*-
"""P1「长路径/文件名截断依赖 title 兜底」断言。

思路：CSS 里凡是设了 `text-overflow: ellipsis` 的选择器，都会把长文本截断；
用户想看全值只能靠 `title`。所以**每个截断选择器，在每个渲染它的 JS 位置，
都必须有 title** —— 少一处就等于信息丢了，而且丢得很安静（看不出来）。

做法：抽出 CSS 里的截断选择器 → 在各 JS 里找用到该 class 的模板 →
检查同一处标签附近有没有 `title=`。缺一处就退出码非零。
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

selectors = []
for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
    if "text-overflow: ellipsis" not in m.group(2):
        continue
    for sel in m.group(1).split(","):
        sel = sel.strip()
        if sel and not sel.startswith("@"):
            selectors.append(sel)

classes = set()
for sel in selectors:
    classes.update(re.findall(r"\.([A-Za-z0-9_-]+)", sel))

print("=== CSS 里会截断的选择器（%d 条）===" % len(selectors))
for sel in selectors:
    print("   %s" % sel)

js_files = {}
for fn in sorted(os.listdir(JS_DIR)):
    if fn.endswith(".js"):
        js_files[fn] = io.open(os.path.join(JS_DIR, fn), encoding="utf-8").read()

problems = []
print("\n=== 逐个 class核对 ===")
for cls in sorted(classes):
    hit_sites = 0
    ok_sites = 0
    for fn, src in js_files.items():
        # ⚠️ 必须按 class **整个 token** 匹配，不能用 `\bname\b` ——
        #    `health-name` / `lib-rule-name` 里的 `-name` 会被误当成 `.name`
        #    （实测误报两处）。所以先把 class 属性拆成 token 集合再比对。
        for m in re.finditer(r'class="([^"]*)"', src):
            tokens = [t for t in m.group(1).split() if "${" not in t]
            if cls not in tokens:
                continue
            hit_sites += 1
            # 标签可能跨行 / 含插值：往后看 320 字符内有没有 title=
            if "title=" in src[m.start(): m.start() + 320]:
                ok_sites += 1
            else:
                line = src[:m.start()].count("\n") + 1
                problems.append("%s:%d  用了 .%s 但标签附近没有 title="
                                % (fn, line, cls))
    if hit_sites:
        flag = "OK " if ok_sites == hit_sites else "缺 "
        print("  %s.%-22s %2d 处，带 title %2d 处" % (flag, cls, hit_sites, ok_sites))

print("\n=== 缺 title 的位置 ===")
if problems:
    for p in problems:
        print("  x " + p)
    print("\n共 %d 处缺 title —— 截断后用户看不到全值" % len(problems))
    sys.exit(1)
print("  无")
sys.exit(0)