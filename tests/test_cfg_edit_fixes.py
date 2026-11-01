# -*- coding: utf-8 -*-
"""守卫：配置页四个实测缺陷（2026-11-01 用户报）。

四个问题都不是「样式不对」，每个都能让玩家直接没法用：

1. 点「新增一条」永远弹「游戏正在运行」，可是游戏根本没开
   → 根因：`if game_running():` 里那个 `game_running` 是
     `GET /api/game/running` 的**端点函数**，返回 `{"running": bool}`，
     非空 dict 恒为真。写操作全被自己的守卫挡死。
2. 点颜色没反应
   → 根因：document 的 click 监听无差别 `closeColor()`，
     按钮的 onclick 刚开、事件冒泡到 document 立刻又关。
3. 「拾取哪些分类」这类数组选项填不进去
   → 根因：`type == "list"` 渲染成只读摘要；而且就算能改，
     端点只写 `ln.value` 不动 `ln.items`，而数组是拿 `items` 渲染的，
     改完保存等于没改。
4. 刷新后视图被重置（内容像丢了半页）
   → 根因：`loadConfig` 固定 `renderConfigView(0)` + 骨架屏把
     scrollTop 夹回 0 + 「更多选项」折叠态没记住。

本守卫抓的是**根因**，不是文案：改了文案而机制没修，这里照样红。
"""
import io
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import config_model as cm            # noqa: E402

API = os.path.join(ROOT, "web", "api.py")

# ★ 2026-11-01：本文件要**真的写配置文件**，写操作会被「游戏正在运行」的闸门
#   拦成 409 —— 游戏开着时整片假红。只在本测试进程内旁路；检测本身由
#   test_gameproc.py / test_running_state_sync.py 负责。
import configview.gameproc as _gp                      # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""   # save_tab 用的是这个

JS = os.path.join(ROOT, "web", "static", "js", "player.js")

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


def read(p):
    return io.open(p, encoding="utf-8").read()


try:
    api_src = read(API)
    js_src = read(JS)

    # =============== 1. 运行守卫：端点函数不能再被当布尔用 ===============
    print("\n=== 1. 「游戏在运行」误报 ===")
    # 允许出现在注释里（本守卫自己的说明文字），代码行必须没有
    # 用 AST 精确找「if 的条件里调用了 game_running」——
    # 按文本 grep 会被注释和说明文字干扰（第一版就误报了自己写的注释）
    import ast as _ast
    _tree = _ast.parse(api_src)
    _bad = []
    for node in _ast.walk(_tree):
        if not isinstance(node, (_ast.If, _ast.While, _ast.Assert)):
            continue
        cond = getattr(node, "test", None)
        if cond is None:
            continue
        for sub in _ast.walk(cond):
            if (isinstance(sub, _ast.Call) and isinstance(sub.func, _ast.Name)
                    and sub.func.id == "game_running"):
                _bad.append(getattr(node, "lineno", 0))
    check("代码里不再把端点 `game_running()` 当布尔用",
          not _bad, "行号 %s" % _bad[:5])
    check("存在纯布尔辅助 `_game_on()`", "def _game_on(" in api_src)
    check("写操作走 `_game_on()`",
          api_src.count("if _game_on():") >= 3, api_src.count("if _game_on():"))

    # 真的调用一次，确认返回 bool 而不是 dict
    import web.api as api                                  # noqa: E402
    check("`_game_on()` 返回 bool", isinstance(api._game_on(), bool),
          type(api._game_on()).__name__)

    # =============== 2. 色盘：点击不能被全局监听立刻关掉 ===============
    print("\n=== 2. 点颜色没反应 ===")
    m = re.search(r'document\.addEventListener\("click", function \(e\) \{(.{0,600}?)\}\);',
                  js_src, re.S)
    check("document 的 click 监听接收事件对象", m is not None)
    if m:
        body = m.group(1)
        check("跳过色块按钮与色盘内部",
              ".pd-colorpick" in body and ".pd-colorpop" in body, body[:160])
    # 滚动误关也要有保护（平滑滚动/布局抖动会补一个 scroll）
    # 监听签名允许带事件参数（2026-11-01：为跳过面板内部滚动，改成了 (e)）
    # 窗口从 400 放宽到 900：函数体里多了「面板内部滚动不算」那几行
    ms = re.search(r'document\.addEventListener\("scroll", function \(e?\) \{(.{0,900}?)\}, true\);',
                   js_src, re.S)
    check("scroll 监听有「刚打开 300ms 内不关」保护",
          bool(ms) and "_colorOpenedAt" in ms.group(1),
          ms.group(1)[:160] if ms else "未找到 scroll 监听")
    check("openColor 记录打开时刻",
          "_colorOpenedAt = Date.now()" in js_src.replace("this.", ""))

    # =============== 3. 数组选项可编辑 + 写回真的生效 ===============
    print("\n=== 3. 数组选项填不进去 ===")
    # 前端：list 类型必须是 input，不是只读 span
    check("list 类型渲染成可编辑输入框", 'data-opt-list=' in js_src)
    check("有 listText / listToken / onOptList 三个函数",
          all(k in js_src for k in ("listText: function", "listToken: function",
                                    "onOptList: function")))
    check("list 输入框绑了 onchange",
          'onchange="PD.onOptList(this)"' in js_src)

    # 后端：set_array 必须同时更新 items（渲染靠 items）
    check("config_model 有公开的 set_array", hasattr(cm, "set_array"))
    ln = cm.Line("entry", 'a = [1, 2]', "toml")
    cm._set_value(ln, "[1, 2]")
    changed = cm.set_array(ln, '["x", "y"]')
    check("set_array 返回 True", changed is True)
    check("items 被同步（渲染字段）", ln.items == ['"x"', '"y"'], ln.items)
    check("vtype 仍是 array", ln.vtype == "array", ln.vtype)
    check("拒绝非法 token", cm.set_array(ln, "not-an-array") is False)
    check("空数组也接受", cm.set_array(ln, "[]") is True and ln.items == [], ln.items)

    # 端点：数组改动要真的落到文件
    from fastapi.testclient import TestClient                 # noqa: E402
    client = TestClient(api.app)
    tmp = tempfile.mkdtemp(prefix="cfgfix_")
    try:
        api.state.settings["game_dir"] = tmp          # 让 tmp 进写白名单
        api.state._pm_cache.clear()
        cfg = os.path.join(tmp, "arr.toml")
        io.open(cfg, "w", encoding="utf-8", newline="\n").write(
            '[sec]\nname = "a"\npickup_categories = ["runes", "gems"]\nnum = 3\n')

        r = client.post("/api/open", params={"path": cfg}, json={}).json()
        tid = r["tab_id"]
        rows = [e for g in r["data"]["groups"] for e in g["entries"]]
        idx = next(e["idx"] for e in rows if e.get("key") == "pickup_categories")
        client.post("/api/tab/%s/update" % tid,
                    json={"idx": idx, "value": '["runes"]'})
        client.post("/api/tab/%s/save" % tid, json={"allow_while_running": False})
        after = read(cfg)
        check("数组改动落盘（不是只改 value）",
              'pickup_categories = ["runes"]' in after,
              [l for l in after.splitlines() if "pickup" in l])

        # 非法数组要被拒，且文件不被写坏
        r2 = client.post("/api/tab/%s/update" % tid,
                         json={"idx": idx, "value": "runes"})
        check("非法数组返回 400", r2.status_code == 400, r2.status_code)
        check("拒绝后文件仍是合法 TOML",
              'pickup_categories = ["runes"]' in read(cfg))

        # 普通字符串不能被塞进引号里（回归：别为了修数组把 text 改坏）
        nidx = next(e["idx"] for e in rows if e.get("key") == "name")
        client.post("/api/tab/%s/update" % tid, json={"idx": nidx, "value": "b"})
        client.post("/api/tab/%s/save" % tid, json={"allow_while_running": False})
        check("字符串改值仍是 name = \"b\"",
              'name = "b"' in read(cfg), [l for l in read(cfg).splitlines() if "name" in l])

        # =============== 4. 刷新不能把视图重置 ===============
        print("\n=== 4. 刷新丢内容 ===")
        check("loadConfig 不再固定 renderConfigView(0)",
              "this.renderConfigView(0);" not in js_src)
        check("按 path 找回原来那个配置", "keepPath" in js_src)
        check("清空内容前先记滚动位置", "this._keepScroll = _c0" in js_src)
        check("折叠态会被记住并还原",
              "_cfgMoreOpen" in js_src and 'cm.classList.add("open")' in js_src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        # 这个测试改过 state.settings，必须撤回（否则污染真实 settings.json）
        try:
            api.state.reload()
        except Exception:                            # noqa: BLE001
            pass

    # =============== 5. 前端 listText / listToken 纯函数 ===============
    print("\n=== 5. 数组文本互转（前端）===")
    node = shutil.which("node")
    if not node:
        print("  （跳过：本机没有 node）")
    else:
        import subprocess

        def grab(name):
            """从 player.js 里抠出 `name: function (...) { ... }` 整块（按括号配平）。"""
            i = js_src.find("    " + name + ": function (")
            assert i > 0, name
            j = js_src.find("{", i)
            depth, k = 0, j
            while k < len(js_src):
                ch = js_src[k]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return js_src[i:k + 1]
                k += 1
            raise AssertionError(name)

        script = ("var PD = {" + grab("listText") + ",\n" + grab("listToken") + "};\n"
                  "var out = [];\n"
                  "function eq(n, a, b) { out.push([n, JSON.stringify(a) === JSON.stringify(b), a, b]); }\n"
                  "eq('字符串数组→文本', PD.listText('[\"runes\", \"gems\"]'), 'runes, gems');\n"
                  "eq('数字数组→文本', PD.listText('[4, 8]'), '4, 8');\n"
                  "eq('空数组→空串', PD.listText('[]'), '');\n"
                  "eq('单引号也认', PD.listText(\"['a', 'b']\"), 'a, b');\n"
                  "eq('文本→字符串数组', PD.listToken('runes, gems', '[]'), '[\"runes\", \"gems\"]');\n"
                  "eq('文本→数字数组', PD.listToken('4, 8', '[1]'), '[4, 8]');\n"
                  "eq('清空→空数组', PD.listToken('', '[\"a\"]'), '[]');\n"
                  "eq('去空格与空项', PD.listToken(' a ,, b ', '[]'), '[\"a\", \"b\"]');\n"
                  "eq('数字数组混字母→加引号', PD.listToken('4, abc', '[1]'), '[4, \"abc\"]');\n"
                  "console.log(JSON.stringify(out));")
        r = subprocess.run([node, "-e", script], capture_output=True, text=True,
                           encoding="utf-8")
        if r.returncode != 0:
            check("node 能跑通两个函数", False, (r.stderr or "")[:200])
        else:
            for name, ok, a, b in json.loads(r.stdout.strip()):
                check(name, ok, "%r != %r" % (a, b))

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    pass

sys.exit(0 if _fail == 0 else 1)
