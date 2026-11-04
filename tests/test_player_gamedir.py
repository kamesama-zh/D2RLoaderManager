# -*- coding: utf-8 -*-
"""守卫：玩家模式自己能选游戏目录。

2026-11-04 用户要求：以前玩家想指定游戏目录，只能「切换到开发者模式」→
设置里选。现在启动页最上面有一张卡：未配置给「选择文件夹 / 自动查找 / 手动填写」，
已配置显示路径 + 「更换…」。

本守卫钉住：
1. 卡片与四个动作都在，且首页**两条分支**都渲染它（有目录 / 没目录）
2. 选目录先校验再保存（不能把错路径写进设置）
3. 三处「请去开发者模式配目录」的过时提示已改掉
4. `[hidden]` 真的能隐藏（`.pd-inline{display:flex}` 会盖掉 UA 规则，实测踩到）
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

JS = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
             encoding="utf-8").read()
CSS = io.open(os.path.join(ROOT, "web", "static", "css", "player.css"),
              encoding="utf-8").read()

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


def body(name):
    """按大括号配平抠出一个方法体。"""
    m = re.search(r"\n    " + re.escape(name) + r": (?:async )?function[^\n]*\{", JS)
    if not m:
        return ""
    i = m.end() - 1
    depth = 0
    for j in range(i, min(len(JS), i + 30000)):
        if JS[j] == "{":
            depth += 1
        elif JS[j] == "}":
            depth -= 1
            if depth == 0:
                return JS[i:j + 1]
    return ""


def main():
    print("\n=== 1. 卡片与动作都在 ===")
    for fn in ("gameDirCard", "pickGameDir", "applyGameDir",
               "applyGameDirInput", "toggleGameDirManual"):
        check("有 %s()" % fn, bool(body(fn)), fn)
    card = body("gameDirCard")
    check("未配置时给三个入口",
          all(k in card for k in ("选择文件夹…", "自动查找", "手动填写")), card[:200])
    check("已配置时给「更换…」", "更换" in card, card[:200])
    check("卡片默认把手动输入框藏起来",
          'id="pd-gamedir-manual" hidden' in card, card[:260])

    print("\n=== 2. 首页两条分支都渲染它 ===")
    # 有目录：html += this.gameDirCard(); 在 viewLanguageCard 之前
    check("已配置 → 卡片在最前面",
          "html += this.gameDirCard();" in JS
          and JS.index("html += this.gameDirCard();")
          < JS.index("html += this.viewLanguageCard(view, path);"))
    # 没目录：空态里也是这张卡 + 一句引导
    check("未配置 → 空态里也是这张卡",
          "host.innerHTML = this.gameDirCard()" in JS)
    check("空态不再叫人去开发者模式",
          "还没有可调的配置" in JS)

    print("\n=== 3. 先校验再保存 ===")
    ap = body("applyGameDir")
    check("调 /api/scopes/discover 校验", '"/api/scopes/discover"' in ap, ap[:200])
    check("校验通过才 /api/settings 保存", '"/api/settings"' in ap, ap[:200])
    check("校验失败就返回、不写盘",
          ap.index("chk.ok") < ap.index('"/api/settings"'), ap[:400])
    check("保存后清缓存并重读（tab/环境/目录/侧栏）",
          all(k in ap for k in ("_tabs.clear()", "loadEnvInfo", "loadFolders",
                                "loadQuick", "loadHome")), ap[-400:])

    print("\n=== 4. 过时提示已改 ===")
    check("没有「请先在开发者模式里配置游戏目录」",
          "请先在开发者模式里配置游戏目录" not in JS)
    check("没有「请切到开发者模式手动选择」",
          "请切到开发者模式手动选择" not in JS)
    check("启动按钮 title 指向启动页",
          "请先选游戏目录（启动页最上面）" in JS)

    print("\n=== 5. [hidden] 真的能隐藏 ===")
    check("CSS 有 [hidden]{display:none !important}",
          re.search(r"\[hidden\]\s*\{\s*display:\s*none\s*!important", CSS) is not None)
    check("原因写清楚了（.pd-inline 会盖掉 UA 规则）",
          ".pd-inline{display:flex}" in CSS.replace(" ", "")
          or ".pd-inline { display: flex" in CSS)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
