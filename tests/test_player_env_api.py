# -*- coding: utf-8 -*-
"""玩家模式「环境/版本号」与「打开文件位置」端点测试（2026-11-01，改进项 2 / 4）。

覆盖：
1. `GET /api/player/env`：游戏目录 + 三段版本号（游戏/Loader/模组），
   读不到的项如实留空；`default_mod` 从**全局范围**读（不能跟着当前范围走）。
2. `POST /api/player/env/detect`：不 adopt 只回报候选、不写设置；
   adopt 才落地（自动写设置最容易覆盖用户既有配置，必须留这一步）。
3. `POST /api/reveal-file`：白名单内放行、越界 400、文件不存在 400、目录转发到 `/api/reveal`。
4. `AppState.bootstrap()` 的一次性迁移：老配置切玩家模式并打标；打过标就不再劫持。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

import web.api as api_mod  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


client = TestClient(api_mod.app)
state = api_mod.state
_settings_before = dict(state.settings)
_file_stub_before = api_mod.FILE_OPEN_STUB
_save_before = state.save
_detect_before = api_mod.env_probe.detect

tmp = tempfile.mkdtemp(prefix="envapi_")
try:
    game = os.path.join(tmp, "game")
    _w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
       '[d2rloader]\ndefault_mod = "MyMod"\n')
    _w(os.path.join(game, "Mods", "MyMod", "MyMod.mpq", "modinfo.json"),
       '{"name": "MyMod", "version": "9.9.9"}')

    state.settings["game_dir"] = game
    state.settings["d2r_root"] = ""
    state.settings["current_scope"] = "global"
    state._pm_cache.clear()

    # ---------- 1. /api/player/env ----------
    r = client.get("/api/player/env")
    check("GET /api/player/env 200", r.status_code == 200, str(r.status_code))
    e = r.json()
    check("configured=True", e.get("configured") is True, str(e.get("configured")))
    check("game_dir 指到沙盒", os.path.normcase(e.get("game_dir", ""))
          == os.path.normcase(game), str(e.get("game_dir")))
    check("mod 名来自全局范围的 default_mod", e["mod"]["name"] == "MyMod",
          str(e["mod"]))
    check("mod 版本读到 9.9.9", e["mod"]["found"] is True
          and e["mod"]["version"] == "9.9.9", str(e["mod"]))
    check("沙盒没有真 exe → 版本号为空串（不编造）",
          e.get("d2r_version") == "" and e.get("loader_version") == "",
          "%r/%r" % (e.get("d2r_version"), e.get("loader_version")))
    check("回报 ui_mode（界面据此判断）", e.get("ui_mode") in ("dev", "player"),
          str(e.get("ui_mode")))

    # ---------- 2. /api/player/env/detect ----------
    fake = {"ok": True, "path": game, "score": 12,
            "candidates": [{"path": game, "score": 12, "why": ["D2R.exe"]}]}
    api_mod.env_probe.detect = lambda *a, **k: fake

    # 2a. 不 adopt：只回报，不改设置
    state.settings["game_dir"] = ""
    state._pm_cache.clear()
    r = client.post("/api/player/env/detect", json={"adopt": False})
    d = r.json()
    check("detect 不 adopt 时报出候选", d.get("ok") is True
          and d.get("path") == game, str(d)[:160])
    check("detect 不 adopt 时不写设置", state.settings.get("game_dir") == "",
          str(state.settings.get("game_dir")))
    check("detect 带回候选清单可解释", len(d.get("candidates") or []) >= 1)

    # 2b. adopt：落地并标记来源 auto
    r = client.post("/api/player/env/detect", json={"adopt": True})
    d2 = r.json()
    check("detect adopt 后写入 game_dir",
          os.path.normcase(state.settings.get("game_dir") or "") ==
          os.path.normcase(game), str(state.settings.get("game_dir")))
    check("game_dir_source 标为 auto",
          state.settings.get("game_dir_source") == "auto",
          str(state.settings.get("game_dir_source")))
    check("adopt 后 scopes 能列出来", isinstance(d2.get("scopes"), list)
          and len(d2["scopes"]) >= 1, str(d2.get("scopes"))[:120])

    # ---------- 3. /api/reveal-file ----------
    opened = []
    api_mod.FILE_OPEN_STUB = lambda p: opened.append(p)

    f_in = os.path.join(game, "d2rloader", "config", "d2rloader.toml")
    r = client.post("/api/reveal-file", json={"path": f_in})
    check("白名单内的文件可打开位置", r.status_code == 200
          and r.json().get("ok") is True, str(r.status_code) + str(r.text)[:120])
    check("桩确实被调用（没真弹资源管理器）", len(opened) == 1, str(opened))

    outside = os.path.join(tmp, "outside.txt")
    _w(outside, "x")
    r = client.post("/api/reveal-file", json={"path": outside})
    check("白名单外的文件被 400 拒绝", r.status_code == 400, str(r.status_code))

    r = client.post("/api/reveal-file", json={"path": os.path.join(game, "nope.dll")})
    check("文件不存在 → 400", r.status_code == 400, str(r.status_code))

    # 目录：转发到 /api/reveal（行为与「打开文件夹」一致）
    api_mod.OPEN_STUB = lambda p: opened.append("DIR:" + p)
    r = client.post("/api/reveal-file", json={"path": os.path.join(game, "Mods")})
    check("传目录时转发到打开文件夹", r.status_code == 200
          and r.json().get("ok") is True, str(r.status_code))
    check("目录分支也走到打开器", any(str(x).startswith("DIR:") for x in opened),
          str(opened))

    # ---------- 4. bootstrap 一次性迁移 ----------
    state.save = lambda: True          # 别把真实 settings.json 写花

    st = state.settings
    st["ui_mode"] = "dev"
    st.pop("ui_mode_migrated", None)
    done = state.bootstrap()
    check("老配置（无标记）→ 切到玩家模式", st.get("ui_mode") == "player",
          str(st.get("ui_mode")))
    check("迁移动作被回报（可日志/被测）", "ui_mode=player" in done, str(done))
    check("迁移后打上标记", st.get("ui_mode_migrated") is True)

    st["ui_mode"] = "dev"
    done2 = state.bootstrap()
    check("已打过标记 → 不再劫持（尊重用户选择）",
          st.get("ui_mode") == "dev" and not any("ui_mode" in x for x in done2),
          "%s / %s" % (st.get("ui_mode"), done2))

    # 4b. auto 来源但目录已消失 → 清空退回未配置引导
    st["game_dir"] = os.path.join(tmp, "gone_game")
    st["game_dir_source"] = "auto"
    done3 = state.bootstrap()
    check("auto 来源的目录消失 → 清空 game_dir",
          st.get("game_dir") == "" and "game_dir=cleared" in done3,
          "%s / %s" % (st.get("game_dir"), done3))
finally:
    api_mod.FILE_OPEN_STUB = _file_stub_before
    api_mod.OPEN_STUB = None
    api_mod.env_probe.detect = _detect_before
    state.save = _save_before
    state.settings.clear()
    state.settings.update(_settings_before)
    state._pm_cache.clear()
    # ★ 本测试里 `POST /api/player/env/detect {adopt:true}` 会调真实 `state.save()`，
    #   把沙盒的临时 game_dir 写进真实 settings.json。只还原内存不够 ——
    #   下一个测试（test_player_page）读到的就是「临时目录」或空值，
    #   再往后 test_fixes 之类依赖 game_dir 的用例会假红（2026-11-01 实测踩到）。
    try:
        state.save()
    except Exception:                            # noqa: BLE001
        pass
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
