# -*- coding: utf-8 -*-
"""页号保存链路守卫（2026-11-01 用户反馈：输入的数值没有被真实保存）。

真实原因（用真键盘复现出来的）：保存成功后 `renderConfigView` **整块重建**
表格 DOM。重建把正在编辑的输入框连根拔掉 ——

  改起始页 → 按 Tab → 焦点落到 body → 接着敲的结束页数字没人接收
  → 文件里只存下起始页那一半，界面还弹「已保存」

合成事件（`el.value = x; dispatchEvent("change")`）绕开了浏览器焦点机制，
所以之前那套验收全绿。行为验证必须用真键盘，见 tools/verify_page_save_cdp.py。

这个测试钉住六条不变量：
  1. 页号格保存走**就地回写**（applyPageValue），不再整块重建
  2. 就地回写只跳过「当前正在编辑」的那个框，其余一律对齐到文件
  3. 重建前抓编辑现场（焦点/光标/没提交的字），重建后放回去
  4. 页号只收整数（小数会被后端 int() 悄悄截断）
  5. 回车就提交，不用非得点别处
  6. 底部「保存」先等排队中的写入、并丢掉 tab 缓存，否则会把刚落的改动盖回去
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:200]) if extra else ""))


def _fn_body(js, name):
    """抠出 PD 里某个方法的源码（到下一个同级方法为止）。"""
    m = re.search(r"\n    " + re.escape(name) + r": (?:async )?function[^\n]*\{", js)
    if not m:
        return ""
    i = m.end() - 1
    depth = 0
    for j in range(i, min(len(js), i + 20000)):
        if js[j] == "{":
            depth += 1
        elif js[j] == "}":
            depth -= 1
            if depth == 0:
                return js[i:j + 1]
    return ""


def main():
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()

    print("\n=== 1. 页号保存：就地回写，不整块重建 ===")
    wt = _fn_body(js, "writeTableCell")
    check("writeTableCell 支持 inplace 选项", "opts.inplace" in wt, wt[:120])
    # 2026-11-21：多了 `opts.noRender`（独立页「仓库与存货」写完要重画的是自己那一页，
    # 不是配置页）。要求不变：**只有就地回写失败时**才退回整块重建。
    check("只有就地回写失败时才退回整块重建",
          re.search(r"if \(!done && !opts\.noRender\) self\.renderConfigView",
                    wt) is not None, "")
    on_page = _fn_body(js, "onPageCell")
    check("配置页那一路仍用 inplace 提交（独立页改为写完重画自己这一页）",
          "inplace: !onStash" in on_page and "noRender: onStash" in on_page,
          on_page[-200:])
    applyv = _fn_body(js, "applyPageValue")
    check("applyPageValue 按 data-table/row/column/end 定点找框",
          "data-table=" in applyv and "data-end=" in applyv, "")
    check("回写时只跳过当前焦点（不覆盖玩家正在敲的字）",
          "document.activeElement !== el" in applyv, "")

    print("\n=== 2. 重建前后要保住编辑现场 ===")
    snap = _fn_body(js, "snapshotEditing")
    rest = _fn_body(js, "restoreEditing")
    check("snapshotEditing 记下「敲了但没提交」的值",
          "dirty" in snap and "dataset.saved" in snap, "")
    check("snapshotEditing 记下焦点格子与光标位置",
          "selectionStart" in snap and "focus" in snap, "")
    check("restoreEditing 把没提交的字放回新节点",
          re.search(r"el\.value = snap\.dirty\[k\]", rest) is not None, "")
    check("restoreEditing 还原焦点",
          re.search(r"f\.focus\(\)", rest) is not None, "")
    rcv = _fn_body(js, "renderConfigView")
    check("renderConfigView 在换 DOM 之前抓现场",
          rcv.index("snapshotEditing") < rcv.index("host.innerHTML"), "")
    check("renderConfigView 渲染后还原现场",
          "restoreEditing(editing)" in rcv, "")

    print("\n=== 3. 校验与类型转换 ===")
    check("页号必须是整数（小数会被后端 int() 截断）",
          "Math.floor(s)" in on_page and "页号必须是整数" in on_page, "")
    check("空值 / 非数字要拦下", "isNaN(s)" in on_page, "")
    check("起止页都要填", "起止页都要填数字" in on_page, "")
    check("越界要拦下", "页号需在" in on_page, "")
    check("起始页大于结束页要拦下", "起始页不能大于结束页" in on_page, "")
    check("校验不过就回滚到文件里的值",
          re.search(r"a\.value = a\.dataset\.saved", on_page) is not None, "")

    print("\n=== 4. 提交时机 ===")
    check("回车即提交", "onPageKey" in js and 'ev.key !== "Enter"' in js, "")
    check("回车不冒泡去点底部「保存」", "ev.preventDefault()" in js, "")

    print("\n=== 5. 底部「保存」不许把刚落的改动盖回去 ===")
    fs = _fn_body(js, "flushSave")
    check("先把排队中的写入做完", "await this._chain" in fs, "")
    check("动手前丢掉 tab 缓存重读（避免用旧内容整份写回）",
          "this._tabs.delete(p)" in fs, "")
    check("丢缓存发生在 ensureTab 之前",
          fs.index("_tabs.delete(p)") < fs.index("ensureTab(p)"), "")

    print("\n=== 6. 后端仍然守着写盘 ===")
    api = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
    check("JSON 页号写入走 set_json_cell 的定点替换 + 写后复验",
          "player_options.set_json_cell(text, edits)" in api, "")
    check("写前拒绝游戏运行中",
          'raise HTTPException(409, "游戏正在运行' in api, "")

    print("\n结果：%d 项通过，%d 项失败" % (_ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
