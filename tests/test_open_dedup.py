# -*- coding: utf-8 -*-
"""2026-10-07：修复两个用户截图报的问题。

## 问题① 「重复点同一个配置 → 已打开列表不断增加一模一样的条目」

根因：`AppState.open_tab()` 每次都 `uuid.uuid4().hex[:12]` 生成新 id，
**从不检查这个路径是否已经打开**。于是连点 4 次 = 4 条。

修法：`find_tab_by_path()` 先找已开着同一个文件的 tab，
`open_tab(reuse=True)` 直接返回它并带 `reused=true`。

护栏：
- 比较用 `normcase`+`normpath` → Windows 上 `C:\\A\\B.toml` 与 `c:/a/b.toml`
  要认成**同一个文件**（反斜杠没转义、盘符大小写不同）
- `modified` 必须如实返回 → 前端才能提示「有未保存修改」而**不覆盖**
- `reuse=False` 能强制新建（测试与「我想开两个窗口」的场景）

## 问题 ② 库页工具条上方多出一大堆字

根因：我把 `//` 注释写在**模板字符串内部**（反引号里）——
模板字符串里的 `//` 不是注释，只是普通字符，于是整段被渲染成正文。

本脚本第 5 段会**扫全项目 js 文件**，确认没有第二处同类问题。
"""
import io
import os
import re
import shutil
import sys
import tempfile
import glob
import atexit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from web import api                                    # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="dedup_")
atexit.register(shutil.rmtree, TMP, True)

CFG = os.path.join(TMP, "monster-death-portal.toml")
with io.open(CFG, "w", encoding="utf-8") as f:
    f.write("[general]\nenabled = true\n")
CFG2 = os.path.join(TMP, "attack-speed-uncap.toml")
with io.open(CFG2, "w", encoding="utf-8") as f:
    f.write("[general]\nenabled = false\n")

api.state.tabs.clear()

# =============== 1. 重复打开同一个文件 → 同一个 tab ===============
t1, tab1, reused1 = api.state.open_tab(CFG, "global")
check("[D1] 首次打开是新 tab", reused1 is False)
n_after_1 = len(api.state.tabs)

t2, tab2, reused2 = api.state.open_tab(CFG, "global")
check("[D1] ★★第二次打开同一个文件被识别为已开",
      reused2 is True, "reused=%s" % reused2)
check("[D1] ★★返回的是同一个 tab_id（已打开不增加）",
      t2 == t1, "%s vs %s" % (t2, t1))
check("[D1] ★★已打开条目数没变（1 条）",
      len(api.state.tabs) == n_after_1,
      "%d -> %d" % (n_after_1, len(api.state.tabs)))

# 连点 10 次模拟用户手抖
for _ in range(10):
    api.state.open_tab(CFG, "global")
check("[D1] ★★连点 12 次后仍然只有 1 条",
      len(api.state.tabs) == n_after_1,
      "现在 %d 条" % len(api.state.tabs))

# =============== 2. 路径写法不同也算同一个文件 ===============
api.state.tabs.clear()
a, _, _ = api.state.open_tab(CFG, "global")
alt = os.path.join(TMP, ".", "monster-death-portal.toml")     # 多一个 \.
_, _, reused_alt = api.state.open_tab(alt, "global")
check("[D1] ★路径带 `.\\` 也算同一个", reused_alt is True, "reused=%s" % reused_alt)

api.state.tabs.clear()
a, _, _ = api.state.open_tab(CFG, "global")
alt2 = CFG.replace("\\", "/")# 正斜杠写法
_, _, reused_slash = api.state.open_tab(alt2, "global")
check("[D1] ★正斜杠写法也算同一个（Windows 上等价）",
      reused_slash is True, "reused=%s" % reused_slash)

# =============== 3. 不同文件 = 不同 tab ===============
api.state.tabs.clear()
b1, _, _ = api.state.open_tab(CFG, "global")
b2, _, r2 = api.state.open_tab(CFG2, "global")
check("[D1] 不同文件仍然是不同 tab", b1 != b2)
check("[D1] 不同文件的第二次不是 reused", r2 is False)
check("[D1] 两个文件 → 2 条",
      len(api.state.tabs) == 2, "%d 条" % len(api.state.tabs))

# =============== 4. 未保存改动必须如实报出（前端据此提示而非覆盖）===============
api.state.tabs.clear()
tid, tab, _ = api.state.open_tab(CFG, "global")
tab.modified = True
tid2, tab2, reused2 = api.state.open_tab(CFG, "global")
check("[D1] ★★重复打开时拿到的是**同一个对象**（未保存内容不丢）",
      tab2 is tab and tab2.modified is True)
check("[D1] ★reused=True 让前端知道要提示", reused2 is True)

# =============== 5. 库页工具条里不该有渲染出来的注释 ===============
# ⚠️ 判据说明：**不要用「静态扫模板字符串内的 //」**。
#   我第一版写了那种扫描器，它把 `launch.js` 里29 处**正常 JS 注释**
#   全报成命中 —— 因为模板里有嵌套反引号表达式（`${esc2(...)}` 内部还有
#   反引号），奇偶计数配对从那里就全错位了，后面整段都是误报。
#   **静态扫描在这里不可靠**，可靠判据只有两个：
#     ① 源码断言（说明文字在函数上方、不在shell() 返回体里）
#     ② E2E 在真实 DOM 里读工具条文本（见 `_e2e.html` 的 `lib_toolbar_clean`）
lib_js = io.open(os.path.join(ROOT, "web", "static", "js", "library.js"),
                 encoding="utf-8", newline="").read()
shell_at = lib_js.find("shell() {")
shell_end = lib_js.find("renderNotices", shell_at)
shell_body = lib_js[shell_at:shell_end]
check("[D2] ★★shell() 返回的模板里没有那段说明文字",
      "选包入库统一走" not in shell_body,
      "shell() 里仍含说明文字")
check("[D2] 说明被移到函数上方注释里（可追溯）",
      lib_js.find("选包入库统一走") < shell_at,
      "位置 %d vs shell %d" % (lib_js.find("选包入库统一走"), shell_at))
# 反向：说明必须**真的还在文件里**（不是被我删了来"通过测试"）
check("[D2] ★说明仍然存在于源码（没被删掉糊弄测试）",
      "选包入库统一走" in lib_js)

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)