# -*- coding: utf-8 -*-
"""守卫：开发者界面里能设置「启动时默认进哪个界面」（2026-11-01 用户要求）。

以前只有两个入口：玩家页「切换到开发者模式」、开发者菜单「切换到玩家模式」——
都是**切过去**才记下来。想「下次启动就落在开发者页」得先切一次再切回来，很别扭。

本守卫盯：
1. 设置弹窗里有 `set-uimode`（玩家 / 开发者），且 fill / save / 脏检查三处都接上
2. `/api/settings` 只接受 player / dev，脏值不落盘
3. 改完 `/` 真的换页（这是「默认界面」的最终判据，不是只看设置里字符串对不对）
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PLUGINS = os.path.join(ROOT, "web", "static", "js", "plugins.js")
API = os.path.join(ROOT, "web", "api.py")
pj = io.open(PLUGINS, encoding="utf-8").read()
api_src = io.open(API, encoding="utf-8").read()

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:200]) if extra else "")


try:
    print("\n=== 1. 设置弹窗 ===")
    check("有「启动时默认进入」下拉", 'id="set-uimode"' in pj)
    check("两个选项是 player / dev",
          '<option value="player">' in pj and '<option value="dev">' in pj)
    check("打开时回填当前值", 'document.getElementById("set-uimode").value' in pj)
    check("保存时带上 ui_mode", "ui_mode: document.getElementById(\"set-uimode\")" in pj)
    check("脏检查也算上它", 'ui_mode: g("set-uimode")' in pj)
    # ★ 2026-11-04：切换模式改成「只影响本次运行」后，文案必须说清这件事
    #   （原来写的是「三处是同一个设置」，那正是被修掉的错误行为）
    check("文案说清「切换只影响本次运行、不改这里」",
          "只切<b>本次运行</b>" in pj and "不会改这里" in pj)

    print("\n=== 2. 后端校验 ===")
    check("save_settings 只收 player/dev",
          'if new["ui_mode"] not in ("player", "dev")' in api_src)
    check("根路由按「当前模式」选页（会话优先、其次默认）",
          'name = "player.html" if state.current_mode() == "player"' in api_src)
    check("切换模式的端点不再回写 settings.ui_mode",
          'state.settings["ui_mode"] = req.mode' not in api_src)

    print("\n=== 3. 端到端：改设置 → 根路由真的换页 ===")
    import web.api as api
    from fastapi.testclient import TestClient
    client = TestClient(api.app)
    old = (api.state.settings or {}).get("ui_mode")

    def page_marks():
        r = client.get("/")
        if r.status_code != 200:
            return "HTTP %s" % r.status_code
        t = r.text
        return "player" if 'id="pd-app"' in t else ("dev" if 'id="menubar"' in t or "menu-file" in t else "?")

    r = client.post("/api/settings", json={"settings": {"ui_mode": "player"}})
    check("保存 player 200", r.status_code == 200, r.text[:120])
    check("根路由返回玩家页", page_marks() == "player", page_marks())

    r = client.post("/api/settings", json={"settings": {"ui_mode": "dev"}})
    check("保存 dev 200", r.status_code == 200, r.text[:120])
    check("根路由返回开发者页", page_marks() == "dev", page_marks())
    check("/api/mode 读回来是 dev", client.get("/api/mode").json().get("mode") == "dev")

    # 脏值：不能把 ui_mode 写成 "xxx" 让根路由落到意料之外的页面
    r = client.post("/api/settings", json={"settings": {"ui_mode": "xxx"}})
    check("脏值被忽略（仍 200）", r.status_code == 200, r.text[:120])
    check("脏值没落盘（仍是 dev）",
          (api.state.settings or {}).get("ui_mode") == "dev",
          api.state.settings.get("ui_mode"))

    # 还原用户原来的设置
    if old in ("player", "dev"):
        client.post("/api/settings", json={"settings": {"ui_mode": old}})
    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    pass

sys.exit(0 if _fail == 0 else 1)
