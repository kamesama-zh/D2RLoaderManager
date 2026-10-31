# -*- coding: utf-8 -*-
"""侧栏「常用配置」端点测试（2026-11-01，改进项 5 · 用户拍板 Q4-C）。

要点：
- `GET` 要同时给出**已加的书签**与**候选列表**（已装插件的配置文件，带中文插件名）
  —— 玩家从列表里挑，才不会像裸文件对话框那样选到奇怪的文件；
- `POST` 是**整体替换**，逐条校验：扩展名只收 toml/json、路径必须在白名单根内、
  重复路径去重。书签点开就直接进编辑器，所以留一条指向任意系统文件的记录
  等于给自己开后门，必须拦住；
- 文件被删后书签仍保留，但 `exists=false`（界面标灰，不静默消失）。

settings 做快照/还原，数据目录与游戏目录都换成临时沙盒。
"""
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
_data_before = api_mod.DATA_DIR

tmp = tempfile.mkdtemp(prefix="quick_")
try:
    game = os.path.join(tmp, "game")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    cfg_dir = os.path.join(game, "d2rloader", "config")
    _w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
       '[d2rloader]\ndefault_mod = ""\n')
    _w(os.path.join(cfg_dir, "d2rl-gold-pet.toml"), "[gold]\nradius = 3\n")
    os.makedirs(os.path.join(game, "d2rloader", "plugins"), exist_ok=True)
    with open(os.path.join(game, "d2rloader", "plugins", "d2rl-gold-pet.dll"), "wb") as f:
        f.write(b"MZ gold pet")

    state.settings["game_dir"] = game
    state.settings["d2r_root"] = ""
    state.settings["current_scope"] = "global"
    state.settings["player_quick_configs"] = []
    state._pm_cache.clear()
    api_mod.DATA_DIR = data

    # ---------- 1. 首屏 ----------
    r = client.get("/api/player/quick-configs")
    d = r.json()
    check("GET 200", r.status_code == 200, str(r.status_code))
    check("空书签列表", d.get("items") == [], str(d.get("items")))
    check("候选里能列出插件的配置文件",
          any(a["config_name"] == "d2rl-gold-pet.toml" for a in d.get("available") or []),
          str(d.get("available"))[:200])
    check("候选带插件名与来源范围",
          all(("plugin" in a and "scope" in a) for a in (d.get("available") or [])),
          str(d.get("available"))[:160])

    # ---------- 2. 保存 ----------
    p1 = os.path.join(cfg_dir, "d2rl-gold-pet.toml")
    r = client.post("/api/player/quick-configs",
                    json={"items": [{"path": p1, "label": "金币宠物"}]})
    check("保存书签 200", r.status_code == 200, r.text[:160])
    check("落盘到 settings",
          len(state.settings.get("player_quick_configs") or []) == 1,
          str(state.settings.get("player_quick_configs")))
    r = client.get("/api/player/quick-configs")
    it = (r.json().get("items") or [])
    check("回读书签（带 exists）", it and it[0]["label"] == "金币宠物"
          and it[0]["exists"] is True, str(it)[:200])

    # ---------- 3. 校验 ----------
    bad = os.path.join(tmp, "note.txt")
    _w(bad, "x")
    r = client.post("/api/player/quick-configs",
                    json={"items": [{"path": bad, "label": "x"}]})
    check("非 toml/json → 400", r.status_code == 400, r.text[:120])

    outside = os.path.join(tmp, "outside.toml")
    _w(outside, "x")
    r = client.post("/api/player/quick-configs",
                    json={"items": [{"path": outside, "label": "x"}]})
    check("白名单外的路径 → 400", r.status_code == 400, r.text[:120])

    # ---------- 4. 去重 ----------
    r = client.post("/api/player/quick-configs",
                    json={"items": [{"path": p1, "label": "A"},
                                    {"path": p1, "label": "B"}]})
    check("重复路径去重（只留一条）",
          len(r.json().get("items") or []) == 1, str(r.json().get("items")))

    # ---------- 5. 文件被删后书签保留但标 exists=false ----------
    os.remove(p1)
    r = client.get("/api/player/quick-configs")
    it = (r.json().get("items") or [])
    check("文件没了书签仍在（不静默消失）", len(it) == 1, str(it))
    check("并如实标 exists=false", it and it[0]["exists"] is False, str(it)[:160])
finally:
    api_mod.DATA_DIR = _data_before
    state.settings.clear()
    state.settings.update(_settings_before)
    state._pm_cache.clear()
    # ⚠ 端点里调过 `state.save()`（保存书签就是写 settings），所以**必须再 save
    #   一次**把还原后的值写回磁盘；只改内存会让真实 settings.json 里留下
    #   这次测试的临时 game_dir（实测踩过：下次启动游戏目录指到临时目录）。
    try:
        state.save()
    except Exception:
        pass
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
