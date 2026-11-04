# -*- coding: utf-8 -*-
"""验收：「常用配置」书签 + 收藏种子能随配置包一起走。

现场复刻：
  发送方 A：9 条常用配置（都在自己游戏目录下）、2 个收藏种子、1 条在游戏目录外
            （换机器定位不到，应被列为"没带上"）；
  接收方 B：游戏装在**另一个盘符/路径**，已有 1 条自己的常用配置 + 1 个重合种子。

判据：
  * 包里 favorites.json 的书签是**相对路径**（不能出现发送方的绝对路径）；
  * B 导入后书签按 B 自己的游戏目录还原、已存在的去重、文件不存在的跳过；
  * 种子合并去重、上限 20；
  * 导入前把 B 的 settings.json 备份；
  * B 的设置里不出现任何发送方的绝对路径。

用法：python tools/verify_fav_pack.py
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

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
        print("FAIL", name, "|", str(extra)[:240])


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def make_side(root, cfgs):
    """造一个"游戏目录 + 数据目录 + settings.json"的完整现场。"""
    game = os.path.join(root, "game")
    gcfg = os.path.join(game, "d2rloader", "config")
    for n in cfgs:
        _w(os.path.join(gcfg, n), "enabled = true\n")
    data = os.path.join(root, "data")
    os.makedirs(data, exist_ok=True)
    return game, gcfg, data


def write_settings(data, payload):
    p = os.path.join(data, "settings.json")
    io.open(p, "w", encoding="utf-8").write(
        json.dumps(payload, ensure_ascii=False, indent=1))
    return p


def read_settings(data):
    p = os.path.join(data, "settings.json")
    if not os.path.isfile(p):
        return {}
    return json.loads(io.open(p, encoding="utf-8").read())


def main():
    tmp = tempfile.mkdtemp(prefix="favpack_")
    old_dir, old_settings, old_running = api.DATA_DIR, dict(api.state.settings), None
    old_sp = api.SETTINGS_PATH          # settings.json 的位置是模块常量，得跟着沙盒走
    try:
        import configview.gameproc as gp
        old_running = gp.is_game_running
        gp.is_game_running = lambda *a, **k: False

        # ---------------- 发送方 A ----------------
        print("=== 一、发送方：导出 ===")
        gameA, cfgA, dataA = make_side(os.path.join(tmp, "A"),
                                       ["a.toml", "b.json", "c.toml"])
        outside = os.path.join(tmp, "A", "loose", "loose.toml")   # 不在游戏/数据目录下
        _w(outside, "x = 1\n")
        write_settings(dataA, {
            "ui_mode": "player",
            "player_quick_configs": [
                {"path": os.path.join(cfgA, "a.toml"), "label": "甲配置"},
                {"path": os.path.join(cfgA, "b.json"), "label": "乙配置"},
                {"path": os.path.join(cfgA, "gone.toml"), "label": "已删掉的"},
                {"path": outside, "label": "目录外的"},
            ],
            "seed_favorites": [{"value": "111", "at": "2026-11-01T10:00:00"},
                               {"value": "222", "at": "2026-11-02T10:00:00"}],
        })
        api.DATA_DIR = dataA
        api.SETTINGS_PATH = os.path.join(dataA, "settings.json")
        api.state.reload()
        api.state.settings["game_dir"] = gameA
        api.state.set_session_mode(None)
        c = TestClient(api.app)

        payload = api._favorites_payload()
        print("  载荷：quick=%d seeds=%d dropped=%d" % (
            len(payload["quick_configs"]), len(payload["seed_favorites"]),
            len(payload["dropped"])))
        ck("目录外的那条被列进 dropped（不是静默丢）",
           len(payload["dropped"]) == 1, payload["dropped"])
        ck("游戏目录内的 3 条都在（含已删文件，靠对方自己判断）",
           len(payload["quick_configs"]) == 3, payload["quick_configs"])
        ck("书签路径是相对路径（不含盘符）",
           all(not os.path.isabs(x["rel"]) and ":" not in x["rel"]
               for x in payload["quick_configs"]),
           [x["rel"] for x in payload["quick_configs"]])
        ck("根名标成 game", all(x["root"] == "game"
                                for x in payload["quick_configs"]),
           [x["root"] for x in payload["quick_configs"]])

        out = os.path.join(tmp, "A", "pack")
        r = c.post("/api/export-pack",
                   json={"include": ["config", "favorites"], "out_dir": out})
        ck("导出 200", r.status_code == 200, r.text[:160])
        res = r.json() if r.status_code == 200 else {}
        parts = res.get("parts") or []
        notes = res.get("notes") or []
        print("  parts:", parts)
        print("  notes:", notes)
        ck("包含内容里写明条数",
           any("常用配置与收藏" in p and "3 条" in p for p in parts), parts)
        ck("notes 说明有 1 条没带上",
           any("常用配置与收藏" in n and "1 条" in n for n in notes), notes)

        zpath = res.get("zip") or ""
        names = zipfile.ZipFile(zpath).namelist() if os.path.isfile(zpath) else []
        ck("zip 里有 favorites.json", "favorites.json" in names, names[:6])
        raw = zipfile.ZipFile(zpath).read("favorites.json").decode("utf-8")
        ck("favorites.json 里没有发送方的绝对路径",
           gameA.replace("\\", "/") not in raw and "H:" not in raw, raw[:200])
        ck("favorites.json 里没有 settings.json 的其它键（不泄密）",
           "game_dir" not in raw and "api_key" not in raw, raw[:200])

        # ---------------- 接收方 B ----------------
        print("\n=== 二、接收方：导入（游戏目录完全不同）===")
        gameB, cfgB, dataB = make_side(os.path.join(tmp, "B", "另一个盘"), 
                                       ["a.toml", "b.json"])   # 少了 c.toml
        keep = os.path.join(cfgB, "mine.toml")
        _w(keep, "mine = true\n")
        write_settings(dataB, {
            "ui_mode": "dev",
            "player_quick_configs": [{"path": keep, "label": "我自己的"}],
            "seed_favorites": [{"value": "222", "at": "2026-10-01T00:00:00"}],
        })
        api.DATA_DIR = dataB
        api.SETTINGS_PATH = os.path.join(dataB, "settings.json")
        api.state.reload()
        api.state.settings["game_dir"] = gameB
        api.state.set_session_mode(None)

        st = api.import_pack_from_zip(zpath)
        print("  导入结果：", json.dumps(st.get("counts"), ensure_ascii=False))
        ck("导入成功", st.get("ok") is True, st)
        cnt = st.get("counts") or {}
        ck("预览/结果里统计到「合并」1 项", cnt.get("merge") == 1, cnt)
        ck("新增 2 条书签（目录外的与对方没有的 c.toml 都不算）",
           cnt.get("fav_quick") == 2, cnt)
        ck("跳过 1 条（B 上没有 c.toml）", cnt.get("fav_skipped") == 1, cnt)
        ck("补进 1 个新种子（222 已存在）", cnt.get("fav_seeds") == 1, cnt)
        ck("导入前备份了 settings.json",
           bool(st.get("backup_dir")) and
           os.path.isfile(os.path.join(st.get("backup_dir") or "",
                                       "settings.json")),
           st.get("backup_dir"))

        disk = read_settings(dataB)
        qc = disk.get("player_quick_configs") or []
        paths = [x.get("path") for x in qc]
        print("  B 的书签:", json.dumps(qc, ensure_ascii=False))
        ck("自己原有的那条还在、并且排在第一位",
           paths and os.path.normcase(paths[0]) == os.path.normcase(keep), paths)
        ck("新加的两条指到 B 自己的游戏目录",
           all(os.path.normcase(os.path.dirname(p)).startswith(
               os.path.normcase(cfgB)) for p in paths[1:]), paths)
        ck("没有把 A 的绝对路径带过来",
           not any(gameA.lower() in (p or "").lower() for p in paths), paths)
        ck("标签跟着过来（甲配置 / 乙配置）",
           {x.get("label") for x in qc} >= {"甲配置", "乙配置"},
           [x.get("label") for x in qc])
        seeds = [s.get("value") for s in (disk.get("seed_favorites") or [])]
        ck("种子合并去重：222 没重复、111 补进来了",
           sorted(seeds) == ["111", "222"], seeds)
        ck("B 的 ui_mode 没被对方的设置覆盖（仍是 dev）",
           disk.get("ui_mode") == "dev", disk.get("ui_mode"))

        print("\n=== 三、重复导入不会翻倍 ===")
        st2 = api.import_pack_from_zip(zpath)
        c2 = st2.get("counts") or {}
        ck("第二次导入：新增 0 条", c2.get("fav_quick") == 0, c2)
        ck("第二次导入：种子新增 0 个", c2.get("fav_seeds") == 0, c2)
        disk2 = read_settings(dataB)
        ck("书签总数没变", len(disk2.get("player_quick_configs") or []) == len(qc),
           len(disk2.get("player_quick_configs") or []))
        ck("种子总数没变", len(disk2.get("seed_favorites") or []) == len(seeds),
           disk2.get("seed_favorites"))

        print("\n=== 四、没有收藏时不硬塞空文件 ===")
        api.DATA_DIR = dataA
        api.SETTINGS_PATH = os.path.join(dataA, "settings.json")
        api.state.reload()
        api.state.settings["player_quick_configs"] = []
        api.state.settings["seed_favorites"] = []
        out2 = os.path.join(tmp, "A", "pack2")
        r = c.post("/api/export-pack",
                   json={"include": ["config", "favorites"], "out_dir": out2})
        d2 = r.json() if r.status_code == 200 else {}
        names2 = zipfile.ZipFile(d2["zip"]).namelist() if d2.get("zip") else []
        ck("没勾收藏时 zip 里不出现空的 favorites.json",
           "favorites.json" not in names2, names2[:6])
        ck("notes 如实说明「没什么可带」",
           any("没什么可带" in n for n in (d2.get("notes") or [])),
           d2.get("notes"))
    finally:
        api.DATA_DIR = old_dir
        api.SETTINGS_PATH = old_sp
        api.state.settings = old_settings
        api.state.set_session_mode(None)
        if old_running is not None:
            import configview.gameproc as gp
            gp.is_game_running = old_running
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n=== 结果：%d 通过 / %d 失败 ===" % (OK, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
