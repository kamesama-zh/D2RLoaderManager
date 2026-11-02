"""验收：导出配置包时「中文名与优化界面」到底带了什么。

复刻现场：数据目录里 player-options **只有一个 .bak 备份文件**（用户真实状态），
中文名全在程序自带的 10 份声明里。分四种组合各导一次，看 zip 里有什么、
「说明.txt」和 notes 怎么讲。

用法：python tools/verify_decl_pack.py
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, ".")
sys.path.insert(0, "tests")

import web.api as api                                    # noqa: E402
from configview import player_options                    # noqa: E402

OK = FAIL = 0


def ck(name, cond, extra=""):
    global OK, FAIL
    if cond:
        OK += 1
        print("PASS", name)
    else:
        FAIL += 1
        print("FAIL", name, "|", extra)


def build():
    tmp = tempfile.mkdtemp(prefix="declpack_")
    data = os.path.join(tmp, "data")
    game = os.path.join(tmp, "game")
    os.makedirs(os.path.join(data, "player-options"))
    os.makedirs(os.path.join(game, "d2rloader", "config"))
    io.open(os.path.join(game, "d2rloader", "config", "a.toml"), "w",
            encoding="utf-8").write('enabled = true\nname = "sandbox"\n')
    # 现场：目录里只有一个备份文件（用户的真实状态）
    io.open(os.path.join(data, "player-options",
                         "ruffneckk-floating-damage.toml.json.bak-20261101-025420"),
            "w", encoding="utf-8").write('{"version": 1}')
    return tmp, data, game


def export(data, game, out, include):
    from fastapi.testclient import TestClient
    api.DATA_DIR = data
    api.state.settings["game_dir"] = game
    try:
        api.state._pm_cache.clear()
    except Exception:                                    # noqa: BLE001
        pass
    c = TestClient(api.app)
    r = c.post("/api/export-pack", json={"include": include, "out_dir": out})
    return r.status_code, (r.json() if r.status_code == 200 else {"raw": r.text})


def zip_names(res):
    z = res.get("zip") or ""
    return zipfile.ZipFile(z).namelist() if os.path.isfile(z) else []


def main():
    tmp, data, game = build()
    old_data = api.DATA_DIR
    old_game = api.state.settings.get("game_dir")
    old_running = None
    try:
        import configview.gameproc as gp
        old_running = gp.is_game_running
        gp.is_game_running = lambda *a, **k: False

        print("=== 一、带本体：声明随 exe 走，不该再喊「目录是空的」===")
        out1 = os.path.join(tmp, "p1")
        code, r1 = export(data, game, out1, ["config", "decls", "exe"])
        ck("导出 200", code == 200, r1)
        notes = r1.get("notes") or []
        parts = r1.get("parts") or []
        ck("notes 里没有「目录是空的」",
           not any("目录是空的" in n for n in notes), notes)
        ck("notes 说明跳过了 1 个备份文件",
           any("备份文件" in n and "1" in n for n in notes), notes)
        ck("parts 写明中文名随本体携带",
           any("随「程序本体」携带" in p for p in parts), parts)
        ck("parts 里报出内置声明份数（10）",
           any("程序自带 10 份" in p for p in parts), parts)
        names1 = zip_names(r1)
        ck("带本体时 zip 里不放 player-options（内置已在本体里）",
           not any(n.startswith("player-options/") for n in names1),
           [n for n in names1 if n.startswith("player-options/")][:3])
        txt1 = io.open(os.path.join(out1, "说明.txt"), encoding="utf-8").read()
        ck("说明.txt 里也没有「目录是空的」", "目录是空的" not in txt1, txt1[-200:])
        ck("说明.txt 的「包含内容」里有中文名",
           "中文名与优化界面" in txt1, txt1[-300:])

        print("\n=== 二、不带本体：必须带生效全集（否则对方没有中文名）===")
        out2 = os.path.join(tmp, "p2")
        code, r2 = export(data, game, out2, ["config", "decls"])
        ck("导出 200（源码态没有 exe 也不会报错）", code == 200, r2)
        names2 = zip_names(r2)
        decls = [n for n in names2 if n.startswith("player-options/")]
        ck("zip 里有 10 份声明", len(decls) == 10, len(decls))
        ck("d2rloader.toml 的中文声明在里面",
           any(n.endswith("d2rloader.toml.json") for n in decls), decls[:4])
        ck("备份文件没被带进去",
           not any(".bak" in n for n in decls), [n for n in decls if ".bak" in n])
        parts2 = r2.get("parts") or []
        ck("parts 报「程序自带 X + 你自定义 Y」",
           any("程序自带" in p and "自定义" in p for p in parts2), parts2)
        txt2 = io.open(os.path.join(out2, "说明.txt"), encoding="utf-8").read()
        ck("说明.txt 提醒可回退（删掉即可回程序自带版本）",
           "删掉该目录下对应文件" in txt2, txt2[-300:])

        print("\n=== 三、用户自定义的声明覆盖内置同名 ===")
        udir = os.path.join(data, "player-options")
        io.open(os.path.join(udir, "d2rloader.toml.json"), "w",
                encoding="utf-8").write('{"version": 1, "target": "d2rloader.toml",'
                                        ' "title": "我的自定义标题", "groups": '
                                        '[{"id": "a", "name": "组", "options": '
                                        '[{"key": "text_locale", "label": "语言",'
                                        ' "type": "text"}]}]}')
        out3 = os.path.join(tmp, "p3")
        code, r3 = export(data, game, out3, ["config", "decls"])
        ck("导出 200", code == 200, r3)
        names3 = zip_names(r3)
        decls3 = [n for n in names3 if n.startswith("player-options/")]
        ck("总量仍是 10 份（同名没变成 11）", len(decls3) == 10, len(decls3))
        ex = os.path.join(out3, "_x")
        api._safe_extract(r3["zip"], ex)
        got = io.open(os.path.join(ex, "player-options",
                                   "d2rloader.toml.json"), encoding="utf-8").read()
        ck("同名那份是**用户的**（标题是我的自定义标题）",
           "我的自定义标题" in got, got[:120])
        parts3 = r3.get("parts") or []
        ck("parts 报「自定义 1」", any("自定义 1" in p for p in parts3), parts3)
        print("\n=== 四、闭环：把包导到一个新数据目录，声明真的生效 ===")
        out4 = os.path.join(tmp, "p4")
        code, r4 = export(data, game, out4, ["decls"])
        ck("导出 200", code == 200, r4)
        recv = os.path.join(tmp, "recv")
        os.makedirs(recv)
        api.DATA_DIR = recv
        res = api.import_pack_from_zip(r4["zip"]) if hasattr(
            api, "import_pack_from_zip") else None
        ck("zip 导入成功", bool(res) and res.get("ok") is True, res)
        got = sorted(os.listdir(os.path.join(recv, "player-options")))
        ck("对方数据目录里出现 10 份声明", len(got) == 10, got[:4])
        d, src, err = player_options.load_decl("d2rloader.toml", recv)
        ck("load_decl 认得（source = user，不是内置）",
           d is not None and src == "user", (src, err))
        groups = [g.get("name") for g in (d or {}).get("groups") or []]
        lo, hi = chr(0x4E00), chr(0x9FFF)          # CJK 统一表意文字
        ck("声明里有中文分组名（不是英文键名）",
           bool(groups) and any(any(lo <= ch <= hi for ch in (nm or ""))
                                for nm in groups), groups[:5])
    finally:
        api.DATA_DIR = old_data
        api.state.settings["game_dir"] = old_game
        if old_running is not None:
            import configview.gameproc as gp
            gp.is_game_running = old_running
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n=== 结果：%d 通过 / %d 失败 ===" % (OK, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
