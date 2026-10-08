# -*- coding: utf-8 -*-
"""第 6 轮（批次 A）后端单测：H3/H4/H6/H8 的引擎与 API 端点。

全部在临时沙盒里跑（假的游戏目录 + 假的数据目录），
**绝不触碰真实的 %APPDATA% 与 H:\\gamess\\D2r3.29777**。

运行：.venv/Scripts/python.exe tests/test_round6.py
"""
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402
from web import api  # noqa: E402
from configview import fsutil, plugin_manager as pm_mod, statepack as sp  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def build_game(root):
    """造一个假游戏目录：三件套 + 全局范围（含 2 个同名作者插件 + 1 个单次名）。"""
    game = os.path.join(root, "game")
    wb(os.path.join(game, "D2RLoader.exe"), b"MZ fake loader")
    wb(os.path.join(game, "D2RCore.dll"), b"MZ fake core")
    wb(os.path.join(game, "d2rloader.mpq"), b"MPQ fake")
    g = os.path.join(game, "d2rloader")
    # 全局 d2rloader.toml：[d2rloader] 段有 launch_arguments（H6 读取）
    w(os.path.join(g, "config", "d2rloader.toml"),
      "# D2RLoader 设置\n[general]\nlanguage = \"zhCN\"\n\n"
      "[d2rloader]\nlaunch_arguments = \"-w -txt\"\n\n"
      "[d2rloader.plugins]\nload_order = [\"ruffneckk-a\", \"*\"]\n")
    w(os.path.join(g, "config", "ruffneckk-a.toml"), "# a\nenabled = true\n")
    wb(os.path.join(g, "plugins", "d2rl-ruffneckk-a.dll"), b"MZ a")
    wb(os.path.join(g, "plugins", "d2rl-ruffneckk-b.dll"), b"MZ b")
    wb(os.path.join(g, "plugins", "d2rl-onceonly-c.dll"), b"MZ c")
    return game


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_r6_")
    # 关键隔离：数据目录 + 翻译缓存都搬到临时目录（只改 DATA_DIR 会清掉真实缓存）
    api.DATA_DIR = os.path.join(tmp, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.state.translator.cache_path = os.path.join(tmp, "translate_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None
    # ★ 免得环境里游戏/loader 恰好在跑导致写操作全被 409 拦下。
    #   `_running_guard` 调的是 `which_game_process()`，两个都要打 ——
    #   只打 is_game_running 会漏（实测 2026-10-07：4 项假失败全是这个）。
    api.gameproc.is_game_running = lambda *a, **k: False
    api.gameproc.which_game_process = lambda *a, **k: ""
    client = TestClient(api.app)

    try:
        game = build_game(tmp)
        api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game,
                              "theme": "dark"}
        api.state.translator.settings = api.state.settings
        api.state._pm_cache.clear()

        print("=== 1. validate_label（H8）===")
        ok, reason = sp.validate_label("1.2.0-beta")
        check("接受正常名", ok and reason == "", f"{ok} {reason!r}")
        ok, reason = sp.validate_label("1.2.0-beta\ufffd")
        check("拒 U+FFFD 并给可读原因", (not ok) and "U+FFFD" in reason, reason)
        ok, reason = sp.validate_label("bad\x01name")
        check("拒控制字符", not ok, reason)
        ok, reason = sp.validate_label("a/b:c*d?e")
        check("拒 Windows 非法字符", not ok, reason)
        ok, reason = sp.validate_label("   ")
        check("拒空/仅空白", not ok, reason)
        ok, reason = sp.validate_label(".hidden")
        check("拒首尾点", not ok, reason)
        ok, reason = sp.validate_label("x" * 65)
        check("拒超长（>64）", not ok, reason)

        print("\n=== 2. rename_pack（H8）===")
        vdir = sp.versions_dir(api.DATA_DIR)
        packdir = os.path.join(vdir, "1.2.0-betaX")
        w(os.path.join(packdir, "manifest.json"), json.dumps(
            {"label": "1.2.0-betaX", "dir_name": "1.2.0-betaX", "kind": "state"},
            ensure_ascii=False))
        r = sp.rename_pack(packdir, "改名后")
        check("改名后目录已重命名",
              os.path.isdir(r["path"]) and not os.path.exists(packdir), str(r["path"]))
        check("改名后 manifest.label 已更新",
              (sp.read_manifest(r["path"]) or {}).get("label") == "改名后")
        check("改名后 manifest.dir_name 已更新",
              (sp.read_manifest(r["path"]) or {}).get("dir_name") == "改名后")
        os.makedirs(os.path.join(vdir, "已存在"), exist_ok=True)
        try:
            sp.rename_pack(r["path"], "已存在")
            check("同名档案冲突抛 ValueError", False)
        except ValueError as e:
            check("同名档案冲突抛 ValueError", "已存在" in str(e), str(e))
        try:
            sp.rename_pack(r["path"], "坏\ufffd名")
            check("非法新名抛 ValueError", False)
        except ValueError as e:
            check("非法新名抛 ValueError", "U+FFFD" in str(e), str(e))

        print("\n=== 3. disable_all（H4）===")
        droot = os.path.join(tmp, "dall")
        pdir = os.path.join(droot, "plugins")
        wb(os.path.join(pdir, "x.dll"), b"MZ x")
        wb(os.path.join(pdir, "y.dll"), b"MZ y")
        wb(os.path.join(pdir, "z.mpq"), b"MPQ resource")     # 非插件，不该动
        dpm = pm_mod.PluginManager(droot)
        moved = dpm.disable_all(backup_dir=os.path.join(tmp, "dall_bak"))
        check("disable_all 处理 2 个", len(moved) == 2, str(moved))
        names = os.listdir(pdir)
        check("关闭后没有任何 .dll", not any(n.lower().endswith(".dll") for n in names),
              str(names))
        mz_ok = all(fsutil.file_magic(os.path.join(pdir, n), 2) == b"MZ"
                    for n in names if "." not in n)
        check("关闭后每个插件文件头两字节 = MZ", mz_ok, str(names))
        check("disable_all 不动 .mpq 资源", os.path.isfile(os.path.join(pdir, "z.mpq")))
        check("关闭后 scan 里 enabled 计数为 0",
              all(not p.enabled for p in dpm.scan()), str([p.name for p in dpm.scan()]))

        print("\n=== 4. detect_authors / author_split（H3）===")
        authors = pm_mod.detect_authors(
            ["d2rl-ruffneckk-a", "d2rl-ruffneckk-b", "d2rl-onceonly-c"])
        check("识别出现 2 次的 ruffneckk", "ruffneckk" in authors, str(authors))
        check("单次出现的 onceonly 不识别", "onceonly" not in authors, str(authors))
        a, rest = pm_mod.author_split("d2rl-ruffneckk-a", authors)
        check("author_split 命中作者", a == "ruffneckk" and rest == "a", f"{a} / {rest}")
        a2, rest2 = pm_mod.author_split("d2rl-onceonly-c", authors)
        check("author_split 未命中则整名", a2 is None and rest2 == "onceonly c",
              f"{a2} / {rest2}")

        print("\n=== 5. load_overrides / save_overrides 容错与往返（H3）===")
        missing = os.path.join(tmp, "no_such.json")
        check("缺文件返回 {}", pm_mod.load_overrides(missing) == {})
        ovp = os.path.join(tmp, "ov", "name_overrides.json")
        check("save_overrides 成功", pm_mod.save_overrides(ovp, {"k1": "名1", "k2": "名2"}))
        check("往返一致", pm_mod.load_overrides(ovp) == {"k1": "名1", "k2": "名2"},
              str(pm_mod.load_overrides(ovp)))
        w(ovp, "{ 这不是合法 json")
        check("损坏文件返回 {}（不抛）", pm_mod.load_overrides(ovp) == {})

        print("\n=== 6. /api/reveal 白名单（H4）===")
        opened = []
        api.OPEN_STUB = lambda p: opened.append(p)
        inside = os.path.join(game, "d2rloader")
        r = client.post("/api/reveal", json={"path": inside})
        check("白名单内（游戏目录子目录）通过",
              r.status_code == 200 and r.json()["ok"] is True, r.text[:160])
        check("白名单内调用了假打开器", opened == [inside], str(opened))
        outside = tmp      # 临时目录根，既不在游戏目录也不在数据目录下
        r2 = client.post("/api/reveal", json={"path": outside})
        check("白名单外 400", r2.status_code == 400, r2.text[:160])
        r3 = client.post("/api/reveal", json={"path": ""})
        check("空路径 400", r3.status_code == 400, r3.text[:120])
        api.OPEN_STUB = None

        print("\n=== 7. /api/launch（H6）===")
        g = client.get("/api/launch").json()
        check("GET /api/launch 读到 launch_arguments（[d2rloader] 段）",
              g.get("launch_arguments") == "-w -txt", str(g.get("launch_arguments")))
        check("GET /api/launch 认出 exe 存在", g.get("exe_exists") is True, str(g)[:200])
        # 游戏/loader 已在运行 → launched:false 且不 Popen
        orig_run = api.gameproc.is_game_running
        orig_which = api.gameproc.which_game_process
        orig_popen = api.subprocess.Popen
        popen_calls = {"n": 0}
        api.gameproc.is_game_running = lambda *a, **k: True
        # ★ 同上：_running_guard 调 which_game_process，两个都要打
        api.gameproc.which_game_process = lambda *a, **k: "d2rloader.exe"
        api.subprocess.Popen = lambda *a, **k: (popen_calls.__setitem__(
            "n", popen_calls["n"] + 1) or object())
        try:
            d = client.post("/api/launch", json={}).json()
            check("已在运行时 launched=false", d.get("launched") is False, str(d))
            check("已在运行时 running=true", d.get("running") is True, str(d))
            check("已在运行时**不启动进程**", popen_calls["n"] == 0, str(popen_calls))
        finally:
            api.gameproc.is_game_running = orig_run
            # ★ 也要还原 which_game_process —— 漏了会让后面所有段都以为
            #   「游戏在跑」，实测把第 10 段的 4 项断言全带崩。
            api.gameproc.which_game_process = orig_which
            api.subprocess.Popen = orig_popen

        print("\n=== 8. name-override 走 /api/plugins（H3）===")
        r = client.post("/api/plugins/name-override",
                        json={"stem": "d2rl-ruffneckk-a", "text": "我的自定义名"})
        check("写入覆盖表成功",
              r.status_code == 200
              and r.json()["overrides"].get("d2rl-ruffneckk-a") == "我的自定义名",
              r.text[:160])
        api.state._pm_cache.clear()
        d = client.get("/api/plugins", params={"scope": "global"}).json()
        by_stem = {p["stem"]: p for p in d["plugins"]}
        pa = by_stem.get("d2rl-ruffneckk-a")
        check("display_name 用 override", pa and pa["display_name"] == "我的自定义名",
              str(pa))
        check("override 命中 name_source=override", pa and pa["name_source"] == "override",
              str(pa))
        check("识别出 author", pa and pa["author"] == "ruffneckk", str(pa))
        pb = by_stem.get("d2rl-ruffneckk-b")
        check("未 override 的 name_source=auto 且剥出作者",
              pb and pb["name_source"] == "auto" and pb["author"] == "ruffneckk"
              and pb["display_name"] == "b", str(pb))
        # 删除覆盖（text 为空）
        client.post("/api/plugins/name-override",
                    json={"stem": "d2rl-ruffneckk-a", "text": ""})
        api.state._pm_cache.clear()
        d = client.get("/api/plugins", params={"scope": "global"}).json()
        pa = {p["stem"]: p for p in d["plugins"]}["d2rl-ruffneckk-a"]
        check("清空文本 = 删除覆盖，回退自动名",
              pa["name_source"] == "auto" and pa["display_name"] == "a", str(pa))
        # 重新写回，供 summaries 用
        client.post("/api/plugins/name-override",
                    json={"stem": "d2rl-ruffneckk-a", "text": "我的自定义名"})

        print("\n=== 9. summaries：作者名不进翻译（H3）===")
        orig_tb = api.state.translator.translate_batch
        api.state.translator.translate_batch = \
            lambda texts, **kw: {t: "中:" + t for t in texts}
        try:
            r = client.get("/api/plugins/summaries", params={"scope": "global"}).json()
            sources = r.get("translated_sources", [])
            check("translated_sources 是真实送翻译的原文", isinstance(sources, list)
                  and "b" in sources, str(sources))
            check("translated_sources 里不含作者名 ruffneckk",
                  not any("ruffneckk" in s for s in sources), str(sources))
            check("author_names 带出作者",
                  r.get("author_names", {}).get("d2rl-ruffneckk-b.dll") == "ruffneckk",
                  str(r.get("author_names")))
            check("override 命中直接返回自定义文本、不进翻译",
                  r["summaries"].get("d2rl-ruffneckk-a.dll") == "我的自定义名",
                  str(r["summaries"]))
        finally:
            api.state.translator.translate_batch = orig_tb

        print("\n=== 10. statepacks label 校验与改名入口（H8）===")
        r = client.post("/api/statepacks/create",
                        json={"label": "坏\ufffd名", "scope_keys": ["global"]})
        check("建档坏 label → 400 且带可读原因",
              r.status_code == 400 and "U+FFFD" in r.json().get("detail", ""),
              r.text[:180])
        # 手动造一个坏名字档案，确认列表标 label_ok=false，且改名后转 true
        try:
            badpack = os.path.join(sp.versions_dir(api.DATA_DIR), "1.2.0-beta\ufffd")
            w(os.path.join(badpack, "manifest.json"), json.dumps(
                {"label": "1.2.0-beta\ufffd", "dir_name": "1.2.0-beta\ufffd",
                 "kind": "state", "totals": {}}, ensure_ascii=False))
            made = os.path.isdir(badpack)
        except OSError:
            made = False
        if made:
            dd = client.get("/api/statepacks").json()
            bb = [p for p in dd["packs"] if p["dir_name"] == "1.2.0-beta\ufffd"]
            check("坏名字档案 label_ok=false 且带 issue",
                  bb and bb[0]["label_ok"] is False and bb[0]["label_issue"], str(bb))
            rr = client.post("/api/statepacks/rename",
                             json={"path": badpack, "label": "1.2.0-beta"})
            check("statepacks/rename 成功",
                  rr.status_code == 200 and rr.json().get("ok") is True, rr.text[:180])
            dd2 = client.get("/api/statepacks").json()
            check("改名后 label_ok 全部为 true",
                  all(p["label_ok"] for p in dd2["packs"]),
                  str([(p["dir_name"], p["label_ok"]) for p in dd2["packs"]]))
            # 守卫：不在 versions 下的路径应 400
            rr2 = client.post("/api/statepacks/rename",
                              json={"path": tmp, "label": "x"})
            check("改名守卫：versions 之外 400", rr2.status_code == 400, rr2.text[:160])
        else:
            check("（跳过）无法在文件系统创建含 U+FFFD 的目录名", True)

        print("\n=== 11. settings.theme 缺省容错（H7 后端部分）===")
        s = client.get("/api/settings").json()
        check("DEFAULT_SETTINGS 带 theme 默认 dark",
              api.DEFAULT_SETTINGS.get("theme") == "dark", str(api.DEFAULT_SETTINGS.get("theme")))
        check("/api/settings 返回 theme", s.get("theme") == "dark", str(s.get("theme")))

    finally:
        api.OPEN_STUB = None
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
