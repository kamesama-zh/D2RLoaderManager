# -*- coding: utf-8 -*-
"""作用范围 / 版本联动 / 快照 / 导入 的 API 层测试（G、A、E、B、F 节）。

全部在临时沙盒里跑（假的游戏目录 + 假的数据目录），
**绝不触碰真实的 %APPDATA% 与 H:\\gamess\\D2r3.29777**。

运行：.venv/Scripts/python.exe tests/test_api_scopes.py
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402
from web import api  # noqa: E402
from configview import statepack  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text, newline=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline=newline) as f:
        f.write(text)


def wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def build_game(root):
    """造一个两层结构的游戏目录：全局 + 一个模组（NewWang）。"""
    game = os.path.join(root, "game")
    wb(os.path.join(game, "D2RLoader.exe"), b"MZ fake loader")
    wb(os.path.join(game, "D2RCore.dll"), b"MZ fake core")
    wb(os.path.join(game, "d2rloader.mpq"), b"MPQ fake")

    g = os.path.join(game, "d2rloader")
    w(os.path.join(g, "config", "d2rloader.toml"),
      "# D2RLoader 设置\n[general]\nlanguage = \"zhCN\"\n")
    w(os.path.join(g, "config", "charm-inv.toml"), "# 护身符背包\nenabled = true\n")
    w(os.path.join(g, "config", "BulkSkillPointAllocation.json"),
      '{\n  // Ctrl + click invests up to this many points\n  "enabled": true,\n'
      '  "skillPointsPerCtrlClick": 5\n}\n')
    w(os.path.join(g, "config", "imgui.ini"), "[Window]\npos=0\n")
    w(os.path.join(g, "config", "old.toml.bak"), "stale = true\n")
    wb(os.path.join(g, "plugins", "d2rl-charm-inv.dll"), b"MZ charm")
    wb(os.path.join(g, "plugins", "d2rl-charm-inv.mpq"), b"MPQ charm")
    wb(os.path.join(g, "plugins", "d2rl-mapsense.dl"), b"MZ disabled would be no-dot")
    wb(os.path.join(g, "plugins", "d2rl-mapsense"), b"MZ mapsense-disabled")
    w(os.path.join(g, "patches", "level100.json"), '{"version": 1, "patches": []}\n')
    w(os.path.join(g, "logs", "D2RLoader-2026-10-04.log"),
      "D2RLoader v1.3.1-beta (Release, Release) started.\n")

    m = os.path.join(game, "Mods", "NewWang", "d2rloader")
    w(os.path.join(m, "config", "d2rloader.toml"), "# 模组覆盖\n[general]\nlanguage = \"enUS\"\n")
    w(os.path.join(m, "config", "xinwang-toolbox.toml"), "# 新王工具箱\nenabled = true\n")
    wb(os.path.join(m, "plugins", "d2rl-xinwang-toolbox.dll"), b"MZ toolbox")
    w(os.path.join(m, "metadata.json"), json.dumps(
        {"schemaVersion": 1,
         "metadata": {"name": "NewWang", "modVersion": "0.5.11",
                      "author": "隔壁大王"},
         "d2rloader": {"version": "1.2.0"}}, ensure_ascii=False))

    # 第二个模组：**不声明**所需版本（实测 ESR 就是这种）
    m2 = os.path.join(game, "Mods", "SomeMod", "d2rloader")
    w(os.path.join(m2, "config", "d2rloader.toml"), "# 无声明\n[general]\nlanguage = \"enUS\"\n")
    return game


def build_plugin_zip(path):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Pack-1.0/README.txt", "readme")
        zf.writestr("Pack-1.0/plugins/d2rl-newthing.dll", "MZ newthing")
        zf.writestr("Pack-1.0/config/newthing.toml", "# newthing\nenabled = true\nlevel = 3\n")
        zf.writestr("Pack-1.0/patches/newthing-patch.json", '{"version": 1}\n')
    return path


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_api_")
    # 关键：把数据目录也搬到临时目录，别把档案写进项目根 / 真实 %APPDATA%
    api.DATA_DIR = os.path.join(tmp, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    # 翻译缓存也必须隔离：/api/cache/clear 会真的写盘，而 state.translator 是在
    # import 时用真实 CACHE_PATH 构造的 —— 不改就会把用户真实缓存清空（已踩到）。
    api.state.translator.cache_path = os.path.join(tmp, "translate_cache.json")
    api.state.translator.cache = {}
    # ★ 免得环境里游戏/loader 恰好在跑导致写操作全被 409 拦下
    #   （实测 2026-10-07：建档被拦 → packs 为空 → IndexError 崩）。
    #   `_running_guard` 调 `which_game_process()`，打桩要打在它上面。
    api.gameproc.is_game_running = lambda *a, **k: False
    api.gameproc.which_game_process = lambda *a, **k: ""
    client = TestClient(api.app)

    try:
        game = build_game(tmp)
        api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game}
        api.state._pm_cache.clear()

        print("=== 1. 作用范围发现（G1/G5）===")
        r = client.post("/api/scopes/discover", json={"game_dir": game})
        d = r.json()
        check("发现 3 个范围", len(d["scopes"]) == 3, str([s["key"] for s in d["scopes"]]))
        check("全局排第一", d["scopes"][0]["key"] == "global", str(d["scopes"][0]["key"]))
        check("模组范围被识别（按名排序）",
              [s["key"] for s in d["scopes"][1:]] == ["NewWang", "SomeMod"],
              str([s["key"] for s in d["scopes"]]))
        check("三件套识别为已就位", all(d["loader_files"].values()), str(d["loader_files"]))
        check("模组元信息可读（A6）",
              ((d["scopes"][1]["metadata"] or {}).get("metadata") or {}
               ).get("name") == "NewWang",
              str(d["scopes"][1]["metadata"])[:200])
        check("模组有独立 d2rloader.toml（A6）", d["scopes"][1]["has_own_config"])
        r = client.post("/api/settings/validate-root", params={"root": game})
        check("设置页校验：填游戏目录即通过", r.json()["ok"] is True, r.text[:120])
        r = client.post("/api/settings/validate-root",
                        params={"root": os.path.join(game, "d2rloader")})
        check("设置页校验：填 ...\\d2rloader 也能通过（向后兼容）",
              r.json()["ok"] is True, r.text[:160])

        print("\n=== 2. 范围列表与切换（G2/G3）===")
        d = client.get("/api/scopes").json()
        check("默认当前范围 = 全局", d["current"] == "global", str(d["current"]))
        check("范围里带插件统计", d["scopes"][0]["plugin_total"] >= 2,
              json.dumps(d["scopes"][0], ensure_ascii=False)[:160])
        r = client.post("/api/scopes/current", json={"key": "NewWang"})
        check("切换到模组范围", r.json()["current"] == "NewWang", r.text[:120])
        r = client.post("/api/scopes/current", json={"key": "不存在的模组"})
        check("切到不存在的范围 → 404", r.status_code == 404, str(r.status_code))

        print("\n=== 3. 插件列表按范围隔离（G4）===")
        g = client.get("/api/plugins", params={"scope": "global"}).json()
        n = client.get("/api/plugins", params={"scope": "NewWang"}).json()
        gnames = sorted(p["name"] for p in g["plugins"])
        nnames = sorted(p["name"] for p in n["plugins"])
        check("全局插件集", gnames == ["d2rl-charm-inv.dll", "d2rl-mapsense"], str(gnames))
        check("模组插件集与之不同", nnames == ["d2rl-xinwang-toolbox.dll"], str(nnames))
        check("禁用插件（去后缀）仍被识别",
              any(not p["enabled"] for p in g["plugins"]), str(gnames))
        extras = [f["name"] for f in g["extra_files"]]
        check(".mpq / .dl 不算插件但如实列出（不丢文件）",
              "d2rl-charm-inv.mpq" in extras and "d2rl-mapsense.dl" in extras,
              str(extras))
        check("配置清单含 .json（F1）",
              "BulkSkillPointAllocation.json" in g["configs"], str(g["configs"]))
        check("排除 imgui.ini / .bak",
              "imgui.ini" not in g["configs"] and "old.toml.bak" not in g["configs"],
              str(g["configs"]))
        check("patches 单独列出", g["patches"] == ["level100.json"], str(g["patches"]))

        print("\n=== 4. 关联表按范围隔离（G4）===")
        r = client.post("/api/plugins/associate",
                        json={"stem": "d2rl-mapsense", "config_name": "charm-inv.toml",
                              "scope": "global"})
        check("全局范围写入关联", r.json()["scope"] == "global", r.text[:120])
        api.state._pm_cache.clear()
        g2 = client.get("/api/plugins", params={"scope": "global"}).json()
        n2 = client.get("/api/plugins", params={"scope": "NewWang"}).json()
        m = [p for p in g2["plugins"] if p["stem"] == "d2rl-mapsense"][0]
        check("全局：手工关联生效", (m["config_name"] or "") == "charm-inv.toml",
              str(m["config_name"]))
        check("模组范围不受影响",
              all((p["config_name"] or "") != "charm-inv.toml" for p in n2["plugins"]),
              str([p["config_name"] for p in n2["plugins"]]))

        print("\n=== 5. 版本双源识别（A1）===")
        v = client.get("/api/version").json()
        check("版本接口已配置", v["configured"] is True)
        check("读到运行时自报版本",
              v["version"]["runtime"] == "1.3.1-beta", str(v["version"])[:220])
        check("采用值为 1.3.1-beta",
              v["version"]["effective"] == "1.3.1-beta", str(v["version"].get("effective")))
        check("运行时证据标出了来自哪个范围",
              v["runtime_sources"] and v["runtime_sources"][0]["scope_key"] == "global",
              str(v["runtime_sources"])[:200])
        check("带出各范围摘要（A6）", len(v["scopes"]) == 3, str(len(v["scopes"])))

        print("\n=== 5b. 模组层版本标记（A6）===")
        mv = {m["scope_key"]: m for m in v["mod_versions"]}
        check("只列模组层，不含全局", set(mv) == {"NewWang", "SomeMod"}, str(set(mv)))
        check("声明 1.2.0 vs 运行 1.3.1-beta → 判定不一致",
              mv["NewWang"]["status"] == "mismatch", str(mv["NewWang"]))
        check("不一致时给出可读说明", "不一致" in mv["NewWang"]["msg"],
              mv["NewWang"]["msg"])
        check("带出模组自身版本号", mv["NewWang"]["mod_version"] == "0.5.11",
              str(mv["NewWang"]["mod_version"]))
        check("未声明版本的模组标 undeclared（不当作错误）",
              mv["SomeMod"]["status"] == "undeclared", str(mv["SomeMod"]))
        check("汇总出不一致清单供界面标红",
              [m["scope_key"] for m in v["mismatched_mods"]] == ["NewWang"],
              str([m["scope_key"] for m in v["mismatched_mods"]]))
        inst = client.get("/api/version/installed").json()
        check("安装态指纹可算", "current" in inst and len(inst["current"]) == 3,
              str(inst.get("current")))
        check("游戏未运行时 game_running=False", v["game_running"] is False,
              str(v["game_running"]))

        print("\n=== 6. 建档 + 切换差异 + 一键成套切换（A2/A3/A11/A13）===")
        r = client.post("/api/statepacks/create", json={"note": "测试建档"})
        check("建档成功", r.status_code == 200, r.text[:200])
        packs = client.get("/api/statepacks").json()["packs"]
        check("档案列表有 1 份", len(packs) == 1, str([p["dir_name"] for p in packs]))
        pack = packs[0]
        check("档案标签取自运行时版本", pack["label"] == "1.3.1-beta", str(pack["label"]))
        check("档案统计含插件数", pack["plugin_total"] >= 3, str(pack["plugin_total"]))
        detail = client.post("/api/statepacks/detail", json={"path": pack["path"]}).json()
        check("档案校验通过（内容未被篡改）", detail["verify"]["ok"] is True,
              str(detail["verify"])[:200])
        check("档案里含三件套",
              os.path.isfile(os.path.join(pack["path"], "loader", "D2RLoader.exe")))
        check("档案里含模组配置层",
              os.path.isfile(os.path.join(pack["path"], "scopes", "NewWang",
                                          "config", "xinwang-toolbox.toml")))

        # 制造改动：改配置 + 删一个插件
        w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
          "# D2RLoader 设置\n[general]\nlanguage = \"enUS\"\n")
        os.remove(os.path.join(game, "d2rloader", "plugins", "d2rl-charm-inv.dll"))

        plan = client.post("/api/statepacks/plan-switch",
                           json={"path": pack["path"]}).json()
        check("差异清单：配置被改（changed）",
              any("d2rloader.toml" in x for x in
                  plan["diff"]["scopes"]["global"]["changed"]),
              str(plan["diff"]["scopes"]["global"]["changed"]))
        check("差异清单：插件被删（added 会补回）",
              any("charm-inv" in x for x in plan["diff"]["scopes"]["global"]["added"]),
              str(plan["diff"]["scopes"]["global"]["added"]))
        check("预告会先自动存档（A13）", plan["will_auto_backup"] is True)

        before_autos = len([p for p in statepack.list_state_packs(api.DATA_DIR)
                            if p.get("kind") == "auto"])
        r = client.post("/api/statepacks/switch", json={"path": pack["path"]})
        sw = r.json()
        check("切换成功", sw.get("ok") is True, json.dumps(sw, ensure_ascii=False)[:300])
        with open(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
                  encoding="utf-8") as f:
            check("配置已还原成档案里的版本", "zhCN" in f.read())
        check("被删的插件已补回",
              os.path.isfile(os.path.join(game, "d2rloader", "plugins",
                                          "d2rl-charm-inv.dll")))
        after_autos = len([p for p in statepack.list_state_packs(api.DATA_DIR)
                           if p.get("kind") == "auto"])
        check("A13：切换前自动存了一份当前状态", after_autos == before_autos + 1,
              f"{before_autos} -> {after_autos}")
        hist = client.get("/api/history").json()["history"]
        check("操作历史有记录", len(hist) >= 1, str(len(hist)))

        print("\n=== 7. 出厂基线与改动标记（A4/A5）===")
        r = client.post("/api/baseline/save", json={"scope": "global"})
        check("基线已保存", r.json()["created"] is True, r.text[:160])
        b = client.get("/api/baseline", params={"scope": "global"}).json()
        check("基线里含配置文件", any(x["name"] == "d2rloader.toml" for x in b["files"]),
              str(b["files"]))
        check("基线里不含插件", all(x["sub"] in ("config", "patches") for x in b["files"]))
        r = client.post("/api/baseline/save", json={"scope": "global"})
        check("重复保存不覆盖（force=False）", r.json()["created"] is False, r.text[:120])
        r = client.post("/api/baseline/save", json={"scope": "global", "force": True})
        check("force=True 时重建", r.json()["created"] is True, r.text[:120])
        # 打开一个配置，应带出基线值供前端标改动
        t = client.post("/api/open",
                        params={"path": os.path.join(game, "d2rloader", "config",
                                                    "d2rloader.toml"),
                                "scope": "global"}).json()
        check("打开配置时带出基线（A5 改动标记可用）",
              t["data"].get("baseline") is not None,
              str(t["data"].get("baseline"))[:160])

        print("\n=== 8. 单范围快照 + 一键还原（E1/E3/E4）===")
        r = client.post("/api/snapshots/create", json={"scope": "NewWang",
                                                       "note": "还原前基线"})
        check("建快照成功", r.status_code == 200, r.text[:200])
        snaps = client.get("/api/snapshots").json()["snapshots"]
        check("快照列表有 1 份", len(snaps) == 1, str([s["dir_name"] for s in snaps]))
        sp = snaps[0]
        check("快照记录了所属范围", sp["scope_key"] == "NewWang", str(sp["scope_key"]))
        snap_cfg = os.path.join(sp["path"], "content", "config", "d2rloader.toml")
        check("快照里是**模组自己那份** d2rloader.toml（不是全局那份）",
              os.path.isfile(snap_cfg)
              and "enUS" in open(snap_cfg, encoding="utf-8").read(),
              open(snap_cfg, encoding="utf-8").read().replace("\n", " | ")
              if os.path.isfile(snap_cfg) else "缺失")
        check("快照只含该范围（不含全局独有的 charm-inv.toml）",
              not os.path.isfile(os.path.join(sp["path"], "content", "config",
                                              "charm-inv.toml")),
              str(os.listdir(os.path.join(sp["path"], "content", "config"))))
        check("快照带上插件启停状态（E4）",
              os.path.isfile(os.path.join(sp["path"], "content", "plugins",
                                          "d2rl-xinwang-toolbox.dll")),
              str(os.listdir(os.path.join(sp["path"], "content", "plugins"))))
        # 快照页要用范围下拉框与「范围内插件数」，接口必须与 /api/scopes 同构
        sd = client.get("/api/snapshots").json()
        sc0 = next(x for x in sd["scopes"] if x["key"] == "NewWang")
        check("/api/snapshots 的 scopes 带插件数（与 /api/scopes 同构）",
              sc0.get("plugin_total") is not None,
              json.dumps(sc0, ensure_ascii=False)[:200])

        # 先破坏模组范围，再预演 —— 预演要看的就是「现在缺了什么」
        os.remove(os.path.join(game, "Mods", "NewWang", "d2rloader", "config",
                              "xinwang-toolbox.toml"))
        pre = client.post("/api/snapshots/plan-restore", json={"path": sp["path"]}).json()
        check("还原预演可用", pre["ok"] is True)
        check("预演列出当前缺失的文件",
              any("xinwang-toolbox.toml" in x for x in pre["absent_now"]),
              str(pre["absent_now"]))
        check("预演预告会先自动另存（E3）", pre["will_auto_backup"] is True)
        # E6：NewWang 声明 1.2.0，而运行的是 1.3.1-beta → 必须预警，不能静默放行
        check("E6：预演给出模组声明所需版本", pre["declared"] == "1.2.0",
              str(pre.get("declared")))
        check("E6：预演认出实际运行版本", pre["running"] == "1.3.1-beta",
              str(pre.get("running")))
        check("E6：版本不一致被标为 mismatch", pre["version_status"] == "mismatch",
              str(pre.get("version_status")))
        check("E6：预警文案同时点出两个版本",
              "1.2.0" in pre["version_msg"] and "1.3.1-beta" in pre["version_msg"],
              pre.get("version_msg"))
        # 未声明版本的模组要「跳过检查并注明」，不能当作通过
        r_skip = client.post("/api/snapshots/create", json={"scope": "SomeMod"})
        sp_skip = r_skip.json()["manifest"]
        pre_skip = client.post("/api/snapshots/plan-restore",
                               json={"path": os.path.join(
                                   statepack.snapshots_dir(api.DATA_DIR, "SomeMod"),
                                   sp_skip["dir_name"])}).json()
        check("E6：未声明版本的模组标记为 undeclared（不是通过）",
              pre_skip["version_status"] == "undeclared",
              str(pre_skip.get("version_status")))
        check("E6：undeclared 的文案明确说「跳过此项检查」",
              "跳过" in (pre_skip.get("version_msg") or ""),
              pre_skip.get("version_msg"))
        r = client.post("/api/snapshots/restore", json={"path": sp["path"]})
        rs = r.json()
        check("还原成功", rs.get("ok") is True, json.dumps(rs, ensure_ascii=False)[:300])
        check("被删的配置回来了",
              os.path.isfile(os.path.join(game, "Mods", "NewWang", "d2rloader",
                                          "config", "xinwang-toolbox.toml")))
        autos = [p for p in statepack.list_snapshots(api.DATA_DIR, None)
                 if p.get("kind") == "auto"]
        check("E3：还原前自动另存了一份", len(autos) >= 1,
              str([p["dir_name"] for p in autos]))

        print("\n=== 9. JSON / JSONC 编辑（F1–F3）===")
        jpath = os.path.join(game, "d2rloader", "config", "BulkSkillPointAllocation.json")
        t = client.post("/api/open", params={"path": jpath, "scope": "global"}).json()
        check("JSON 文件可打开", t["kind"] == "json", str(t.get("kind")))
        ent = [e for g2_ in t["data"]["groups"] for e in g2_["entries"]
               if e["key"] == "skillPointsPerCtrlClick"]
        check("JSON 值被展平为条目", len(ent) == 1 and ent[0]["value"] == "5", str(ent))
        tid = t["tab_id"]
        r = client.post(f"/api/tab/{tid}/update",
                        json={"path": ["skillPointsPerCtrlClick"], "value": "7"})
        check("按路径改值成功", r.status_code == 200, r.text[:200])
        r = client.post(f"/api/tab/{tid}/update",
                        json={"path": ["不存在的键"], "value": "1"})
        check("改不存在的键 → 400", r.status_code == 400, r.text[:120])
        r = client.post(f"/api/tab/{tid}/undo")
        check("JSON 可撤销", r.status_code == 200 and r.json()["ok"] is True, r.text[:120])
        r = client.post(f"/api/tab/{tid}/update",
                        json={"path": ["skillPointsPerCtrlClick"], "value": "7"})
        r = client.post(f"/api/tab/{tid}/save")
        check("保存成功", r.status_code == 200, r.text[:200])
        saved = open(jpath, encoding="utf-8").read()
        check("F2：注释保留", "Ctrl + click invests" in saved, saved.replace("\n", " | "))
        check("F2：值已更新", "\"skillPointsPerCtrlClick\": 7" in saved,
              saved.replace("\n", " | "))
        check("F2：缩进与键序未变",
              saved == '{\n  // Ctrl + click invests up to this many points\n'
                       '  "enabled": true,\n  "skillPointsPerCtrlClick": 7\n}\n',
              saved.replace("\n", " | "))

        print("\n=== 10. 配置页文件清单（G3）===")
        fl = client.get("/api/files", params={"scope": "global"}).json()
        names = [f["name"] for f in fl["files"]]
        check("列出该范围全部可编辑文件",
              "d2rloader.toml" in names and "BulkSkillPointAllocation.json" in names
              and "level100.json" in names, str(names))
        check("每个文件都带所属范围",
              all(f["scope_key"] == "global" for f in fl["files"]))
        check("文件都带绝对路径",
              all(os.path.isabs(f["path"]) for f in fl["files"]),
              str([f["path"] for f in fl["files"]][:2]))

        print("\n=== 11. 导入解析与安装（B1–B5）===")
        pkg = build_plugin_zip(os.path.join(tmp, "Pack-1.0.zip"))
        r = client.post("/api/import/analyze", json={"source": pkg, "scope": "global"})
        plans = r.json()["plans"]
        check("解析出 1 个包", len(plans) == 1, r.text[:200])
        p0 = plans[0]
        check("B2：识别 1 个插件 / 1 个配置 / 1 个 patch",
              len(p0["plugins"]) == 1 and len(p0["configs"]) == 1
              and len(p0["patches"]) == 1,
              json.dumps({k: len(p0[k]) for k in ("plugins", "configs", "patches")}))
        check("README 归入文档而非内容", any("README" in x for x in p0["docs"]),
              str(p0["docs"]))
        r = client.post("/api/import/install",
                        json={"source": pkg, "scope": "global", "mode": "skip"})
        ins = r.json()
        check("安装成功", ins["ok"] is True, json.dumps(ins, ensure_ascii=False)[:250])
        gp = os.path.join(game, "d2rloader")
        check("dll 落到 plugins/",
              os.path.isfile(os.path.join(gp, "plugins", "d2rl-newthing.dll")))
        check("toml 落到 config/",
              os.path.isfile(os.path.join(gp, "config", "newthing.toml")))
        check("json 落到 patches/",
              os.path.isfile(os.path.join(gp, "patches", "newthing-patch.json")))
        # B5：改过旧值后升级，旧值不能丢
        w(os.path.join(gp, "config", "newthing.toml"),
          "# newthing\nenabled = false\nlevel = 99\n")
        r = client.post("/api/import/install",
                        json={"source": pkg, "scope": "global", "mode": "overwrite",
                              "inherit_config": True})
        rep = r.json()["result"]["inherited"]
        check("B5：覆盖时继承旧值（报告非空）", bool(rep), str(rep)[:250])
        after = open(os.path.join(gp, "config", "newthing.toml"), encoding="utf-8").read()
        check("B5：改过的 level=99 没被新默认 3 覆盖", "level = 99" in after,
              after.replace("\n", " | "))
        check("B5：enabled 也保留了 false", "enabled = false" in after,
              after.replace("\n", " | "))
        r = client.post("/api/import/analyze",
                        json={"source": os.path.join(tmp, "nope.rar")})
        check("不支持的类型给出可读错误",
              "error" in r.json()["plans"][0], r.text[:200])

        print("\n=== 12. 游戏进程保护（E7）===")
        r = client.get("/api/game/running").json()
        check("运行状态接口返回布尔", isinstance(r["running"], bool), str(r))

        print("\n=== 13. 环境信息 ===")
        check("翻译缓存已隔离到临时目录（清缓存不会碰真实文件）",
              os.path.abspath(api.state.translator.cache_path).startswith(tmp),
              api.state.translator.cache_path)
        mt = client.get("/api/meta").json()
        check("meta 带数据目录与各库位置",
              mt["data_dir"] == api.DATA_DIR and set(mt["db"]) ==
              {"versions", "snapshots", "backups", "baselines"}, str(mt.get("db")))
        check("应用名已改名（D2）", mt["app_name"] == "D2RLoader管理器", mt["app_name"])
        # C2：缓存条数要能在界面上看到，清空后归零
        check("meta 带翻译缓存条数（C2）", isinstance(mt.get("cache_count"), int),
              str(mt.get("cache_count")))
        api.state.translator.cache = {"k1": "v1", "k2": "v2"}
        check("缓存条数随实际内容变化",
              client.get("/api/meta").json()["cache_count"] == 2,
              str(client.get("/api/meta").json().get("cache_count")))
        r = client.post("/api/cache/clear", json={}).json()
        check("清空缓存返回条数（C2）", r.get("cleared") == 2, str(r))
        check("清空后缓存条数归零（C2）",
              client.get("/api/meta").json()["cache_count"] == 0,
              str(client.get("/api/meta").json().get("cache_count")))

        print("\n=== 14. 旧设置兼容（G5：只填过 d2r_root 的机器）===")
        # 这一条是 UI E2E 抓到的真实缺陷：只看 game_dir 时，老用户升级上来
        # 只有「全局」一个范围，模组范围/A6 版本表/模组层快照全部消失。
        api.state.settings["game_dir"] = ""
        api.state.settings["d2r_root"] = os.path.join(game, "d2rloader")
        lst2, game2 = api.state.scope_list()
        keys2 = [x.key for x in lst2]
        check("只有 d2r_root 时也能发现各模组范围",
              "NewWang" in keys2 and "SomeMod" in keys2, str(keys2))
        check("上溯出的游戏目录正确", os.path.abspath(game2) == os.path.abspath(game),
              str(game2))
        check("game_root 也走同一套回退",
              os.path.abspath(api.state.game_root()) == os.path.abspath(game),
              str(api.state.game_root()))
        api.state.settings["d2r_root"] = os.path.join(game, "Mods", "NewWang",
                                                     "d2rloader")
        lst3, g3 = api.state.scope_list()
        check("d2r_root 指向模组层时也能上溯到游戏目录",
              "NewWang" in [x.key for x in lst3] and
              os.path.abspath(g3) == os.path.abspath(game),
              f"{[x.key for x in lst3]} game={g3}")
        # normalize_game_dir 的直接断言（注释承诺的三种形状都要对）
        from configview import scopes as _sc
        shapes = {
            game: game,
            os.path.join(game, "d2rloader"): game,
            os.path.join(game, "Mods", "NewWang", "d2rloader"): game,
        }
        for src, want in shapes.items():
            got = _sc.normalize_game_dir(src)
            check(f"normalize_game_dir({os.path.basename(src) or src})",
                  os.path.abspath(got) == os.path.abspath(want), f"得到 {got}")
        api.state.settings["d2r_root"] = ""
        api.state.settings["game_dir"] = game

    finally:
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
