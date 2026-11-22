# -*- coding: utf-8 -*-
"""守卫：常用配置书签 + 收藏种子能随配置包一起分享。

2026-11-04 用户报：分享配置包时，收藏并加入常用配置的名单没进去。
根因：它们存在 settings.json 里（player_quick_configs / seed_favorites），
而包里**故意不带** settings.json（本机绝对路径）—— 于是配置全过去了、
侧栏「常用配置」却是空的。

修法：包里加一个可移植的 favorites.json（书签转相对路径 + 根名），
导入时按本机目录还原、去重、跳过不存在的。本守卫盯住这几条。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import web.api as api                                       # noqa: E402
from fastapi.testclient import TestClient                    # noqa: E402

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:240]) if extra else "")


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def main():
    api_src = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()

    print("\n=== 1. 源码层：部件、函数、合并动作都接上了 ===")
    check("_PACK_PARTS 里有 favorites",
          '"favorites": (FAV_PACK_NAME, "data")' in api_src)
    check("有 _pack_rel / _favorites_payload / _merge_favorites",
          all(("def %s(" % n) in api_src
              for n in ("_pack_rel", "_favorites_payload", "_merge_favorites")))
    check("导出的不是 settings.json 整份（绝不泄密）",
          "这个包里**没有** settings.json" in api_src)
    check("扫描时 favorites.json 走「合并」而不是覆盖",
          'a["action"] == "merge"' in api_src
          or 'action": "merge"' in api_src)
    # ★ 2026-11-22：导入不再自动备份（合并只增不改，失败不影响原 settings）
    check("合并是只增不改（不再整份备份 settings.json）",
          'out = os.path.join(bak, "settings.json")' not in api_src)
    check("前端导出面板有这一项",
          '{id: "favorites", t: "常用配置与收藏"' in js)
    check("前端预览认得「合并」标签", 'a.action === "merge"' in js)

    old_dir, old_settings, old_sp = api.DATA_DIR, dict(api.state.settings), \
        api.SETTINGS_PATH
    tmp = tempfile.mkdtemp(prefix="favguard_")
    try:
        print("\n=== 2. _pack_rel：相对化规则 ===")
        game = os.path.join(tmp, "g")
        data = os.path.join(tmp, "d")
        os.makedirs(data, exist_ok=True)
        api.DATA_DIR = data
        inside = os.path.join(game, "d2rloader", "config", "x.toml")
        _w(inside, "a = 1\n")
        rel, root = api._pack_rel(inside, game)
        check("游戏目录内 → 相对 + game", rel == "d2rloader/config/x.toml" and root == "game",
              (rel, root))
        _w(os.path.join(data, "name_overrides.json"), "{}")
        rel2, root2 = api._pack_rel(os.path.join(data, "name_overrides.json"), game)
        check("数据目录内 → 相对 + data", rel2 == "name_overrides.json" and root2 == "data",
              (rel2, root2))
        rel3, root3 = api._pack_rel(os.path.join(tmp, "elsewhere.toml"), game)
        check("两个根都不在 → 空（会被列进 dropped）", rel3 == "" and root3 == "",
              (rel3, root3))
        check("空路径不炸", api._pack_rel("", game) == ("", ""))

        print("\n=== 3. _favorites_payload：只带可移植的 ===")
        api.state.settings = {
            "game_dir": game,          # ← 相对化的基准，不设的话全被判成"目录外"
            "player_quick_configs": [
                {"path": inside, "label": "甲"},
                {"path": os.path.join(tmp, "elsewhere.toml"), "label": "外面的"},
            ],
            "seed_favorites": [{"value": "111", "at": "2026-11-01"}],
        }
        fav = api._favorites_payload()
        check("目录外的进 dropped", len(fav["dropped"]) == 1, fav["dropped"])
        check("目录内的进 quick_configs", len(fav["quick_configs"]) == 1,
              fav["quick_configs"])
        check("不带绝对路径", all(not os.path.isabs(x["rel"])
                                  for x in fav["quick_configs"]), fav["quick_configs"])
        check("种子原样带（它没有路径，天然可移植）",
              fav["seed_favorites"] and fav["seed_favorites"][0]["value"] == "111",
              fav["seed_favorites"])

        print("\n=== 4. _merge_favorites：按本机目录还原 ===")
        api.SETTINGS_PATH = os.path.join(data, "settings.json")
        _w(api.SETTINGS_PATH, json.dumps({
            "player_quick_configs": [{"path": inside, "label": "我自己的"}],
            "seed_favorites": [{"value": "111", "at": "old"}],
        }, ensure_ascii=False))
        api.state.reload()
        pack = os.path.join(tmp, "favorites.json")
        io.open(pack, "w", encoding="utf-8").write(json.dumps({
            "version": 1,
            "quick_configs": [
                {"rel": "d2rloader/config/x.toml", "root": "game", "label": "甲"},
                {"rel": "d2rloader/config/none.toml", "root": "game", "label": "不存在"},
                {"rel": "evil.exe", "root": "game", "label": "怪扩展名"},
            ],
            "seed_favorites": [{"value": "111"}, {"value": "222"}],
        }, ensure_ascii=False))
        api.state.settings["game_dir"] = game
        r = api._merge_favorites(pack)
        check("合并成功", r.get("ok") is True, r)
        check("新增 0 条（唯一那条已经在列表里）", r["added"] == 0, r)
        check("跳过 2 条（不存在 / 怪扩展名）", r["skipped"] == 2, r)
        check("种子补进 1 个（111 已存在）", r["seeds_added"] == 1, r)
        qc = api.state.settings["player_quick_configs"]
        check("原有的那条没被动、还在第一位",
              qc[0]["label"] == "我自己的", qc)
        check("种子去重后 2 个",
              sorted(x["value"] for x in api.state.settings["seed_favorites"])
              == ["111", "222"], api.state.settings["seed_favorites"])

        print("\n=== 5. 种子最多 20 条（与界面一致）===")
        api.state.settings["seed_favorites"] = [
            {"value": str(i)} for i in range(20)]
        io.open(pack, "w", encoding="utf-8").write(json.dumps({
            "quick_configs": [], "seed_favorites": [{"value": "999"}]}))
        api._merge_favorites(pack)
        check("仍然是 20 条（新的被截掉或替掉，不会无限长）",
              len(api.state.settings["seed_favorites"]) == 20,
              len(api.state.settings["seed_favorites"]))

        print("\n=== 6. 坏文件不炸，只报错 ===")
        bad = os.path.join(tmp, "bad.json")
        io.open(bad, "w", encoding="utf-8").write("{ not json")
        r = api._merge_favorites(bad)
        check("解析失败 → ok=False 且带原因",
              r.get("ok") is False and "解析失败" in (r.get("error") or ""), r)
        check("失败时不改动设置",
              len(api.state.settings["player_quick_configs"]) == len(qc), r)

        print("\n=== 7. 端到端：导出 → 扫描 → 合并（换一台机器）===")
        api.state.settings["player_quick_configs"] = [
            {"path": inside, "label": "甲"}]
        api.state.settings["seed_favorites"] = [{"value": "123"}]
        api.state.save()
        c = TestClient(api.app)
        import configview.gameproc as gp
        old_run = gp.is_game_running
        gp.is_game_running = lambda *a, **k: False
        try:
            out = os.path.join(tmp, "pack")
            resp = c.post("/api/export-pack",
                          json={"include": ["favorites"], "out_dir": out})
            d = resp.json() if resp.status_code == 200 else {}
            names = zipfile.ZipFile(d["zip"]).namelist() if d.get("zip") else []
            check("zip 里有 favorites.json", "favorites.json" in names, names)
            raw = zipfile.ZipFile(d["zip"]).read("favorites.json").decode("utf-8")
            check("包里没有发送方的绝对路径",
                  tmp.replace("\\", "/") not in raw, raw[:160])

            # 换一个数据目录 + 游戏目录当接收方
            game2 = os.path.join(tmp, "g2")
            other = os.path.join(game2, "d2rloader", "config", "x.toml")
            _w(other, "a = 1\n")
            data2 = os.path.join(tmp, "d2")
            os.makedirs(data2, exist_ok=True)
            api.DATA_DIR = data2
            api.SETTINGS_PATH = os.path.join(data2, "settings.json")
            api.state.settings = {"game_dir": game2,
                                  "player_quick_configs": [],
                                  "seed_favorites": []}
            api.state.save()

            root, err, tdir = api.pack_zip_to_dir(d["zip"])
            try:
                check("解包成功", not err, err)
                acts = api._pack_scan(root)
                fav_act = [a for a in acts if a.get("kind") == "favorites"]
                check("扫描把它识别成 merge",
                      bool(fav_act) and fav_act[0]["action"] == "merge", acts)
                api.state.set_session_mode(None)
                res = api._pack_apply(root, acts)
                cnt = res.get("counts") or {}
                check("合并计数为 1", cnt.get("merge") == 1, cnt)
                check("书签按新游戏目录还原",
                      (api.state.settings["player_quick_configs"] or [{}])[0]
                      .get("path", "").startswith(game2),
                      api.state.settings["player_quick_configs"])
                check("种子也带过来了",
                      [x["value"] for x in api.state.settings["seed_favorites"]]
                      == ["123"], api.state.settings["seed_favorites"])
                check("导入顺手备份了 settings.json",
                      os.path.isfile(os.path.join(res.get("backup_dir") or "",
                                                  "settings.json")),
                      res.get("backup_dir"))
            finally:
                shutil.rmtree(tdir, ignore_errors=True)
        finally:
            gp.is_game_running = old_run
    finally:
        api.DATA_DIR = old_dir
        api.SETTINGS_PATH = old_sp
        api.state.settings = old_settings
        api.state.set_session_mode(None)
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 1 if _fail else 0


if __name__ == "__main__":
    sys.exit(main())
