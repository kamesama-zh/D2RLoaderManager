# -*- coding: utf-8 -*-
"""守卫：切换界面模式**不能**改「启动时默认进入」。

2026-11-04 用户报：设置里定好「启动时默认进入 = 玩家模式」，进玩家页点了
「切换到开发者模式」之后，这个设置跟着变成开发者模式，下次启动也进开发者页。

根因：`POST /api/mode` 写的是 `settings.ui_mode` —— 那正是「启动默认界面」
这个设置项本身。于是「切一次」等于「改默认」。

本守卫钉住：
1. 源码层：切换端点不再回写 settings.ui_mode；根路由按「当前模式」选页
2. 行为层：切换后磁盘里 ui_mode 不变；/ 立刻换页；清掉会话（≈重启）后回到默认
3. 设置页那条路仍然有效（改默认要能改）
"""
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import web.api as api                                      # noqa: E402
from fastapi.testclient import TestClient                   # noqa: E402

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


def main():
    api_src = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()

    print("\n=== 1. 源码层：两个概念分开了 ===")
    check("有 default_mode / current_mode / set_session_mode",
          all(("def %s(" % n) in api_src
              for n in ("default_mode", "current_mode", "set_session_mode")))
    check("会话模式只存内存（__init__ 里 _session_mode = None）",
          "self._session_mode = None" in api_src)
    check("切换端点不再写 settings.ui_mode",
          'state.settings["ui_mode"] = req.mode' not in api_src)
    check("切换端点也不再 save()（切一次不该落盘）",
          "state.save()" not in api_src.split("async def set_mode")[1].split("@app.")[0])
    check("根路由按 current_mode 选页",
          'name = "player.html" if state.current_mode() == "player"' in api_src)
    check("GET /api/mode 同时报 default（界面能说清这是临时状态）",
          '"default": state.default_mode()' in api_src)

    print("\n=== 2. 行为层：切过去 / 重启回来 ===")
    old_sp = api.SETTINGS_PATH
    old_settings = dict(api.state.settings)
    tmp = tempfile.mkdtemp(prefix="modesess_")
    try:
        api.SETTINGS_PATH = os.path.join(tmp, "settings.json")
        io.open(api.SETTINGS_PATH, "w", encoding="utf-8").write(
            json.dumps({"ui_mode": "player", "ui_mode_migrated": True}))
        api.state.reload()
        api.state.set_session_mode(None)
        c = TestClient(api.app)

        check("默认在玩家页", 'id="pd-app"' in c.get("/").text)

        r = c.post("/api/mode", json={"mode": "dev"})
        check("POST dev 200", r.status_code == 200, r.text[:100])
        check("回来就说明 default 没变", r.json().get("default") == "player", r.json())
        check("/ 立刻换成开发者页", 'id="sidebar"' in c.get("/").text)

        disk = json.loads(io.open(api.SETTINGS_PATH, encoding="utf-8").read())
        check("磁盘 ui_mode 仍是 player（用户报的就是这条）",
              disk.get("ui_mode") == "player", disk.get("ui_mode"))
        check("内存 settings.ui_mode 也没变",
              api.state.settings.get("ui_mode") == "player",
              api.state.settings.get("ui_mode"))

        api.state.set_session_mode(None)         # ≈ 进程重启
        api.state.reload()
        check("重启后回到玩家页（默认说了算）", 'id="pd-app"' in c.get("/").text)
        check("重启后 GET /api/mode 报 player",
              c.get("/api/mode").json().get("mode") == "player")

        print("\n=== 3. 设置页那条路仍然有效 ===")
        r = c.post("/api/settings", json={"settings": {"ui_mode": "dev"}})
        check("POST /api/settings 200", r.status_code == 200, r.text[:100])
        api.state.set_session_mode(None)
        check("清掉会话后 / 给开发者页（默认真的改了）",
              'id="sidebar"' in c.get("/").text)
        api.state.set_session_mode(None)
        api.state.reload()
        check("重启后仍是开发者页", 'id="sidebar"' in c.get("/").text)

        print("\n=== 4. 脏值 ===")
        r = c.post("/api/mode", json={"mode": "nope"})
        check("非法 mode → 400", r.status_code == 400, r.status_code)
        check("非法值不会改当前模式", api.state.current_mode() == "dev",
              api.state.current_mode())
    finally:
        api.SETTINGS_PATH = old_sp
        api.state.settings = old_settings
        api.state.set_session_mode(None)
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
