# -*- coding: utf-8 -*-
"""验收：切换界面模式**不会**改「启动时默认进入」。

现场复刻：
  1. 设置里「启动时默认进入」= 玩家模式（ui_mode=player）；
  2. 玩家页点「切换到开发者模式」→ POST /api/mode {mode:dev}；
  3. 看：/ 是否给开发者页、ui_mode 是否被改、重启（state.reload）后 / 回到哪一页。

关键判据（也是用户报的那条）：**第 3 步之后 ui_mode 仍必须是 player**。

用法：python tools/verify_mode_session.py
"""
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, ".")

import web.api as api                                     # noqa: E402
from fastapi.testclient import TestClient                  # noqa: E402

OK = FAIL = 0


def ck(name, cond, extra=""):
    global OK, FAIL
    if cond:
        OK += 1
        print("PASS", name)
    else:
        FAIL += 1
        print("FAIL", name, "|", str(extra)[:220])


def marks(html):
    """一眼认出是哪一页：玩家页有 pd-nav / 开发者页有 app.js 的特征。"""
    if "pd-nav" in html or "player.html" in html and "PD" in html:
        return "player"
    return "dev"


def main():
    old_settings_path = api.SETTINGS_PATH
    old_settings = dict(api.state.settings)
    tmp = tempfile.mkdtemp(prefix="modesess_")
    try:
        api.SETTINGS_PATH = os.path.join(tmp, "settings.json")
        io.open(api.SETTINGS_PATH, "w", encoding="utf-8").write(
            json.dumps({"ui_mode": "player", "ui_mode_migrated": True},
                       ensure_ascii=False))
        api.state.reload()
        api.state.set_session_mode(None)
        c = TestClient(api.app)

        print("=== 一、初始：默认玩家模式 ===")
        r = c.get("/api/mode").json()
        ck("mode=player", r.get("mode") == "player", r)
        ck("default=player", r.get("default") == "player", r)
        ck("session=False（还没切过）", r.get("session") is False, r)
        html = c.get("/").text
        ck("/ 返回玩家页", "pd-nav" in html, html[:80])

        print("\n=== 二、切到开发者模式（玩家页那个按钮）===")
        r = c.post("/api/mode", json={"mode": "dev"})
        ck("POST 200", r.status_code == 200, r.text[:120])
        body = r.json() if r.status_code == 200 else {}
        ck("返回 mode=dev", body.get("mode") == "dev", body)
        ck("返回 default 仍是 player（明说默认没变）",
           body.get("default") == "player", body)

        g = c.get("/api/mode").json()
        ck("GET mode=dev（当前在开发者页）", g.get("mode") == "dev", g)
        ck("GET default=player（默认没被改）", g.get("default") == "player", g)
        ck("GET session=True（这是本次运行的临时状态）",
           g.get("session") is True, g)

        print("\n=== 三、最关键：ui_mode 没被改写、没落盘 ===")
        disk = json.loads(io.open(api.SETTINGS_PATH, encoding="utf-8").read())
        ck("内存 settings.ui_mode 仍是 player",
           api.state.settings.get("ui_mode") == "player",
           api.state.settings.get("ui_mode"))
        ck("磁盘 settings.json 里 ui_mode 仍是 player",
           disk.get("ui_mode") == "player", disk.get("ui_mode"))

        html = c.get("/").text
        ck("切过去后 / 给开发者页（本次运行确实切了）",
           "pd-nav" not in html, html[:80])

        print("\n=== 四、模拟重启：默认设置说了算 ===")
        api.state.set_session_mode(None)      # = 进程重启后的内存状态
        api.state.reload()                    # 从磁盘重读
        g2 = c.get("/api/mode").json()
        ck("重启后 mode=player（按默认走）", g2.get("mode") == "player", g2)
        ck("重启后 / 回到玩家页", "pd-nav" in c.get("/").text)

        print("\n=== 五、反向：开发页「切换到玩家模式」同样不改默认 ===")
        api.state.settings["ui_mode"] = "dev"     # 默认改成开发者
        api.state.save()
        api.state.set_session_mode(None)
        r = c.post("/api/mode", json={"mode": "player"})
        ck("切到 player 返回 default=dev",
           r.json().get("default") == "dev", r.json())
        ck("磁盘 ui_mode 仍是 dev",
           json.loads(io.open(api.SETTINGS_PATH, encoding="utf-8").read())
           .get("ui_mode") == "dev")
        ck("当前在玩家页", c.get("/api/mode").json().get("mode") == "player")

        print("\n=== 六、设置页仍能改默认（这条路没被误伤）===")
        r = c.post("/api/settings", json={"settings": {"ui_mode": "player"}})
        ck("POST /api/settings 200", r.status_code == 200, r.text[:120])
        ck("磁盘 ui_mode 变成 player",
           json.loads(io.open(api.SETTINGS_PATH, encoding="utf-8").read())
           .get("ui_mode") == "player")
        api.state.set_session_mode(None)
        ck("清掉会话后 / 给玩家页", "pd-nav" in c.get("/").text)

        print("\n=== 七、脏值仍然被拒 ===")
        r = c.post("/api/mode", json={"mode": "xxx"})
        ck("非法 mode → 400", r.status_code == 400, r.status_code)
        ck("非法值不会污染会话", api.state.current_mode() == "player",
           api.state.current_mode())
    finally:
        api.SETTINGS_PATH = old_settings_path
        api.state.settings = old_settings
        api.state.set_session_mode(None)
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n=== 结果：%d 通过 / %d 失败 ===" % (OK, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
