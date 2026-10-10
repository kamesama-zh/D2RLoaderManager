# -*- coding: utf-8 -*-
"""CSS token 守卫：圆角必须走 token，且用到的 token 必须有定义。

背景（UI 报告 P1「圆角未全走 token」）：以前圆角散落着 2/3/6/10/20/999px
这 6 个「不在档」的值，要改圆角得满文件找。这里钉两条：
  ① 不许再出现裸的 `border-radius: Npx`（注释里的不算）
  ② 用到的 `var(--xxx)` 必须在上层 `:root` 里有定义 ——
     否则浏览器当无效值处理，圆角会**静默失效**（跟没写一样）
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CSS = os.path.join(os.path.dirname(HERE), "web", "static", "css", "style.css")

raw = io.open(CSS, encoding="utf-8").read()
css = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)

# JS 里设置过的运行时 token（CSS 里查不到定义是正常的，比如编辑器侧栏宽）
_js_dir = os.path.join(os.path.dirname(CSS), "..", "js")
_js_bits = []
for _fn in sorted(os.listdir(_js_dir)):
    if _fn.endswith(".js"):
        _js_bits.append(io.open(os.path.join(_js_dir, _fn), encoding="utf-8").read())
js_src = "\n".join(_js_bits)

bad = []
ok = []

# ① 裸 px 圆角
for m in re.finditer(r"border-radius:\s*(\d+)px", css):
    bad.append("第 %d 行还有裸圆角：border-radius: %spx"
               % (css[:m.start()].count("\n") + 1, m.group(1)))
if not bad:
    ok.append("没有裸 px 圆角（全部走 token）")

# ② var(--xxx) 必须有定义 —— 但下面两种是**合法**的：
#    · `var(--x, 回退值)` —— 写了兜底，没定义也不至于失效
#    · 运行时才设的 token（如 JS 设的 `--eside-w`），CSS 里查不到定义
runtime_set = set()
for name in ("eside-w",):
    # JS/HTML 里出现 `setProperty("--x"` 或 `style="--x:` 就算运行时设置
    if re.search(r'["\']--%s["\']' % re.escape(name), js_src) or \
            ("--%s:" % name) in js_src:
        runtime_set.add("--" + name)

defined = set(re.findall(r"(--[a-z0-9-]+):", css))
# 无回退值的引用才算「会静默失效」
no_fallback = set(re.findall(r"var\((--[a-z0-9-]+)\s*\)", css))
undefined = sorted(u for u in no_fallback
                   if u not in defined and u not in runtime_set)
if undefined:
    bad.append("用到了**既没定义、也没回退值**的 token（样式会静默失效）：%s"
               % "、".join(undefined))
else:
    ok.append("无回退值的 %d 个 token 全部有定义（或运行时设置）" % len(no_fallback))
if runtime_set:
    ok.append("运行时设置的 token：%s（CSS 里本就不该有定义）"
              % "、".join(sorted(runtime_set)))

# ③ 字号只能来自 5 档角色 token（Token 草案 A3）。
#    豁免只有两处**装饰性图标**，它们不是文字，不参与阶梯。
FS_EXEMPT = {".dz-icon", ".empty-state .icon"}
raw_rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
for sel, body in raw_rules:
    sel = sel.strip().split(",")[0].strip()
    for fs in re.findall(r"font-size:\s*([0-9.]+px)", body):
        if sel in FS_EXEMPT:
            continue
        bad.append("%s 的 font-size: %s 没走 --fs-* token（豁免名单外）"
                   % (sel or "?", fs))
if not any("font-size" in b for b in bad):
    ok.append("字号全部走 --fs-*（豁免 %s 两处装饰图标）"
              % "、".join(sorted(FS_EXEMPT)))

# ④ 间距只能来自 6 档 --space-*。两种豁免：
#    · `1px`  —— 描边 / 分隔线的发丝间距
#    · 负值   —— 是「重叠偏移量」（如编辑器拖拽条的 margin:0 -9px），
#               不是「留白」，不在阶梯里
for sel, body in raw_rules:
    sel = sel.strip().split(",")[0].strip()
    for prop, _suffix, val in re.findall(r"(padding|margin|gap)(-[a-z]+)?:([^;]+)", body):
        for lit in re.findall(r"(-?\d+)px", val):
            if lit in ("1",) or lit.startswith("-"):
                continue
            bad.append("%s 的 %s 含裸间距 %spx（应走 --space-*）"
                       % (sel or "?", prop, lit))
if not any("裸间距" in b for b in bad):
    ok.append("间距全部走 --space-*（1px 发丝与负值重叠偏移豁免）")

for line in ok:
    print("  PASS " + line)
for line in bad:
    print("  FAIL " + line)
print("\nCSS token 守卫：%d 项通过，%d 项失败" % (len(ok), len(bad)))
sys.exit(1 if bad else 0)