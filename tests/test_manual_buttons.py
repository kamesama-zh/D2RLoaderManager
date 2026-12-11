# -*- coding: utf-8 -*-
"""玩家手册与真实界面同步（T13 验收条件的固化）。

跑：.venv/Scripts/python.exe tests/test_manual_buttons.py

为什么值得一条测试：手册写错一个按钮名，玩家会以为是自己点错了，
而界面一改（改字、删页、改名）手册就悄悄过期 —— 这种事没人会主动记得去核。
把验收条件变成一条会红的测试，界面改动顺手跑一次就知道有没有漏改手册。
"""
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DOC = os.path.join(ROOT, "docs", "整合包分发-玩家操作说明-2026-12-11.md")

#: 手册里声明过「这些按钮今天点不到」的旧说法。它们**必须**出现在
#: 「现在还没有的两件事」一节里，否则说明这节的结论被删了、读者会以为有入口。
ABSENT_CLAIMS = ("点检查更新", "从 Hub 添加")

PASS, FAIL = [], []


def check(cond, msg, detail=""):
    (PASS if cond else FAIL).append(msg)
    print(("PASS " if cond else "FAIL ") + msg + (("  -> " + detail) if detail else ""))


def _read(path):
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


def main():
    check(os.path.isfile(DOC), "手册存在", DOC)
    if not os.path.isfile(DOC):
        print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
        sys.exit(1)
    doc = _read(DOC)

    # ---- 1. 核对器本身能跑，且不报「找不到」 ----
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import _check_manual_buttons as cmb           # noqa: E402

    ui = cmb._collect_ui_texts()
    check(len(ui) > 300, "从界面源码里收到足够多的界面文字",
          "%d 条（少于 300 说明解析失效，别信后面的绿）" % len(ui))

    names, seen = [], set()
    for m in re.finditer(r"「([^「」]{1,24})」", doc):
        raw = m.group(1).strip()
        if raw and raw not in seen:
            seen.add(raw)
            names.append((raw, doc.count("\n", 0, m.start()) + 1))
    check(len(names) >= 30, "手册里「」名字数量合理", "%d 个" % len(names))

    base = {}
    for t in ui:
        base.setdefault(cmb._strip_ellipsis(t), t)
    bad = []
    for raw, line in names:
        b = cmb._strip_ellipsis(raw)
        if raw in ui or b in base:
            continue
        if any(t.startswith(b) or b.startswith(cmb._strip_ellipsis(t)) for t in ui):
            continue
        bad.append("%s(第%d行)" % (raw, line))
    check(not bad, "★ 每个「」都是真实界面文字（不是子串、不是编的）",
          "、".join(bad[:6]))

    # ---- 2. 旧手册的两个不存在按钮：只能出现在「还没有」那节 ----
    absent_sec = ""
    m = re.search(r"### 0\.2[^\n]*\n(.*?)\n### ", doc, re.S)
    if m:
        absent_sec = m.group(1)
    check(bool(absent_sec), "有「现在还没有的两件事」这一节")
    for claim in ABSENT_CLAIMS:
        check(claim in absent_sec, "「%s」被明确标为不存在" % claim)
        # 除那一节之外，正文不许再把它们写成能点的按钮
        elsewhere = doc.replace(absent_sec, "")
        check(claim not in elsewhere, "「%s」在正文别处没被当成按钮" % claim,
              "出现在正文 = 读者会去找")

    # ---- 3. 真正的入口写对了 ----
    check("「开始对齐」" in doc, "写到了真入口「开始对齐」")
    check("「重新检查」" in doc, "写到了真入口「重新检查」")
    check("packs" in doc and "pack.json" in doc,
          "写清了安装包放哪（packs\\ + pack.json）")
    check("state\\quarantine" in doc or "state/quarantine" in doc,
          "写清了隔离区（找回原件的位置）")

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
