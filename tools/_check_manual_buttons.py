# -*- coding: utf-8 -*-
"""手册按钮名核对：手册里每个「…」都要能在真实 UI 上**整条**找到。

## 为什么要有这个

T13 的验收条件就是「手册里每个按钮名都能在 UI 上找到」。靠人眼核 60 多个名字
必然漏；而**手册写了不存在的按钮**比不写更糟 —— 玩家会以为是自己点错了。

## 判据分三档（不许混用）

1. **✓ 强命中**：这个名字作为**一条完整界面文字**出现过。
   界面文字 = `>文字<`（HTML 内联）或 `"文字"` / `'文字'`（短字面量）。
   这才是「屏幕上能点到的字」。
2. **~ 弱命中**：只在源码里作为子串出现（例如「消失」出现在某句提示语中间）。
   这**不算**按钮名 —— 手册不该用它指代一个按钮。
3. **✗ 找不到**：源码里根本没有。

`--strict` 时，弱命中与找不到都算失败 —— 因为手册里 `「」` 的约定就是「能点到的字」。

## 用法

    .venv/Scripts/python.exe tools/_check_manual_buttons.py
    .venv/Scripts/python.exe tools/_check_manual_buttons.py --doc docs/xxx.md --strict

## 尾注

名字后面带 `…`/`...` 的，比较时两边都去尾再比（界面常见「更换…」）。
名字是某条界面文字的**前缀**也算强命中（「更换」↔「更换…」），
但**子串不算** —— 前缀仍是"从第一个字开始读到的标签"，子串不是。
"""
from __future__ import annotations

import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

#: 真实 UI 的源码。玩家模式看 player.*；index/其余 js 只作「开发者模式也有」的旁证。
UI_FILES = [
    "web/static/player.html",
    "web/static/js/player.js",
    "web/static/index.html",
    "web/static/js/app.js",
    "web/static/js/launch.js",
    "web/static/js/mods.js",
    "web/static/js/plugins.js",
    "web/static/js/packs.js",
    "web/static/js/library.js",
    "web/static/js/snapshots.js",
    "web/static/js/versions.js",
    "web/static/js/import.js",
]

DEFAULT_DOC = "docs/整合包分发-玩家操作说明-2026-12-11.md"

_CJK = re.compile(r"[\u4e00-\u9fa5]")
#: HTML / 模板里 `>文字<`
_TEXT_RE = re.compile(r">\s*([^<>{}]{1,22}?)\s*<")
#: 短字面量 `"文字"` / `'文字'`（不带转义、不带拼接）
_LIT_RE = re.compile(r"""(["'])([^"'\\\n]{1,22})\1""")


def _read(path):
    p = os.path.join(ROOT, path.replace("/", os.sep))
    try:
        with io.open(p, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _strip_ellipsis(s):
    return s.rstrip("… .．·")


def _collect_ui_texts():
    """返回 {界面文字: [(file, line)]}。"""
    texts = {}

    def _add(t, name, off, buf):
        t = t.strip()
        if not t or not _CJK.search(t):
            return
        texts.setdefault(t, [])
        if len(texts[t]) < 3:
            texts[t].append((name, buf.count("\n", 0, off) + 1))

    for name in UI_FILES:
        buf = _read(name)
        if not buf:
            continue
        for m in _TEXT_RE.finditer(buf):
            _add(m.group(1), name, m.start(), buf)
        for m in _LIT_RE.finditer(buf):
            _add(m.group(2), name, m.start(), buf)
    return texts


def main(argv):
    doc = DEFAULT_DOC
    strict = False
    for i, a in enumerate(argv):
        if a == "--doc" and i + 1 < len(argv):
            doc = argv[i + 1]
        if a == "--strict":
            strict = True

    text = _read(doc)
    if not text:
        print("读不到手册：%s" % doc)
        return 2

    ui = _collect_ui_texts()
    base_map = {}
    for t in ui:
        base_map.setdefault(_strip_ellipsis(t), t)
    blob = "\n".join(_read(n) for n in UI_FILES)

    names, seen = [], set()
    for m in re.finditer(r"「([^「」]{1,24})」", text):
        raw = m.group(1).strip()
        if not raw or raw in seen:
            continue
        seen.add(raw)
        names.append((raw, text.count("\n", 0, m.start()) + 1))

    strong, weak, bad = [], [], []
    for raw, line in names:
        base = _strip_ellipsis(raw)
        if raw in ui:
            strong.append((raw, line, ui[raw], raw))
            continue
        if base in base_map:
            strong.append((raw, line, ui[base_map[base]], base_map[base]))
            continue
        pref = [t for t in ui if t.startswith(base) or base.startswith(_strip_ellipsis(t))]
        if pref:
            strong.append((raw, line, ui[pref[0]], pref[0]))
            continue
        if base in blob:
            weak.append((raw, line))
        else:
            bad.append((raw, line))

    print("== 手册按钮名核对：%s ==" % doc)
    print("   「」里的名字 %d 个：强命中 %d / 仅子串 %d / 找不到 %d"
          % (len(names), len(strong), len(weak), len(bad)))
    print()

    for raw, line, hits, matched in strong:
        tag = "" if matched == raw else "（界面原文：%s）" % matched
        print("  ✓ %-18s 第 %-4d 行 → %s%s"
              % (raw, line, "、".join("%s:%d" % h for h in hits[:2]), tag))
    if weak:
        print()
        for raw, line in weak:
            print("  ~ %-18s 第 %-4d 行 → 只作为子串出现，不是一条界面文字" % (raw, line))
    if bad:
        print()
        for raw, line in bad:
            print("  ✗ %-18s 第 %-4d 行 → 源码里没有" % (raw, line))

    print()
    bad_n = len(bad) + len(weak)
    if bad_n:
        print("== %d 个名字不是「屏幕上能点到的字」，手册必须改 ==" % bad_n)
        return 1 if strict else 0
    print("== 全部是真实界面文字（%d 个） ==" % len(strong))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
