# -*- coding: utf-8 -*-
"""过滤器 P2 端点（导入 / 复制 / 移除）的 HTTP 层测试（2026-12-10）。

业务逻辑在 `configview/lootfilters.py`（已由 `test_lootfilters_p2.py` 逐条钉住），
这里只验**端点适配层**的行为 —— 那些「只在端点才暴露」的坑：

1. **导入**：端点会把新过滤器**设为当前生效的**（照抄 ESR 的
   `s.ActiveFilter = copy.Id`），并把它写进 `selection.json`；
2. **重名**：同名的再导入 → 落成 ``" (2)"``（ESR 逐字对照）；
3. **复制**：端点会把**原档位带过去**，并切到副本；
4. **移除**：只允许 `user:` 类 —— `shipped:` / `repo:` 都得 400；
5. **移除后清理**：指向被删过滤器的 `levels` 条目要消失，
   它是当前过滤器时 `activeFilter` 要清空；
6. **移除是删文件的** —— 这几个端点会动玩家真实目录，
   所以这里全程在临时沙盒里（`D2RL_SAVED_GAMES_ROOT` 改写），
   **不碰玩家真实的 Saved Games**；
7. **写盘不套运行守卫** —— 游戏运行中也必须能写（否则游戏里毫无变化）。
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
from configview import lootfilters as lf  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _filter_json(title, levels=None, default=1):
    return json.dumps({
        "title": title, "author": "t", "version": "1.0",
        "filterLevels": levels or [{"id": 1, "name": "Default"}],
        "defaultLevel": default,
    }, ensure_ascii=False)


client = TestClient(api_mod.app)
state = api_mod.state
_settings_before = dict(state.settings)
_data_before = api_mod.DATA_DIR
_sg_before = os.environ.get(lf.SAVED_GAMES_ROOT_ENV)

tmp = tempfile.mkdtemp(prefix="lf_p2_api_")
try:
    game = os.path.join(tmp, "game")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    saved_games = os.path.join(tmp, "saved_games")

    _w(os.path.join(game, "Mods", "Alpha", "Alpha.mpq", "modinfo.json"),
       '{"name": "Alpha", "version": "3.2.24", "savepath": "Alpha/"}')
    _lf_ship = os.path.join(game, "Mods", "Alpha", "LootFilters")
    _w(os.path.join(_lf_ship, "shipped-a.json"), _filter_json(
        "随包过滤器", [{"id": 1, "name": "开荒"}, {"id": 2, "name": "严格"}], 2))
    _lf_user = os.path.join(saved_games, "mods", "Alpha", "LootFilters")
    _w(os.path.join(_lf_user, "mine.json"), _filter_json("自建过滤器"))
    sel_path = os.path.join(_lf_user, "selection.json")

    state.settings["game_dir"] = game
    state.settings["d2r_root"] = ""
    state._pm_cache.clear()
    api_mod.DATA_DIR = data
    api_mod.gameproc.which_game_process = lambda: None
    os.environ[lf.SAVED_GAMES_ROOT_ENV] = saved_games

    # ---------- 0. 夹具就位 ----------
    r = client.get("/api/player/lootfilters?mod=Alpha")
    check("首屏 200", r.status_code == 200, str(r.status_code))
    ids = [f["id"] for f in (r.json().get("filters") or [])]
    check("夹具过滤器都在",
          "shipped:shipped-a.json" in ids and "user:mine.json" in ids, str(ids))

    # ---------- 1. 导入 ----------
    src_dir = os.path.join(tmp, "src")
    _w(os.path.join(src_dir, "imported.json"), _filter_json("导入的过滤器"))
    _w(os.path.join(src_dir, "sounds", "ding.wav"), "WAV")
    _w(os.path.join(src_dir, "sounds", "deep", "boom.mp3"), "MP3")
    _w(os.path.join(src_dir, "icons", "gem.sprite"), "SPR")

    r = client.post("/api/player/lootfilters/import", json={
        "mod": "Alpha", "path": os.path.join(src_dir, "imported.json")})
    check("导入端点 200", r.status_code == 200, r.text[:240])
    j = r.json()
    check("导入后新条目在列表里",
          "user:imported.json" in [f["id"] for f in (j.get("filters") or [])],
          str([f["id"] for f in (j.get("filters") or [])]))
    check("★ 导入后自动切到它（照抄 ESR 的 ActiveFilter = copy.Id）",
          (j.get("selection") or {}).get("activeFilter") == "user:imported.json",
          str(j.get("selection"))[:200])
    check("导入的文件落到了玩家目录",
          os.path.isfile(os.path.join(_lf_user, "imported.json")))
    check("★ 音效资源随迁（sounds 顶层）",
          os.path.isfile(os.path.join(_lf_user, "sounds", "ding.wav")))
    check("★ 音效资源随迁（sounds 子目录）",
          os.path.isfile(os.path.join(_lf_user, "sounds", "deep", "boom.mp3")))
    check("★ 图标资源随迁（icons 顶层）",
          os.path.isfile(os.path.join(_lf_user, "icons", "gem.sprite")))
    check("导入端点写盘了 selection.json", os.path.isfile(sel_path))
    sel = lf.load_selection(sel_path)
    check("磁盘上的 activeFilter 是新导入的",
          sel.get("activeFilter") == "user:imported.json",
          str(sel.get("activeFilter")))

    # ---------- 2. 导入重名 → " (2)" ----------
    r = client.post("/api/player/lootfilters/import", json={
        "mod": "Alpha", "path": os.path.join(src_dir, "imported.json")})
    check("重名导入 200", r.status_code == 200, r.text[:200])
    j = r.json()
    check("★ 重名导入落成「imported (2).json」（★ 带空格）",
          os.path.isfile(os.path.join(_lf_user, "imported (2).json")),
          str(sorted(os.listdir(_lf_user))))
    check("重名导入后 activeFilter 指向新副本",
          (j.get("selection") or {}).get("activeFilter") == "user:imported (2).json",
          str(j.get("selection"))[:200])

    # ---------- 3. 导入坏文件 / 不存在的文件 ----------
    bad = os.path.join(tmp, "bad.json")
    _w(bad, "{ nope")
    r = client.post("/api/player/lootfilters/import", json={
        "mod": "Alpha", "path": bad})
    check("导入坏 JSON → 400", r.status_code == 400, str(r.status_code))
    check("导入坏 JSON 没落盘", not os.path.exists(
        os.path.join(_lf_user, "bad.json")))

    r = client.post("/api/player/lootfilters/import", json={
        "mod": "Alpha", "path": os.path.join(tmp, "nope.json")})
    check("导入不存在的文件 → 400", r.status_code == 400, str(r.status_code))

    r = client.post("/api/player/lootfilters/import", json={"mod": "Alpha"})
    check("导入没给路径 → 400", r.status_code == 400, str(r.status_code))

    # ---------- 4. 复制 ----------
    # 先给 shipped 记一个档位，复制后应继承
    client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "active_filter": "shipped:shipped-a.json",
        "levels": {"shipped:shipped-a.json": 1}})
    r = client.post("/api/player/lootfilters/copy", json={
        "mod": "Alpha", "filter_id": "shipped:shipped-a.json"})
    check("复制端点 200", r.status_code == 200, r.text[:240])
    j = r.json()
    check("★ 复制 shipped 不加「 copy」后缀",
          "user:shipped-a.json" in [f["id"] for f in (j.get("filters") or [])],
          str([f["id"] for f in (j.get("filters") or [])]))
    check("★ 复制后继承原档位（ESR：Levels[copy.Id] = 原档位）",
          (j.get("selection") or {}).get("levels", {}).get(
              "user:shipped-a.json") == 1,
          str(j.get("selection"))[:240])
    check("★ 复制后切到副本",
          (j.get("selection") or {}).get("activeFilter") == "user:shipped-a.json",
          str(j.get("selection"))[:200])
    check("副本文件真的落盘了",
          os.path.isfile(os.path.join(_lf_user, "shipped-a.json")))

    # 复制 user: 的要加 " copy" 后缀
    r = client.post("/api/player/lootfilters/copy", json={
        "mod": "Alpha", "filter_id": "user:mine.json"})
    check("复制 user: 的 200", r.status_code == 200, r.text[:200])
    check("★ 复制 user: 的加「 copy」后缀",
          "user:mine copy.json" in [f["id"] for f in (j.get("filters") or [])] or
          os.path.isfile(os.path.join(_lf_user, "mine copy.json")),
          str(sorted(os.listdir(_lf_user))))

    r = client.post("/api/player/lootfilters/copy", json={
        "mod": "Alpha", "filter_id": "user:does-not-exist.json"})
    check("复制不存在的过滤器 → 400", r.status_code == 400, str(r.status_code))

    # ---------- 5. 移除：只允许 user: 类 ----------
    r = client.post("/api/player/lootfilters/remove", json={
        "mod": "Alpha", "filter_id": "shipped:shipped-a.json"})
    check("★ 移除 shipped: → 400", r.status_code == 400, str(r.status_code))
    check("拒绝后 shipped 文件还在",
          os.path.isfile(os.path.join(_lf_ship, "shipped-a.json")))

    # repo: 类：造一个仓库目录
    repo_dir = os.path.join(_lf_user, "QoL")
    _w(os.path.join(repo_dir, ".esr-repo.json"), "{}")
    _w(os.path.join(repo_dir, "live.json"), _filter_json("LIVE 过滤器"))
    r = client.post("/api/player/lootfilters/remove", json={
        "mod": "Alpha", "filter_id": "repo:QoL/live.json"})
    check("★ 移除 repo: → 400", r.status_code == 400, str(r.status_code))
    check("拒绝后 repo 文件还在", os.path.isfile(os.path.join(repo_dir, "live.json")))

    r = client.post("/api/player/lootfilters/remove", json={
        "mod": "Alpha", "filter_id": "user:not-there.json"})
    check("移除不存在的过滤器 → 400", r.status_code == 400, str(r.status_code))

    # ---------- 6. 移除 user:：文件没了 + 状态清理 ----------
    # 先让它成为当前过滤器，并给它记一个档位
    client.post("/api/player/lootfilters/save", json={
        "mod": "Alpha", "active_filter": "user:mine.json",
        "levels": {"user:mine.json": 1}})
    r = client.post("/api/player/lootfilters/remove", json={
        "mod": "Alpha", "filter_id": "user:mine.json"})
    check("移除 user: 端点 200", r.status_code == 200, r.text[:240])
    j = r.json()
    check("移除后文件真的没了",
          not os.path.exists(os.path.join(_lf_user, "mine.json")))
    check("★ 移除后 levels 里那条被清掉",
          "user:mine.json" not in (j.get("selection") or {}).get("levels", {}),
          str(j.get("selection"))[:240])
    check("★ 移除后 activeFilter 被清空（它是当前过滤器）",
          (j.get("selection") or {}).get("activeFilter") == "",
          str(j.get("selection"))[:200])
    check("移除后列表里没有它了",
          "user:mine.json" not in [f["id"] for f in (j.get("filters") or [])],
          str([f["id"] for f in (j.get("filters") or [])]))

    # ---------- 7. 写盘不套运行守卫 ----------
    #   游戏运行中也要能写（游戏侧插件实时读 selection.json）。
    #   `_running_guard` 看的是 `gameproc.which_game_process()` ——
    #   把它打成「游戏在跑」，验证端点**没有**因此 409/403。
    orig_which = api_mod.gameproc.which_game_process
    try:
        api_mod.gameproc.which_game_process = lambda: "D2R.exe"
        r = client.post("/api/player/lootfilters/save", json={
            "mod": "Alpha", "active_filter": "user:imported.json"})
        check("★ 游戏运行中写盘不 409（写盘不套 _running_guard）",
              r.status_code == 200, str(r.status_code) + " " + r.text[:160])
        r = client.post("/api/player/lootfilters/import", json={
            "mod": "Alpha", "path": os.path.join(src_dir, "imported.json")})
        check("★ 游戏运行中导入不 409", r.status_code == 200,
              str(r.status_code) + " " + r.text[:160])
        r = client.post("/api/player/lootfilters/copy", json={
            "mod": "Alpha", "filter_id": "user:imported.json"})
        check("★ 游戏运行中复制不 409", r.status_code == 200,
              str(r.status_code) + " " + r.text[:160])
        r = client.post("/api/player/lootfilters/remove", json={
            "mod": "Alpha", "filter_id": "user:imported (2).json"})
        check("★ 游戏运行中移除不 409", r.status_code == 200,
              str(r.status_code) + " " + r.text[:160])
    finally:
        api_mod.gameproc.which_game_process = orig_which

    # ---------- 8. 打开目录端点 ----------
    r = client.get("/api/player/lootfilters/folder?mod=Alpha")
    check("打开目录端点 200", r.status_code == 200, str(r.status_code))
    j = r.json()
    check("打开目录返回玩家过滤器目录",
          (j.get("path") or "").endswith(os.path.join("Alpha", "LootFilters")),
          j.get("path"))
    check("打开目录的路径在沙盒里（没碰玩家真实存档）",
          (j.get("path") or "").startswith(tmp), j.get("path"))

    # ---------- 9. 端点不写玩家真实目录 ----------
    check("沙盒里 selection.json 在玩家目录之外",
          sel_path.startswith(tmp), sel_path)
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
