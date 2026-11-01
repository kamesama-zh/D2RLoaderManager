# -*- coding: utf-8 -*-
"""守卫：JSON 配置可编辑 + 规则表可删除 + 双引号写坏（2026-11-01 用户报）。

## 一、自动整理背包整页不可编辑

上一轮把 JSON 配置整体标了只读，注释理由是「按行写会毁格式」——
但 JSON 走的是 `JsonTab` + `jsonconf` 的**区间替换**，注释/缩进/键序都不动，
本来就能安全编辑。真正缺的是「数组写入」：`set_scalar` 只懂标量，
数组会被 `str()` 成 Python repr 塞回去，那才会坏。

本守卫盯的是：
- `set_value` 能写数组，且**按原文缩进宽度**重排（你那份是 2 空格，不是 4）
- `_flatten_json_paths` 给的路径能定位到真实键
- `build_view` 里只有「对象 / 对象数组」才 readonly，标量/普通数组必须可编辑
- 前端把 jpath 带上了，写回时走 `path` 而不是 `idx`

## 二、规则表没有删除入口，且逐格编辑会写出双引号

格子显示的是文件里的**原始 token**（`"511-512"` 连引号），玩家照着连引号输进去，
后端按 string 又补一层引号 → `""5133-515""`，TOML 直接解析失败。

本守卫盯的是：删除按块处理（含注释归属、条数复验）+ string 写回剥多余引号。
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

from configview import jsonconf                        # noqa: E402
from configview import player_options as po           # noqa: E402

JS = os.path.join(ROOT, "web", "static", "js", "player.js")
API = os.path.join(ROOT, "web", "api.py")

# ★ 2026-11-01：本文件要**真的写配置文件**，写操作会被「游戏正在运行」的闸门
#   拦成 409 —— 游戏开着时整片假红。只在本测试进程内旁路；检测本身由
#   test_gameproc.py / test_running_state_sync.py 负责。
import configview.gameproc as _gp                      # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""   # save_tab 用的是这个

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


try:
    # =============== 1. jsonconf：数组写入与排版 ===============
    print("\n=== 1. JSON 数组写入 ===")
    t_multi = '{\n  "list": [\n    "x",\n    "y"\n  ],\n  "n": 1\n}'
    doc = jsonconf.parse(t_multi, "t.json")
    out = jsonconf.set_value(doc, ("list",), ["x", "y", "z"])
    check("数组写回后仍是合法 JSON", json.loads(out)["list"] == ["x", "y", "z"], out)
    check("多行数组保持多行 + 原缩进（2 空格）",
          '\n    "z"\n  ]' in out.replace("\r", ""), repr(out))
    check("对象数组也能写", json.loads(
        jsonconf.set_value(doc, ("list",), [{"a": 1}]))["list"] == [{"a": 1}])

    doc2 = jsonconf.parse('{"k": ["a", "b"], "b": true}', "t.json")
    check("单行数组仍输出单行",
          jsonconf.set_value(doc2, ("k",), ["a", "c"]).startswith('{"k": ["a", "c"]'),
          jsonconf.set_value(doc2, ("k",), ["a", "c"]))
    check("标量走 scalar_token（true 不加引号）",
          jsonconf.set_value(doc2, ("b",), False) == '{"k": ["a", "b"], "b": false}',
          jsonconf.set_value(doc2, ("b",), False))

    # =============== 2. 路径与类型推断 ===============
    print("\n=== 2. JSON 路径与控件类型 ===")
    real = r"H:\gamess\Diablo3.3\d2rloader\config\d2rl-auto-organize.json"
    if os.path.isfile(real):
        txt = io.open(real, encoding="utf-8").read()
        vals, paths = po._flatten_json_paths(txt)
        check("能拿到路径表", bool(paths))
        check("blacklist 的路径是 ('blacklist',)", paths.get("blacklist") == ("blacklist",),
              paths.get("blacklist"))
        check("布尔推断为 bool", po._json_vtype(True) == "bool")
        check("整数推断为 number", po._json_vtype(32) == "number")
        check("字符串数组推断为 list", po._json_vtype(["a"]) == "list")
        check("对象数组推断为 objarray（不可用输入框改）",
              po._json_vtype([{"a": 1}]) == "objarray")

        # 声明视图：只有 objarray 才只读
        decl, _src, err = po.load_decl("d2rl-auto-organize.json", r"C:\__n__")
        check("内置声明可用", decl is not None and err is None, err)
        view = po.build_view(txt, decl)
        opts = [o for g in view["groups"] for o in g["options"]]
        ro = [o["key"] for o in opts if o.get("readonly")]
        check("只有 categoryPages 是只读", ro == ["categoryPages"], ro)
        editable = [o for o in opts if not o.get("readonly")]
        check("可编辑项都带 jpath",
              all(o.get("jpath") for o in editable),
              [o["key"] for o in editable if not o.get("jpath")][:4])
        check("可编辑项占比 > 90%",
              len(editable) >= len(opts) * 0.9, (len(editable), len(opts)))
    else:
        print("  （跳过：本机没有真实配置）")

    # =============== 3. delete_table_row ===============
    print("\n=== 3. 规则表删除 ===")
    T = ('# 领头注释\n[[rules]]\npage = "1-2"\ncodes = ["a"]\n\n'
         '# 第二条的说明\n[[rules]]\npage = "3-4"\ncodes = ["b"]\n\n'
         '[[rules]]\npage = "5-6"\ncodes = ["c"]\n')
    check("原始 3 条", len(tomllib.loads(T)["rules"]) == 3)

    n0, e0 = po.delete_table_row(T, "rules", 0)
    check("删第一条：无错误", e0 is None, e0)
    if n0:
        d = tomllib.loads(n0)
        check("删第一条：剩 2 条", len(d["rules"]) == 2, d["rules"])
        check("删第一条：剩下的是 3-4 / 5-6",
              [x["page"] for x in d["rules"]] == ["3-4", "5-6"], d["rules"])

    n1, e1 = po.delete_table_row(T, "rules", 1)
    check("删中间那条：无错误", e1 is None, e1)
    if n1:
        d = tomllib.loads(n1)
        check("删中间：剩 1-2 / 5-6",
              [x["page"] for x in d["rules"]] == ["1-2", "5-6"], d["rules"])
        check("中间删除后块之间仍有空行分隔", "[[rules]]\n\n\n[[rules]]" not in n1, n1)
        check("被删那条的说明注释一起带走", "第二条的说明" not in n1, n1)

    n2, e2 = po.delete_table_row(T, "rules", 2)
    check("删最后那条：无错误", e2 is None, e2)
    if n2:
        check("删最后：剩 2 条", len(tomllib.loads(n2)["rules"]) == 2)
        check("删最后：文件仍可解析", tomllib.loads(n2)["rules"][-1]["page"] == "3-4")

    check("越界报错而不是乱删",
          po.delete_table_row(T, "rules", 9)[0] is None
          and "越界" in (po.delete_table_row(T, "rules", 9)[1] or ""))
    check("表不存在时报错", po.delete_table_row(T, "nope", 0)[0] is None)
    check("表名非法时报错", po.delete_table_row(T, "a b", 0)[0] is None)

    # =============== 4. 前端/接口的接线 ===============
    print("\n=== 4. 界面与接口接线 ===")
    check("前端行上带 data-jpath", "data-jpath" in js_src)
    check("writeOption 有路径时传 path", "payload.path = JSON.parse(jp)" in js_src)
    check("表格每行有删除按钮", "delTableRow" in js_src and "pd-rowdel" in js_src)
    check("删除有二次确认", "删除后不可撤销" in js_src)
    check("删除后丢 tab 缓存重读", "this._tabs.delete(path)" in js_src)
    check("后端有 table-del 端点", "/api/player/options/table-del" in api_src)
    check("删除端点也走写白名单", "_cfg_write_allowed(req.path)" in api_src)
    check("删除端点也守游戏运行", "_game_on()" in api_src)
    # 双引号：string 类型写回要剥一层
    check("string 写回会剥掉多余引号", "raw[1:-1]" in api_src)

    # =============== 5. 端到端：删除接口 + 数组写入 ===============
    print("\n=== 5. 端到端（临时文件）===")
    import web.api as api                              # noqa: E402
    from fastapi.testclient import TestClient          # noqa: E402

    client = TestClient(api.app)
    tmp = tempfile.mkdtemp(prefix="jsonfix_")
    try:
        api.state.settings["game_dir"] = tmp
        api.state._pm_cache.clear()

        # 5.1 删除
        tf = os.path.join(tmp, "rules.toml")
        io.open(tf, "w", encoding="utf-8", newline="\n").write(T)
        r = client.post("/api/player/options/table-del",
                        json={"path": tf, "table": "rules", "index": 1})
        check("接口删中间一条 200", r.status_code == 200, r.text[:120])
        aft = io.open(tf, encoding="utf-8").read()
        check("接口删除后剩 2 条", len(tomllib.loads(aft)["rules"]) == 2)
        check("接口删除后仍是合法 TOML", "page" in aft)

        # 5.2 JSON 写入（数组 + 标量）
        jf = os.path.join(tmp, "cfg.json")
        io.open(jf, "w", encoding="utf-8", newline="\n").write(
            '{\n  "flag": true,\n  "num": 3,\n  "list": [\n    "a",\n    "b"\n  ]\n}\n')
        rt = client.post("/api/open", params={"path": jf}, json={}).json()
        jt = rt["tab_id"]
        check("JSON 打开成功", bool(jt))

        def push(path, value):
            rr = client.post("/api/tab/%s/update" % jt, json={"path": path, "value": value})
            if rr.status_code != 200:
                return "HTTP %s %s" % (rr.status_code, rr.text[:100])
            client.post("/api/tab/%s/save" % jt, json={"allow_while_running": False})
            return "ok"

        check("写 bool", push(["flag"], "false") == "ok")
        check("写 number", push(["num"], "9") == "ok")
        check("写数组", push(["list"], '["a", "c"]') == "ok")
        d = json.loads(io.open(jf, encoding="utf-8").read())
        check("三种都落到文件里",
              d == {"flag": False, "num": 9, "list": ["a", "c"]}, d)

        # 5.3 双引号：string 行连引号一起写入也不会写坏
        sf = os.path.join(tmp, "s.toml")
        io.open(sf, "w", encoding="utf-8", newline="\n").write(
            '[[r]]\npage = "1-2"\ncodes = ["a"]\n')
        st = client.post("/api/open", params={"path": sf}, json={}).json()["tab_id"]
        rows = [e for g in client.get("/api/tab/%s" % st).json()["data"]["groups"]
                for e in g["entries"]]
        idx = next(e["idx"] for e in rows if e.get("key") == "page")
        rr = client.post("/api/tab/%s/update" % st,
                         json={"idx": idx, "value": '"3-4"'})   # 玩家连引号一起输
        client.post("/api/tab/%s/save" % st, json={"allow_while_running": False})
        txt = io.open(sf, encoding="utf-8").read()
        check("连引号输入不会被写成双引号",
              'page = "3-4"' in txt and '""' not in txt, txt.strip())
        check("写回后仍是合法 TOML", tomllib.loads(txt)["r"][0]["page"] == "3-4")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            api.state.reload()
        except Exception:                              # noqa: BLE001
            pass

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    pass

sys.exit(0 if _fail == 0 else 1)
