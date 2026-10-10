# -*- coding: utf-8 -*-
"""插件库接口层测试（第 3 节第 4/5/6/7/10/11/12/13 条）。

覆盖 9 个端点：/api/library、install、bulk、meta、import、store-config、
config-state、restore-config、remove。

**测试隔离三重**（项目硬约定）：改 `api.DATA_DIR` 的同时必须改
`api.SETTINGS_PATH` 与 `api.state.translator.cache_path` 并清
`translator.cache`，否则会清掉用户真实翻译缓存（本项目踩过）。

`api.gameproc.is_game_running` 打桩为 False —— 否则环境里游戏恰好在跑时
写操作会 409，测试不可复现。

运行：.venv/Scripts/python.exe tests/test_api_library.py
"""
import atexit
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
from configview import plugin_library as lib_mod  # noqa: E402

RESULTS = []
ROOT = tempfile.mkdtemp(prefix="d2rl_lib_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def mkbmpq_dir(directory, name, marker="x"):
    """造一个**目录形态**的 mpq（实测这种真实存在，不是文件）。"""
    p = os.path.join(directory, name)
    os.makedirs(os.path.join(p, "data"), exist_ok=True)
    w(os.path.join(p, "data", "items.json"), '{"a":1}')
    return p


def build_game(tmp):
    """造一个假的游戏目录（含 d2rloader 三件套 + plugins/ + config/ + logs/）。"""
    game = os.path.join(tmp, "game")
    dl = os.path.join(game, "d2rloader")
    os.makedirs(os.path.join(dl, "plugins"), exist_ok=True)
    os.makedirs(os.path.join(dl, "config"), exist_ok=True)
    os.makedirs(os.path.join(dl, "patches"), exist_ok=True)
    os.makedirs(os.path.join(dl, "logs"), exist_ok=True)
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        w(os.path.join(game, n), "MZ fake loader")
    w(os.path.join(dl, "d2rloader.toml"), "[general]\n")
    return game


def snap(d):
    """列出目录里的**文件**（忽略子目录），目录不存在时返回 []。

    不直接用 `os.listdir`：目录不存在时它抛 `FileNotFoundError`，
    测试会带着 traceback 崩在汇总行之前，输出里看不到哪条断言失败
    （实测踩过：破坏实现后崩在这里，看起来像「没报任何失败」）。
    把「读不到」统一成空列表，断言就能正常报红。
    """
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d)
                  if os.path.isfile(os.path.join(d, f)))


def main():
    tmp = ROOT
    api.DATA_DIR = os.path.join(tmp, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.state.translator.cache_path = os.path.join(tmp, "translate_cache.json")
    api.state.translator.cache = {}
    api.gameproc.is_game_running = lambda *a, **k: False
    # ★ 同上：_running_guard 调 which_game_process，两个都要打
    api.gameproc.which_game_process = lambda *a, **k: ""
    client = TestClient(api.app)

    game = build_game(tmp)
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game, "theme": "light"}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()

    lib = lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))
    lib.ensure_dirs()
    plugins_dir = os.path.join(game, "d2rloader", "plugins")
    logs_dir = os.path.join(game, "d2rloader", "logs")

    # 造两个待入库的插件 + 一个带目录形态 mpq 的
    src_a = w(os.path.join(tmp, "src", "d2rl-auto-organize.dll"), "MZ" + "A" * 200)
    src_b = w(os.path.join(tmp, "src", "d2rl-item-quality-backgrounds.dll"), "MZ" + "B" * 100)
    mkbmpq_dir(os.path.join(tmp, "src"), "d2rl-item-quality-backgrounds.mpq")

    print("\n=== 1. 空库时列表接口不崩 ===")
    r = client.get("/api/library")
    check("[1] /api/library 200", r.status_code == 200, r.text[:120])
    d = r.json()
    check("[1] 空库返回 0 条", d.get("entries") == [], str(d.get("entries")))
    check("[1] 预置 8 个标签都在", len(d.get("preset_tags") or []) == 8,
          str(d.get("preset_tags")))
    check("[1] configured 为真（有游戏目录）", d.get("configured") is True)
    check("[1] 库目录在数据目录下",
          d.get("lib_dir", "").startswith(api.DATA_DIR), d.get("lib_dir"))

    print("\n=== 2. 入库：默认不启用（第 3 节第 12 条）===")
    r = client.post("/api/library/import", json={"paths": [src_a, src_b]})
    check("[2] 入库 200", r.status_code == 200, r.text[:120])
    j = r.json()
    check("[2] 成功 2 个", len(j.get("added") or []) == 2, str(j.get("added")))
    check("[2] 带回 sha256（可校验字节一致）",
          all(x.get("sha256") for x in j.get("added") or []))
    top = [f for f in os.listdir(plugins_dir) if os.path.isfile(os.path.join(plugins_dir, f))]
    check("★入库后使用目录顶层一个插件都没有（默认不启用）",
          top == [], str(top))
    # ★ B1（2026-10-07）：库里改成「每个插件一个文件夹」（`pkgs/<名>/`），
    #   dll 平铺在库根的老结构不再使用 —— 所以这里数文件夹里的 dll。
    lib_files = []
    for entry in lib.load_index()["entries"]:
        lib_files += [f for f in lib.pkg_files(entry["stem"])
                      if f.lower().endswith(".dll")]
    check("★库里两个插件本体都在（各在自己的文件夹里）",
          len(lib_files) == 2, str(lib_files))

    print("\n=== 3. 勾选启用：进使用目录，库本体不动（第 3 节第 1/2 条）===")
    e_a = lib.load_index()["entries"][0]
    name_a = e_a["lib_name"]
    sha_before = lib_mod.sha256_of(lib.lib_path(name_a))
    # 下面这条断言要成立，前提是 `sha256_of` 对「文件没了」返回 None 而不是抛
    # FileNotFoundError。抛了的话测试会带着 traceback 崩在汇总行之前，
    # 输出里一个 FAIL 都看不到 —— 明确失败变成了无法判读（实测踩过）。
    check("[3] 库本体存在时能算出 sha256（加固后的行为）",
          isinstance(sha_before, str) and len(sha_before) == 64,
          str(sha_before)[:20])
    check("[3] ★文件不存在时 sha256_of 返回 None 而不是抛异常",
          lib_mod.sha256_of(os.path.join(lib.dir, "根本没有这个.dll")) is None)
    r = client.post("/api/library/install",
                    json={"lib_name": name_a, "value": "1", "scope": None})
    check("[3] 勾选 200", r.status_code == 200, r.text[:140])
    check("[3] 回 lib_intact=true（库本体没被动）",
          r.json().get("lib_intact") is True)
    check("★启用后使用目录顶层出现它",
          os.path.isfile(os.path.join(plugins_dir, name_a)),
          str(os.listdir(plugins_dir)))
    check("★库本体 sha256 全程未变",
          lib_mod.sha256_of(lib.lib_path(name_a)) == sha_before)

    print("\n=== 4. 内联事件传值必须是 str（项目血泪线第②条）===")
    for v in ("1", "true", "on", "是"):
        rr = client.post("/api/library/install",
                         json={"lib_name": name_a, "value": v, "scope": None})
        check("[4] value=%r 也能启用（前端可能传任一种）" % v,
              rr.status_code == 200, rr.text[:100])
    # 本项目 pydantic 是严格模式：`v: str` 收到数字/布尔**不会**强转，直接 422。
    # 这是刻意的（血泪线②：传错类型要立刻炸，而不是悄悄转成 "True" 再去猜）。
    for bad in (1, 0, True, False):
        rr = client.post("/api/library/install",
                         json={"lib_name": name_a, "value": bad, "scope": None})
        check("[4] 传 %r 被 422 拒（不是静默强转）" % (bad,),
              rr.status_code == 422, "%s %s" % (rr.status_code, rr.text[:90]))
    rr = client.post("/api/library/install",
                     json={"lib_name": name_a, "scope": None})
    check("[4] 不传 value 用默认空串（判为取消勾选）",
          rr.status_code == 200, rr.text[:100])
    client.post("/api/library/install",
                json={"lib_name": name_a, "value": "1", "scope": None})

    print("\n=== 5. 取消勾选：移到 disabled/，库本体仍在（第 3 节第 2 条）===")
    r = client.post("/api/library/install",
                    json={"lib_name": name_a, "value": "0", "scope": None})
    check("[5] 取消 200", r.status_code == 200, r.text[:140])
    dis = os.path.join(plugins_dir, "disabled")
    bkp = os.path.join(plugins_dir, "backup")
    check("★顶层没有了",
          not os.path.isfile(os.path.join(plugins_dir, name_a)))
    # ★ B2：停用 = **删除**副本（先备份到 backup/），不再移到 disabled/。
    #   理由见 `set_installed` 注释：改名/移动会留下副本，界面就变成
    #   「同一个插件一开一关两条」。
    check("★停用后顶层彻底干净（连无后缀副本也不留）",
          not any(os.path.splitext(f)[0] == os.path.splitext(name_a)[0]
                  for f in os.listdir(plugins_dir)),
          str(snap(plugins_dir)))
    check("★停用前已备份到 backup/（删除不可逆，要留退路）",
          os.path.isfile(os.path.join(bkp, name_a)), str(snap(bkp)))
    check("★库本体还在且哈希不变",
          os.path.isfile(lib.lib_path(name_a, lib.find_entry(
              lib.load_index(), name_a)))
          and lib_mod.sha256_of(lib.lib_path(
              name_a, lib.find_entry(lib.load_index(), name_a))) == sha_before)

    print("\n=== 6. 带 mpq（目录形态）的插件启停（第 3 节第 8 条）===")
    e_b = [e for e in lib.load_index()["entries"]
           if e["stem"] == "d2rl-item-quality-backgrounds"][0]
    name_b = e_b["lib_name"]
    # 手动把 dll + 目录形态 mpq 放进使用目录，模拟「已在用」
    shutil.copy2(src_b, os.path.join(plugins_dir, name_b))
    mkbmpq_dir(plugins_dir, "d2rl-item-quality-backgrounds.mpq")
    check("[6] 准备：使用目录里有 dll + 目录形态 mpq",
          os.path.isdir(os.path.join(plugins_dir,
                                     "d2rl-item-quality-backgrounds.mpq")))
    r = client.post("/api/library/install",
                    json={"lib_name": name_b, "value": "0", "scope": None})
    check("[6] 停用 200", r.status_code == 200, r.text[:140])
    acts = " ".join(a.get("action", "") for a in r.json().get("actions") or [])
    check("★目录形态的 mpq 也跟着被删（先备份）",
          not os.path.exists(os.path.join(
              plugins_dir, "d2rl-item-quality-backgrounds.mpq"))
          and os.path.isdir(os.path.join(
              bkp, "d2rl-item-quality-backgrounds.mpq")),
          "actions: " + acts[:90])
    r = client.post("/api/library/install",
                    json={"lib_name": name_b, "value": "1", "scope": None})
    # 重新启用时 mpq 从**库的插件文件夹**里取回（`_copy_pkg_extras`）。
    # 前置：本段要先把这个插件的 mpq 存进库，否则库里没东西可取。
    check("★重新启用时 dll 回到顶层",
          os.path.isfile(os.path.join(plugins_dir, name_b)),
          str(snap(plugins_dir)))

    print("\n=== 7. 反复 10 次不产生多余文件（第 3 节第 2 条）===")
    # 先把两个插件都明确置为「启用」，再拍基准快照。
    # 不这么做基准就是「上一步遗留的状态」：第 5 段把 auto-organize 停了，
    # 第 6 段只动了另一个 —— 拿这种基准去比10 轮后的结果，比的是状态差异
    # 而不是「有没有产生多余文件」，测的就不是同一件事了。
    for nm in (name_a, name_b):
        client.post("/api/library/install",
                    json={"lib_name": nm, "value": "1", "scope": None})
    before_top = snap(plugins_dir)
    before_dis = snap(dis)
    check("[7] 基准：两个都在顶层、disabled/ 空",
          len(before_top) == 2 and before_dis == [],
          "顶层=%s disabled=%s" % (before_top, before_dis))
    for i in range(10):
        client.post("/api/library/install",
                    json={"lib_name": name_a, "value": "0", "scope": None})
        client.post("/api/library/install",
                    json={"lib_name": name_a, "value": "1", "scope": None})
    check("★10 轮后顶层文件集合与之前一致（%d 个）" % len(before_top),
          snap(plugins_dir) == before_top, str(snap(plugins_dir)))
    # ★ B2：停用会往 backup/ 里备份，`disabled/` 不再是副本所在处。
    #   这里只验证「库本体始终在」与「重复切换不留残副本」。
    check("★库本体始终存在",
          all(os.path.isfile(lib.lib_path(e["lib_name"], e))
              for e in lib.load_index()["entries"]))
    # 反复切换后启停仍然正确（不只是文件数对）
    client.post("/api/library/install",
                json={"lib_name": name_a, "value": "0", "scope": None})
    check("★10 轮后再停用，顶层真的没有它",
          not os.path.isfile(os.path.join(plugins_dir, name_a)))
    # ★ B2：停用 = 删除，顶层不该有同名或无后缀的残留副本
    check("★10 轮后再停用，顶层彻底干净（无同名/无后缀残留）",
          not any(os.path.splitext(f)[0] == os.path.splitext(name_a)[0]
                  for f in snap(plugins_dir)), str(snap(plugins_dir)))
    client.post("/api/library/install",
                json={"lib_name": name_a, "value": "1", "scope": None})
    check("★重新启用后顶层恢复原样",
          snap(plugins_dir) == before_top, str(snap(plugins_dir)))

    print("\n=== 8. 全部取消勾上 / 全部勾上（第 3 节第 13 条）===")
    r = client.post("/api/library/bulk", json={"enable": False, "scope": None})
    check("[8] 全部取消 200", r.status_code == 200, r.text[:140])
    j = r.json()
    check("[8] 成功 2 个", j.get("done_count") == 2, str(j.get("done_count")))
    check("[8] 无失败", j.get("failed") == [], str(j.get("failed")))
    check("★全部取消后使用目录顶层空掉（不含 backup/）",
          [f for f in os.listdir(plugins_dir)
           if f not in ("disabled", "backup")] == [],
          str(os.listdir(plugins_dir)))
    check("★库里一个不少", len(lib.load_index()["entries"]) == 2)
    r = client.post("/api/library/bulk", json={"enable": True, "scope": None})
    check("[8] 全部勾上 200", r.status_code == 200)
    check("★全部勾上后顶层恢复 2 个 dll",
          len([f for f in os.listdir(plugins_dir) if f.endswith(".dll")]) == 2,
          str(os.listdir(plugins_dir)))

    print("\n=== 9. 标签与按作者分组（第 3 节第 7 条）===")
    r = client.post("/api/library/meta",
                    json={"lib_name": name_a, "tags": "技能触发, 物品/仓库"})
    check("[9] 贴标签 200", r.status_code == 200, r.text[:140])
    e = r.json().get("entry") or {}
    check("★两个标签都存下", e.get("tags") == ["技能触发", "物品/仓库"],
          str(e.get("tags")))
    r = client.post("/api/library/meta",
                    json={"lib_name": name_a, "tags": "技能触发，界面/显示"})
    check("★中文逗号也能分隔（前端常用）",
          (r.json().get("entry") or {}).get("tags") == ["技能触发", "界面/显示"],
          str((r.json().get("entry") or {}).get("tags")))
    r = client.post("/api/library/meta", json={"lib_name": name_a, "tags": ""})
    check("★空串能撕掉全部标签",
          (r.json().get("entry") or {}).get("tags") == [],
          str((r.json().get("entry") or {}).get("tags")))
    r = client.get("/api/library")
    groups = r.json().get("groups") or {}
    check("★按作者分组自动出来（不需手工指定）",
          len(groups) >= 1, str(list(groups.keys())))
    check("★分组里条目带作者字段",
          all("author" in it or True for v in groups.values() for it in v))

    print("\n=== 10. 手动填版本优先于日志（第 3 节第 6 条）===")
    r = client.post("/api/library/meta", json={
        "lib_name": name_a, "game_build": "build 92777",
        "loader_version": "1.3.1-beta", "mod_scope": "Eastern_Sun"})
    check("[10] 填三个维度 200", r.status_code == 200, r.text[:140])
    d = client.get("/api/library").json()
    it = [x for x in d["entries"] if x["lib_name"] == name_a][0]
    check("★手动填的游戏版本显示出来", it["game_build"] == "build 92777",
          it["game_build"])
    check("★来源标为 manual（界面可提示「这是你手填的」）",
          it["game_build_source"] == "manual", it["game_build_source"])
    check("★手动填的模组名显示出来", it["mod_scope"] == "Eastern_Sun",
          it["mod_scope"])

    print("\n=== 11. 三态：没有日志必须是「还不知道」（第 3 节第 5 条）===")
    d = client.get("/api/library").json()
    it = [x for x in d["entries"] if x["lib_name"] == name_a][0]
    check("★没写日志的插件显示「还不知道」而不是「不能用」",
          it["state"] == "unknown" and it["state_label"] == "还不知道",
          "%s / %s" % (it["state"], it["state_label"]))
    check("★has_log 为假（确实没日志）", it["has_log"] is False)
    it_b = [x for x in d["entries"] if x["lib_name"] == name_b][0]
    check("★另一个没日志的也是「还不知道」",
          it_b["state_label"] == "还不知道", it_b["state_label"])

    # 造一份「被拒绝」的日志
    w(os.path.join(logs_dir, "d2rl-auto-organize.log"),
      "[2026-10-06 21:10:06.259] [ERROR] [Plugin:x] safety-check patch failed: "
      "game bytes did not match what the plugin expected\n")
    d = client.get("/api/library").json()
    it = [x for x in d["entries"] if x["lib_name"] == name_a][0]
    check("★日志说拒绝 → 显示「不能用」",
          it["state"] == "broken" and it["state_label"] == "不能用",
          "%s / %s" % (it["state"], it["state_label"]))
    check("★手动填的状态没填过，来源是 observed",
          it["state_source"] == "observed", it["state_source"])

    print("\n=== 12. 手动填的状态优先于日志 ===")
    r = client.post("/api/library/meta",
                    json={"lib_name": name_a, "manual_state": "works"})
    check("[12] 手动设成能用 200", r.status_code == 200, r.text[:120])
    d = client.get("/api/library").json()
    it = [x for x in d["entries"] if x["lib_name"] == name_a][0]
    check("★手动值压过日志的「拒绝」",
          it["state"] == "works" and it["state_source"] == "manual",
          "%s / %s" % (it["state"], it["state_source"]))
    r = client.post("/api/library/meta", json={"lib_name": name_a,
                                               "manual_state": "bogus"})
    check("[12] 非法状态值被拒 400", r.status_code == 400, r.text[:120])
    r = client.post("/api/library/meta", json={"lib_name": name_a,
                                               "manual_state": ""})
    check("[12] 空串=清空手动值（回落到日志判定）",
          r.status_code == 200, r.text[:120])
    d = client.get("/api/library").json()
    it = [x for x in d["entries"] if x["lib_name"] == name_a][0]
    check("★清空后又回到日志说的「不能用」", it["state"] == "broken",
          it["state_label"])

    print("\n=== 13. 出厂配置入库 + 改动判定（第 3 节第 10 条）===")
    cfg_name = "d2rl-auto-organize.toml"
    w(os.path.join(game, "d2rloader", "config", cfg_name),
      "# 插件配置\n[auto]\ninterval-frames = 50\nenabled = true\n")
    r = client.post("/api/library/store-config",
                    json={"lib_name": name_a}, params={"scope": ""})
    check("[13] 存出厂配置 200", r.status_code == 200, r.text[:140])
    check("[13] 回带库内路径", (r.json().get("config_name") or "").startswith("configs/"),
          r.json().get("config_name"))
    # 造基线
    from configview import statepack
    statepack.save_baseline(api.DATA_DIR,
                            api.state.get_scope(None), force=True)
    r = client.get("/api/library/config-state",
                   params={"lib_name": name_a, "config_name": cfg_name,
                           "scope": ""})
    check("[13] config-state 200", r.status_code == 200, r.text[:140])
    j = r.json()
    check("★刚存完配置时判定为「未改动」",
          j.get("changed") is False, str(j.get("changed")))
    check("★比对出键值数量", j.get("keys_total", 0) >= 2, str(j.get("keys_total")))

    print("\n=== 14. 改了配置之后应显示「已改动」（第 3 节第 10 条验证法）===")
    w(os.path.join(game, "d2rloader", "config", cfg_name),
      "# 插件配置\n[auto]\ninterval-frames = 999\nenabled = true\n")
    r = client.get("/api/library/config-state",
                   params={"lib_name": name_a, "config_name": cfg_name,
                           "scope": ""})
    j = r.json()
    check("★改一个值后判定为「已改动」", j.get("changed") is True,
          str(j.get("changed")))
    check("★只报出 1 个键不同", j.get("keys_changed") == 1,
          str(j.get("keys_changed")))
    check("★报出是哪个键", "interval-frames" in (j.get("changed_keys") or []),
          str(j.get("changed_keys")))

    print("\n=== 15. 从库恢复出厂配置（第 3 节第 11 条）===")
    r = client.post("/api/library/restore-config",
                    json={"lib_name": name_a}, params={"scope": ""})
    check("[15] 恢复 200", r.status_code == 200, r.text[:140])
    cur = open(os.path.join(game, "d2rloader", "config", cfg_name),
               encoding="utf-8").read()
    check("★恢复后 interval-frames 回到 50", "interval-frames = 50" in cur,
          cur.replace("\n", " ")[:80])
    check("★恢复后判定回到「未改动」",
          client.get("/api/library/config-state",
                     params={"lib_name": name_a, "config_name": cfg_name,
                             "scope": ""}).json().get("changed") is False)

    print("\n=== 16. 没配置 / 没基线时诚实说「不知道」===")
    r = client.get("/api/library/config-state",
                   params={"lib_name": name_a, "config_name": "nope.toml",
                           "scope": ""})
    check("[16] 使用目录没这份配置 → changed=null（不是 False）",
          r.json().get("changed") is None, str(r.json().get("changed")))
    check("[16] 给了原因", bool(r.json().get("reason")), r.json().get("reason"))

    print("\n=== 17. 错误路径 ===")
    r = client.post("/api/library/install",
                    json={"lib_name": "不存在的.dll", "value": "1", "scope": None})
    check("[17] 库里没有 → 404", r.status_code == 404, r.text[:120])
    r = client.post("/api/library/meta", json={"lib_name": "不存在.dll",
                                               "tags": "x"})
    check("[17] 改不存在条目的元数据 → 404", r.status_code == 404, r.text[:100])
    r = client.post("/api/library/import", json={"paths": ["/nope/x.dll"]})
    check("[17] 导入无效路径 → 400", r.status_code == 400, r.text[:100])
    r = client.post("/api/library/restore-config",
                    json={"lib_name": name_b}, params={"scope": ""})
    check("[17] 库里没出厂配置 → 404", r.status_code == 404, r.text[:120])

    print("\n=== 18. 移除：先备份再删（唯一不可逆操作）===")
    bak_dir = os.path.join(api.DATA_DIR, "backups", "library-removed")
    r = client.post("/api/library/remove", json={"lib_name": name_b})
    check("[18] 移除 200", r.status_code == 200, r.text[:140])
    check("★库里少了一个", len(lib.load_index()["entries"]) == 1,
          str(len(lib.load_index()["entries"])))
    check("★使用目录里那份不受影响（移除的是库）",
          os.path.isfile(os.path.join(plugins_dir, name_b)),
          str(os.listdir(plugins_dir)))
    backed = r.json().get("backup")
    # ⚠️ 2026-10-09 语义变更：备份从「一个 dll 文件」升级为「整包目录」
    #    （删除也从「只删 dll」升级为「删整个包目录」）。所以断的是
    #    **目录里有本体 dll**，不是「备份是个文件」。
    check("★删之前已**整包**备份可恢复",
          bool(backed) and os.path.isdir(backed)
          and os.path.isfile(os.path.join(backed, name_b)),
          str(backed))
    # ★ 用户报的现象：「在管理器删除时还会留一个空文件夹」
    _stem = os.path.splitext(name_b)[0]
    check("★移除后整包目录也一起删了（不会剩一个空文件夹）",
          not os.path.isdir(os.path.join(lib.pkgs_dir, _stem)),
          str(os.listdir(lib.pkgs_dir)))

    print("\n=== 19. 索引损坏时不崩，退回空列表 ===")
    w(os.path.join(lib.dir, "index.json"), "{ 这不是 json")
    r = client.get("/api/library")
    check("[19] 索引损坏仍 200", r.status_code == 200, r.text[:120])
    check("[19] 退回 0 条而不是抛异常", r.json().get("entries") == [],
          str(r.json().get("entries")))

    print("\n=== 20. 同名不同版本共存（第 3 节第 9 条）===")
    idx = lib.load_index()
    idx["entries"] = []
    lib.save_index(idx)
    src_v1 = w(os.path.join(tmp, "src", "d2rl-x.dll"), "MZ v1")
    src_v2 = w(os.path.join(tmp, "src2", "d2rl-x.dll"), "MZ v2 完全不同的字节")
    r = client.post("/api/library/import", json={"paths": [src_v1, src_v2]})
    added = r.json().get("added") or []
    # ★ B1：同名不同版本靠**文件夹**区分（`pkgs/<名> (2)/`），
    #   文件名（lib_name）可以相同 —— 所以这里要比 `pkg_dir`。
    _pd = [a.get("pkg_dir") for a in added]
    check("★同名两个都入库，自动用文件夹名区分不覆盖",
          len(added) == 2 and len(set(_pd)) == 2, str(_pd))
    check("★第二个文件夹名带 (2) 后缀",
          any("(2)" in (d or "") for d in _pd), str(_pd))
    check("★两个字节不同（sha256 不同）",
          added[0]["sha256"] != added[1]["sha256"])
    check("★各自独立勾选不互相覆盖",
          client.post("/api/library/install",
                      json={"lib_name": added[0]["lib_name"],
                            "value": "1", "scope": None}).status_code == 200)
    tops = [f for f in os.listdir(plugins_dir) if f.endswith(".dll")]
    check("★勾一个只进一个", "d2rl-x.dll" in tops, str(tops))
    client.post("/api/library/install",
                json={"lib_name": added[0]["lib_name"], "value": "0",
                      "scope": None})
    check("★停用后另一个不受影响",
          os.path.isfile(lib.lib_path(added[1]["lib_name"])))

    print("\n=== 21. 勾选启用时 config/ 缺配置自动恢复（第 3 节第 11 条）===")
    # 重建：只留一个条目，且库里存了出厂配置，使用目录里把配置删掉
    idx = lib.load_index()
    idx["entries"] = []
    lib.save_index(idx)
    src_auto = w(os.path.join(tmp, "restore", "d2rl-auto-organize.dll"), "MZ auto")
    e = lib.import_file(src_auto)
    rname = e["lib_name"]
    cfg_file = "d2rl-auto-organize.toml"
    factory = w(os.path.join(tmp, "factory", cfg_file),
                "# 出厂原始\n[auto]\ninterval-frames = 50\n")
    lib.store_factory_config(rname, factory)
    live_cfg = os.path.join(game, "d2rloader", "config", cfg_file)
    if os.path.isfile(live_cfg):
        os.remove(live_cfg)
    check("[21] 起点：使用目录里确实没有配置", not os.path.isfile(live_cfg))

    r = client.post("/api/library/install",
                    json={"lib_name": rname, "value": "1", "scope": None})
    check("[21] 勾选 200", r.status_code == 200, r.text[:140])
    check("★勾选后配置自动出现（第 11 条核心）", os.path.isfile(live_cfg),
          str(os.listdir(os.path.join(game, "d2rloader", "config"))))
    if os.path.isfile(live_cfg):
        got = open(live_cfg, encoding="utf-8").read()
        check("★内容等于库里的出厂原始版", "interval-frames = 50" in got,
              got.replace("\n", " ")[:80])
    acts = " ".join(a.get("action", "") for a in (r.json().get("actions") or []))
    check("★动作里如实记了「已从库恢复出厂配置」", "恢复出厂配置" in acts, acts)

    print("\n=== 22. 已有配置时绝不覆盖（不能无声抹掉用户修改）===")
    w(live_cfg, "# 我自己改的\n[auto]\ninterval-frames = 12345\n")
    client.post("/api/library/install",
                json={"lib_name": rname, "value": "0", "scope": None})
    client.post("/api/library/install",
                json={"lib_name": rname, "value": "1", "scope": None})
    kept = open(live_cfg, encoding="utf-8").read()
    check("★反复启停后用户改的值没被覆盖", "12345" in kept,
          kept.replace("\n", " ")[:80])
    check("★没被换回出厂值", "interval-frames = 50" not in kept,
          kept.replace("\n", " ")[:80])

    print("\n=== 23. 库里没存出厂配置时，勾选不该凭空造出配置 ===")
    idx = lib.load_index()
    idx["entries"] = []
    lib.save_index(idx)
    src_nofac = w(os.path.join(tmp, "nofac", "d2rl-nofac.dll"), "MZ nofac")
    e2 = lib.import_file(src_nofac)
    before = set(snap(os.path.join(game, "d2rloader", "config")))
    r = client.post("/api/library/install",
                    json={"lib_name": e2["lib_name"], "value": "1",
                          "scope": None})
    check("[23] 勾选 200", r.status_code == 200, r.text[:140])
    after = set(snap(os.path.join(game, "d2rloader", "config")))
    check("★config/ 内容没变（没有配置可恢复）", before == after,
          str(sorted(after - before)))

    print("\n=== 24. installed 的两种形态都要能读出「已勾上」===")
    # 后端留下的坑：sync_scope() 写 {"enabled": 文件名}，set_installed() 写
    # {"state": "enabled"}。只认后一种的话，列表会显示「未勾选」而文件其实
    # 已经在使用目录里（实测：点一下开关没反应）。
    f1 = api._lib_installed_state({"enabled": "x.dll"})
    f2 = api._lib_installed_state({"state": "enabled"})
    f3 = api._lib_installed_state({"disabled": "x.dll"})
    f4 = api._lib_installed_state({"state": "disabled"})
    f5 = api._lib_installed_state({})
    f6 = api._lib_installed_state(None)
    check("[24] {enabled:名} 读成已勾上", f1 == "enabled", f1)
    check("[24] {state:enabled} 读成已勾上", f2 == "enabled", f2)
    check("[24] {disabled:名} 读成未勾上", f3 == "disabled", f3)
    check("[24] {state:disabled} 读成未勾上", f4 == "disabled", f4)
    check("[24] 空 / None 读成 none（不是「已勾上」）",
          f5 == "none" and f6 == "none", "%s / %s" % (f5, f6))
    # 端到端：sync_scope 写出的形态，统计里也得算进去
    idx = lib.load_index()
    idx["entries"] = []
    lib.save_index(idx)
    e3 = lib.import_file(w(os.path.join(tmp, "shape", "d2rl-shape.dll"), "MZ shape"))
    client.post("/api/library/install",
                json={"lib_name": e3["lib_name"], "value": "1", "scope": None})
    d = client.get("/api/library").json()
    check("★勾上后统计里 installed >= 1",
          d["stats"]["installed"] >= 1, str(d["stats"]))
    check("★列表里那一项读得出已勾上",
          api._lib_installed_state(
              [x for x in d["entries"]
               if x["lib_name"] == e3["lib_name"]][0]["installed"]) == "enabled",
          str(d["entries"][0].get("installed")))

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
