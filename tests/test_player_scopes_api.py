# -*- coding: utf-8 -*-
"""玩家模式「全局 / 模组分类」与「打开当前文件夹」端点测试（2026-10-31）。

## 覆盖什么

1. `GET /api/player/scopes`：一次聚合**全部作用范围**的插件清单
   （全局 + 每个模组），且
   - 全局排第一、`is_global` 正确；
   - 每个范围的 `plugins` 各自独立（同名文件不串台）；
   - 停用插件（去掉 .dll 后缀）如实标 `enabled=false`；
   - `config_path` 只给真的有配置的插件；
   - `default_mod` 从全局范围读出；
   - **不读 PE 版本**（`version` 字段不存在 —— 这是载荷契约，不是巧合）。
2. `GET /api/player/folders`：四个页面对应的目录（config / plugins / Mods），
   路径由作用范围推导，并带 `exists`。
3. `POST /api/reveal`：上面每个目录都在白名单里（玩家点「打开当前文件夹」
   不会被打回「路径不在允许的目录范围内」）；越界路径仍 400。
4. 跨范围写操作：`POST /api/plugins/toggle` 带 `scope` 能改到**那个模组**的
   插件（不是当前范围的同名文件）。

## 环境隔离

- 造一个临时游戏目录（全局 + 一个模组 M1），把 `settings.game_dir` 指过去，
  清 `_pm_cache`；**测试前后对 settings 做快照/还原**。
- `OPEN_STUB` 注入一个只记路径的桩，避免真的弹资源管理器。
- `gameproc.which_game_process` 打桩返回空（本机游戏可能在跑，真实守卫
  会让 toggle 直接 409，那就测不到写入了）。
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


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


client = TestClient(api_mod.app)
_state = api_mod.state
_settings_before = dict(_state.settings)
_open_stub_before = api_mod.OPEN_STUB
_wgp_before = api_mod.gameproc.which_game_process

tmp = tempfile.mkdtemp(prefix="pdscopes_")
game = os.path.join(tmp, "game")

try:
    # ---------- 造沙盒：全局 + 模组 M1 ----------
    _w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
       '[d2rloader]\ndefault_mod = "M1"\ntext_locale = "zhCN"\n')
    _wb(os.path.join(game, "d2rloader", "plugins", "d2rl-global-a.dll"), b"MZ global a")
    _wb(os.path.join(game, "d2rloader", "plugins", "d2rl-global-b"), b"MZ global b off")
    _w(os.path.join(game, "d2rloader", "config", "d2rl-global-a.toml"),
       "[main]\nflag = true\n")
    _w(os.path.join(game, "Mods", "M1", "d2rloader", "config", "d2rloader.toml"),
       "[d2rloader]\nmax_level = 99\n")
    _wb(os.path.join(game, "Mods", "M1", "d2rloader", "plugins", "d2rl-mod-x.dll"),
        b"MZ mod x")
    _wb(os.path.join(game, "Mods", "M1", "d2rloader", "plugins", "d2rl-mod-y"),
        b"MZ mod y off")
    _w(os.path.join(game, "Mods", "M1", "d2rloader", "config", "d2rl-mod-x.toml"),
       "[modx]\npower = 5\n")

    _state.settings["game_dir"] = game
    _state.settings["d2r_root"] = ""
    _state.settings["current_scope"] = "global"
    _state._pm_cache.clear()
    api_mod.gameproc.which_game_process = lambda: None      # 别让运行守卫挡住写测试
    api_mod.OPEN_STUB = lambda p: opened.append(p)
    opened = []

    # ---------- 1. /api/player/scopes ----------
    r = client.get("/api/player/scopes")
    check("GET /api/player/scopes 200", r.status_code == 200, str(r.status_code))
    d = r.json()
    check("ok=True 且 configured", d.get("ok") is True and d.get("configured") is True)
    keys = [s["key"] for s in d.get("scopes", [])]
    check("范围数=2（全局 + M1）", len(keys) == 2, str(keys))
    check("全局排第一", keys and keys[0] == "global", str(keys))
    check("default_mod 读到 M1", d.get("default_mod") == "M1", str(d.get("default_mod")))

    g = next((s for s in d["scopes"] if s["key"] == "global"), {})
    m = next((s for s in d["scopes"] if s["key"] == "M1"), {})
    check("全局 is_global=True", g.get("is_global") is True)
    check("M1 is_global=False", m.get("is_global") is False)
    check("全局 2 个插件（1 启用 1 停用）",
          g.get("stats", {}).get("total") == 2
          and g.get("stats", {}).get("enabled") == 1,
          str(g.get("stats")))
    check("M1 2 个插件（1 启用 1 停用）",
          m.get("stats", {}).get("total") == 2
          and m.get("stats", {}).get("enabled") == 1,
          str(m.get("stats")))
    gnames = sorted(p["name"] for p in g.get("plugins", []))
    mnames = sorted(p["name"] for p in m.get("plugins", []))
    check("全局插件清单不掺模组插件", gnames == ["d2rl-global-a.dll", "d2rl-global-b"],
          str(gnames))
    check("模组插件清单不掺全局插件",
          mnames == ["d2rl-mod-x.dll", "d2rl-mod-y"], str(mnames))
    check("停用插件标 enabled=False",
          any(p["name"] == "d2rl-global-b" and p["enabled"] is False
              for p in g.get("plugins", [])))
    check("有配置的插件带 config_path",
          any(p["name"] == "d2rl-global-a.dll" and p["config_path"]
              for p in g.get("plugins", [])), str(g.get("plugins")))
    check("无配置的插件 config_path 为 None",
          any(p["name"] == "d2rl-global-b" and not p["config_path"]
              for p in g.get("plugins", [])))
    # 载荷契约：玩家页不需要 PE 版本，聚合端点不能读（否则 4 个范围会卡）
    check("载荷不含 version 字段（省掉逐个读 PE）",
          all("version" not in p for s in d["scopes"] for p in s["plugins"]))
    check("总量统计 = 各范围之和",
          d.get("stats", {}).get("total") == 4, str(d.get("stats")))

    # ---------- 2. /api/player/folders ----------
    r = client.get("/api/player/folders")
    check("GET /api/player/folders 200", r.status_code == 200, str(r.status_code))
    f = r.json()
    check("folders ok", f.get("ok") is True)
    fo = f.get("folders", {})
    check("config 目录 = <game>/d2rloader/config",
          os.path.normcase(fo.get("config", {}).get("path", ""))
          == os.path.normcase(os.path.join(game, "d2rloader", "config")),
          str(fo.get("config")))
    check("plugins 目录 = <game>/d2rloader/plugins",
          os.path.normcase(fo.get("plugins", {}).get("path", ""))
          == os.path.normcase(os.path.join(game, "d2rloader", "plugins")),
          str(fo.get("plugins")))
    check("mods 目录 = <game>/Mods",
          os.path.normcase(fo.get("mods", {}).get("path", ""))
          == os.path.normcase(os.path.join(game, "Mods")), str(fo.get("mods")))
    check("已建的目录标 exists=True",
          all(fo.get(k, {}).get("exists") is True
              for k in ("home", "config", "plugins", "mods", "scope")), str(fo))
    # 沙盒没建 patches/ —— 必须**如实**报 False，界面才会提示「目录还不存在」，
    # 而不是让玩家点了没反应（`plugins/` 官方 README 也允许缺失）。
    check("缺的目录诚实标 exists=False（patches）",
          fo.get("patches", {}).get("exists") is False, str(fo.get("patches")))
    check("带当前范围信息（key=global）",
          f.get("scope", {}).get("key") == "global", str(f.get("scope")))

    # ---------- 3. reveal 白名单放行这些目录 ----------
    for key in ("config", "plugins", "mods", "home", "patches", "scope"):
        p = fo.get(key, {}).get("path")
        if not p or not os.path.isdir(p):
            continue
        rr = client.post("/api/reveal", json={"path": p})
        check("reveal 放行 %s 目录" % key,
              rr.status_code == 200 and rr.json().get("ok") is True,
              "%s → %s" % (p, rr.status_code))
    check("reveal 真的调到了打开器（桩被调用 ≥1 次）", len(opened) >= 1, str(len(opened)))
    outside = os.path.join(tmp, "outside")
    os.makedirs(outside, exist_ok=True)
    rr = client.post("/api/reveal", json={"path": outside})
    check("reveal 越界路径仍被 400 拒绝", rr.status_code == 400, str(rr.status_code))

    # ---------- 4. 跨范围 toggle ----------
    rr = client.post("/api/plugins/toggle",
                     json={"name": "d2rl-mod-x.dll", "enable": False, "scope": "M1"})
    check("模组范围可停用插件", rr.status_code == 200, str(rr.status_code))
    mod_pl = os.path.join(game, "Mods", "M1", "d2rloader", "plugins")
    check("模组插件被改成无后缀（停用）",
          not os.path.isfile(os.path.join(mod_pl, "d2rl-mod-x.dll"))
          and os.path.isfile(os.path.join(mod_pl, "d2rl-mod-x")),
          str(sorted(os.listdir(mod_pl))))
    check("全局范围的同名目录没被动",
          os.path.isfile(os.path.join(game, "d2rloader", "plugins", "d2rl-global-a.dll")))
    d2 = client.get("/api/player/scopes").json()
    m2 = next((s for s in d2["scopes"] if s["key"] == "M1"), {})
    check("再查 scopes 反映新的启用数（0 启用）",
          m2.get("stats", {}).get("enabled") == 0, str(m2.get("stats")))

finally:
    # ---------- 还原 ----------
    api_mod.OPEN_STUB = _open_stub_before
    api_mod.gameproc.which_game_process = _wgp_before
    _state.settings.clear()
    _state.settings.update(_settings_before)
    _state._pm_cache.clear()
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name + (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败" % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
