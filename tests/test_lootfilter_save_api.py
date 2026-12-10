# -*- coding: utf-8 -*-
"""过滤器「保存改动」端点的 HTTP 层测试（2026-12-10 新增）。

核心逻辑在 `configview/lootfilters.py`（已由 `test_lootfilters.py` 逐条钉住），
这里只验**端点适配层**的行为，尤其是那些「只在端点才暴露」的坑：

1. **一次提交写全**：`/api/player/lootfilters/save` 一次写完
   activeFilter / levels / playSounds / chatNotifications；
2. **陈旧条目不许阻塞保存**（★ 本文件存在的主要理由）：
   磁盘上的 `levels` 可能留着**已经被删掉的过滤器**的条目（ESRLauncher 允许
   这种条目存在，它自己也是原样保留）。旧实现逐项严格校验 → 一个陈旧条目
   就让**整次保存** 400 → 保存按钮等于永久废了。
   实测：真实机器的 `selection.json` 里就有 `user:sullys-qol-zhCN.json`
   这条，而那个过滤器文件已经不在了。
3. **未知 id 宽容**：提交一个当前不存在的过滤器 id → 不写、不报错、
   **保持原值**（不破坏别人已经写进去的状态）；
4. **真错误仍要拦**：已知过滤器 + 不存在的档位 → 400；
5. **省略即不改**：`active_filter=None` / `levels=None` / `play_sounds=None`
   → 对应字段保持原值（前端只提交差异，正是靠这个语义）；
6. **ESR 语义**：选过滤器不动 levels、换档位不动 activeFilter；
7. **字节形态**：写盘后仍是无 BOM / LF / 缩进 1 / 末尾 `\\n` / 键序固定。

全程在临时目录里，**不碰玩家真实的 Saved Games**（靠 `D2RL_SAVED_GAMES_ROOT` 改写）。
"""
import hashlib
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
from configview import lootfilters as lf  # noqa: E402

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
_sg_before = os.environ.get(lf.SAVED_GAMES_ROOT_ENV)

tmp = tempfile.mkdtemp(prefix="lf_save_api_")
try:
    game = os.path.join(tmp, "game")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    saved_games = os.path.join(tmp, "saved_games")

    # modinfo.json 要有 savepath —— 玩家目录靠它推导
    _w(os.path.join(game, "Mods", "Alpha", "Alpha.mpq", "modinfo.json"),
       '{"name": "Alpha", "version": "3.2.24", "savepath": "Alpha/"}')
    # 随 mod 发布的过滤器（2 档）
    _lf_ship = os.path.join(game, "Mods", "Alpha", "LootFilters")
    _w(os.path.join(_lf_ship, "shipped-a.json"), json.dumps({
        "title": "沙盒随包过滤器", "author": "t", "version": "1.0",
        "filterLevels": [{"id": 1, "name": "开荒"}, {"id": 2, "name": "严格"}],
        "defaultLevel": 2,
    }, ensure_ascii=False))
    # 玩家自建的过滤器（单档）
    _lf_user = os.path.join(saved_games, "mods", "Alpha", "LootFilters")
    _w(os.path.join(_lf_user, "mine.json"), json.dumps({
        "title": "沙盒自建过滤器", "author": "t",
        "filterLevels": [{"id": 1, "name": "Default"}],
        "defaultLevel": 1,
    }, ensure_ascii=False))
    sel_path = os.path.join(_lf_user, "selection.json")

    state.settings["game_dir"] = game
    state.settings["d2r_root"] = ""
    state._pm_cache.clear()
    api_mod.DATA_DIR = data
    api_mod.gameproc.which_game_process = lambda: None
    os.environ[lf.SAVED_GAMES_ROOT_ENV] = saved_games

    # ---------- 1. 首屏能读到夹具 ----------
    r = client.get("/api/player/lootfilters")
    d = r.json()
    check("GET /api/player/lootfilters 200", r.status_code == 200,
          str(r.status_code))
    ids = [f["id"] for f in (d.get("filters") or [])]
    check("两个过滤器都在（shipped: + user:）",
          "shipped:shipped-a.json" in ids and "user:mine.json" in ids, str(ids))
    check("状态文件路径落在沙盒里（没碰玩家真实存档）",
          (d.get("selection_path") or "").startswith(tmp), d.get("selection_path"))

    # ---------- 2. 首次保存：一次写全四项 ----------
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "active_filter": "shipped:shipped-a.json",
        "levels": {"shipped:shipped-a.json": 1},
        "play_sounds": False, "chat_notifications": True})
    check("首次保存 200", r.status_code == 200, r.text[:200])
    j = r.json()
    check("保存后 activeFilter 是提交的那个",
          (j.get("selection") or {}).get("activeFilter") == "shipped:shipped-a.json",
          str(j.get("selection"))[:200])
    check("保存后 levels 写进去了",
          (j.get("selection") or {}).get("levels", {}).get(
              "shipped:shipped-a.json") == 1, str(j.get("selection"))[:200])
    check("保存后 音效关了",
          (j.get("selection") or {}).get("playSounds") is False,
          str(j.get("selection"))[:200])
    check("保存后 聊天提示仍开着",
          (j.get("selection") or {}).get("chatNotifications") is True,
          str(j.get("selection"))[:200])
    check("磁盘上真的落了盘", os.path.isfile(sel_path), sel_path)

    # 字节形态（ESR 逐字对照）
    raw = open(sel_path, "rb").read()
    check("写盘后仍无 BOM", not raw.startswith(b"\xef\xbb\xbf"))
    check("写盘后仍以 LF 结尾且无 CRLF",
          raw.endswith(b"\n") and b"\r\n" not in raw, repr(raw[-8:]))
    txt = raw.decode("utf-8")
    check("写盘后键序仍是 ESR 那套",
          txt.index('"formatVersion"') < txt.index('"activeFilter"') <
          txt.index('"levels"') < txt.index('"playSounds"') <
          txt.index('"chatNotifications"'), txt[:160])

    # ---------- 3. ESR 语义：选过滤器不动 levels / 换档位不动 activeFilter ----------
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "active_filter": "user:mine.json"})
    j = r.json()
    check("只换选中项 → levels 不被动（ESR 语义）",
          (j.get("selection") or {}).get("levels", {}).get(
              "shipped:shipped-a.json") == 1, str(j.get("selection"))[:200])
    check("只换选中项 → activeFilter 变了",
          (j.get("selection") or {}).get("activeFilter") == "user:mine.json",
          str(j.get("selection"))[:200])

    # ---------- 4. ★ 陈旧条目不许阻塞保存 ----------
    #   造一个「过滤器文件已经不在、但 levels 里还记着档位」的陈旧条目
    with open(sel_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps({
            "formatVersion": 1,
            "activeFilter": "user:mine.json",
            "levels": {"user:mine.json": 1,
                       "user:deleted-long-ago.json": 3},
            "playSounds": True, "chatNotifications": True,
        }, ensure_ascii=False, indent=1) + "\n")
    # 整份提交（**含**陈旧条目）—— 旧实现这里会 400
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha",
        "active_filter": "shipped:shipped-a.json",
        "levels": {"user:mine.json": 1,
                   "user:deleted-long-ago.json": 3,
                   "shipped:shipped-a.json": 2},
        "play_sounds": False, "chat_notifications": False})
    check("★ 整份提交（含陈旧条目）→ 200，不再 400",
          r.status_code == 200, "%s %s" % (r.status_code, r.text[:200]))
    j = r.json() if r.status_code == 200 else {}
    check("★ 陈旧条目被**原样保留**（ESR 语义，不擅自清理别人的状态）",
          (j.get("selection") or {}).get("levels", {}).get(
              "user:deleted-long-ago.json") == 3, str(j.get("selection"))[:240])
    check("★ 同一批里真正要改的条目写进去了",
          (j.get("selection") or {}).get("levels", {}).get(
              "shipped:shipped-a.json") == 2, str(j.get("selection"))[:240])

    # ---------- 5. 未知 id 宽容：保持原值，不报错 ----------
    before = client.get("/api/player/lootfilters").json()
    before_active = (before.get("selection") or {}).get("activeFilter")
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "active_filter": "user:no-such-filter.json"})
    check("未知 active_filter → 200（不报错）", r.status_code == 200,
          "%s %s" % (r.status_code, r.text[:200]))
    j = r.json() if r.status_code == 200 else {}
    check("未知 active_filter → 原值保持不变",
          (j.get("selection") or {}).get("activeFilter") == before_active,
          "%s -> %s" % (before_active,
                        (j.get("selection") or {}).get("activeFilter")))

    # ---------- 6. 真错误仍要拦：非法档位 → 400 ----------
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "levels": {"shipped:shipped-a.json": 999999}})
    check("已知过滤器 + 不存在的档位 → 400", r.status_code == 400,
          str(r.status_code))
    check("400 的文案可读（说清是档位问题）", "档位" in (r.text or ""),
          (r.text or "")[:200])
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "levels": {"shipped:shipped-a.json": "不是数字"}})
    check("档位不是数字 → 400", r.status_code == 400, str(r.status_code))

    # ---------- 7. 省略即不改 ----------
    snap_before = open(sel_path, "rb").read()
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "active_filter": "shipped:shipped-a.json",
        "levels": {"shipped:shipped-a.json": 1},
        "play_sounds": False, "chat_notifications": False})
    check("省略字段的保存 200", r.status_code == 200, str(r.status_code))
    j = r.json() if r.status_code == 200 else {}
    lv = (j.get("selection") or {}).get("levels", {})
    check("levels 只写提交的那一条，没提交的保持原值",
          lv.get("shipped:shipped-a.json") == 1 and
          lv.get("user:deleted-long-ago.json") == 3, str(lv))

    # 整份提交时陈旧条目**依然**不会被写坏（幂等）
    snap_mid = open(sel_path, "rb").read()
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha",
        "levels": {"user:mine.json": 1, "user:deleted-long-ago.json": 3}})
    check("再存一次 200", r.status_code == 200, str(r.status_code))
    j = r.json() if r.status_code == 200 else {}
    check("陈旧条目反复保存后仍然在",
          (j.get("selection") or {}).get("levels", {}).get(
              "user:deleted-long-ago.json") == 3,
          str(j.get("selection"))[:240])

    # ---------- 8. 不存在的 mod → 400（不会写到别的目录去） ----------
    r = client.post("/api/player/lootfilters/save", json={
        "mod": "__no_such_mod__", "active_filter": ""})
    check("不存在的 mod → 400", r.status_code == 400, str(r.status_code))

    # ---------- 9. 连点 5 次保存不会把文件写坏 ----------
    for _i in range(5):
        rr = client.post("/api/player/lootfilters/save", json={
            "mod": "Alpha", "active_filter": "shipped:shipped-a.json",
            "levels": {"shipped:shipped-a.json": 2},
            "play_sounds": True, "chat_notifications": True})
        if rr.status_code != 200:
            break
    check("连点 5 次保存后仍是 200", rr.status_code == 200, str(rr.status_code))
    j = client.get("/api/player/lootfilters").json()
    check("连点 5 次后状态仍正确",
          (j.get("selection") or {}).get("activeFilter") == "shipped:shipped-a.json"
          and (j.get("selection") or {}).get("levels", {}).get(
              "shipped:shipped-a.json") == 2,
          str(j.get("selection"))[:240])
    raw2 = open(sel_path, "rb").read()
    check("连点 5 次后字节形态仍合规",
          not raw2.startswith(b"\xef\xbb\xbf") and raw2.endswith(b"\n")
          and b"\r\n" not in raw2)
finally:
    state.settings.clear()
    state.settings.update(_settings_before)
    api_mod.DATA_DIR = _data_before
    if _sg_before is None:
        os.environ.pop(lf.SAVED_GAMES_ROOT_ENV, None)
    else:
        os.environ[lf.SAVED_GAMES_ROOT_ENV] = _sg_before
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
