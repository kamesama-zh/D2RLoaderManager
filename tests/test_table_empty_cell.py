# -*- coding: utf-8 -*-
"""空标签格：没有标签的格子也要能加第一个标签（用户 2026-11-01 要求）。

背景：规则表里「这一条还没收任何物品类型 / 还没用名称规则」时，文件里连
`codes` / `patterns` 这个键都没有 —— 视图层于是**没有这一格**，前端只能画
一个「—」，玩家想加第一个标签时没有入口（以前得先有标签才有「＋」，反了）。

这个测试锁住四件事：
  1. 视图层给声明的标签列补一格空的（``missing: True``），前端据此画按钮
  2. 写盘口支持「这一格还不存在 → 补一行」，且只多一行、条数不变
  3. 页号列**不**享受这个待遇（没有页号的规则不成立，该走「新增一条」）
  4. 空格子 + 一个标签都没选 = 不写盘（别塞一行 `codes = []`）
"""
import io
import os
import shutil
import sys
import tempfile
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 会真的写配置文件 → 旁路「游戏运行中」的闸门（开发机上游戏常开着）
import configview.gameproc as _gp                              # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""

from configview import player_options as po                     # noqa: E402

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:200]) if extra else ""))


# 三段规则：一段只有 codes、一段只有 patterns、一段两者都有
CFG = '''# 一键存入材料（测试样例）
[general]
enabled = true

[[page_rules]]
page = "505-506"
codes = ["jew"]

[[page_rules]]
page = "507-508"
patterns = ["##[a-k]"]

[[page_rules]]
page = "509-510"
codes = ["rvl"]
patterns = ["##[a-k]"]
'''

# 声明：两列标签 + 一列页号（与内置声明同构，但不依赖真实插件/物品库）
DECL = {
    "version": 1,
    "target": "zz-empty-tag.toml",
    "title": "空标签格测试",
    "groups": [{
        "id": "common", "name": "常用",
        "options": [{
            "key": "page_rules", "label": "规则", "type": "table",
            "columns": [
                {"key": "page", "label": "箱子页", "type": "page_range",
                 "fields": ["first", "last"], "min": 1, "max": 999},
                {"key": "codes", "label": "这一页收什么", "type": "item_tags",
                 "tag_set": "t"},
                {"key": "patterns", "label": "按名称规则", "type": "pattern_tags",
                 "tag_set": "t"},
            ],
        }],
    }],
    "auto_append": False,
}


def main():
    print("=== 1. 视图层：缺的标签列补一格空的 ===")
    view = po.build_view(CFG, DECL, game_root=r"C:\__none__", data_dir=ROOT)
    tbl = [o for g in view["groups"] for o in g["options"] if o["type"] == "table"][0]
    check("表格渲染出来了", tbl["rowcount"] == 3, tbl["rowcount"])
    for ri, want in ((0, "patterns"), (1, "codes")):
        by = {c["k"]: c for c in tbl["cells"][ri]}
        check("第 %d 条补出了「%s」这一格" % (ri + 1, want), want in by, list(by))
        got = by.get(want) or {}
        check("补出来的这一格标记为 missing（前端据此画空态按钮）",
              got.get("missing") is True, got.get("missing"))
        check("补出来的这一格 chips 为空、可渲染",
              got.get("chips") == [] and got.get("extras") == [] and
              got.get("readable") is True, got)
    by2 = {c["k"]: c for c in tbl["cells"][2]}
    check("本来就有标签的格子不打 missing",
          not any(c.get("missing") for c in by2.values()), list(by2))
    check("页号列用真实值（不补空格子）",
          by2["page"].get("page") == {"start": 509, "end": 510}, by2["page"])

    print("\n=== 2. 写盘口：这一格还不存在 → 补一行 ===")
    out, err = po.set_table_cell(CFG, "page_rules", 0, "patterns", '["##[a-k]"]',
                                 insert=True)
    check("insert=True 能补出来", err is None and out, err)
    if out:
        d = tomllib.loads(out)
        check("补的是第 1 条", d["page_rules"][0].get("patterns") == ["##[a-k]"],
              d["page_rules"][0])
        check("条数不变（3 条）", len(d["page_rules"]) == 3, len(d["page_rules"]))
        check("只多一行", len(out.splitlines()) == len(CFG.splitlines()) + 1,
              "%d -> %d" % (len(CFG.splitlines()), len(out.splitlines())))
        check("别的行一字不动",
              [l for l in out.splitlines() if l in ('page = "507-508"',
                                                    'patterns = ["##[a-k]"]')],
              out.splitlines()[:8])
        check("注释还在", out.startswith("# 一键存入材料"))
        # 新增行必须落在第 1 段里（在 507-508 之前）
        lines = out.splitlines()
        i_new = [i for i, l in enumerate(lines) if l.strip() == 'patterns = ["##[a-k]"]'][0]
        i_next = [i for i, l in enumerate(lines) if l.strip() == 'page = "507-508"'][0]
        check("补的那一行落在第 1 段内部（不是跑到最后一段）", i_new < i_next,
              "%d vs %d" % (i_new, i_next))

    print("\n=== 3. insert=False 时仍然拒绝（别把「改」变成「无声新增」）===")
    out2, err2 = po.set_table_cell(CFG, "page_rules", 0, "patterns", '["x"]')
    check("没开 insert → 报「没有这一项」", out2 is None and "没有" in (err2 or ""), err2)

    print("\n=== 4. 这一格本来就存在时，insert 不该多插一行 ===")
    out3, err3 = po.set_table_cell(CFG, "page_rules", 2, "codes", '["rvl","toa"]',
                                   insert=True)
    check("insert=True 改已有格子：不报错", err3 is None and out3, err3)
    if out3:
        check("没有多出一行（仍是 3 段 4 行值）",
              len(out3.splitlines()) == len(CFG.splitlines()),
              "%d -> %d" % (len(CFG.splitlines()), len(out3.splitlines())))
        check("值真的改了",
              tomllib.loads(out3)["page_rules"][2]["codes"] == ["rvl", "toa"],
              tomllib.loads(out3)["page_rules"][2])

    print("\n=== 5. 接口层：空格子加标签走通，页号空格子仍 400 ===")
    # 这一段用**真实内置声明**（tag_set 才有定义）+ 真实物品库，
    # 只把配置文件换成自己造的三条规则 —— 声明/标签/物品库口径都跟线上一致
    import web.api as api
    REAL_GAME = r"H:\gamess\Diablo3.3"
    LIB = os.path.join(REAL_GAME, "d2rloader", "plugins", "d2rl-auto-organize.mpq")
    if not os.path.isdir(LIB):
        print("  （没找到物品库，跳过接口层三项）")
    else:
        tmp = tempfile.mkdtemp(prefix="emptycell_")
        try:
            gdir = os.path.join(tmp, "game", "d2rloader")
            os.makedirs(os.path.join(gdir, "config"))
            for n in ("D2RLoader.exe", "d2rloader.mpq"):
                io.open(os.path.join(tmp, "game", n), "w").write("MZ")
            libd = os.path.join(gdir, "plugins", "d2rl-auto-organize.mpq")
            os.makedirs(libd)
            for n in ("sizes.json", "names.json"):
                shutil.copy2(os.path.join(LIB, n), os.path.join(libd, n))
            path = os.path.join(gdir, "config",
                                "ruffneckk-bulk-currency-deposit.toml")
            # 第 1 条只写 patterns（既没 page 也没 codes）——两条断言都用它
            io.open(path, "w", encoding="utf-8", newline="\n").write(
                '# 测试样例\n[[page_rules]]\npatterns = ["##[a-k]"]\n')
            old_game = api.state.settings.get("game_dir")
            api.state.settings["game_dir"] = os.path.join(tmp, "game")
            try:
                api.state._pm_cache.clear()
            except Exception:                          # noqa: BLE001
                pass
            try:
                from fastapi.testclient import TestClient
                c = TestClient(api.app)
                r = c.post("/api/player/options/table-cell",
                           json={"path": path, "table": "page_rules", "index": 0,
                                 "column": "codes",
                                 "value": {"tags": ["potion"], "extra": []}})
                after = tomllib.loads(io.open(path, encoding="utf-8").read())
                check("空格子加标签 → 200 且补出 codes 这一行",
                      r.status_code == 200 and after["page_rules"][0].get("codes"),
                      r.text[:140])
                txt1 = io.open(path, encoding="utf-8").read()
                r = c.post("/api/player/options/table-cell",
                           json={"path": path, "table": "page_rules", "index": 0,
                                 "column": "page", "value": {"start": 1, "end": 2}})
                txt2 = io.open(path, encoding="utf-8").read()
                check("页号格子缺失时仍然拒绝（该走「新增一条」）",
                      r.status_code == 400, r.text[:140])
                check("被拒绝的那次没有偷偷改文件", txt1 == txt2, "")
            finally:
                api.state.settings["game_dir"] = old_game
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    print("\n=== 6. 前端：空态按钮与写盘短路 ===")
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()
    check("空格子画的是「＋ 添加标签」而不是空白",
          "'＋ 添加标签' in js" or "＋ 添加标签" in js, "")
    check("空态按钮带 empty 类（样式与紧凑「＋」区分）",
          'pd-chip-add\' + (isEmpty ? " empty" : "")' in js, "")
    check("空态按钮有说明文案（不是光秃秃一个加号）",
          "这一条还没收任何物品类型" in js and "这一条还没用名称规则" in js, "")
    # ★ 2026-11-22（合并面板改版）：空格 + 什么都没勾的**正确行为**是
    #   触发「取消删空行」钩子（stash/rule del 删掉刚建的空规则），不再是
    #   纯不发请求；真正的写盘（table-cell）仍然不发。
    check("空格子 + 什么都没勾 → 删空规则钩子（pendingClose）",
          "var pendingClose = this._tagOnClose;" in js and
          "if (wasEmpty && nothing) {" in js, "")
    check("空格子 + 什么都没勾 → 不写 table-cell",
          "if (wasEmpty && nothing) {" in js and
          "PD.keepScroll(function () { return PD.loadStash(); });" in js, "")
    check("空态按钮与已有标签共用同一个面板入口（PD.openTags）",
          js.count('onclick="PD.openTags(this)"') == 1, "")

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
