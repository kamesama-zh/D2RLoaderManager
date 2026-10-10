# -*- coding: utf-8 -*-
"""反向验证：改坏实现 → 确认对应断言**真的会红**。

项目铁律：新断言必须验证过它自己。历史上栽过十一类「假绿灯」，
这里栽的是第十一类：**断言指错了被测机制**（断言看着合理，实际测不到它）。

★ 本脚本自身踩过的两个坑（下方已标注）：
  1. 变异清单里的换行若经 heredoc 传递会被 shell 吃掉 → 字符串截断、
     脚本 SyntaxError。**所以这个文件用 Write 生成，别用 Bash 内联改它。**
  2. 目标文件清单必须列全：漏一个就 KeyError，后续变异全不执行 ——
     看起来像「没发现问题」，其实是根本没跑。

跑法：`.venv/Scripts/python.exe tools/_verify_mutations.py`
"""
import io
import os
import re
import subprocess
import sys
import atexit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
E2E = os.path.join(ROOT, "tests", "e2e_ui.py")

# 目标清单要列全所有会被变异的文件
TARGETS = ["web/static/js/editor.js", "web/static/js/tooltip.js",
           "web/static/js/plugins.js", "web/static/css/style.css",
           "web/static/css/tooltip.css"]
ORIG = {}
for _p in TARGETS:
    ORIG[_p] = io.open(os.path.join(ROOT, _p), encoding="utf-8",
                       newline="").read()


def restore():
    for _p, _s in ORIG.items():
        io.open(os.path.join(ROOT, _p), "w", encoding="utf-8",
                newline="").write(_s)


atexit.register(restore)


def run(keys):
    _p = subprocess.run([PY, E2E], cwd=ROOT, capture_output=True, text=True,
                        encoding="utf-8", errors="replace")
    _out = (_p.stdout or "") + (_p.stderr or "")
    _got = {}
    for _line in _out.split("\n"):
        _m = re.match(r"\s*(\w+)\s*=\s*(.+?)\s*$", _line)
        if _m and _m.group(1) in keys:
            _got[_m.group(1)] = _m.group(2).strip()
    return _got


CLAMP = ("    const clamp = (h) => Math.max(this.SIDE_H_MIN,\n"
         "                                  Math.min(this.plugHeightCap(), h));")
EDGE = ("    left = Math.max(M, Math.min(left, vw - r.width - M));\n"
        "    top = Math.max(M, Math.min(top, vh - r.height - M));")
FLIP_X = "    if (left + r.width + M > vw) left = x - GAP - r.width;"
FLIP_Y = "    if (top + r.height + M > vh) top = y - GAP - r.height;"

# 三段避让在源码里是**连续**的一段（含两行注释），供「整块失效」用。
# 顺序必须与源码完全一致，否则替换点找不到。
AVOID_ALL = (
    "    // 右边放不下 → 翻到指针左侧\n"
    + FLIP_X + "\n"
    "    // 下边放不下 → 翻到指针上方\n"
    + FLIP_Y + "\n"
    "    // 还是越界（指针就在角落、浮层又大）→ 贴边钳制，"
    "宁可挨着指针也不被裁\n"
    + EDGE)

CASES = [
    ("1 侧栏垂直拖拽条",
     "web/static/js/editor.js",
     '<div class="side-vresizer" id="side-vresizer" role="separator"',
     '<div class="gone-vresizer" id="side-vresizer-gone" role="separator"',
     ["p1_vresizer_exists"]),

    ("2 垂直拖拽的**上限**钳制",
     "web/static/js/editor.js", CLAMP,
     "    const clamp = (h) => Math.max(this.SIDE_H_MIN, h);",
     ["p1_vresizer_clamp_ceiling"]),

    ("3 垂直拖拽的**下限**钳制",
     "web/static/js/editor.js", CLAMP,
     "    const clamp = (h) => Math.min(this.plugHeightCap(), h);",
     ["p1_vresizer_clamp_floor"]),

    ("4 双击恢复默认比例",
     "web/static/js/editor.js",
     '    rz.addEventListener("dblclick", () => {',
     '    rz.addEventListener("no-dblclick-zzz", () => {',
     ["p1_vresizer_dblclick_reset"]),

    # ⚠️ 变异必须是**合法 JS**。第一版把三段换成 /* 注释（其中一段没闭合）
    #    → tooltip.js 语法错误 → 整个脚本加载失败 → E2E 崩，
    #    断言产出 None（不是 false）。看起来像「断言没牙齿」，
    #    其实是变异根本没生效。
    #
    # ⚠️⚠️ 第二版只替换了 FLIP_X 一行，**三段互为兜底**（探针算过：
    #    右翻面失效后 left = VW + 4，但贴边钳制的 Math.min 立刻拉回视口内）
    #    ⇒ 只废一段，行为完全不变，断言当然还绿。必须**一次废掉三段**。
    #    三段在源码里是**连续的**（含两行注释），所以按整块替换。
    #    探针实测：全废之后 left=1404 > vw=1400，确实越界 ⇒ 这条才打红。
    #    ⚠️ 这条只挂 in_viewport：全废后浮层是「偏到指针右侧并越界」，
    #       **没有压在指针上**（探针：left=1404 而指针在 1394）——
    #       两条断的是不同性质，用同一变异去红其中一条是合理结果。
    ("5 tooltip 避让**三段全失效**",
     "web/static/js/tooltip.js", AVOID_ALL,
     "    // 变异：三段避让全部失效（仍占据原来三行的位置）\n"
     "    left = left; top = top;",
     ["p2_tip_in_viewport"]),
    ("6 tooltip 贴边钳制（浮层超宽时）",
     "web/static/js/tooltip.js", EDGE,
     "    left = left; top = top;",
     ["p2_tip_clamped_when_huge"]),
    # ★ 让「压住指针」这条打红，要动的是**GAP**（指针与浮层的间距）。
    #   三段全失效后浮层是「偏到指针右侧并越界」，并没有**压在指针上** ——
    #   两条断言断的是不同性质，用同一个变异打红其中一条、另一条仍绿是
    #   **合理**的（探针实测：left=1404 而指针在 1394，在指针右侧）。
    #   把 GAP 归零才真的让浮层盖住指针。
    ("7 tooltip 不压住指针（GAP 归零）",
     "web/static/js/tooltip.js",
     "  const GAP = 10;          // 指针与浮层的间距",
     "  const GAP = 0;           // 变异：不再避让指针",
     ["p2_tip_not_cover_pointer"]),
    ("8 tooltip 不吃掉点击",
     "web/static/css/tooltip.css",
     "  pointer-events: none;",
     "  pointer-events: auto;",
     ["p2_tip_pointer_events_none"]),

    ("9 通知带**默认折叠**",
     "web/static/js/plugins.js",
     '    if (this.noticeOpen === undefined) '
     'this.noticeOpen = this._noticeRead("open", false);',
     '    if (this.noticeOpen === undefined) this.noticeOpen = true;',
     ["p3_default_collapsed"]),

    ("10 每条失效引用的**移除按钮**",
     "web/static/js/plugins.js",
     '<button class="btn tiny danger" title="从配置里移除这一条（会先备份）"',
     '<button class="btn tiny" title="（变异：没有 danger 的移除按钮）"',
     ["p3_has_remove_btn"]),

    ("11 每条失效引用的**定位按钮**",
     "web/static/js/plugins.js",
     'onclick="Plugins.openDanglingFileByIndex(${i})"',
     'onclick="/* 变异：没有定位动作 */"',
     ["p3_has_locate_btn"]),

    ("12 索引寻址（事件里不许塞条目名）",
     "web/static/js/plugins.js",
     'onclick="Plugins.removeDanglingByIndex(${i})"',
     'onclick="Plugins.removeDanglingByIndex(\'${it.name}\')"',
     ["p3_index_addressing"]),
]

_all_keys = sorted({k for _, _, _, _, ks in CASES for k in ks})
_base = run(_all_keys)
print("基线（应全部 true 或期望值）：")
fails = []
for _k in _all_keys:
    _v = _base.get(_k, "(没产出)")
    print("   %-30s %s" % (_k, _v))
    if _v in ("(没产出)", "false", "NONE", ""):
        fails.append("基线就异常：%s = %s" % (_k, _v))

for _label, _path, _old, _new, _keys in CASES:
    _full = os.path.join(ROOT, _path)
    _src = ORIG[_path]
    if _old not in _src:
        print("\n【%s】变异点未找到（代码已变，先查）" % _label)
        fails.append("变异点未找到：%s" % _label)
        continue
    io.open(_full, "w", encoding="utf-8", newline="").write(
        _src.replace(_old, _new, 1))
    _got = run(_keys)
    restore()
    print("\n【%s】" % _label)
    for _k in _keys:
        _b, _g = _base.get(_k), _got.get(_k)
        # ⚠️ 三种结果必须分清（实测踩过：把 None 当「没红」过）：
        #   None  = **断言没产出** —— 多半是变异破坏了语法导致脚本加载失败，
        #           属于「变异无效」，不是「断言没牙齿」；
        #   ==_b  = 仍绿  —— 断言真的测不到这个变异点；
        #   其他   = 红了  —— 断言有牙齿。
        if _g is None:
            _verdict, _why = "★没产出★", "变异很可能破坏了语法（断言压根没跑）"
        elif _g == _b:
            _verdict, _why = "★仍绿★", "断言测不到这个变异点"
        else:
            _verdict, _why = "红", ""
        if _verdict != "红":
            fails.append("%s：%s（%s）" % (_k, _verdict, _why))
        print("    %-30s %s -> %s  %s"
              % (_k, _b, _g, _verdict))

print("\n" + "=" * 64)
if fails:
    print("反向验证**失败**：")
    for _f in fails:
        print("  - " + _f)
    sys.exit(1)
print("反向验证通过：%d 个变异点全部被打红" % len(CASES))
