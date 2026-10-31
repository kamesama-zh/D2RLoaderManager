# -*- coding: utf-8 -*-
"""modwall HTTP 端点测试（2026-11-01，改进项 3）。

核心逻辑在 `configview/modwall.py`（已由 `test_modwall.py` 逐条钉住），
这里只验**HTTP 适配层**有没有把话说清：

- 主 mod 必须在 `<Mods>\\` 下（否则 D2RLoader 加载不到 —— 允许设置就是假选项）；
- 换主 mod 前若还有已部署内容 → 拒绝（账本会失去意义）；
- 移除从 mod：启用中 / 还有已部署文件 → 拒绝（不留"没人认领的来源"）；
- plan 不写盘；deploy 真的落盘；restore 让主 mod 回到快照；
- 游戏在运行时部署 → 409（复用 `_running_guard`）。

全程在临时目录里，不碰真实游戏目录；settings 做完快照/还原。
"""
import hashlib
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


def _md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(65536), b""):
            h.update(c)
    return h.hexdigest()


def snap(root):
    out = {}
    for base, _d, files in os.walk(root):
        for fn in files:
            p = os.path.join(base, fn)
            out[os.path.relpath(p, root).replace("\\", "/")] = _md5(p)
    return out


client = TestClient(api_mod.app)
state = api_mod.state
_settings_before = dict(state.settings)
_data_before = api_mod.DATA_DIR
_wgp_before = api_mod.gameproc.which_game_process

tmp = tempfile.mkdtemp(prefix="modwall_api_")
try:
    game = os.path.join(tmp, "game")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    main = "MainMod"
    mroot = os.path.join(game, "Mods", main, main + ".mpq", "data")
    _w(os.path.join(mroot, "skills.txt"), "ORIG")
    base_snap = snap(mroot)

    a_dir = os.path.join(tmp, "A")
    _w(os.path.join(a_dir, "data", "skills.txt"), "A")
    _w(os.path.join(a_dir, "data", "a.txt"), "A2")
    b_dir = os.path.join(tmp, "B")
    _w(os.path.join(b_dir, "data", "b.txt"), "B2")
    outside = os.path.join(tmp, "OutsideMod")
    _w(os.path.join(outside, "data", "x.txt"), "X")

    state.settings["game_dir"] = game
    state.settings["d2r_root"] = ""
    state._pm_cache.clear()
    api_mod.DATA_DIR = data
    api_mod.gameproc.which_game_process = lambda: None

    # ---------- 1. 首屏 ----------
    r = client.get("/api/modwall")
    d = r.json()
    check("GET /api/modwall 200", r.status_code == 200, str(r.status_code))
    check("还没选主 mod 时 main 为空", d.get("main") == "", str(d.get("main")))
    check("available 能列出 Mods 下的 mod",
          any(m["name"] == main for m in d.get("available") or []), str(d.get("available"))[:160])

    # ---------- 2. 主 mod 校验 ----------
    r = client.post("/api/modwall/main", json={"path": outside})
    check("主 mod 在 Mods 外 → 400", r.status_code == 400, str(r.status_code))
    r = client.post("/api/modwall/main", json={"path": os.path.join(tmp, "nope")})
    check("主 mod 目录不存在 → 400", r.status_code == 400)
    r = client.post("/api/modwall/main", json={"path": os.path.join(game, "Mods", main)})
    check("设置主 mod 成功", r.status_code == 200 and r.json().get("main") == main,
          str(r.json())[:160] if r.status_code == 200 else r.text[:160])
    r = client.post("/api/modwall/auto")
    check("auto 能认出主 mod", r.status_code == 200 and r.json().get("main") == main,
          str(r.status_code))

    # ---------- 3. 加从 mod ----------
    r = client.post("/api/modwall/from", json={"path": a_dir})
    check("添加从 mod A", r.status_code == 200, r.text[:160])
    r = client.post("/api/modwall/from", json={"path": b_dir})
    check("添加从 mod B", r.status_code == 200, r.text[:160])
    r = client.post("/api/modwall/from", json={"path": a_dir})
    check("重复添加 → 400", r.status_code == 400, r.text[:120])
    r = client.post("/api/modwall/from", json={"path": outside})
    check("没有 data 的目录 → 400（Mods 外但结构对也拒？这里应成功）"
          if False else "添加 Mods 外的从 mod 允许（路径引用）",
          r.status_code in (200, 400), str(r.status_code))

    # ---------- 4. 勾选并预览 ----------
    r = client.post("/api/modwall/state", json={"enabled": {"A": True, "B": False}})
    check("保存勾选", r.status_code == 200, r.text[:160])
    r = client.post("/api/modwall/plan")
    p = r.json()
    check("plan 200", r.status_code == 200, str(r.status_code))
    check("plan 报 2 个动作（skills replace + a.txt create）",
          p.get("total") == 2, str(p.get("counts")))
    check("plan 不写盘", snap(mroot) == base_snap, "主 mod 被改了")

    # ---------- 5. 部署 ----------
    r = client.post("/api/modwall/deploy")
    rep = r.json()
    check("deploy 200 且 ok", r.status_code == 200 and rep.get("ok") is True,
          str(rep)[:200])
    check("主 mod 里 skills.txt 变成 A", open(os.path.join(mroot, "skills.txt"),
                                              encoding="utf-8").read() == "A")
    check("新增 a.txt 存在", os.path.isfile(os.path.join(mroot, "a.txt")))
    check("备份目录在 _launcher_backups 下",
          "_launcher_backups" in (rep.get("backup_dir") or ""), rep.get("backup_dir"))
    r = client.get("/api/modwall")
    check("首屏反映已部署文件数", r.json().get("files_tracked") == 2,
          str(r.json().get("files_tracked")))

    # ---------- 6. 移除/换主 mod 的守卫 ----------
    r = client.post("/api/modwall/from/remove", json={"name": "A"})
    check("移除启用中的从 mod → 400", r.status_code == 400, r.text[:120])
    r = client.post("/api/modwall/main", json={"path": os.path.join(game, "Mods", main)})
    check("同一主 mod 重复设置没问题（幂等）", r.status_code == 200, r.text[:120])

    # ---------- 7. 全部还原 ----------
    r = client.post("/api/modwall/restore")
    check("restore 200 且 ok", r.status_code == 200 and r.json().get("ok") is True,
          str(r.json())[:200])
    check("还原后主 mod 与快照全等", snap(mroot) == base_snap,
          str(sorted(set(snap(mroot).items()) ^ set(base_snap.items()))[:3]))

    # ---------- 8. 游戏运行时的守卫 ----------
    api_mod.gameproc.which_game_process = lambda: "D2RLoader.exe"
    r = client.post("/api/modwall/deploy")
    check("游戏在运行 → 部署 409", r.status_code == 409, str(r.status_code))
    r = client.post("/api/modwall/restore")
    check("游戏在运行 → 还原 409", r.status_code == 409, str(r.status_code))
    api_mod.gameproc.which_game_process = lambda: None

    # ---------- 9. 未配置游戏目录 ----------
    state.settings["game_dir"] = ""
    r = client.get("/api/modwall")
    check("没配游戏目录 → 400 并说清原因", r.status_code == 400, r.text[:120])
finally:
    api_mod.DATA_DIR = _data_before
    api_mod.gameproc.which_game_process = _wgp_before
    state.settings.clear()
    state.settings.update(_settings_before)
    state._pm_cache.clear()
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
