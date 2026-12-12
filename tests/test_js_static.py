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


# --------------------------------- ⑤ 面向用户的文案里统一用 "…"，不用半角 "..."
# 半角三连点在中文界面里有两个具体问题（2026-10-31 梳理时发现 7 处）：
#   1) 项目里已有 73 处 "…"，同一界面两种省略号并存；
#   2) 三个半角点累积宽度比 "…" 大，窄按钮 / 占位符里会断行。
# 只扫**字符串字面量**里的，且跳过注释行 —— 注释里的 JSON 示例
# （如 `{"detail": "文件不存在: ..."}`）是文档，不是给用户看的文案。
ellipsis_bad = []
for path in all_js() + [os.path.join(ROOT, "web", "static", "index.html")]:
    try:
        text = io.open(path, encoding="utf-8").read()
    except OSError:
        continue                      # index.html 之类不存在就跳过
    for i, line in enumerate(text.splitlines(), 1):
        st = line.lstrip()
        if st.startswith(("//", "*", "/*")):
            continue                  # 注释行不算文案
        if re.search(r"""(["'])[^"'\n]*\.\.\.[^"'\n]*\1""", line):
            ellipsis_bad.append("%s:%d" % (os.path.basename(path), i))
if ellipsis_bad:
    bad.append("文案里用了半角省略号 `...`（请改成 `…`）：%s"
               % "、".join(sorted(set(ellipsis_bad))[:8]))
else:
    ok.append("界面文案的省略号统一是 `…`（没有半角 `...`）")

# --------------- ⑥ addEventListener 的第二参数必须是**函数引用**，不能是函数调用
# 真实事故（2026-10-31，本轮 P0-3 自己写出来的）：把
#     addEventListener("click", () => App.refreshWithFeedback({...}))
# 写成了
#     addEventListener("click",    App.refreshWithFeedback({...}))
# 漏掉 `() =>`。于是监听器不是"点了才跑"，而是**绑定那一刻就执行**：
#     bindEvents() → refreshWithFeedback() → load() → render() → bindEvents() → …
# **无限递归**，整页卡死。E2E 的表现是 `--dump-dom` 再也不触发、连卡 3 次，
# 而 `node --check` **完全通过**（语法合法）。
# → 静态扫：`addEventListener("<事件>", <大写对象>.<方法>(` 这种"逗号后直接调用对象方法"
#   一律报错。⚠ 只认**大写开头**的对象名（`App.` / `Library.` …）：
#   `debounceInput(() => …)` 这类**返回函数的工具**是小写开头，是合法写法，不能误报。
_ev_bad = []
for path in all_js():
    s = _visible_src(io.open(path, encoding="utf-8").read())
    for m in re.finditer(
            r"""addEventListener\(\s*["'][a-zA-Z]+["']\s*,\s*"""
            r"""[A-Z][\w$]*\.[\w$]+\s*\(""", s):
        ln = s[:m.start()].count("\n") + 1
        _ev_bad.append("%s:%d" % (os.path.basename(path), ln))
if _ev_bad:
    bad.append("addEventListener 的第二参数是**函数调用**（漏了 `() =>`，"
               "会在绑定时就执行 → 可能无限递归）：%s"
               % "、".join(sorted(set(_ev_bad))[:6]))
else:
    ok.append("addEventListener 的监听器都是函数引用（没有「绑定即执行」）")

# --------------- ⑦ 表单校验类提示不许用 error（2026-10-31，UI 审核 #50）
# 背景：toast 级别统计里 error 曾占 ~75%（171 处），其中一大半是**预期内的用户问题**：
# 「没选东西」「请先填」「得是整数」…… 全红一片会让用户对真正严重的错误脱敏。
# 本轮把 43 处降级成 warn（error 75% → 49%），并留这条守卫防回弹。
#
# 判据只认**明确的表单校验措辞**（宁可漏抓，不要误伤）：
#   「不能为空」「请先填」「得是整数」「未选择/没有选择」「一个都没」「没有勾选」
# 反例说明：plugins.js 的「插件文件被占用，请先关闭游戏后重试」**不是**表单校验，
# 是一次真实写失败的说明 —— 那个继续用 error 是对的，不能被抓。
_LEVEL_BAD = ("不能为空", "请先填", "得是整数", "未选择", "没有选择",
              "一个都没", "没有勾选", "未勾选")
_old_pages = ("versions.js", "snapshots.js")   # 已合并进「环境档案」，等 #46 删除，不再管
_lv_bad = []
for path in all_js():
    base = os.path.basename(path)
    if base in _old_pages:
        continue
    s = _visible_src(io.open(path, encoding="utf-8").read())
    for m in re.finditer(r"""toast\(\s*([^;]{0,160}?),\s*["']error["']\s*\)""", s):
        txt = m.group(1)
        if any(k in txt for k in _LEVEL_BAD):
            ln = s[:m.start()].count("\n") + 1
            _lv_bad.append("%s:%d「%s」" % (base, ln, " ".join(txt.split())[:32]))


def _level_scan(src):
    """给反向对照用：返回命中的消息片段（不读磁盘）。"""
    out = []
    for m in re.finditer(r"""toast\(\s*([^;]{0,160}?),\s*["']error["']\s*\)""", src):
        if any(k in m.group(1) for k in _LEVEL_BAD):
            out.append(" ".join(m.group(1).split())[:32])
    return out


# 反向对照：合成的违规写法必须被抓到（证明这条守卫有牙齿）
_fake_lv = _level_scan('toast("名字不能为空", "error"); '
                       'toast("请先填路径", "error"); '
                       'toast("保存失败：" + errText(e), "error");')
if _lv_bad:
    bad.append("表单校验类提示用了 error（应为 warn，避免对真正的错误脱敏）：%s"
               % "、".join(sorted(set(_lv_bad))[:6]))
elif len(_fake_lv) != 2:
    bad.append("★反向对照失败：合成的两条校验提示应被抓到，实际 %d 条（守卫失效）"
               % len(_fake_lv))
else:
    ok.append("表单校验类提示都用 warn（error 只留给真实失败；含反向对照）")

# --------------- ⑧ 顶层函数名不许跨文件重复（2026-10-31，本轮踩到的真坑）
# 真实事故：给 F5 快捷键写了个 `refreshCurrentPage()`，而 app.js 第 812 行
# **本来就有**一个同名函数 —— 它是 `switchPage()` 用来加载当前页的。
# 后声明的函数声明会**静默覆盖**前者（预解析提升），于是：
#     switchPage() → refreshCurrentPage() 变成"点一下刷新按钮"（或直接 toast 提示）
#     → **页面根本不再加载** → 各页空白 → 一连串 Cannot read properties of null
# `node --check` 完全通过（语法合法！），单测也全绿，只有 E2E 会崩，
# 而且崩的地方离真因很远（版本页的一个按钮）。所以必须有这条静态守卫。
_decl = {}
for path in all_js():
    base = os.path.basename(path)
    src = _visible_src(io.open(path, encoding="utf-8").read())
    for m in re.finditer(r"(?m)^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", src):
        _decl.setdefault(m.group(1), []).append(base)
_dup = {k: v for k, v in _decl.items() if len(v) > 1}
# 反向对照：合成的重复声明必须被抓到
_fake_dup = {}
for m in re.finditer(r"(?m)^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(",
                     "function dupThing() {}" + chr(10)
                     + "async function dupThing() {}"):
    _fake_dup.setdefault(m.group(1), []).append("x")
if _dup:
    bad.append("顶层函数名跨文件重复（后声明的会**静默覆盖**前一个）：%s"
               % "、".join("%s(%s)" % (k, "/".join(v)) for k, v in sorted(_dup.items())[:6]))
elif len(_fake_dup) != 1:
    bad.append("★反向对照失败：合成的重复函数声明应被抓到（守卫失效）")
else:
    ok.append("顶层函数名没有跨文件重复（不会静默覆盖，含反向对照）")

# --------------- ⑨ 工具条必须带基础类 `.toolbar`（2026-10-31，UI 审核 #39）
# 真实状况（改前）：模组页写的是 `class="mods-toolbar"`、插件页/插件库/环境档案写的是
# `class="toolbar"` —— 同一个位置在两页长得不一样（一个像"卡"、一个像"条"），
# 而且 `tools/_probe_ui_audit.py` 按 `.toolbar` 找工具条，模组页量出来 tbH=0，
# 等于这项体检**一直在空转**（"工具条高度/是否换行"根本没测到）。
# 判据：类名里出现 toolbar 字样的，token 里必须有独立的 `toolbar`。
_tb_bad, _tb_n = [], 0
for path in all_js():
    base = os.path.basename(path)
    if base in _old_pages:
        continue
    s = _visible_src(io.open(path, encoding="utf-8").read())
    for m in re.finditer(r'class="([^"]*)"', s):
        toks = m.group(1).split()
        if not any("toolbar" in t for t in toks):
            continue
        _tb_n += 1
        if "toolbar" not in toks:
            ln = s[:m.start()].count("\n") + 1
            _tb_bad.append("%s:%d「%s」" % (base, ln, m.group(1)))


def _tb_scan(src):
    """给反向对照用：返回不合规的工具条类名（不读磁盘）。"""
    out = []
    for m in re.finditer(r'class="([^"]*)"', src):
        toks = m.group(1).split()
        if any("toolbar" in t for t in toks) and "toolbar" not in toks:
            out.append(m.group(1))
    return out


_fake_tb = _tb_scan('<div class="mods-toolbar">…</div>'
                    '<div class="toolbar toolbar-packs">…</div>')
if _tb_bad:
    bad.append("工具条没带基础类 `.toolbar`（样式/几何探针都按它对齐，会静默漏测）：%s"
               % "、".join(_tb_bad[:6]))
elif len(_fake_tb) != 1:
    bad.append("★反向对照失败：合成的 `mods-toolbar` 应被抓到（守卫失效），实际 %d 条"
               % len(_fake_tb))
elif _tb_n < 4:
    bad.append("★工具条只找到 %d 处（应 ≥4），扫描可能失效" % _tb_n)
else:
    ok.append("工具条都带基础类 `.toolbar`（%d 处，含反向对照）" % _tb_n)

# -------- 跨页面函数引用：调了「本页没加载的脚本里定义的函数」--------
# 实例（2026-12-13 复发）：player.js 调了 app.js 里的 confirmDialog，
# 而 player.html 只加载 ctxmenu.js + player.js → 点一下就 ReferenceError。
# 这类错误 node --check 查不出来（语法合法），单测也测不到（那行没被执行）。
def _defs(src):
    """本文件里定义的函数名。

    三种形态都要认（第一版只认前两种，把 `var errText = function` 判成"外部"，
    对 player.js 产生 68 处误报）：
      1. `function NAME(`           顶层/嵌套函数声明
      2. `window.NAME =`           显式挂全局
      3. `var|let|const NAME = function` / `= (…) =>`   函数表达式
    """
    names = set(re.findall(r'^\s*function\s+([A-Za-z_$][\w$]*)', src, re.M))
    names |= set(re.findall(r'^\s*window\.([A-Za-z_$][\w$]*)\s*=', src, re.M))
    names |= set(re.findall(
        r'^\s*(?:var|let|const)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?'
        r'(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)', src, re.M))
    # `NAME: function` / `NAME: async function`（对象字面量里的方法，PD.xxx 就这种）
    names |= set(re.findall(
        r'^\s{2,}([A-Za-z_$][\w$]*)\s*:\s*(?:async\s+)?function\b', src, re.M))
    return names


def _scripts_of(html_name):
    """页面实际加载的 js 文件名（按 <script src>）。"""
    hp = os.path.join(ROOT, "web", "static", html_name)
    if not os.path.isfile(hp):
        return []
    h = io.open(hp, encoding="utf-8", errors="replace").read()
    return [os.path.basename(m.split("?")[0])
            for m in re.findall(r'<script[^>]+src="([^"]+)"', h)]


_PAGE_JS = {"player.html": "player.js", "index.html": "app.js"}
_cross_bad = []
for _html, _main in _PAGE_JS.items():
    _loaded = _scripts_of(_html)
    if _main not in _loaded:
        continue                      # 页面结构变了，跳过（不误报）
    if "app.js" in _loaded:
        continue                      # 自己就加载了 app.js，不存在这个问题
    _avail = set()
    for _js in _loaded:
        _fp = os.path.join(JS, _js)
        if os.path.isfile(_fp):
            _avail |= _defs(io.open(_fp, encoding="utf-8",
                                    errors="replace").read())
    _app_defs = _defs(io.open(os.path.join(JS, "app.js"), encoding="utf-8",
                              errors="replace").read())
    _lonely = _app_defs - _avail
    _src = io.open(os.path.join(JS, _main), encoding="utf-8",
                   errors="replace").read()
    # 去掉注释再找调用，避免把注释里提到的函数名当成 bug
    _code = re.sub(r'/\*[\s\S]*?\*/', '', _src)
    _code = re.sub(r'^\s*//.*$', '', _code, flags=re.M)
    for _fn in sorted(_lonely):
        if re.search(r'(?<![\w$.])' + re.escape(_fn) + r'\s*\(', _code):
            _cross_bad.append("%s 调了 %s()，但 %s 没有加载 app.js"
                              % (_main, _fn, _html))

# 反向对照：合成一段调外部函数的代码，守卫必须抓到，否则说明正则失效
_fake_code = 'if (!await confirmDialog("x", "y")) return;'
_fake_hit = bool(re.search(r'(?<![\w$.])confirmDialog\s*\(', _fake_code))
if not _fake_hit:
    bad.append("★反向对照失败：合成的 confirmDialog 调用没被抓到（守卫失效）")
elif _cross_bad:
    bad.append("跨页面函数引用（会 ReferenceError）：" + "；".join(_cross_bad[:5]))
else:
    ok.append("没有跨页面函数引用（player.js 不调 app.js 独有函数，含反向对照）")

for line in ok:
    print("  PASS " + line)
for line in bad:
    print("  FAIL " + line)
print("\nJS 静态守卫：%d 项通过，%d 项失败" % (len(ok), len(bad)))
sys.exit(1 if bad else 0)

