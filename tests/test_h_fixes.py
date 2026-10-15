# -*- coding: utf-8 -*-
"""H1–H4 回归（2026-10-08）：插件库改名 / 配置名继承 / 切范围刷新 / 滚动不归零。

## 四条各自的判据
- **H1** 插件库页要有「改名」入口，且**与插件管理页共用同一份覆盖表** ——
  核心契约是「同一个插件在两页显示同一个名字」。这里打**真实端点**
  （`/api/plugins/name-override` 写、`/api/library` 与 `/api/plugins` 都读），
  证明共用的是**一份** store，而不是各存各的。
- **H2** 库页「配置」那格要显示**插件名**（自定义名 / 翻译名口径同插件行），
  文件名不能丢（放 `title`）。后端字段（`display_name` / `config_basename`）
  用真实接口取；前端模板串用静态断言钉住。
- **H3** 切作用范围 → 配置编辑页必须**强制重读**（`Editor.loadTree(force)`）。
  根因是 `loadTree` 非 force 时复用 `this._tree`。静态断言钉调用链。
- **H4** 点配置时 `renderTree()` 整体替换滚动容器 → `scrollTop` 归零。
  断言 `renderTree` / `renderShell` 都保存并还原 `scrollTop`。

> H3/H4 是**纯前端行为**：静态断言只能钉「调用链没被改回去」，
> 真实效果由 `tests/e2e_ui.py`（真实 DOM）覆盖 —— 别拿静态当行为证据。

## 隔离三重（项目硬约定）
改 `DATA_DIR` 时必须同改 `SETTINGS_PATH` 与 `translator.cache_path` 并清缓存。
"""
import atexit
import io
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient                 # noqa: E402
from web import api                                       # noqa: E402
from configview import plugin_library as lib_mod          # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_hfix_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


# ---- 隔离三重 ----
api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_upload")
api.TMP_IMPORT_DIR = os.path.join(api.DATA_DIR, ".tmp_import")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""

client = TestClient(api.app, raise_server_exceptions=False)


def build_game(tmp):
    game = os.path.join(tmp, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "patches", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        w(os.path.join(game, n), "MZ fake loader")
    w(os.path.join(dl, "d2rloader.toml"), "[general]\n")
    return game


GAME = build_game(ROOT)
api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": GAME,
                      "current_scope": "global", "theme": "light"}
api.state.translator.settings = api.state.settings
api.state._pm_cache.clear()

lib = lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))
lib.ensure_dirs()
PLUGINS_DIR = os.path.join(GAME, "d2rloader", "plugins")

# ==========================================================================
# 造一条库条目（带出厂配置，供 H2 的 config_basename 用）
# ==========================================================================
SRC = w(os.path.join(ROOT, "src", "d2rl-alpha.dll"), "MZ" + "A" * 64)
r_imp = client.post("/api/library/import", json={"paths": [SRC]})
_added = (r_imp.json() or {}).get("added") or []
check("[H1] 起点：库里有 1 条（真实接口入库）",
      r_imp.status_code == 200 and len(_added) == 1,
      "%s %s" % (r_imp.status_code, r_imp.text[:120]))
STEM = _added[0]["stem"] if _added else "d2rl-alpha"
LIB_NAME = _added[0]["lib_name"] if _added else "d2rl-alpha.dll"

# 给这条挂一份出厂配置（pkgs/<stem>/<name>.toml + 索引 config_name）
CFG_NAME = "alpha-range.toml"
w(os.path.join(lib.pkg_dir(STEM), CFG_NAME), "[a]\nx = 1\n")
_idx = lib.load_index()
for _e in _idx["entries"]:
    if _e.get("stem") == STEM:
        _e["config_name"] = CFG_NAME
lib.save_index(_idx)


def lib_entry():
    """走真实接口取库条目（界面真正用的那个）。"""
    d = client.get("/api/library", params={"scope": "global"}).json()
    for e in d.get("entries", []):
        if e.get("stem") == STEM:
            return e
    return None


# ==========================================================================
# H2（后端前提）：库条目同时给出 display_name 与 config_basename
# ==========================================================================
ent0 = lib_entry()
check("[H2] 起点：库接口取到该条目",
      bool(ent0), str(ent0)[:160])
check("[H2] 库条目带 config_basename（H2 的 title 用它）",
      bool(ent0) and ent0.get("config_basename") == CFG_NAME,
      str((ent0 or {}).get("config_basename")))
check("[H2] 库条目带 display_name（H2 的正文用它）",
      bool(ent0) and bool(ent0.get("display_name")),
      str((ent0 or {}).get("display_name")))

# ==========================================================================
# H1（后端契约）：覆盖表是**一份**，两页都读它
# ==========================================================================
NEWNAME = "我的自定义名"
r_ov = client.post("/api/plugins/name-override",
                   json={"stem": STEM, "text": NEWNAME})
check("[H1] 写入覆盖表（插件管理页那个端点）200",
      r_ov.status_code == 200
      and (r_ov.json().get("overrides") or {}).get(STEM) == NEWNAME,
      r_ov.text[:160])

api.state._pm_cache.clear()
ent1 = lib_entry()
check("[H1] ★库页条目 display_name 跟着变成覆盖名（两页共用）",
      bool(ent1) and ent1.get("display_name") == NEWNAME,
      str((ent1 or {}).get("display_name")))
check("[H1] ★库页条目 name_source = override",
      bool(ent1) and ent1.get("name_source") == "override",
      str((ent1 or {}).get("name_source")))

# 让插件进入使用目录 → /api/plugins 才列得出来（证明两页读的是同一份）
client.post("/api/library/install",
            json={"lib_name": LIB_NAME, "value": "1", "scope": None})
api.state._pm_cache.clear()
d_pl = client.get("/api/plugins", params={"scope": "global"}).json()
by_stem = {p["stem"]: p for p in d_pl.get("plugins", [])}
pa = by_stem.get(STEM)
check("[H1] ★插件管理页对同一 stem 显示**同一个**名字",
      bool(pa) and pa.get("display_name") == NEWNAME,
      str((pa or {}).get("display_name")))
check("[H1] ★两页名源一致（都是 override）",
      bool(pa) and pa.get("name_source") == "override"
      and bool(ent1) and ent1.get("name_source") == "override",
      "plugins=%s library=%s" % ((pa or {}).get("name_source"),
                                 (ent1 or {}).get("name_source")))

# 覆盖文件真的只有一份（不是两页各写各的）
_ov_path = api._name_overrides_path()
_ov = api.load_overrides(_ov_path)
check("[H1] ★覆盖只落在一份 name_overrides.json 里",
      isinstance(_ov, dict) and _ov.get(STEM) == NEWNAME,
      "%s -> %s" % (_ov_path, _ov))

# 清空 = 删除覆盖 → 两页一起回退
client.post("/api/plugins/name-override", json={"stem": STEM, "text": ""})
api.state._pm_cache.clear()
ent2 = lib_entry()
check("[H1] ★清空后库页回退自动名（name_source=auto）",
      bool(ent2) and ent2.get("name_source") == "auto"
      and ent2.get("display_name") != NEWNAME,
      str((ent2 or {}).get("display_name")))
d_pl2 = client.get("/api/plugins", params={"scope": "global"}).json()
pa2 = {p["stem"]: p for p in d_pl2.get("plugins", [])}.get(STEM)
check("[H1] ★清空后插件页也一起回退（两页仍一致）",
      bool(pa2) and pa2.get("name_source") == "auto"
      and bool(ent2) and ent2.get("name_source") == "auto",
      "plugins=%s library=%s" % ((pa2 or {}).get("name_source"),
                                 (ent2 or {}).get("name_source")))

# ==========================================================================
# 静态断言：前端调用链（H1 入口 / H2 模板 / H3 force / H4 滚动）
# ==========================================================================
def read(*parts):
    with io.open(os.path.join(PROJECT_ROOT, "web", "static", "js", *parts),
                 "r", encoding="utf-8") as f:
        return f.read()


APP_JS = read("app.js")
EDITOR_JS = read("editor.js")
LIBRARY_JS = read("library.js")
PLUGINS_JS = read("plugins.js")


def fn_braces(src, header):
    """按**花括号配对**截出 `header` 开头的那一块（含 header 本身）。

    为什么不用「找下一个固定结束标记」那种写法（旧的 `fn_body`）—— 两个坑：

    1. **下标口径**：`src.find(end, i)` 返回的 `j` 是**绝对**下标，若拿它当长度
       写成 `src[i:i + j]`，实际是从 `2*i` 起截 → **多截 i 个字符**（`i` 通常是
       几千），函数**后面**的代码全被算成"函数体"，断言被稀释成
       「整个文件里存在某串字符」。本实现只用**绝对**下标 `i` / `k`，不混用口径。
    2. **标记脆性**：`end` 形如 `"\\n  },"` 是**固定文本**，函数体内若出现同形文本
       （内嵌对象 / 回调）就会**提前截断** → 同样假绿。数花括号把两个问题一起绕开。

    正确性依据：13 个调用点已用 **Node 分词器**（跳过字符串 / 模板串 / `${` / 注释）
    交叉校验，截取结果全部落在方法真正的收尾 `}` 上、其后紧跟 `,`（对象字面量成员
    的收尾）；且被断言的 30 个 needle 字面量**全部**落在本函数区间内
    （"只因多截才找得到"的 needle = 0）→ 换用它是对断言的**纯收紧**。

    已知边界：若函数体内出现**花括号不成对**的字符串字面量（如 `'{'`），数括号会失准。
    本文件这 13 处不存在这种情况（已实测）。
    """
    i = src.find(header)
    if i < 0:
        return ""
    depth = 0
    started = False
    for k in range(i, len(src)):
        c = src[k]
        if c == "{":
            depth += 1
            started = True
        elif c == "}":
            depth -= 1
            if started and depth == 0:
                return src[i:k + 1]
    return src[i:]


# ---- H3：切范围 → 强制重读 ----
check("[H3] ★switchScope 里 refreshCurrentPage 传了 force=true",
      "refreshCurrentPage(true)" in fn_braces(
          APP_JS, "async function switchScope(key) {"),
      fn_braces(APP_JS, "async function switchScope(key) {")[:200])
check("[H3] ★refreshCurrentPage 把 force 透传给 Editor.loadTree",
      "Editor.loadTree(force)" in fn_braces(
          APP_JS, "async function refreshCurrentPage(force) {"),
      fn_braces(APP_JS, "async function refreshCurrentPage(force) {")[:200])
check("[H3] ★editor.loadTree 在非 force 时才复用缓存（force 真生效）",
      "if (!force && this._tree" in fn_braces(
          EDITOR_JS, "async loadTree(force) {"),
      fn_braces(EDITOR_JS, "async loadTree(force) {")[:200])
check("[H3] 换游戏目录也强制重读（同一类「范围变了」）",
      "refreshCurrentPage(true)" in fn_braces(
          APP_JS, "async function setGameDir(gameDir) {"),
      "setGameDir 未强制重读")

# ---- H4：滚动位置保存 / 还原 ----
_rt = fn_braces(EDITOR_JS, "renderTree() {")
check("[H4] ★renderTree 重建前记住 scrollTop",
      "const top = box.scrollTop" in _rt, _rt[:200])
# ★ 2026-10-11：还原方式从「同步写回」改成 `restoreScroll()` ——
#   同步写在 innerHTML 之后，布局未重算时赋一个**超出可滚动范围**的值会被
#   浏览器静默钳到 0（就是「点文件后列表跳回顶部」那个现象）。
#   现在是「立即 + 下一帧」各还原一次。守卫跟着更新，并**加强**：
#   除了「renderTree 有调用」，还要求 restoreScroll 本体确实双重还原。
check("[H4] ★renderTree 重建后还原 scrollTop（走 restoreScroll）",
      "this.restoreScroll(box, top)" in _rt, _rt[:200])
_rs = fn_braces(EDITOR_JS, "renderShell() {")
check("[H4] ★renderShell 也保存并还原 scrollTop（整页重建那条路）",
      "scrollTop" in _rs and "prevTop" in _rs
      and "this.restoreScroll(box, prevTop)" in _rs,
      _rs[-240:])
_rsc = fn_braces(EDITOR_JS, "restoreScroll(box, top) {")
check("[H4] ★restoreScroll 是双重还原（立即 + 下一帧）",
      "box.scrollTop = top" in _rsc
      and "requestAnimationFrame" in _rsc,
      _rsc[:260])

# ---- H1：库页有改名入口，走**索引寻址** + 共用 setPluginName ----
check("[H1] ★库页行渲染出改名按钮",
      "Library.editNameByIndex(${i})" in LIBRARY_JS, "library.js 无改名按钮")
check("[H1] ★库页改名走 API.setPluginName（插件管理页那个端点）",
      "API.setPluginName(stem, text)" in fn_braces(
          LIBRARY_JS, "async saveName() {"),
      fn_braces(LIBRARY_JS, "async saveName() {")[:200])
check("[H1] 插件管理页仍走同一个端点（回归）",
      "API.setPluginName(p.stem, text)" in fn_braces(
          PLUGINS_JS, "async saveName() {")
      or "API.setPluginName(" in PLUGINS_JS,
      "plugins.js 未用 setPluginName")

# ---- H2：配置那格显示插件名、文件名进 title ----
_cfg = fn_braces(LIBRARY_JS, "configHtml(e, cfg) {")
check("[H2] ★配置正文用 display_name（继承插件名）优先于裸文件名",
      "e.display_name || e.stem || e.config_basename" in _cfg, _cfg[:260])
check("[H2] ★文件名没丢：config_basename 进了 title 属性",
      "title=\"${esc2(e.config_basename" in _cfg, _cfg[:260])


# ==========================================================================
# H6f（2026-10-08）：配置编辑页三处 —— 左栏拖宽 / 配置名翻译 / 分组头翻译
# ==========================================================================
# ---- A：左栏拖宽 ----
# 真实拖拽行为（PointerEvent 拖），静态断言只能钉「常量 + 钳制链没被改回去」。
# ★ 2026-10-11（问题 2「插件窗口过小」）：下限由 200 抬到 240 ——
#   200px 装不下「开关 + 名称 + 四个 26px 行内按钮」，按钮会被挤到换行。
#   **意图没变**（边界常量必须存在、且下限不许低于「装得下一行」）。
#   所以这里不断言字面 200，而是断「下限 >= 240 且 <= 400」——
#   守卫比原来更严：既能挡住下限被改小，也能挡住它被抬到没意义。
def _side_min():
    m = re.search(r"SIDE_W_MIN:\s*(\d+)", EDITOR_JS)
    return int(m.group(1)) if m else -1

def _side_max():
    m = re.search(r"SIDE_W_MAX:\s*(\d+)", EDITOR_JS)
    return int(m.group(1)) if m else -1

# ★ 2026-10-11（二轮问题 2「用户点名移除上限」）：SIDE_W_MAX 常量已删。
#   上限改成 sideWidthCap() = 视口宽 − 8 —— 只挡「拖出窗口」这种物理上
#   无意义的值，不再有 600 的业务上限。守卫反过来钉：**不许再把上限加回来**。
#   ⚠ 匹配**定义形态**（`SIDE_W_MAX:`）而不是裸名字 —— editor.js 里的
#   说明注释会提到旧常量名（"SIDE_W_MAX=600 已删"），裸匹配会误伤。
def _has_const(src, name):
    return re.search(name + r"\s*:", src) is not None

check("[H6f-A] 宽度记忆键/边界常量齐（键名 d2rl.editorSideWidth，下限 >=240）"
      "，★上限常量必须已删除（二轮问题 2 移除）",
      'SIDE_W_KEY: "d2rl.editorSideWidth"' in EDITOR_JS
      and 240 <= _side_min() <= 400
      and not _has_const(EDITOR_JS, "SIDE_W_MAX")
      and not _has_const(EDITOR_JS, "SIDE_W_MAIN_MIN"),
      "下限=%s（SIDE_W_MAX/SIDE_W_MAIN_MIN 定义必须不存在）" % _side_min())
_rdw = fn_braces(EDITOR_JS, "readSideWidth() {")
check("[H6f-A] ★readSideWidth 非法/缺失回默认 300（不把 NaN 带进 CSS）",
      "if (!v) v = 300" in _rdw, _rdw[:220])
check("[H6f-A] ★readSideWidth 读回时钳制到 [MIN, 当前上限]",
      "Math.max(this.SIDE_W_MIN, Math.min(this.sideWidthCap(), v))" in _rdw,
      _rdw[:220])
_capf = fn_braces(EDITOR_JS, "sideWidthCap() {")
check("[H6f-A] ★上限 = 视口宽 − 8（自由拖拽，只挡拖出窗口；不含 600 旧上限）",
      "innerWidth" in _capf and "SIDE_W_MAX" not in _capf
      and "SIDE_W_MAIN_MIN" not in _capf
      and "- 8" in _capf, _capf[:260])
# ★ 二轮问题 2：恢复默认布局按钮 —— 上限没了，拖过头得有一键归位
check("[H6f-A] ★「恢复默认布局」按钮存在且接了 resetLayout",
      'onclick="Editor.resetLayout()"' in EDITOR_JS, "按钮缺失")
# ---- 三轮问题 1（2026-10-11）：启动默认页 = editor，旧插件页不得残留 ----
_IDX_HTML = io.open(os.path.join(PROJECT_ROOT, "web", "static", "index.html"),
                    encoding="utf-8").read()
check("[三轮1] ★index.html 默认激活页 = page-editor（page-plugins 不得带 active）",
      'id="page-editor" class="page active"' in _IDX_HTML
      and 'id="page-plugins" class="page active"' not in _IDX_HTML,
      "默认激活页写错或旧页还在激活态")
check("[三轮1] ★init() 启动显式渲染编辑页（不靠 HTML 写死的 active）",
      "switchPage(\"editor\")" in APP_JS
      and "Editor.render({ tab_id: null, data: null })" in APP_JS
      and "switchPage(\"plugins\")" not in APP_JS,
      "app.js 里不得再有 switchPage(\"plugins\")")
# ---- 三轮问题 3（2026-10-11）：搜索 / 译名对照 / 详情卡 / 打开配置 ----
check("[三轮3] ★左栏插件搜索框存在且有输入监听（bindPlugSearch）",
      'id="side-plug-search"' in EDITOR_JS
      and "bindPlugSearch()" in EDITOR_JS
      and "_plugSearch" in EDITOR_JS, "搜索框或过滤逻辑缺失")
check("[三轮3] ★译名/文件名两行对照（side-plug-sub 小字文件名）",
      "side-plug-sub" in EDITOR_JS and "side-plug-info" in EDITOR_JS
      and "side-plug-sub" in io.open(os.path.join(
          PROJECT_ROOT, "web", "static", "css", "style.css"),
          encoding="utf-8").read(), "对照行或样式缺失")
# ---- B1 定位分化（2026-10-13，用户拍板 A 方案）----
#   ⚠ 本节**取代**原来的「[三轮3] 详情卡全量扩容」守卫：详情卡与行内四按钮
#     按用户决定移到插件管理页（那里是全量操作台）。方向必须**反转**着写
#     —— 断「侧栏不再有」+「能力仍在管理页」，不能简单删掉断言：
#     删掉等于以后把它们加回来也没人拦。
check("[B1] ★编辑页侧栏不再有详情卡与行内管理按钮（已移至插件管理页）",
      "side-detail" not in EDITOR_JS and "side-act" not in EDITOR_JS,
      "侧栏仍有详情卡/行内按钮的引用")
check("[B1] ★侧栏「打开配置」必须绑 onclick（死按钮教训继续生效）",
      'onclick="Plugins.openConfigByIndex(' in EDITOR_JS,
      "打开配置没接行为（旧死按钮只有文案没有 onclick）")
check("[B1] ★管理页保留改名/挪库/删除三个操作按钮（能力一个不少）",
      "重命名" in PLUGINS_JS and "挪到插件库" in PLUGINS_JS
      and "从使用目录删除" in PLUGINS_JS,
      "管理页操作按钮缺失")
# ---- 问题 2（2026-10-11）：tooltip 的视口避让 ----
# ⚠️ 本文件的 ROOT 是**测试沙盒**（tempfile.mkdtemp），项目根是
#    PROJECT_ROOT —— 读项目文件必须用后者，否则会去沙盒里找而报 FileNotFound。
_TIP_JS = io.open(os.path.join(PROJECT_ROOT, "web", "static", "js",
                               "tooltip.js"), encoding="utf-8").read()
_TIP_CSS = io.open(os.path.join(PROJECT_ROOT, "web", "static", "css",
                                "tooltip.css"), encoding="utf-8").read()


def _fn_braces_tip(src, sig):
    i = src.index(sig)
    j = src.index("{", i)
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return src[i:]


_place = _fn_braces_tip(_TIP_JS, "function place(")

# ★ 这里断「三段都在」而不是「行为」—— 行为已由 DOM E2E 的
#   p2_tip_in_viewport 覆盖。原因是算出来的：place() 里三段避让
#   **互为兜底** —— 删掉右翻面后 left = VW + 4，贴边钳制的 Math.min
#   立刻把它拉回视口内，结果完全一样。所以「删单段要能打红」
#   在数学上做不到。这里断**结构**，防止将来有人「简化」掉某一段
#   而无人察觉。
check("[问题2] ★tooltip 有右翻面（指针靠右时翻到左侧）",
      "if (left + r.width + M > vw) left = x - GAP - r.width;" in _place,
      _place[:400])
check("[问题2] ★tooltip 有下翻面（指针靠下时翻到上方）",
      "if (top + r.height + M > vh) top = y - GAP - r.height;" in _place,
      _place[:400])
check("[问题2] ★tooltip 有贴边钳制（兜底：越界时拉回视口）",
      "left = Math.max(M, Math.min(left, vw - r.width - M));" in _place
      and "top = Math.max(M, Math.min(top, vh - r.height - M));" in _place,
      _place[:400])
check("[问题2] ★tooltip 不吃掉点击（pointer-events:none）",
      "pointer-events: none;" in _TIP_CSS, "tooltip.css")
check("[问题2] ★tooltip 有显示延迟（扫过一排按钮时不该闪）",
      "const DELAY = 350;" in _TIP_JS, "显式值，不靠猜")
# 顶层 const 不会自动挂到 window —— 不显式挂的话页面与 E2E 都拿不到
check("[问题2] ★TIP 显式挂到 window（顶层 const 不会自动挂）",
      "window.TIP = TIP;" in _TIP_JS, "window.TIP = TIP 缺失")

# ---- 问题 1（2026-10-11）：侧栏垂直方向也要可拖拽 ----
# ★ 二轮问题 2：上限（SIDE_H_MAX_RATIO=0.7）已按用户要求移除 ——
#   垂直方向同样只受物理边界（侧栏高度 − 8）约束。守卫钉「不许加回来」。
check("[问题1] 垂直拖拽的常量齐（记忆键 + 下限），★上限常量必须已删除",
      'SIDE_H_KEY: "d2rl.editorPlugHeight"' in EDITOR_JS
      and "SIDE_H_MIN: 72" in EDITOR_JS
      and not _has_const(EDITOR_JS, "SIDE_H_MAX_RATIO"),
      "常量缺失或旧上限还在")
# ★ 2026-10-13：垂直拖拽的实现抽到了通用的 `_bindSplitDrag(cfg)`（未归类段复用同一套），
#   所以这两条守卫改为钉**通用实现**，并额外钉一条「插件段确实按 top 锚定接入」的契约 ——
#   否则 wrapper 传错参数（anchor 写反、cap 传错）时守卫会放过。
_bvr = fn_braces(EDITOR_JS, "_bindSplitDrag(cfg) {")
check("[问题1] ★垂直拖拽高度被钳制在 [MIN, 上限]（拖不出范围）",
      "Math.max(cfg.min" in _bvr and "cfg.cap()" in _bvr, _bvr[:260])
check("[问题1] ★拖拽中禁选文本，pointercancel / blur 都兜底解绑",
      "editor-resizing" in _bvr
      and 'removeEventListener("pointercancel", onUp)' in _bvr
      and 'addEventListener("blur", onUp)' in _bvr, _bvr[:400])
_wrap = fn_braces(EDITOR_JS, "bindSideVResizer() {")
check("[问题1] ★插件段仍以 top 锚定 + 自己的上限接入通用绑定",
      "_bindSplitDrag" in _wrap and 'anchor: "top"' in _wrap
      and "this.plugHeightCap()" in _wrap and "this.SIDE_H_MIN" in _wrap,
      _wrap[:300])
check("[问题1] ★读回高度要钳制（非法记忆值不能直接进 CSS）",
      "Math.max(this.SIDE_H_MIN" in fn_braces(EDITOR_JS, "readPlugHeight() {"),
      fn_braces(EDITOR_JS, "readPlugHeight() {")[:220])

_bz = fn_braces(EDITOR_JS, "bindResizer() {")
check("[H6f-A] ★拖动时钳制在 [MIN, 当前上限]（拖不出范围）",
      "Math.max(this.SIDE_W_MIN," in _bz
      and "Math.min(this.sideWidthCap(), w)" in _bz, _bz[:260])
check("[H6f-A] ★拖动期间给 body 加/去 editor-resizing（user-select:none，不刷蓝）",
      'classList.add("editor-resizing")' in _bz
      and 'classList.remove("editor-resizing")' in _bz, _bz[:260])
_rz_i = _rs.find('class="editor-resizer"')
_rz_tag = _rs[_rz_i - 5:_rs.find(">", _rz_i) + 1] if _rz_i >= 0 else ""
check("[H6f-A] ★拖拽条是独立元素（自身无 onclick → 点它不会误触开文件）",
      "<div" in _rz_tag and "editor-resizer" in _rz_tag
      and "onclick" not in _rz_tag, _rz_tag[:200])
check("[H6f-A] 打开文件仍由 .file-row 的 onclick 触发（未被拖拽条顶替）",
      "openFromTreeByIndex(${i})" in fn_braces(
          EDITOR_JS, "treeRowsHtml() {"),
      "文件行的 opener 不见了")
check("[H6f-A] 松手把宽度写回本地（saveSideWidth）",
      "this.saveSideWidth(" in _bz, _bz[:260])
# ★兜底（2026-10-08）：pointerup 万一没送达（拖出窗口/切走再松手）也要收尾，
#   否则 .editor-resizing（user-select:none）残留 → 整页选不中文字。
check("[H6f-A] ★兜底：pointercancel 也绑收尾（触控/触笔被系统取消）",
      'document.addEventListener("pointercancel", onUp)' in _bz, _bz[:340])
check("[H6f-A] ★兜底：窗口 blur 也绑收尾（拖出窗口后失焦，防卡住）",
      'window.addEventListener("blur", onUp)' in _bz, _bz[:340])
check("[H6f-A] ★兜底收尾会**解绑** cancel/blur（不残留监听）",
      'document.removeEventListener("pointercancel", onUp)' in _bz
      and 'window.removeEventListener("blur", onUp)' in _bz, _bz[:340])
check("[H6f-A] ★兜底收尾摘掉 .editor-resizing（user-select:none 不残留）",
      'document.body.classList.remove("editor-resizing")' in _bz, _bz[:340])


def read_css():
    with io.open(os.path.join(PROJECT_ROOT, "web", "static", "css", "style.css"),
                 "r", encoding="utf-8") as f:
        return f.read()


STYLE_CSS = read_css()
check("[H6f-A] CSS：.editor-side 宽度由 --eside-w 驱动（不是写死 300）",
      "flex-basis: var(--eside-w, 300px)" in STYLE_CSS
      and "max-width: var(--eside-w, 300px)" in STYLE_CSS, "缺变量宽度")
check("[H6f-A] CSS：.editor-resizer 存在且光标为 col-resize",
      ".editor-resizer {" in STYLE_CSS and "col-resize" in STYLE_CSS,
      "缺拖拽条样式")
check("[H6f-A] CSS：拖动期间整页 user-select:none",
      "body.editor-resizing" in STYLE_CSS and "user-select: none" in STYLE_CSS,
      "缺禁选中规则")
# 窄屏隐藏：`.editor-resizer { display: none; }` 必须在 900px 媒体查询**之内**。
_mq = STYLE_CSS.find("@media (max-width: 900px)")
check("[H6f-A] ★CSS：窄屏(<=900px)堆叠时隐藏横向拖拽条",
      _mq >= 0
      and ".editor-resizer { display: none; }"
      in STYLE_CSS[_mq:_mq + 400],
      "窄屏未隐藏拖拽条")

# ---- B/C：配置名 / 分组头显示翻译（后端**只读缓存**，不联网）----
check("[H6f-B] 后端有 _cached_name_tr 只读缓存助手",
      hasattr(api, "_cached_name_tr"), "缺助手")

# 造文件：配置名（B）两份；段名（C）一份含「命中段 + 未命中段」两份 section。
api.state.settings["engine"] = "baidu"
api.state.settings["target_lang"] = "zh"
_ENG, _TGT = "baidu", "zh"
CFG_DIR = os.path.join(GAME, "d2rloader", "config")
NAME_FILE = w(os.path.join(CFG_DIR, "cfgtrfile.toml"), "# cfg tr\nenabled = true\n")
MISS_FILE = w(os.path.join(CFG_DIR, "cfgtrmiss.toml"), "# miss\nenabled = true\n")
# C 用：同一份里既有一个「缓存命中」的段、又有一个「未命中」的段 ——
# 才能三面夹住（命中显译文 / 未命中显原名）。
SEC_FILE = w(os.path.join(CFG_DIR, "cfgtrsec.toml"),
             "# sec\n[sectiontr]\nkey = 1\n\n[missingsec]\nk = 2\n")
_cfg_hit_txt, _sec_hit_txt = "配置名译文", "段名译文"
api.state.translator.cache[
    api.state.translator.cache_key(_ENG, _TGT, "cfgtrfile")] = _cfg_hit_txt
api.state.translator.cache[
    api.state.translator.cache_key(_ENG, _TGT, "sectiontr")] = _sec_hit_txt
api.state._pm_cache.clear()

_d = client.get("/api/files", params={"scope": "global"}).json()
_by_name = {f.get("name"): f for f in _d.get("files", [])}
f_hit = _by_name.get("cfgtrfile.toml")
f_miss = _by_name.get("cfgtrmiss.toml")
check("[H6f-B] 起点：/api/files 列出了这两份配置",
      bool(f_hit) and bool(f_miss),
      "hit=%s miss=%s" % (bool(f_hit), bool(f_miss)))
check("[H6f-B] ★命中缓存 → name_tr 是译文（配置名显示翻译）",
      bool(f_hit) and f_hit.get("name_tr") == _cfg_hit_txt,
      str((f_hit or {}).get("name_tr")))
check("[H6f-B] ★未命中 → name_tr 为空（前端回退原名，不显示空白/undefined）",
      bool(f_miss) and (f_miss.get("name_tr") or "") == "",
      repr((f_miss or {}).get("name_tr")))

# C：分组头段名。开一份含 [sectiontr]（命中）与 [missingsec]（未命中）的 TOML。
_r_open = client.post("/api/open", params={"path": SEC_FILE, "scope": "global"})
_tab_id = (_r_open.json() or {}).get("tab_id")
check("[H6f-C] 起点：/api/open 成功开了这份 TOML",
      _r_open.status_code == 200 and bool(_tab_id), _r_open.text[:160])
if _tab_id:
    _td = client.get("/api/tab/%s" % _tab_id).json()
    _groups = (_td.get("data") or {}).get("groups", [])
    _by_sec = {g.get("section"): g for g in _groups}
    g_hit = _by_sec.get("[sectiontr]")
    g_miss = _by_sec.get("[missingsec]")
    check("[H6f-C] ★命中缓存 → section_tr 是译文（分组头显示翻译）",
          bool(g_hit) and g_hit.get("section_tr") == _sec_hit_txt,
          str((g_hit or {}).get("section_tr")))
    check("[H6f-C] ★未命中 → section_tr 为空（前端回退原名段名）",
          bool(g_miss) and (g_miss.get("section_tr") or "") == "",
          repr((g_miss or {}).get("section_tr")))
    # 前端口径：section_tr 为空时用原标题，且原标题进 title（不丢）。
    _rg = fn_braces(EDITOR_JS, "renderGroups(data) {")
    check("[H6f-C] ★前端：section_tr 命中用译文、否则回退原名",
          "group.section_tr && String(group.section_tr).trim()" in _rg
          and "? group.section_tr : sectionName" in _rg, _rg[:300])
    check("[H6f-C] ★前端：真实段名进 title（不丢）",
          'title="${esc2(sectionName)}"' in _rg, _rg[:300])
    try:
        client.post("/api/tab/%s/force-close" % _tab_id)
    except Exception:
        pass

# B 前端口径：name_tr 命中用译文、否则回退原名；真实文件名进 title。
_tr_rows = fn_braces(EDITOR_JS, "treeRowsHtml() {")
check("[H6f-B] ★前端：name_tr 命中用译文、否则回退原名",
      "f.name_tr && String(f.name_tr).trim()" in _tr_rows
      and "? f.name_tr : f.name" in _tr_rows, _tr_rows[:320])
check("[H6f-B] ★前端：真实文件名进 title（不丢）",
      'title="${esc2(f.name)}"' in _tr_rows, _tr_rows[:320])


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
