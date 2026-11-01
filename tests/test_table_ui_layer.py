# -*- coding: utf-8 -*-
"""守卫：规则表「界面层」重构（2026-11-01 用户报）。

## 一、问题

玩家在「分类存到指定的箱子」表里看到的是**文件里的原始 token**：

.. code-block:: toml

    page = "505-506"        → 格子里就写着 "505-506"（连引号）
    codes = ["*jew","*mjw"] → 格子里就写着 ["*jew","*mjw"]

玩家照着敲，写出 `page = ""5133-515""` —— TOML 直接解析失败。
还有一行只读提示写着「在高级编辑器里改」，但界面上**根本没有**这个入口。

## 二、修法（本守卫盯的就是这些）

1. 格子不再渲染原始 token：页 = 起/止数字框，物品 = 中文标签 chips；
2. 玩家只能选**预设类型**，token 一律由后端用「页号 / 标签 id」重新构造；
3. 物品库缺失时「添加」按钮直接标灰、后端拒写 —— 绝不悄悄写一条空规则；
4. 「高级编辑器」文案与真实入口对齐（文件编辑器），不留死链。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import item_tags                       # noqa: E402
from configview import player_options as po            # noqa: E402

# ★ 2026-11-01：这些用例要**真的写配置文件**，而写操作会被「游戏正在运行」的
#   闸门拦成 409 —— 开发机上游戏开着时它们会集体假红（看起来像代码坏了）。
#   这里只在本测试进程内旁路闸门；检测逻辑本身由 test_gameproc.py 负责。
#   （端到端那边对应的是 D2RL_E2E_STUB_RUNNING_GUARD=1）
import configview.gameproc as _gp                      # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""   # save_tab 用的是这个


JS = os.path.join(ROOT, "web", "static", "js", "player.js")
API = os.path.join(ROOT, "web", "api.py")
js_src = io.open(JS, encoding="utf-8").read()
api_src = io.open(API, encoding="utf-8").read()

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


# 一份最小假物品库：typeId 7=珠宝、5=符文、10=咒符（靠名字分大小）
FAKE_SIZES = {"jew": [1, 1, 7, 0], "mjw": [1, 1, 7, 0],
              "r01": [1, 1, 5, 0], "r02": [1, 1, 5, 0],
              "cx1": [1, 1, 10, 0], "cx2": [1, 2, 10, 0]}
FAKE_NAMES = {"jew": ["珠宝", "invgswe"], "mjw": ["珠宝", "invgswe"],
              "r01": ["新符-01（I）", "invr01"], "r02": ["新符-02（U）", "invr02"],
              "cx1": ["小型咒符", "invch1"], "cx2": ["大型咒符", "invch2"]}

CFG = '''# 分类存到指定的箱子
[[page_rules]]
page = "505-506"
codes = ["jew","mjw"]

[[page_rules]]
page = 600
codes = ["r01"]
'''

try:
    tmp = tempfile.mkdtemp(prefix="tableui_")
    game = os.path.join(tmp, "game")
    lib = os.path.join(game, "d2rloader", "plugins", "d2rl-auto-organize.mpq")
    os.makedirs(lib, exist_ok=True)
    for name, data in (("sizes.json", FAKE_SIZES), ("names.json", FAKE_NAMES)):
        io.open(os.path.join(lib, name), "w", encoding="utf-8", newline="\n").write(
            json.dumps(data, ensure_ascii=False))

    # =============== 1. 标签库：规则 → 代码 ===============
    print("\n=== 1. 物品类型标签库 ===")
    tbl = item_tags.tag_table("currency", tmp, game)
    check("标签集可用", tbl["ok"] and len(tbl["tags"]) >= 5, tbl.get("error"))
    by_id = {t["id"]: t for t in tbl["tags"]}
    check("珠宝标签 = typeId 7 的两种", by_id.get("jewel", {}).get("codes") == ["jew", "mjw"],
          by_id.get("jewel"))
    check("符文标签 = typeId 5 的两种", by_id.get("rune", {}).get("codes") == ["r01", "r02"],
          by_id.get("rune"))
    check("咒符按名字分小/大", by_id.get("charm_small", {}).get("codes") == ["cx1"] and
          by_id.get("charm_large", {}).get("codes") == ["cx2"])
    check("兑换券是「规则」形态（不逐个展开 758 个 code）",
          by_id.get("voucher", {}).get("kind") == "pattern" and
          by_id.get("voucher", {}).get("patterns") == ["##[a-k]"])

    cls = item_tags.classify(["jew"], [], tbl["tags"])
    check("只收了珠宝的一半 → 显示「部分」",
          cls["chips"] and cls["chips"][0]["partial"] is True, cls)
    cls = item_tags.classify([], ["##[a-k]"], tbl["tags"])
    check("兑换券规则能认回来", cls["chips"] and cls["chips"][0]["id"] == "voucher", cls)
    codes, pats = item_tags.expand(["jewel", "voucher"], tbl["tags"])
    check("展开：标签 → 代码 + 规则",
          codes == ["jew", "mjw"] and pats == ["##[a-k]"], (codes, pats))

    # =============== 2. build_view：格子里不再有原始 token ===============
    print("\n=== 2. 表格界面层（build_view）===")
    decl, _src, err = po.load_decl("ruffneckk-bulk-currency-deposit.toml", tmp)
    check("内置声明可用", decl is not None and err is None, err)
    view = po.build_view(CFG, decl, game_root=game, data_dir=tmp)
    ti = [o for g in view["groups"] for o in g["options"] if o["type"] == "table"][0]
    cols = {c["key"]: c for c in ti["columns"]}
    check("声明了页号列 → page_range", cols["page"]["type"] == "page_range", cols.get("page"))
    check("声明了物品列 → item_tags", cols["codes"]["type"] == "item_tags")
    check("声明了规则列 → pattern_tags", cols["patterns"]["type"] == "pattern_tags")

    c0 = {c["k"]: c for c in ti["cells"][0]}
    check("页号格解析成起止", c0["page"]["page"] == {"start": 505, "end": 506}, c0["page"])
    check("页号格显示中文摘要（不再显示 \"505-506\"）",
          c0["page"]["shown"] == "505–506 页", c0["page"]["shown"])
    check("物品格给出中文 chips",
          [x["label"] for x in c0["codes"]["chips"]] == ["珠宝"], c0["codes"]["chips"])
    raw_forms = ["505-506", '["jew","mjw"]']
    shown_all = [c.get("shown") or "" for row in ti["cells"] for c in row]
    check("任何一格的摘要都不是原始 token 形态",
          not any(s in raw_forms for s in shown_all), shown_all)
    check("物品库状态传给前端", ti["tag_library"]["ok"] is True, ti["tag_library"])

    # =============== 3. set_table_cell：定点写 + 复验 ===============
    print("\n=== 3. 单元格写盘 ===")
    out, e = po.set_table_cell(CFG, "page_rules", 0, "page",
                               po.page_token(505, 510, "string", '"505-506"'))
    check("写页号区间", e is None and tomllib.loads(out)["page_rules"][0]["page"] == "505-510", e)
    check("别的行一字不动", 'page = 600' in out and 'codes = ["r01"]' in out)
    check("注释还在", out.startswith("# 分类存到指定的箱子"))
    out2, e2 = po.set_table_cell(CFG, "page_rules", 1, "page",
                                 po.page_token(600, 600, "number", "600"))
    check("单页沿用原类型（600 仍是数字）",
          e2 is None and tomllib.loads(out2)["page_rules"][1]["page"] == 600, e2)
    out3, e3 = po.set_table_cell(CFG, "page_rules", 0, "codes",
                                 po.list_token(["jew", "r01"]))
    check("写物品清单", e3 is None and
          tomllib.loads(out3)["page_rules"][0]["codes"] == ["jew", "r01"], e3)
    out4, e4 = po.set_table_cell(CFG, "page_rules", 0, "codes", po.list_token([]))
    check("可以清空成 []", e4 is None and tomllib.loads(out4)["page_rules"][0]["codes"] == [])
    bad, eb = po.set_table_cell(CFG, "page_rules", 0, "nosuch", "1")
    check("不存在的列拒绝写", bad is None and "没有" in eb, eb)
    bad2, eb2 = po.set_table_cell(CFG, "page_rules", 9, "page", "1")
    check("条号越界拒绝写", bad2 is None and "越界" in eb2, eb2)

    # =============== 4. 新增一条：物品清空 + 页号顺延 ===============
    print("\n=== 4. 新增一条的口径 ===")
    blank, bump = po.table_hints(decl, "page_rules")
    check("从声明推出「清空物品列 / 页号顺延」", blank == ["codes", "patterns"] and bump == "page",
          (blank, bump))
    grown, e5 = po.append_row(CFG, "page_rules", blank=blank, bump=bump)
    rows = tomllib.loads(grown)["page_rules"]
    check("新增后共 3 条", e5 is None and len(rows) == 3, e5)
    check("新条页号 = 上一条末页 + 1", rows[-1]["page"] == 601, rows[-1])
    check("新条物品清单是空的（不照抄上一条）", rows[-1]["codes"] == [], rows[-1])

    # =============== 5. 前端守卫 ===============
    print("\n=== 5. 前端：不再渲染原始 token ===")
    check("player.js 有 pageCell（页号输入）", "pageCell: function" in js_src)
    check("player.js 有 chipsCell（中文标签）", "chipsCell: function" in js_src)
    check("格子不再用 cell.raw 当输入值",
          'value="\' + esc(String(cell.raw' not in js_src)
    check("调用 table-cell 端点", "/api/player/options/table-cell" in js_src)
    check("滚动/点外/Esc 会收起标签面板",
          "PD.closeTags()" in js_src and "closeTags: function" in js_src)
    check("高级编辑器死链已废", "在高级编辑器里改" not in io.open(
        os.path.join(ROOT, "configview", "player_options.py"), encoding="utf-8").read())
    check("只读项给了真实入口（文件编辑器）", "用文件编辑器打开" in js_src)
    check("后端有 table-cell 端点", '"/api/player/options/table-cell"' in api_src)
    check("端点走白名单 + 运行守卫",
          "_cfg_write_allowed(req.path)" in api_src and "_game_on()" in api_src)
    check("未声明列禁止改", "这个格子没有声明成可编辑项" in api_src)

    # =============== 6. 用真 JS 跑一遍渲染 ===============
    print("\n=== 6. 真 JS 渲染（node 抠函数）===")
    # 只抠 pageCell / chipsCell 两个纯函数出来跑：断言产出的 HTML 里
    # 出现的是「505」「珠宝」而不是 `"505-506"` / `["jew","mjw"]`
    i = js_src.index("    pageCell: function")
    j = js_src.index("    /** 打开「物品类型」选择面板")
    body = js_src[i:j].rstrip().rstrip(",").strip()
    harness = """
function esc(s){ return String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
var F = {
""" + body + """
};
var cell = {k: "page", page: {start: 505, end: 506}, shown: "505–506 页", readable: true, raw: '"505-506"'};
var cd = {key: "page", type: "page_range", min: 1, max: 999};
var o = {key: "page_rules", tag_library: {ok: true}};
var h1 = F.pageCell(cell, cd, o, "C:/x.toml", 0);
var codes = {k: "codes", chips: [{kind:"tag", id:"jewel", label:"珠宝", partial:true, covered:2, total:3}],
             extras: [], shown: "珠宝", readable: true, raw: '["jew","mjw"]'};
var cd2 = {key: "codes", type: "item_tags", tag_set: "currency"};
var h2 = F.chipsCell(codes, cd2, o, "C:/x.toml", 0);
console.log(JSON.stringify({h1: h1, h2: h2}));
"""
    hp = os.path.join(tmp, "_cell.js")
    io.open(hp, "w", encoding="utf-8", newline="\n").write(harness)
    import subprocess
    try:
        pr = subprocess.run(["node", hp], capture_output=True, text=True, timeout=30)
        hh = json.loads(pr.stdout.strip() or "{}")
    except Exception as e:                             # noqa: BLE001
        hh = {}
        print("  （node 不可用：%s）" % e)
    h1, h2 = hh.get("h1", ""), hh.get("h2", "")
    check("页号格渲染出两个数字框", h1.count("pd-pagein") == 2, h1[:160])
    check("页号格显示 505 / 506", 'value="505"' in h1 and 'value="506"' in h1, h1[:160])
    check("页号格不含原始 token（连引号）", "&quot;505-506&quot;" not in h1 and '"505-506"' not in h1)
    check("物品格渲染出中文 chip", "珠宝" in h2 and "pd-chip" in h2, h2[:200])
    check("物品格不含原始代码数组",
          '["jew","mjw"]' not in h2 and "mjw" not in h2 and '"jew"' not in h2, h2[:200])
    check("物品格带「添加」按钮并记住已选 tag",
          'data-tags="[&quot;jewel&quot;]"' in h2, h2[:260])

    # =============== 7. 端到端 ===============
    print("\n=== 7. 端到端（临时配置）===")
    import web.api as api                              # noqa: E402
    from fastapi.testclient import TestClient          # noqa: E402

    client = TestClient(api.app)
    try:
        api.state.settings["game_dir"] = game
        api.state._pm_cache.clear()
        tf = os.path.join(game, "ruffneckk-bulk-currency-deposit.toml")
        io.open(tf, "w", encoding="utf-8", newline="\n").write(CFG)

        r = client.post("/api/player/options/table-cell",
                        json={"path": tf, "table": "page_rules", "index": 0,
                              "column": "page", "value": {"start": 505, "end": 511}})
        check("接口改页号 200", r.status_code == 200, r.text[:140])
        got = tomllib.loads(io.open(tf, encoding="utf-8").read())
        check("页号写进文件", got["page_rules"][0]["page"] == "505-511", got)

        r = client.post("/api/player/options/table-cell",
                        json={"path": tf, "table": "page_rules", "index": 0,
                              "column": "codes", "value": {"tags": ["rune"], "extra": []}})
        check("接口改物品类型 200", r.status_code == 200, r.text[:140])
        got = tomllib.loads(io.open(tf, encoding="utf-8").read())
        check("标签展开成代码写进文件", got["page_rules"][0]["codes"] == ["r01", "r02"], got)

        r = client.post("/api/player/options/table-cell",
                        json={"path": tf, "table": "page_rules", "index": 0,
                              "column": "codes", "value": {"tags": ["nope"], "extra": []}})
        check("不认识的类型被拒（400）", r.status_code == 400, r.text[:140])

        r = client.post("/api/player/options/table-cell",
                        json={"path": tf, "table": "page_rules", "index": 0,
                              "column": "codes", "value": {"tags": [], "extra": ["hax"]}})
        check("物品库里没有的代码被拒（400）", r.status_code == 400, r.text[:140])

        r = client.post("/api/player/options/table-cell",
                        json={"path": tf, "table": "page_rules", "index": 0,
                              "column": "page", "value": {"start": 0, "end": 5}})
        check("页号 0 被拒（400）", r.status_code == 400, r.text[:140])

        r = client.post("/api/player/options/table-cell",
                        json={"path": tf, "table": "page_rules", "index": 0,
                              "column": "hack", "value": {"text": "1"}})
        check("未声明的列被拒（403）", r.status_code == 403, r.text[:140])

        # 视图走接口：格子里依然是中文摘要
        v = client.get("/api/player/options", params={"path": tf}).json()
        ti2 = [o for g in v["groups"] for o in g["options"] if o["type"] == "table"][0]
        c0 = {c["k"]: c for c in ti2["cells"][0]}
        check("接口视图页号是中文摘要", c0["page"]["shown"] == "505–511 页", c0["page"]["shown"])
        check("接口视图物品是中文 chips",
              [x["label"] for x in c0["codes"]["chips"]] == ["符文"],
              c0["codes"]["chips"])
    finally:
        try:
            api.state.reload()
        except Exception:                              # noqa: BLE001
            pass

    # =============== 8. JSON 对象数组也走同一套界面层 ===============
    print("\n=== 8. 分类对应的页（JSON 对象数组）===")
    ORG = json.dumps({"categoryPages": [
        {"key": "material:ore", "first": 10, "last": 19},
        {"key": "*:unique", "first": 50, "last": 69},
    ], "blacklist": []}, ensure_ascii=False, indent=2) + "\n"
    decl2, _s2, err2 = po.load_decl("d2rl-auto-organize.json", tmp)
    check("自动整理背包声明可用", decl2 is not None and err2 is None, err2)
    v2 = po.build_view(ORG, decl2, game_root=game, data_dir=tmp)
    t3 = [o for g in v2["groups"] for o in g["options"] if o.get("type") == "table"][0]
    check("JSON 对象数组渲染成表格（2 条）", t3["rowcount"] == 2, t3["rowcount"])
    check("行操作关闭（分类由插件定义，不能加删）", t3["row_ops"] == "", t3["row_ops"])
    check("格子可编辑", t3["editable"] is True)
    check("分类列只读 + 显示中文", t3["columns"][0]["readonly"] is True and
          t3["cells"][0][0]["shown"] == "材料 · 矿石", t3["cells"][0][0])
    c1 = {c["k"]: c for c in t3["cells"][0]}
    check("页号列解析成起止", c1["page"]["page"] == {"start": 10, "end": 19}, c1["page"])
    check("页号列是 page_range + fields 声明",
          t3["columns"][1]["type"] == "page_range" and
          t3["columns"][1]["fields"] == ["first", "last"], t3["columns"][1])

    outj, ej = po.set_json_cell(ORG, [(("categoryPages", 0, "first"), 11),
                                      (("categoryPages", 0, "last"), 19)])
    check("JSON 单元格写入成功", ej is None, ej)
    d2 = json.loads(outj)
    check("只改了一条的 first", d2["categoryPages"][0]["first"] == 11
          and d2["categoryPages"][1]["first"] == 50, d2["categoryPages"])
    check("只差 1 行（注释/缩进/键序不动）",
          len([1 for a, b in zip(ORG.splitlines(), outj.splitlines()) if a != b]) == 1,
          outj)
    badj, ebj = po.set_json_cell(ORG, [(("categoryPages", 0, "nope"), 1)])
    check("不存在的字段拒绝写", badj is None and "找不到" in ebj, ebj)

    jf = os.path.join(game, "d2rl-auto-organize.json")
    io.open(jf, "w", encoding="utf-8", newline="\n").write(ORG)
    # 上一节的 finally 调过 api.state.reload()，game_dir 被还原成真机路径了，
    # 不重设回来，下面写沙盒文件会被白名单挡掉（403）
    api.state.settings["game_dir"] = game
    r = client.post("/api/player/options/table-cell",
                    json={"path": jf, "table": "categoryPages", "index": 1,
                          "column": "page", "value": {"start": 50, "end": 66}})
    check("接口改 JSON 页号 200", r.status_code == 200, r.text[:140])
    got = json.loads(io.open(jf, encoding="utf-8").read())
    check("JSON 页号写进文件", got["categoryPages"][1]["last"] == 66,
          got["categoryPages"][1])
    r = client.post("/api/player/options/table-cell",
                    json={"path": jf, "table": "categoryPages", "index": 1,
                          "column": "page", "value": {"start": 1200, "end": 66}})
    check("JSON 页号越界被拒（400）", r.status_code == 400, r.text[:140])
    r = client.post("/api/player/options/table-cell",
                    json={"path": jf, "table": "categoryPages", "index": 0,
                          "column": "key", "value": {"text": "x"}})
    check("只读的分类列被拒（400）", r.status_code == 400, r.text[:140])

    # =============== 9. 标签面板交互 + 托盘 ===============
    print("\n=== 9. 面板交互 / 托盘 ===")
    check("面板选项是 div（label 会因焦点滚动触发关闭）",
          'class="pd-tagopt' in js_src and '<label class="pd-tagopt' not in js_src)
    check("面板内部点击不外泄",
          'pop.addEventListener("click"' in js_src and
          'pop.addEventListener("pointerdown"' in js_src)
    check("滚动监听跳过面板内部", 't.closest(".pd-tagpop, .pd-colorpop")' in js_src)
    check("表格用 thead/tbody（表头不再算成数据行）",
          "<thead>" in js_src and "<tbody>" in js_src)
    css_src = io.open(os.path.join(ROOT, "web", "static", "css", "player.css"),
                      encoding="utf-8").read()
    check("长表内部滚动 + 吸顶表头（CSS）", ".pd-tablescroll.tall" in css_src)
    check("页号非法时输入框回滚（data-saved）", "data-saved" in js_src)
    tray_src = os.path.join(ROOT, "web", "tray.py")
    check("托盘模块存在", os.path.isfile(tray_src))
    tsrc = io.open(tray_src, encoding="utf-8").read() if os.path.isfile(tray_src) else ""
    check("托盘用 Shell_NotifyIcon", "Shell_NotifyIconW" in tsrc and "NIM_ADD" in tsrc)
    check("托盘菜单有「打开配置页面」「退出启动器」",
          "打开配置页面" in tsrc and "退出启动器" in tsrc)
    app_src = io.open(os.path.join(ROOT, "web", "app.py"), encoding="utf-8").read()
    check("网页模式接入托盘 + 可退出",
          "tray.start(" in app_src and "quit_evt" in app_src)
    check("托盘图标随包（spec 收录 icon.ico）",
          "assets/icon.ico" in io.open(os.path.join(ROOT, "D2RLoaderManager.spec"),
                                       encoding="utf-8").read())

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

sys.exit(0 if _fail == 0 else 1)
