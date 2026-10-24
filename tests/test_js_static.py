# -*- coding: utf-8 -*-
r"""JS 静态守卫：专抓「模板字符串被提前结束 / 返回值被截断」这类**静态可查**的坑。

两条都来自实测（2026-10-15，Hub 融合 P4c-2）：

1. **HTML 注释块里不许出现反引号**。
   `shell()` 这类方法的返回值是**模板字符串**，里面的 `<!-- … -->` 是给浏览器看的
   注释。可一旦注释里写了反引号（比如想强调某个 CSS 类名：用反引号包 `.btn`），
   那个反引号会**提前结束模板** —— 后面整段 HTML 就跑到了模板外面。
   实测：我在注释里写了 `.btn` / `.lib-chips`，`shell()` 的返回值被**截断**在筛选条
   中间，整页的插件列表与「更多」按钮全没了，E2E 一次 **75 条硬失败**；
   而 `node --check` **居然通过**（几个反引号恰好成对，语法仍然合法）。
   → 语法检查抓不到，只有静态扫描能提前拦。

2. **`return` 后面的模板必须「干净地结束」**（**兜底网，不是主判据**）。
   对每一处 `return \`` 做一次模板扫描（识别 `\\` 转义、`${…}` 里的嵌套模板与字符串），
   找到模板真正结束的位置；其后**只允许**表达式继续的字符（`;` `)` `.` `+` `?` `:` `,` `]` `}`）
   或空白 —— 后面跟着中文正文之类的，就是被提前结束了。
   ⚠ 已知局限：像「反引号后紧跟 `.属性`」这种形状它判不出来（`.` 是合法续接字符），
   所以第 1 条才是主判据，这条只覆盖其它形状。真正的兜底是 E2E 里
   「整页构件都在不在」（`lib_has_filterbar` / `#lib-list` 等）那批断言。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JS = os.path.join(ROOT, "web", "static", "js")

bad, ok = [], []


def all_js():
    return [os.path.join(JS, f) for f in sorted(os.listdir(JS))
            if f.endswith(".js")]


# ---------------------------------------------------------------- 模板扫描器
def template_end(src, start):
    """`src[start]` 必须是反引号（模板开头）。返回模板**结束**处的下标；没闭合返回 -1。

    与 JS 同规则地跳过：`\\` 转义、`${…}` 表达式（其中允许嵌套模板与字符串字面量）。
    """
    assert src[start] == "`"
    i, n = start + 1, len(src)
    while i < n:
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "`":
            return i
        if ch == "$" and i + 1 < n and src[i + 1] == "{":
            i += 2
            depth = 1
            while i < n and depth > 0:
                c = src[i]
                if c == "\\":
                    i += 2
                    continue
                if c == "`":                      # 表达式里的嵌套模板
                    j = template_end(src, i)
                    if j < 0:
                        return -1
                    i = j + 1
                    continue
                if c in "'\"" and c != "`":       # 字符串字面量（里面可能有 } 或 {）
                    q = c
                    i += 1
                    while i < n and src[i] != q:
                        if src[i] == "\\":
                            i += 1
                        i += 1
                    i += 1
                    continue
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                i += 1
            continue
        i += 1
    return -1


# ------------------------------------------------ ① HTML 注释里不许有反引号
hits = []
for path in all_js():
    s = io.open(path, encoding="utf-8").read()
    for m in re.finditer(r"<!--.*?-->", s, re.S):
        if "`" in m.group(0):
            ln = s[:m.start()].count("\n") + 1
            hits.append("%s:%d" % (os.path.basename(path), ln))
if hits:
    bad.append("HTML 注释块里出现了反引号（会提前结束模板字符串、把后面的 HTML "
               "甩到模板外）：%s —— 注释里想强调类名就直接写名字或用「」" % "、".join(hits))
else:
    ok.append("JS 里的 HTML 注释块没有反引号（模板不会被提前结束）")

# ------------------------------------------ ② `return <模板>` 必须干净结束
#: 模板结束后**允许**紧跟着的字符（表达式可以继续；反之为游离反引号/正文）
OK_AFTER = set(";).,+?:]} \t\r\n")
scanned = 0
truncated = []
for path in all_js():
    s = io.open(path, encoding="utf-8").read()
    for m in re.finditer(r"\breturn\s+(?=`)", s):
        scanned += 1
        tstart = s.index("`", m.end() - 1)
        tpos = template_end(s, tstart)
        ln = s[:m.start()].count("\n") + 1
        if tpos < 0:
            truncated.append("%s:%d（模板没闭合）" % (os.path.basename(path), ln))
            continue
        rest = s[tpos + 1:tpos + 2]
        if rest and rest not in OK_AFTER:
            truncated.append("%s:%d（模板后紧跟 %r —— 像是被提前结束了）"
                             % (os.path.basename(path), ln, rest))
if truncated:
    bad.append("有 `return <模板>` 的模板被提前结束 / 没闭合：%s" % "、".join(truncated))
else:
    ok.append("扫描了 %d 处 `return <模板>`，全部干净结束" % scanned)

# ------------------------------------------- ③ 用户可见文案里不许有 markdown 星号
# 来源（2026-10-15，遗留清单第 7 项）：好几处文案写了 `**粗体**` 的 markdown，
# 但界面是**纯文本 / 内联 HTML** 渲染 —— 星号会**原样显示**（截图里就是
# `**游戏目录**`）。注释里的星号无所谓（不渲染），所以要先把三类注释去掉：
#   ① /* … */（含 JSDoc） ② <!-- … -->（模板里的 HTML 注释，不渲染）
#   ③ // 行注释（只认前面不是 `:` 的 `//`，免得把 `https://` 当注释起点）
def _visible_src(s):
    # ⚠ 抹掉注释时**保留原有换行数** —— 否则报出来的行号会与真实文件错位，
    #   定位时得自己数，容易误伤（第一版就报了错位的行号）。
    def _blank(m):
        return "\n" * m.group(0).count("\n")
    s = re.sub(r"/\*.*?\*/", _blank, s, flags=re.S)
    s = re.sub(r"<!--.*?-->", _blank, s, flags=re.S)
    lines = []
    for ln in s.split("\n"):
        for m in re.finditer(r"(?<!:)//", ln):
            if ln[:m.start()].count('"') % 2 == 0 and \
                    ln[:m.start()].count("'") % 2 == 0:
                ln = ln[:m.start()]
                break
        lines.append(ln)
    return "\n".join(lines)


star_hits = []
for path in all_js():
    s = _visible_src(io.open(path, encoding="utf-8").read())
    for m in re.finditer(r"\*\*", s):
        ln = s[:m.start()].count("\n") + 1
        star_hits.append("%s:%d" % (os.path.basename(path), ln))
if star_hits:
    bad.append("用户可见文案里出现了 markdown 星号（会原样显示，界面不解析 "
               "markdown）：%s —— 要加粗用 <b>（HTML 渲染）或改用「」"
               % "、".join(sorted(set(star_hits))))
else:
    ok.append("用户可见文案里没有 markdown 星号（注释里的不计）")

# ------------------------------------------- ④ `API.xxx(` 必须是 API 上真实存在的方法
# 来源（2026-10-15，收口遗留时抓到的**真 bug**）：`library.js` 里写了
# `API.install(...)`，而 `app.js` 的 `API` 对象上**根本没有 `install` 这个方法**
# （只有 `libInstall`）→ 一点「切换到此版本」就抛
# `TypeError: API.install is not a function`，按钮从来没生效过。
# 既有断言只探测按钮**存在**，没人点过它，所以一直没暴露。
# → 静态扫一遍：所有 `API.<name>(` 里的 name 必须能在 app.js 的 API 字面量里找到。
_app_js = io.open(os.path.join(JS, "app.js"), encoding="utf-8").read()
# API 字面量：`const API = {` 到与之配对的 `};`（按大括号配平截取）
_apos = _app_js.index("const API")
_b0 = _app_js.index("{", _apos)
_d, _i = 0, _b0
while _i < len(_app_js):
    if _app_js[_i] == "{":
        _d += 1
    elif _app_js[_i] == "}":
        _d -= 1
        if _d == 0:
            break
    _i += 1
_api_lit = _app_js[_b0:_i]
# 方法名：`name(...) {` 或 `name: function` 或 `name: (...)=>`
_api_members = set(re.findall(r"(?:^|[,{\s])([A-Za-z_$][\w$]*)\s*\(", _api_lit))
_api_members |= set(re.findall(r"([A-Za-z_$][\w$]*)\s*:", _api_lit))

missing = []
for path in all_js():
    if os.path.basename(path) == "app.js":
        continue
    s = _visible_src(io.open(path, encoding="utf-8").read())
    for m in re.finditer(r"\bAPI\.([A-Za-z_$][\w$]*)\s*\(", s):
        if m.group(1) not in _api_members:
            ln = s[:m.start()].count("\n") + 1
            missing.append("%s:%d（API.%s）" % (os.path.basename(path), ln, m.group(1)))
if missing:
    bad.append("调用了 API 上**不存在**的方法（运行时必然 TypeError）：%s"
               % "、".join(sorted(set(missing))))
else:
    ok.append("所有 `API.xxx(` 都是 API 上真实存在的方法")

for line in ok:
    print("  PASS " + line)
for line in bad:
    print("  FAIL " + line)
print("\nJS 静态守卫：%d 项通过，%d 项失败" % (len(ok), len(bad)))
sys.exit(1 if bad else 0)

