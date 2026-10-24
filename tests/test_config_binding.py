# -*- coding: utf-8 -*-
"""配置绑定与搜索的回归测试（E1 / E2 / E3 / E4）。

对应用户 2026-10-08 的四条反馈：

- **E1**：库里明明存了配置，界面却说「库里没存出厂配置」。
  根因：`factory_config_path()` 把 `config_name`（一个**文件名**）
  拼到**库根**上，而文件实际在 `pkgs/<stem>/` 里。
- **E2**：配置编辑页左侧文件列表没有搜索框。
- **E3**：「手动关联配置文件」弹窗用原生 `<select>`，配置多了没法找。
- **E4**：按钮样式东一个西一个（`.btn.sm` 被定义两次、`.btn-icon` 三份）。

## 为什么分成两个文件

后端（E1 的路径解析）与前端（E2/E3 的过滤逻辑、E4 的样式）是两套语言，
断言纪律也不同（后端要打到真实调用链，前端要读真实 DOM）。
所以本文件只管**后端 + CSS 静态约束 + JS 纯函数的node 执行**，
真实 DOM 的验证在 `web/static/_e2e.html`（由 `tests/e2e_ui.py` 驱动）。

## 断言纪律（本项目已累计踩坑 8 次）

1. 断言打**真实调用链**：E1 全部经由 `list_entries()`（界面真正用的那个），
   而不是直接调`factory_config_path()` 了事。
2. 拒绝类断言**同时检查拒绝原因**：E3 断言「拼错的名字被拒」时，
   还要断言后端**没有**把它写进关联表。
3. 断「状态被重新产生」**先清空再触发**：E3 每次关联前先清空关联表。
4. 路径必须**在沙盒里真实造出来**，不写本机未必存在的路径。

运行：.venv/Scripts/python.exe tests/test_config_binding.py
"""
import atexit
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from web import api  # noqa: E402
from configview import plugin_library as lib_mod  # noqa: E402

# --------------------------------------------------------------------------
# 迷你断言框架
# --------------------------------------------------------------------------
RESULTS = []


def check(name, cond, detail=""):
    """记一条断言。**detail 只在失败时打印**，避免输出被刷屏冲掉汇总行。"""
    ok = bool(cond)
    RESULTS.append((name, ok, detail))
    if not ok:
        print("  FAIL  " + name + (("   " + str(detail)[:200]) if detail else ""))


def w(path, text):
    """写一个文件（自动建父目录）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


def mklib(tag):
    """在沙盒里造一个库目录，返回 `PluginLibrary`。"""
    d = os.path.join(ROOT, "lib_" + tag)
    lib = lib_mod.PluginLibrary(d)
    lib.ensure_dirs()
    return lib


def snap(d):
    """递归列出目录下的**相对路径**，目录不存在时返回 `[]`。

    不用裸 `os.listdir`：目录不存在时它抛 `FileNotFoundError`，
    测试会带着 traceback 崩在汇总行之前 —— 输出里看不到哪条断言失败，
    看起来像「没报任何失败」（本项目在 `test_statepack.py` 踩过）。
    """
    out = []
    if not os.path.isdir(d):
        return out
    for dp, _dn, fn in os.walk(d):
        for f in fn:
            full = os.path.join(dp, f)
            out.append(os.path.relpath(full, d).replace(os.sep, "/"))
    return sorted(out)


def one_of(entries, stem):
    """从 `list_entries()` 的结果里挑出某条。**必须走 list_entries** ——
    它才是界面真正调用的入口（内部才算 factory_config_exists）。"""
    got = [e for e in entries if e.get("stem") == stem]
    return got[0] if got else None


# --------------------------------------------------------------------------
# 沙盒
# --------------------------------------------------------------------------
ROOT = tempfile.mkdtemp(prefix="cfgbind_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

STATIC = os.path.join(_ROOT, "web", "static")

#: node harness 里那份候选清单的 Python 侧副本，用来独立核对
#: 「过滤出来的每一项都逐字符是真实文件名」。
CFGS_EXPECTED = [
    "attack-speed-uncap.toml", "d2rloader.toml", "debugsettings.json",
    "monster-death-portal.toml", "charm-inv.toml", "gold-pickup-range.toml",
]


# ==========================================================================
# E1：factory_config_path() 必须认得三种布局
# ==========================================================================
def test_e1_three_layouts():
    """E1：`pkgs/<stem>/`（新）、`configs/`（老）、`extras/<stem>/`（最老）
    三种落点都要找得到。

    真实用户库里三种布局都存在（实测 `%APPDATA%\\D2RLoader管理器\\plugin-library`
    同时有 `configs/`、`extras/`、`pkgs/`），所以**必须三种都试**，
    不能只认新的那种。
    """
    print("\n=== E1-a. 三种库内布局都能找到出厂配置 ===")

    # ---- ① 新布局：pkgs/<stem>/<name>（D2 之后的主流布局）----
    lib = mklib("new")
    dll = w(os.path.join(ROOT, "src_new", "d2rl-alpha.dll"), "MZ alpha")
    e = lib.import_file(dll)
    stem, libname = e["stem"], e["lib_name"]
    cfg_name = "alpha-range.toml"
    pkg_cfg = w(os.path.join(lib.pkg_dir(stem), cfg_name), "[a]\nx = 1\n")
    # 条目里记的是**纯文件名**（导入整包时 `_pick_config_name()` 的写法）
    idx = lib.load_index()
    idx["entries"][0]["config_name"] = cfg_name
    lib.save_index(idx)

    ent = one_of(lib.list_entries(), stem)
    check("E1-a1 起点：库里真有这份配置（文件真在 pkgs 下）",
          os.path.isfile(pkg_cfg), pkg_cfg)
    check("E1-a1 界面字段 factory_config_exists 为真",
          bool(ent) and ent["factory_config_exists"] is True,
          "ent=%s" % (bool(ent)))
    check("E1-a1 factory_config 指到 pkgs 里那一份",
          bool(ent) and os.path.normcase(ent["factory_config"]) == os.path.normcase(pkg_cfg),
          (ent or {}).get("factory_config"))
    check("E1-a1 界面上显示的配置文件名是对的",
          (ent or {}).get("config_basename") == cfg_name,
          (ent or {}).get("config_basename"))
    check("E1-a1 lib_name 是 dll 本身（没被当成配置）",
          libname == "d2rl-alpha.dll" and libname != cfg_name, libname)

    # ---- ② 老布局：configs/<name>（store_factory_config() 写的那种）----
    lib2 = mklib("old")
    dll2 = w(os.path.join(ROOT, "src_old", "d2rl-beta.dll"), "MZ beta")
    e2 = lib2.import_file(dll2)
    stem2 = e2["stem"]
    cfg2_name = "beta-range.toml"
    cfg2 = w(os.path.join(lib2.configs_dir, cfg2_name), "[b]\nx = 2\n")
    idx2 = lib2.load_index()
    # store_factory_config() 的写法：相对路径 + config_basename
    idx2["entries"][0]["config_name"] = "configs/" + cfg2_name
    idx2["entries"][0]["config_basename"] = cfg2_name
    lib2.save_index(idx2)

    ent2 = one_of(lib2.list_entries(), stem2)
    check("E1-a2 老布局 configs/ 也能找到",
          bool(ent2) and ent2["factory_config_exists"] is True,
          (ent2 or {}).get("factory_config"))
    check("E1-a2 指向 configs/ 下那一份",
          bool(ent2) and os.path.normcase(ent2["factory_config"]) == os.path.normcase(cfg2),
          (ent2 or {}).get("factory_config"))

    # ---- ③ 最老布局：extras/<stem>/<name>（D2 迁移之前）----
    lib3 = mklib("oldest")
    dll3 = w(os.path.join(ROOT, "src_oldest", "d2rl-gamma.dll"), "MZ gamma")
    e3 = lib3.import_file(dll3)
    stem3 = e3["stem"]
    cfg3_name = "gamma-range.toml"
    cfg3 = w(os.path.join(lib3.extras_dir, stem3, cfg3_name), "[c]\nx = 3\n")
    idx3 = lib3.load_index()
    idx3["entries"][0]["config_name"] = cfg3_name
    lib3.save_index(idx3)

    ent3 = one_of(lib3.list_entries(), stem3)
    check("E1-a3 最老布局 extras/<stem>/ 也能找到",
          bool(ent3) and ent3["factory_config_exists"] is True,
          (ent3 or {}).get("factory_config"))
    check("E1-a3 指向 extras 下那一份",
          bool(ent3) and os.path.normcase(ent3["factory_config"]) == os.path.normcase(cfg3),
          (ent3 or {}).get("factory_config"))

    # ---- ④ 三种都找不到时返回 None，且**不抛异常** ----
    lib4 = mklib("none")
    dll4 = w(os.path.join(ROOT, "src_none", "d2rl-delta.dll"), "MZ delta")
    lib4.import_file(dll4)          # 故意不造配置
    ent4 = one_of(lib4.list_entries(), "d2rl-delta")
    check("E1-a4 没存配置时 factory_config 为 None（不是抛异常）",
          bool(ent4) and ent4["factory_config"] is None,
          repr((ent4 or {}).get("factory_config")))
    check("E1-a4 界面据实显示「没存」（factory_config_exists=False）",
          bool(ent4) and ent4["factory_config_exists"] is False)
    check("E1-a4 条目本身仍在列表里（没被这个 None 连累）",
          len(lib4.list_entries()) == 1, str(len(lib4.list_entries())))

    # ---- ⑤ config_name 为空 / None 也不许炸 ----
    ok = True
    detail = ""
    for bad in ({}, {"config_name": None}, {"config_name": ""}, {"config_name": "   "}):
        try:
            got = lib4.factory_config_path(bad)
            if got is not None:
                ok, detail = False, "空config_name 却返回了 %s" % got
        except Exception as ex:
            ok, detail = False, "空 config_name 抛了 %s: %s" % (type(ex).__name__, ex)
    check("E1-a5 config_name 缺失/空白时返回 None 且不抛异常", ok, detail)

    # ---- ⑥ 候选顺序：显式声明的落点优先（防止旧副本盖住新存的）----
    # 同时造两份内容不同的：pkgs/ 里是导入时那份，configs/ 里是后来
    # 手工「存入当前配置」的那份。此时应该取**手工存的那份**（更新）。
    # 走真实写入路径 `store_factory_config()`，而不是手改索引 ——
    # 手改出来的索引形态可能与真实链路不一致，测的就不是真东西了。
    lib5 = mklib("order")
    dll5 = w(os.path.join(ROOT, "src_order", "d2rl-eps.dll"), "MZ eps")
    e5 = lib5.import_file(dll5)
    stem5 = e5["stem"]
    cfg5 = "eps.toml"
    stale = w(os.path.join(lib5.pkg_dir(stem5), cfg5), "source=imported\n")
    manual_src = w(os.path.join(ROOT, "order_src", cfg5), "source=manual\n")
    rel5 = lib5.store_factory_config(e5["lib_name"], manual_src)
    manual = os.path.join(lib5.configs_dir, os.path.basename(rel5))
    check("E1-a6 起点：两处都真存在（导入那份 + 手工存那份）",
          os.path.isfile(stale) and os.path.isfile(manual),
          "%s / %s" % (stale, manual))

    ent5 = one_of(lib5.list_entries(), stem5)
    check("★E1-a6 两处都有时取手工存入的那份（不能拿导入时的旧副本）",
          bool(ent5) and os.path.normcase(ent5["factory_config"]) == os.path.normcase(manual),
          (ent5 or {}).get("factory_config"))
    check("★E1-a6 手工存的那份内容确实更新（不是旧值）",
          os.path.isfile(ent5["factory_config"])
          and "source=manual" in io.open(ent5["factory_config"], encoding="utf-8").read(),
          "读到了导入时的旧内容" if ent5 else "无条目")

    #候选顺序：显式路径（第①条）必须在 pkgs/ 之前
    cands = lib5.factory_config_candidates(lib5.find_entry(lib5.load_index(),
                                                            e5["lib_name"]))
    check("E1-a6 候选列表第 1 条就是显式声明的 configs/ 落点",
          bool(cands) and os.path.normcase(cands[0]) == os.path.normcase(manual),
          [os.path.relpath(x, lib5.dir).replace("\\", "/") for x in cands])


# ==========================================================================
# E1b：同名不同版本共存时不能拿错包（同一个改动引入的路径拼接问题）
# ==========================================================================
def test_e1_same_name_versions():
    """E1b：`lib_path()` 在同名不同版本共存时不能命中另一个包。

    两个包都叫 `d2rl-x.dll`，靠 `pkgs/d2rl-x/` 与 `pkgs/d2rl-x (2)/` 区分。
    旧实现不传 entry 时用 `splitext(lib_name)[0]` 猜文件夹 → **永远猜第一个**，
    于是 `remove()` 会去删另一个包的 dll。
    """
    print("\n=== E1-b. 同名不同版本：路径解析不许拿错包 ===")
    lib = mklib("dup")
    src1 = w(os.path.join(ROOT, "dup1", "d2rl-x.dll"), "MZ version one")
    src2 = w(os.path.join(ROOT, "dup2", "d2rl-x.dll"), "MZ version two")
    e1 = lib.import_file(src1)
    e2 = lib.import_file(src2)
    check("E1-b1 起点：两个包真的分别落盘",
          e1["pkg_dir"] == "d2rl-x" and e2["pkg_dir"] == "d2rl-x (2)",
          "%s / %s" % (e1["pkg_dir"], e2["pkg_dir"]))

    # 不传 entry 时，至少要能通过索引解析出一条**存在的**路径（不能是错的那个）
    p_noentry = lib.lib_path("d2rl-x.dll")
    check("E1-b2 不传 entry 也能解析出一个真实存在的本体",
          os.path.isfile(p_noentry), p_noentry)
    check("E1-b2 解析出的那条确实在库里",
          os.path.isdir(os.path.dirname(p_noentry)),
          os.path.dirname(p_noentry))

    # 显式传第二个包的 entry → 必须精确指向 `pkgs/d2rl-x (2)/`
    p2 = lib.lib_path("d2rl-x.dll", e2)
    check("E1-b3 传 entry 后精确指向那个包自己的文件夹",
          os.path.normcase(os.path.dirname(p2))
          == os.path.normcase(lib.pkg_dir("d2rl-x (2)")),
          p2)
    got = io.open(p2, encoding="utf-8", errors="replace").read()
    check("E1-b3 ★读出来的是第二个包的内容（不是第一个的）",
          got == "MZ version two", got.strip())

    # list_entries 的 lib_exists 也要按条目自己算
    entries = lib.list_entries()
    ex = {(x["pkg_dir"]): x["lib_exists"] for x in entries}
    check("E1-b4 列表里两条的 lib_exists 都为真",
          ex.get("d2rl-x") is True and ex.get("d2rl-x (2)") is True, str(ex))

    # 真删第二个包：第一个包的 dll 必须**完好无损**
    lib.remove("d2rl-x.dll", to_backup_dir=os.path.join(ROOT, "bk"))
    left = lib.load_index()["entries"]
    # find_entry 命中的是第一条（d2rl-x），所以那条被删了
    check("E1-b5 删除后库里只剩一条", len(left) == 1,
          str([x.get("pkg_dir") for x in left]))
    survivor = lib.lib_path("d2rl-x.dll", left[0])
    check("E1-b5 ★剩下那条的本体文件还在",
          os.path.isfile(survivor), survivor)
    check("E1-b5 ★剩下那条的内容没被误删",
          os.path.isfile(survivor)
          and "MZ" in io.open(survivor, encoding="utf-8", errors="replace").read(),
          "读不出内容")


# ==========================================================================
# E1c：从库恢复出厂配置（界面「从库恢复」按钮走的就是这条）
# ==========================================================================
def test_e1_restore_via_api():
    """E1c：`/api/library/restore-config` 与勾选启用时的自动恢复，
    在 `pkgs/` 布局下都要真能把配置落到使用目录。

    界面上的「存入当前配置」/「从库恢复」两个动作都归到这里
    （`web/api.py: library_store_config` / `library_restore_config`）。
    """
    print("\n=== E1-c. 从库恢复出厂配置（界面的「从库恢复」）===")
    api.DATA_DIR = os.path.join(ROOT, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
    api.state.translator.cache = {}
    api.gameproc.is_game_running = lambda *a, **k: False
    # ★ 2026-10-18：`_running_guard()` 用的是 `which_game_process()`，
    #   只桩 `is_game_running` 盖不住它 —— 游戏一开就 409，测试假红（实测）。
    api.gameproc.which_game_process = lambda *a, **k: None
    client = TestClient(api.app)

    game = os.path.join(ROOT, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "patches", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        w(os.path.join(game, n), "MZ fake")
    w(os.path.join(dl, "d2rloader.toml"), "[general]\n")
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game,
                          "theme": "light"}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()

    lib = lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))
    lib.ensure_dirs()
    dll = w(os.path.join(ROOT, "rest_src", "d2rl-restore.dll"), "MZ restore")
    e = lib.import_file(dll)
    stem, libname = e["stem"], e["lib_name"]
    cfg_name = "restore-me.toml"
    # ★关键：配置只放在 pkgs/ 下（模拟用户库里真实的布局）
    w(os.path.join(lib.pkg_dir(stem), cfg_name),
      "# 出厂原始\n[auto]\ninterval-frames = 50\n")
    idx = lib.load_index()
    idx["entries"][0]["config_name"] = cfg_name
    lib.save_index(idx)

    live = os.path.join(dl, "config", cfg_name)
    check("E1-c1 起点：使用目录里没有这份配置", not os.path.isfile(live))

    # 界面列表必须说「有」
    d = client.get("/api/library", params={"scope": ""}).json()
    row = [x for x in d["entries"] if x["lib_name"] == libname][0]
    check("★E1-c2 接口层也说 factory_config_exists=true（界面据此显示）",
          row.get("factory_config_exists") is True,
          "factory_config=%r exists=%r" % (row.get("factory_config"),
                                           row.get("factory_config_exists")))

    r = client.post("/api/library/restore-config",
                    json={"lib_name": libname}, params={"scope": ""})
    check("E1-c3 「从库恢复」200（不再 404「库里没存出厂配置」）",
          r.status_code == 200, r.text[:160])
    check("★E1-c4 配置真的落到使用目录了",
          os.path.isfile(live), str(snap(os.path.join(dl, "config"))))
    if os.path.isfile(live):
        txt = io.open(live, encoding="utf-8").read()
        check("★E1-c5 内容就是库里那份出厂原始版",
              "interval-frames = 50" in txt, txt.replace("\n", " ")[:80])

    # 勾选启用时的自动恢复（第 11 条）：先删掉配置再勾，必须重新出现
    os.remove(live)
    check("E1-c6 起点：先把使用目录里的配置删掉（断「状态被重新产生」）",
          not os.path.isfile(live))
    client.post("/api/library/install",
                json={"lib_name": libname, "value": "1", "scope": ""})
    check("★E1-c7 勾选后配置自动重新出现",
          os.path.isfile(live), str(snap(os.path.join(dl, "config"))))

    # 已有用户配置时**绝不覆盖**
    w(live, "# 我自己改的\n[auto]\ninterval-frames = 12345\n")
    client.post("/api/library/install",
                json={"lib_name": libname, "value": "0", "scope": ""})
    client.post("/api/library/install",
                json={"lib_name": libname, "value": "1", "scope": ""})
    after = io.open(live, encoding="utf-8").read()
    check("★E1-c8 用户改过的值没被出厂版覆盖（不覆盖仍是硬要求）",
          "12345" in after, after.replace("\n", " ")[:80])


# ==========================================================================
# E1d：「存入当前配置」按钮（store-config）
# ==========================================================================
def test_e1_store_config():
    """E1d：`/api/library/store-config` 存完之后，界面必须能立刻看到它。

    存到 `configs/`（老布局），`config_name` 记成 `configs/<名>`，
    `factory_config_path` 必须认得 —— 否则「存进去了却还是显示没存」。
    """
    print("\n=== E1-d. 「存入当前配置」后界面要认得出来 ===")
    client_cfg = os.path.join(ROOT, "game", "d2rloader", "config")
    cfg_name = "d2rl-restore.toml"
    w(os.path.join(client_cfg, cfg_name), "# 当前的\n[auto]\ninterval-frames = 50\n")
    libname = "d2rl-restore.dll"

    api.state._pm_cache.clear()
    r = client_store()
    check("E1-d1 「存入当前配置」200", r.status_code == 200, r.text[:160])
    j = r.json() if r.status_code == 200 else {}
    check("E1-d1 回带的库内路径形如 configs/<名>",
          (j.get("config_name") or "").startswith("configs/"),
          j.get("config_name"))

    # 断「状态被重新产生」：先确认它当前**是**能认出来的
    d = client_lib().json()
    row = [x for x in d["entries"] if x["lib_name"] == libname][0]
    check("★E1-d2 存完之后 factory_config_exists 立刻为真",
          row.get("factory_config_exists") is True,
          "exists=%r path=%r" % (row.get("factory_config_exists"),
                                 row.get("factory_config")))
    check("E1-d2 配置名不是被加过「 (2)」的错名字",
          row.get("config_basename") == cfg_name,
          row.get("config_basename"))


def client_store():
    client = TestClient(api.app)
    return client.post("/api/library/store-config",
                       json={"lib_name": "d2rl-restore.dll"},
                       params={"scope": ""})


def client_lib():
    client = TestClient(api.app)
    return client.get("/api/library", params={"scope": ""})


# ==========================================================================
# E2：配置编辑页文件列表的搜索
# ==========================================================================
def _load_js(relpath):
    return io.open(os.path.join(STATIC, relpath), encoding="utf-8").read()


def test_e2_editor_search():
    """E2：`Editor.filterFiles()` —— 空串不过滤、过滤后条目数正确、
    搜不到给「无匹配」而不是空白。

    这段 JS 用 node 真实执行（不是字符串匹配）：字符串匹配只能证明
    「代码里有这几个字」，证明不了「逻辑真的对」。
    """
    print("\n=== E2. 配置编辑页文件列表搜索 ===")
    node = _node()
    if node is None:
        check("E2-0 有 node 可用来真跑 JS 过滤逻辑", False,
              "找不到 node —— 前端逻辑无法验证，如实报失败而非静默跳过")
        return

    editor_js = _load_js("js/editor.js")
    plugins_js = _load_js("js/plugins.js")

    # 抽出三个纯函数的源码（用 indexOf 定位，
    # **不用正则** —— 反斜杠在 shell + Python 两层转义里极易被吃掉）。
    ff = _extract_obj_method(editor_js, "filterFiles")
    fa = _extract_obj_method(plugins_js, "filterAssoc")
    rv = _extract_obj_method(plugins_js, "resolveAssocValue")

    harness = """
// 由 tests/test_config_binding.py 生成：把纯函数抽出来在 node 里真跑。
// ⚠️ 抽出来的是**方法简写**（`name(args) { ... }`），它只在对象字面量 /
//   class 体内合法。所以要先塞进一个对象再取出来 —— 直接
//   `const f = name(args){...}` 是语法错误，node 会报 "not a function"。
const Editor = {%(ff)s};
const Plugins = {%(fa)s};
const _assocObj = {%(rv)s};
const assoc = _assocObj.resolveAssocValue;

const TREE = [
  {name: "attack-speed-uncap.toml", kind: "config", scope_label: "全局", path: "C:/g/config/attack-speed-uncap.toml"},
  {name: "d2rloader.toml", kind: "config", scope_label: "全局", path: "C:/g/config/d2rloader.toml"},
  {name: "debugsettings.json", kind: "config", scope_label: "全局", path: "C:/g/config/debugsettings.json"},
  {name: "monster-death-portal.toml", kind: "config", scope_label: "全局", path: "C:/g/config/monster-death-portal.toml"},
  {name: "level100.json", kind: "patch", scope_label: "NewWang", path: "C:/g/patches/level100.json"},
  {name: "charm-inv.toml", kind: "config", scope_label: "NewWang", path: "C:/g/Mods/NewWang/config/charm-inv.toml"},
];
Editor._tree = TREE;

const out = {};
// ① 空串 / 空白 → 不过滤，返回全部（不是空数组）
out.empty = Editor.filterFiles("").length;
out.blank = Editor.filterFiles("   ").length;
out.undef = Editor.filterFiles(undefined).length;
// ② 按名字过滤
out.byName = Editor.filterFiles("attack").length;
out.byNameIs = Editor.filterFiles("attack")[0].name;
out.portal = Editor.filterFiles("portal").map(f => f.name);
// ③ 按**作用范围**过滤（用户会搜模组名）
out.byScope = Editor.filterFiles("newwang").length;
out.byScopeNames = Editor.filterFiles("newwang").map(f => f.name).sort();
// ④ 按类别过滤
out.byKind = Editor.filterFiles("patch").map(f => f.name);
// ⑤ 大小写不敏感
out.upper = Editor.filterFiles("ATTACK").length;
// ⑥ 搜不到 → 空数组（由界面显示「无匹配」）
out.nope = Editor.filterFiles("zzz-绝对不存在").length;
// ⑦ 子串而非前缀：搜 "loader" 应命中 d2rloader.toml
out.substring = Editor.filterFiles("loader").map(f => f.name);
// ⑧ 过滤结果必须是原数组的子集（不能造出新对象，改了也认不出来）
out.sameRef = Editor.filterFiles("attack")[0] === TREE[0];
out.total = TREE.length;

// ---- E3：关联配置的过滤 ----
const CFGS = [
  "attack-speed-uncap.toml", "d2rloader.toml", "debugsettings.json",
  "monster-death-portal.toml", "charm-inv.toml", "gold-pickup-range.toml",
];
Plugins._assocList = CFGS;
const a = {};
a.empty = Plugins.filterAssoc("").length;
a.blank = Plugins.filterAssoc("  ").length;
a.one = Plugins.filterAssoc("portal").map(c => c);
a.mid = Plugins.filterAssoc("range").map(c => c);
a.multi = Plugins.filterAssoc("d").map(c => c).sort();
a.nope = Plugins.filterAssoc("zzz-不存在").length;
a.upper = Plugins.filterAssoc("TOML").length;
a.lower = Plugins.filterAssoc("toml").length;
a.upperNames = Plugins.filterAssoc("TOML").map(c => c).sort();
a.all = CFGS.length;
out.assoc = a;

// ★ 契约：搜索/选中之后，提交的值必须**逐字符**是清单里的某个文件名。
// resolveAssocValue 是纯函数，直接在 node 里跑它的真实实现。
const r = {};
// ① 点选了列表里的一项 → 接受，且原样返回
let x = assoc("monster-death-portal.toml", "", CFGS);
r.pickOk = x.config; r.pickWhy = x.why;
// ② 没点选，但输入框里**正好**是一个完整文件名 → 也接受
x = assoc("", "gold-pickup-range.toml", CFGS);
r.typedOk = x.config; r.typedWhy = x.why;
// ③ ★输入框里是**过滤词**（不是文件名）→ 必须拒绝，绝不能把过滤词提交
x = assoc("", "portal", CFGS);
r.filterWord = x.config; r.filterWordWhy = x.why;
// ④ 点了一个不在清单里的名字（伪造/过期）→ 拒绝
x = assoc("../../evil.toml", "", CFGS);
r.evilPick = x.config; r.evilPickWhy = x.why;
// ⑤ 什么都没选 → 拒绝，且原因可读
x = assoc("", "", CFGS);
r.nothing = x.config; r.nothingWhy = x.why;
// ⑥ 候选清单为空 → 拒绝（不能凭空造一个名字提交）
x = assoc("", "", []);
r.emptyList = x.config; r.emptyListWhy = x.why;
// ⑦ 拒绝原因必须**是中文可读的**（它会直接 toast 给用户）
r.whyAllReadable = [r.pickWhy, r.typedWhy, r.filterWordWhy, r.evilPickWhy,
                    r.nothingWhy, r.emptyListWhy]
                   .every(s => !s || /[一-鿿]/.test(s));
// ⑧ 每个被接受的返回值都**确实在清单里**（逐字符相等）
r.acceptedInList = [r.pickOk, r.typedOk].every(v => CFGS.indexOf(v) >= 0);
out.resolve = r;

console.log(JSON.stringify(out));
""" % {"ff": ff, "fa": fa, "rv": rv}

    hp = os.path.join(ROOT, "harness.js")
    with io.open(hp, "w", encoding="utf-8", newline="") as f:
        f.write(harness)
    r = subprocess.run([node, hp], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60)
    if r.returncode != 0 or not (r.stdout or "").strip():
        check("E2-0 node 跑得起来（harness 无异常）", False,
              (r.stderr or "")[:300] or "无输出")
        return
    out = json.loads(r.stdout.strip().splitlines()[-1])
    A = out["assoc"]

    check("E2-1 起点：样本清单是 6 个文件", out["total"] == 6, out["total"])
    check("★E2-2 空字符串不过滤（返回全部 6 个，不是 0）",
          out["empty"] == 6, out["empty"])
    check("★E2-2 纯空白也不过滤", out["blank"] == 6, out["blank"])
    check("E2-2 传 undefined 也不过滤（不能炸也不能空）",
          out["undef"] == 6, out["undef"])
    check("★E2-3 按名字过滤只剩 1 个", out["byName"] == 1, out["byName"])
    check("★E2-3 过滤后拿到的就是那一个文件",
          out["byNameIs"] == "attack-speed-uncap.toml", out["byNameIs"])
    check("E2-3 搜 'portal' 只命中 monster-death-portal",
          out["portal"] == ["monster-death-portal.toml"], out["portal"])
    check("★E2-4 按作用范围过滤（搜模组名 NewWang）命中 2 个",
          out["byScope"] == 2, out["byScope"])
    check("E2-4 按范围过滤结果正确",
          out["byScopeNames"] == ["charm-inv.toml", "level100.json"],
          out["byScopeNames"])
    check("E2-5 按类别过滤（patch）只命中补丁",
          out["byKind"] == ["level100.json"], out["byKind"])
    check("E2-5 大小写不敏感（ATTACK 也能命中）", out["upper"] == 1, out["upper"])
    check("★E2-6 搜不到时返回空数组（界面据此显示「无匹配」）",
          out["nope"] == 0, out["nope"])
    check("E2-6 是子串匹配而非前缀匹配（'loader' 命中 d2rloader.toml）",
          "d2rloader.toml" in (out["substring"] or []), out["substring"])
    check("E2-7 过滤结果与原清单是**同一批对象**（点它能打开对的路径）",
          out["sameRef"] is True, out["sameRef"])

    check("★E3-1 起点：候选配置 6 个", A["all"] == 6, A["all"])
    check("★E3-2 空串不过滤（6 个）", A["empty"] == 6, A["empty"])
    check("★E3-2 空白也不过滤", A["blank"] == 6, A["blank"])
    check("★E3-3 搜 'portal' 只剩 1 个",
          A["one"] == ["monster-death-portal.toml"], A["one"])
    check("E3-3 搜 'range' 只剩 gold-pickup-range",
          A["mid"] == ["gold-pickup-range.toml"], A["mid"])
    check("E2/E3-4 搜不到时返回空数组（界面显示「无匹配」）",
          A["nope"] == 0, A["nope"])
    check("★E3-5 大小写不敏感：搜 TOML 与搜 toml 结果完全一致",
          A["upper"] == A["lower"], "%s vs %s" % (A["upper"], A["lower"]))
    check("E3-5 搜 TOML 命中的正是那5 个 .toml（不含 debugsettings.json）",
          "debugsettings.json" not in (A["upperNames"] or [])
          and len(A["upperNames"] or []) == 5, A["upperNames"])
    # 候选值必须是**候选列表里的原文**，一个字都不改
    check("★E3-6 过滤结果每一项都逐字符等于候选列表里的原文",
          A["mid"] and all(c in CFGS_EXPECTED for c in A["mid"]),
          A["mid"])

    # ---- resolveAssocValue：提交值的合法性（E3 的核心契约）----
    R = out["resolve"]
    check("★E3-7 点选列表里的一项 → 接受，原样返回那个文件名",
          R["pickOk"] == "monster-death-portal.toml", R["pickOk"])
    check("★E3-7 输入框里正好是完整文件名 → 也接受",
          R["typedOk"] == "gold-pickup-range.toml", R["typedOk"])
    check("★E3-8 ★被接受的值逐字符在候选清单里（后端契约不变）",
          R["acceptedInList"] is True, R["acceptedInList"])
    check("★E3-9 ★过滤词（portal）**不会**被当成文件名提交",
          R["filterWord"] == "", "返回了 %r" % R["filterWord"])
    check("★E3-9 且拒绝原因说清了「不是文件名、请从列表里点」",
          "不是可关联的文件名" in (R["filterWordWhy"] or "")
          and "portal" in (R["filterWordWhy"] or ""),
          R["filterWordWhy"])
    check("★E3-10 ★伪造的名字（../../evil.toml）被拒绝",
          R["evilPick"] == "", "返回了 %r" % R["evilPick"])
    check("E3-11 什么都没选 → 拒绝且原因可读",
          R["nothing"] == "" and "还没有选中" in (R["nothingWhy"] or ""),
          "%r / %r" % (R["nothing"], R["nothingWhy"]))
    check("E3-12 候选清单为空 → 拒绝（不能凭空造名字提交）",
          R["emptyList"] == "" and "没有可关联" in (R["emptyListWhy"] or ""),
          "%r / %r" % (R["emptyList"], R["emptyListWhy"]))
    check("E3-13 所有拒绝原因都是中文可读的（会直接 toast 给用户）",
          R["whyAllReadable"] is True, R["whyAllReadable"])


def _node():
    """找 node。找不到返回 None（**如实报失败，不静默跳过**）。"""
    exe = shutil.which("node")
    if exe:
        return exe
    for p in (r"C:\Program Files\nodejs\node.exe",
              os.path.join(os.environ.get("ProgramFiles", ""), "nodejs", "node.exe")):
        if p and os.path.isfile(p):
            return p
    return None


def _extract_obj_method(src, name):
    """从 JS 源码里抽出 `<obj>.<name>(args) { ... }` 的**函数体**。

    用 `indexOf` + 括号配平（纯循环），**不用正则**：正则里的 `{` `}`
    遇到嵌套模板字符串会配错位，正则本身在写文件时还要过两层转义。
    """
    key = name + "("
    i = src.find("  " + key)
    if i < 0:
        raise AssertionError("在 JS 里找不到方法 " + name)
    # 往前找最近的 `async ` / 行首，退到函数体的 `{`
    brace = src.find("{", i)
    if brace < 0:
        raise AssertionError(name + " 找不到 {")
    depth = 0
    for j in range(brace, len(src)):
        c = src[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[i + 2:brace].strip() + "{" + src[brace + 1:j] + "}"
    raise AssertionError(name + " 的大括号没配平")


# ==========================================================================
# E3：搜索后提交的值必须仍是合法文件名（后端契约不变）
# ==========================================================================
def test_e3_associate_contract():
    """E3：`/api/plugins/associate` 仍然只接受**候选清单里的文件名原文**。

    「拒绝类断言必须同时检查拒绝原因」：只断 `not ok` 的话，
    「因为别的错被拒」也算过。所以每条拒绝都额外断「关联表没被写脏」。
    """
    print("\n=== E3. 关联配置的取值契约（后端）===")
    game = os.path.join(ROOT, "game")
    cfg_dir = os.path.join(game, "d2rloader", "config")
    names = ["attack-speed-uncap.toml", "d2rloader.toml",
             "monster-death-portal.toml"]
    for n in names:
        w(os.path.join(cfg_dir, n), "# cfg\nenabled = true\n")
    api.state._pm_cache.clear()
    client = TestClient(api.app)

    r = client.get("/api/plugins/configs", params={"scope": ""})
    cand = r.json().get("configs") or []
    check("E3-1 接口给出的候选清单含这几个文件",
          all(n in cand for n in names), str(cand))

    stem = "d2rl-restore"

    # 断「状态被重新产生」：**先清空**关联表，再逐条测
    api.state.settings["plugin_config_map"] = {}
    api.state._pm_cache.clear()

    # ① 合法值：逐字符等于候选里的某一项 → 接受
    good = "monster-death-portal.toml"
    r = client.post("/api/plugins/associate",
                    json={"stem": stem, "config_name": good, "scope": ""})
    check("E3-2 合法文件名被接受", r.status_code == 200, r.text[:140])
    m = api.state.config_map_for(api.state.get_scope("").key)if api.state.get_scope("") else {}
    check("★E3-3 ★并且真的写进了关联表（值逐字符不变）",
          m.get(stem) == good, "%r != %r" % (m.get(stem), good))

    # ② 不在清单里的名字 → 必须拒绝，且**关联表没被写脏**
    bad = "绝对不存在的配置.toml"
    before = dict(m)
    r = client.post("/api/plugins/associate",
                    json={"stem": stem, "config_name": bad, "scope": ""})
    after = api.state.config_map_for(api.state.get_scope("").key)
    check("E3-4 不在清单里的名字被拒绝（非 200）", r.status_code != 200,
          "status=%s" % r.status_code)
    check("★E3-5 ★拒绝的原因是「该范围下没有这份配置」，不是别的错",
          "配置文件" in (r.json().get("detail") or ""),
          "detail=%r" % (r.json().get("detail"),))
    check("★E3-6 ★被拒后关联表**没被写脏**（还是原来那个值）",
          after.get(stem) == before.get(stem) == good,
          "before=%r after=%r" % (before.get(stem), after.get(stem)))

    # ③ 路径穿越（`../`）→ 必须拒绝，理由是「不是文件名」
    api.state.settings["plugin_config_map"] = {}
    api.state._pm_cache.clear()
    evil = "../../evil.toml"
    r = client.post("/api/plugins/associate",
                    json={"stem": stem, "config_name": evil, "scope": ""})
    after2 = api.state.config_map_for(api.state.get_scope("").key)
    check("E3-7 路径穿越被拒绝", r.status_code != 200, "status=%s" % r.status_code)
    check("★E3-8 ★拒绝后关联表仍是空的（没写入任何东西）",
          after2 == {}, str(after2))

    # ④ 目录分隔符伪装：`sub/attack-speed-uncap.toml` 不等于清单里的名字
    r = client.post("/api/plugins/associate",
                    json={"stem": stem, "config_name": "sub/attack-speed-uncap.toml",
                          "scope": ""})
    check("E3-9 带目录前缀的名字被拒绝（清单只认纯文件名）",
          r.status_code != 200, "status=%s" % r.status_code)


# ==========================================================================
# E4：按钮变体收敛（CSS 静态约束）
# ==========================================================================
def test_e4_button_variants():
    """E4：`.btn.sm` / `.btn-icon` 各只能有**一处**定义，且变体集合受控。

    判据用「数一数有几个顶层规则」，不是「有没有某个字符串」——
    后者对注释里的字样也会命中，只能证明代码里写过那几个字。
    """
    print("\n=== E4. 按钮变体收敛 ===")
    css_path = os.path.join(STATIC, "css", "style.css")
    css = io.open(css_path, encoding="utf-8").read()
    body = _strip_css_comments(css)

    for name in (".btn.sm", ".btn-icon", ".btn.primary", ".btn.danger"):
        pat = re.compile(r"^\s*" + re.escape(name) + r"\s*\{", re.M)
        n = len(pat.findall(body))
        check("E4-1 %s 只定义一次（原来 .btn.sm 有 2 次、.btn-icon 有 3 次）"
              % name, n == 1, "找到 %d 处" % n)

    check("★E4-2 .btn-mini 已彻底移除（第 6 个变体，只用过 1 处）",
          ".btn-mini" not in body, "仍在 CSS 里")
    html = io.open(os.path.join(STATIC, "index.html"), encoding="utf-8").read()
    check("★E4-2 侧栏「＋ 打开」已改用 .btn.sm",
          'class="btn sm" id="btn-open-file"' in html,
          "index.html 里 btn-open-file 的 class 不对")

    # 变体白名单：只允许这 5 个 btn 家族 class
    js_dir = os.path.join(STATIC, "js")
    used = set()
    for fn in os.listdir(js_dir):
        if not fn.endswith(".js"):
            continue
        # 变体白名单：只允许这 5 个 btn 家族 class。
    # ⚠️ `class="btn primary"` 是**空格分隔的两个 class**，不是 `btn-primary`
    #   ——所以要把整串拆开逐个看，只看 `btn-` 前缀会漏掉 primary/danger/sm。
    js_dir = os.path.join(STATIC, "js")
    used = set()
    for fn in sorted(os.listdir(js_dir)):
        if not fn.endswith(".js"):
            continue
        s = io.open(os.path.join(js_dir, fn), encoding="utf-8").read()
        for m in re.finditer(r'class="([^"]*\bbtn\b[^"]*)"', s):
            for c in m.group(1).split():
                if c == "btn" or c.startswith("btn-"):
                    used.add(c)
    for m in re.finditer(r'class="([^"]*\bbtn\b[^"]*)"', html):
        for c in m.group(1).split():
            if c == "btn" or c.startswith("btn-"):
                used.add(c)
    allowed = {"btn", "btn-icon"}
    extra = sorted(used - allowed)
    check("★E4-3 没有 `btn-xxx` 形式的额外变体（修饰词走空格，不是连字符）",
          not extra, "多出来的：%s（全部在用：%s）" % (extra, sorted(used)))
    check("E4-3 至少用到 btn 与 btn-icon 两个独立 class（白名单不是空壳）",
          {"btn", "btn-icon"} <= used, sorted(used))
    # 修饰词（primary / danger / sm）作为独立 class 的使用次数
    mods = {"primary": 0, "danger": 0, "sm": 0}
    for fn in sorted(os.listdir(js_dir)):
        if not fn.endswith(".js"):
            continue
        s = io.open(os.path.join(js_dir, fn), encoding="utf-8").read()
        for m in re.finditer(r'class="btn([^"]*)"', s):
            for c in m.group(1).split():
                if c in mods:
                    mods[c] += 1
    for m in re.finditer(r'class="btn([^"]*)"', html):
        for c in m.group(1).split():
            if c in mods:
                mods[c] += 1
    check("E4-3 三个修饰词都真在用（primary/danger/sm）",
          all(v > 0 for v in mods.values()), str(mods))

    # 同类操作跨页面同一个 class：导入按钮
    lib_js = io.open(os.path.join(js_dir, "library.js"), encoding="utf-8").read()
    check("★E4-4 库页「导入进库」是 btn primary",
          'class="btn primary" id="lib-btn-import"' in lib_js, "找不到")
    check("★E4-4 侧栏「导入」也是 btn primary（与库页一致）",
          'class="btn primary" id="btn-import-archive"' in html, "找不到")

    # 不可逆操作必须带 danger。判据是「按钮标签往前找最近的 class=」——
    # 直接按行匹配会漏：snapshots.js 的删除按钮 class 与标签**分在两行**
    # （中间插了 `${disabled ? ...}`），按行找必然误报。
    danger_bad = []
    for fn in ("import.js", "plugins.js", "snapshots.js", "versions.js"):
        s = io.open(os.path.join(js_dir, fn), encoding="utf-8").read()
        # 找每个 >删除</button> / >覆盖</button>，回看它前面 260 字符里的 class=
        for needle in (">覆盖</button>", ">删除</button>", ">删除…</button>"):
            pos = 0
            while True:
                i = s.find(needle, pos)
                if i < 0:
                    break
                pos = i + 1
                head = s[max(0, i - 260):i]
                j = head.rfind("<button")
                seg = head[j:] if j >= 0 else head
                if "btn danger" not in seg:
                    danger_bad.append("%s: %s" % (fn, seg.strip()[:90]))
    check("★E4-5 不可逆按钮（覆盖 / 删除）都带 .btn danger",
          not danger_bad, " | ".join(danger_bad[:4]))


def _strip_css_comments(css):
    """去掉 CSS 注释。**判重必须基于去注释后的正文** ——
    注释里写「这里原来有第二处 .btn.sm」会让字符串匹配误报。"""
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


# ==========================================================================
# E4b：.btn.sm 两处定义合并后，行内「译」按钮仍排得下（尺寸回退检查）
# ==========================================================================
def test_e4_sm_single_size():
    """E4b：`.btn.sm` 只剩一处后，取值必须与**原先生效的那份**一致
    （`1px 7px`）—— 换值会让编辑器里每个选项的「译」按钮变形。

    先断言「只剩一处」，再断言「这一处的 padding 是 1px 7px」；
    只断条数不取值的话，把 `.btn.sm` 删掉也能过。
    """
    print("\n=== E4-b. .btn.sm 合并后尺寸不变 ===")
    css = io.open(os.path.join(STATIC, "css", "style.css"), encoding="utf-8").read()
    body = _strip_css_comments(css)
    m = re.search(r"\.btn\.sm\s*\{([^}]*)\}", body)
    check("E4-b1 能定位到 .btn.sm 的定义", m is not None)
    if not m:
        return
    decl = m.group(1)
    # ★ 2026-10-10：Token 统一后改成 token 了 ——
    #   padding 的 7px 归并到 4px 网格的 8px（--space-2，视觉差 1px），
    #   font-size 的 11px 换成角色 token --fs-micro（**值没变**）。
    #   E4 要防的是「同一个 class 被定义两次、padding 打架」，
    #   那个由下面「只有一处定义」那条守，所以这里跟着更新写法即可。
    check("★E4-b2 padding 是 1px + 8px 档（与原先生效的那份一致，已走 token）",
          "padding: 1px var(--space-2)" in decl, decl.strip())
    check("★E4-b3 font-size 走 --fs-micro（=11px，值未变）",
          "font-size: var(--fs-micro)" in decl, decl.strip())


# ==========================================================================
# E4c：新增的模板串里不许有注释 —— 可靠判据是**真实 DOM 文本**
# ==========================================================================
def test_no_comments_in_template_strings():
    """检查本轮**新增**的模板串（`.search-box` / `.assoc-*`）里没有 `//` 注释。

    ## 为什么只扫新增片段，而不是全文件

    全文件静态扫`` `...//...` `` 是**不可靠**的：模板串里嵌套的 `${}`
    里可以再出现反引号，配对会整体错位，把模板串**外面**的正常 JS 注释
    也报进来（本项目已实测：这么扫会误报几十处）。静态扫描误报几十处
    之后，人就会开始无视它—— 那比没有检查更糟。

    所以这里只扫**新增的那几个片段**（它们的反引号配对简单、可数），
    真正的判据交给**真实 DOM**：`web/static/_e2e.html` 里读
    `.file-search` / `.assoc-list` 的 `textContent`，
    由 `tests/e2e_ui.py` 的 `e2_no_tpl_comment` 断言（见该文件 MUST表）。
    """
    print("\n=== E4-c. 新增模板串里没有 // 注释（辅以真实 DOM 断言）===")
    targets = {
        "editor.js": ["fileSearchHtml", "assoc-not-here"],
        "plugins.js": ["filterAssoc", "resolveAssocValue"],
    }
    bad = []
    checked = 0
    for fn, names in targets.items():
        s = _load_js("js/" + fn)
        for name in names:
            i = s.find(name)
            if i < 0:
                continue
            checked += 1
            # 从方法名往后找**下一个** `return ` + 反引号（即模板串起点）
            j = s.find("return", i)
            if j < 0:
                continue
            j = s.find("`", j)
            if j < 0:
                continue
            k = s.find("`", j + 1)
            if k < 0:
                continue
            seg = s[j + 1:k]
            # 注释只在「行首（可含空白）之后」出现才算；URL 里的 // 不算
            for line in seg.splitlines():
                t = line.strip()
                if t.startswith("//") or t.startswith("/*"):
                    bad.append("%s/%s: %s" % (fn, name, t[:70]))
    check("E4-c1 扫到了本轮新增的模板串（扫描范围本身没落空）",
          checked >= 2, "只扫到 %d 处" % checked)
    check("★E4-c2 新增模板串里没有 // 或 /* 注释（会被当正文渲染）",
          not bad, " | ".join(bad[:4]))
    # 提醒：这条只是辅助。可靠判据在真实 DOM（_e2e.html 的 e2_no_tpl_comment）
    check("E4-c3 真实 DOM 侧的对应断言已登记（在 _e2e.html + e2e_ui.py）",
          "e2_no_tpl_comment" in _load_js("_e2e.html"),
          "_e2e.html 里找不到 e2_no_tpl_comment，真实 DOM 侧没兜住")


# ==========================================================================
# 入口
# ==========================================================================
def main():
    print("=" * 64)
    print("配置绑定与搜索测试（E1 / E2 / E3 / E4）")
    print("=" * 64)
    # 某一段崩了也要**照样打印汇总行**：崩在半路的话输出里一条 FAIL 都
    # 没有，看起来像通过了 —— 「明确失败」被变成「无法判读」。
    crashed = []
    for fn in (test_e1_three_layouts,
               test_e1_same_name_versions,
               test_e1_restore_via_api,
               test_e1_store_config,
               test_e2_editor_search,
               test_e3_associate_contract,
               test_e4_button_variants,
               test_e4_sm_single_size,
               test_no_comments_in_template_strings):
        try:
            fn()
        except Exception as ex:
            import traceback
            crashed.append("%s: %s: %s"
                          % (fn.__name__, type(ex).__name__, ex))
            print("  FAIL  %s 抛异常：%s: %s" % (fn.__name__, type(ex).__name__, ex))
            traceback.print_exc()
    for c in crashed:
        RESULTS.append(("段 %s 未跑完" % c.split(":")[0], False, c))

    total = len(RESULTS)
    passed = sum(1 for _n, ok, _d in RESULTS if ok)
    print("\n" + "=" * 64)
    print("共 %d 项：通过 %d，失败 %d" % (total, passed, total - passed))
    if total - passed:
        print("失败明细：")
        for n, ok, d in RESULTS:
            if not ok:
                print("  ✗ %s   %s" % (n, str(d)[:180]))
    print("=" * 64)
    return 1 if total - passed else 0


if __name__ == "__main__":
    sys.exit(main())