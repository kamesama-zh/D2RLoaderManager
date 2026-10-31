# -*- coding: utf-8 -*-
"""玩家模式页 + 双模式入口测试（步骤③）。

验证：
1. `/` 默认返回开发者页（改造前行为不变）；
2. POST /api/mode 切到 player 后 `/` 返回玩家页；
3. player.html / player.css / player.js 静态资源可访问；
4. 玩家页引用的三件套文件真实存在且相互引用一致；
5. 非法 mode 被 400 拒绝。

**零污染**：settings 在测试前做快照、测完还原并 save。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

import web.api as api_mod  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


client = TestClient(api_mod.app)
_state = api_mod.state
_snapshot = dict(_state.settings)

try:
    # =============== 1. 默认返回玩家页（2026-11-01 起默认玩家模式）===============
    # 老配置的迁移由 AppState.bootstrap() 的 ui_mode_migrated 标记完成；
    # 这里直接断言「当前设置是 player 时 `/` 给玩家页」与「切 dev 后给开发者页」。
    state = api_mod.state
    _ui_before = state.settings.get("ui_mode")
    state.settings["ui_mode"] = "player"
    r = client.get("/")
    txt = r.text
    check("ui_mode=player 时 / 返回玩家页", r.status_code == 200
          and 'id="pd-app"' in txt, "len=%d" % len(txt))

    # =============== 2. 切到开发者模式 → 返回 index.html ===============
    r = client.post("/api/mode", json={"mode": "dev"})
    check("POST /api/mode dev → ok", r.status_code == 200 and r.json()["mode"] == "dev")
    r = client.get("/api/mode")
    check("GET /api/mode 回读 dev", r.json()["mode"] == "dev")
    r = client.get("/")
    txt = r.text
    check("dev 模式 / 返回开发者页（index.html）",
          r.status_code == 200 and 'id="sidebar"' in txt and "D2RLoader管理器" in txt,
          "len=%d" % len(txt))

    # =============== 2b. 再切回玩家模式 ===============
    r = client.post("/api/mode", json={"mode": "player"})
    check("POST /api/mode player → ok", r.status_code == 200 and r.json()["mode"] == "player")
    r = client.get("/api/mode")
    check("GET /api/mode 回读 player", r.json()["mode"] == "player")

    r = client.get("/")
    txt = r.text
    check("切模式后 / 返回玩家页（player.html）",
          r.status_code == 200 and "D2R 启动器" in txt and 'id="pd-app"' in txt,
          "len=%d" % len(txt))
    check("玩家页四页容器齐全",
          all(('id="pd-%s"' % p) in txt for p in ("home", "mods", "plugins", "config")))
    check("玩家页引用 player.css 与 player.js",
          "/css/player.css" in txt and "/js/player.js" in txt)

    # =============== 3. 静态资源 ===============
    for path in ("/player.html", "/css/player.css", "/js/player.js"):
        r = client.get(path)
        check("静态资源 200：%s" % path, r.status_code == 200 and len(r.text) > 500,
              "%d bytes" % len(r.text))

    # =============== 4. 三件套文件真实存在 ===============
    st = os.path.join(ROOT, "web", "static")
    for f in ("player.html", "css/player.css", "js/player.js"):
        check("文件存在：%s" % f, os.path.isfile(os.path.join(st, f)))

    # =============== 5. 非法 mode ===============
    r = client.post("/api/mode", json={"mode": "hacker"})
    check("非法 mode → 400", r.status_code == 400, r.text[:120])

    # =============== 6. 切回 dev ===============
    r = client.post("/api/mode", json={"mode": "dev"})
    r = client.get("/")
    check("切回 dev 后 / 恢复开发者页",
          "D2RLoader管理器" in r.text and 'id="pd-app"' not in r.text)
finally:
    # 还原 settings（测试写的 ui_mode 键不留在真实配置里）
    _state.settings.clear()
    _state.settings.update(_snapshot)
    # 端点可能已经 save 过（把 ui_mode 等写进真实 settings.json）：
    # 只还原内存会让磁盘留着测试值，必须再 save 一次
    try:
        _state.save()
    except Exception:                            # noqa: BLE001
        pass
    _state.save()

# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
