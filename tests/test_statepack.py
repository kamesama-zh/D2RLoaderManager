# -*- coding: utf-8 -*-
"""档案引擎测试：完整状态包 / 单范围快照 / 差异清单 / 悬空引用 / 基线。

**全部在临时沙盒里跑**，绝不触碰真实游戏目录。
自跑式：`python tests/test_statepack.py`，逐项打印 PASS/FAIL，末尾给汇总。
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

from configview import fsutil, jsonconf, plugin_manager as pm_mod, scopes, statepack  # noqa: E402
from configview import versioning  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text, newline="\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", newline))


def build_fake_game(root):
    """造一个假游戏目录：三件套 + 全局范围 + 一个模组范围。"""
    w(os.path.join(root, "D2RLoader.exe"), "MZ fake exe v1")
    w(os.path.join(root, "D2RCore.dll"), "MZ fake dll v1")
    w(os.path.join(root, "d2rloader.mpq"), "MPQ fake v1")

    # 全局范围
    g = os.path.join(root, "d2rloader")
    w(os.path.join(g, "metadata.json"), json.dumps({"metadata": {"name": "global"}}))
    w(os.path.join(g, "config", "d2rloader.toml"),
      "# D2RLoader settings\n[d2rcore.game_rules]\nmax_level = 99\n")
    w(os.path.join(g, "config", "ruffneckk-mapsense.toml"),
      "# MapSense\nenabled = true\nscale = 1.5\n")
    w(os.path.join(g, "config", "BulkSkillPointAllocation.json"),
      '{\n  // comment kept\n  "enabled": true,\n  "skillPointsPerCtrlClick": 5\n}\n')
    w(os.path.join(g, "config", "input-bindings.toml"),
      '[bindings."ruffneckk-mapsense/toggle"]\nkey = "F9"\n'
      '[bindings."charm-inv/toggle-panel"]\nkey = "F10"\n')
    w(os.path.join(g, "config", "imgui.ini"), "[Window]\nPos=0,0\n")
    w(os.path.join(g, "config", "d2rloader.toml.bak"), "old backup\n")
    w(os.path.join(g, "patches", "ruffneckk-level-100-plus.json"),
      '{\n  "version": 1,\n  "name": "L100",\n  "patches": [\n    {"op": "nop", "rva": "0x404D50", "size": 6, "expected": "0F 86"}\n  ]\n}\n')
    w(os.path.join(g, "patches", "example.json.template"), "{}\n")
    # 插件：2 启用 + 1 禁用（无后缀 + MZ 头）
    w(os.path.join(g, "plugins", "d2rl-ruffneckk-mapsense.dll"), "MZ" + "a" * 200)
    w(os.path.join(g, "plugins", "charm-inv.dll"), "MZ" + "b" * 100)
    w(os.path.join(g, "plugins", "d2rl-gold-pet"), "MZ" + "c" * 150)   # 禁用
    w(os.path.join(g, "plugins", "README.txt"), "readme\n")             # 非插件
    w(os.path.join(g, "plugins", "d2rl-charm-inv.mpq"), "resource")     # 非插件
    # 运行时产物：必须被排除
    w(os.path.join(g, "data", "state.json"), '{"x":1}\n')
    w(os.path.join(g, "data", "compiler", "m", "manifest.json"), '{"y":2}\n')
    w(os.path.join(g, "logs", "d2rloader.log"),
      "[2026-10-05 10:00:00.000] [INFO] D2RLoader v9.9.9-test (Release, Release) started.\n")
    w(os.path.join(g, "crashes", "crash.dmp"), "dump")

    # 模组范围
    m = os.path.join(root, "Mods", "ModA", "d2rloader")
    w(os.path.join(m, "metadata.json"),
      json.dumps({"metadata": {"name": "ModA", "modVersion": "1.0"},
                  "d2rloader": {"version": "9.9.9"}}))
    w(os.path.join(m, "config", "modcfg.toml"), "# mod cfg\nvalue = 1\n")
    w(os.path.join(m, "plugins", "modplugin.dll"), "MZ" + "d" * 50)
    w(os.path.join(m, "patches", "p.json"), '{"version": 1, "patches": []}\n')
    w(os.path.join(m, "logs", "modplugin.log"), "log\n")
    w(os.path.join(m, "data", "cache.bin"), "cache")
    return root


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_test_")
    # 退出时无条件清理：否则每次跑测试都会在 %TEMP% 留下一个沙盒目录
    # （实测一天能堆到 145 个）。atexit 比 try/finally 覆盖面更广——中途抛异常、
    # 或 sys.exit 提前返回时也都会清。
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    try:
        game = os.path.join(tmp, "game")
        data = os.path.join(tmp, "appdata")
        os.makedirs(data, exist_ok=True)
        build_fake_game(game)

        print("=== 1. 作用范围发现 ===")
        ss = scopes.discover(game)
        check("发现 2 个范围（全局 + ModA）", len(ss) == 2, str([s.key for s in ss]))
        check("全局排第一", ss[0].is_global and ss[0].key == "global")
        check("模组范围 key = ModA", ss[1].key == "ModA")
        check("normalize 兼容旧的 d2rloader 尾路径",
              scopes.normalize_game_dir(os.path.join(game, "d2rloader")) == game)

        print("\n=== 2. 插件识别与启停机制 ===")
        pm = pm_mod.PluginManager(ss[0].path)
        ps = pm.scan()
        en = [p.name for p in ps if p.enabled]
        dis = [p.name for p in ps if not p.enabled]
        check("插件总数 3", len(ps) == 3, f"启用 {en} 禁用 {dis}")
        check("启用 = 有 .dll 后缀", sorted(en) == ["charm-inv.dll", "d2rl-ruffneckk-mapsense.dll"])
        check("无后缀 + MZ 头 = 禁用", dis == ["d2rl-gold-pet"])
        extra = [e["name"] for e in pm.scan_extra_files()]
        check("README/mpq 不算插件但如实列出",
              sorted(extra) == ["README.txt", "d2rl-charm-inv.mpq"], str(extra))
        check("可编辑 config 排除 imgui.ini 与 .bak",
              "imgui.ini" not in pm.available_configs() and
              "d2rloader.toml.bak" not in pm.available_configs(),
              str(pm.available_configs()))
        check("config 含 .json", "BulkSkillPointAllocation.json" in pm.available_configs())
        check("patches 排除 .template",
              pm.available_patches() == ["ruffneckk-level-100-plus.json"])
        check("input-bindings 解析出 2 个绑定",
              len(pm.read_bindings()["bindings"]) == 2)
        check("load_order 未设置时返回 None", pm.read_load_order()[0] is None)

        print("\n=== 3. 启停切换（重命名机制）===")
        r = pm.toggle("d2rl-gold-pet", True, backup_dir=os.path.join(tmp, "bk"))
        check("启用 = 加回 .dll", os.path.isfile(os.path.join(ss[0].path, "plugins", "d2rl-gold-pet.dll")),
              str(r))
        r = pm.toggle("d2rl-gold-pet.dll", False, backup_dir=os.path.join(tmp, "bk"))
        check("禁用 = 去掉 .dll",
              os.path.isfile(os.path.join(ss[0].path, "plugins", "d2rl-gold-pet"))
              and not os.path.exists(os.path.join(ss[0].path, "plugins", "d2rl-gold-pet.dll")))
        # 同名冲突：造一个内容不同的 .dll
        w(os.path.join(ss[0].path, "plugins", "d2rl-gold-pet.dll"), "MZ different content")
        try:
            pm.toggle("d2rl-gold-pet", True, backup_dir=os.path.join(tmp, "bk"))
            check("同名不同内容应抛冲突", False)
        except pm_mod.PluginConflictError:
            check("同名不同内容抛 PluginConflictError", True)
        # 同名同内容：去重（移入备份，不删）
        w(os.path.join(ss[0].path, "plugins", "d2rl-gold-pet.dll"), "MZ" + "c" * 150)
        r = pm.toggle("d2rl-gold-pet", True, backup_dir=os.path.join(tmp, "bk"))
        check("同名同内容走去重", r["action"] == "dedup", str(r))
        check("去重后无后缀副本已移走",
              not os.path.exists(os.path.join(ss[0].path, "plugins", "d2rl-gold-pet")))
        check("去重是移动而非删除（备份存在）",
              os.path.isfile(os.path.join(tmp, "bk", "d2rl-gold-pet")))

        print("\n=== 4. 完整状态包建档 ===")
        m1 = statepack.create_state_pack(data, game, ss, label="9.9.9-test")
        check("建档返回 manifest", bool(m1.get("dir_name")), m1.get("dir_name"))
        check("三件套齐全", not m1["loader"]["missing"], str(m1["loader"]["files"].keys()))
        check("收录 2 个范围", len(m1["scopes"]) == 2)
        pack_dir = os.path.join(statepack.versions_dir(data), m1["dir_name"])
        check("排除 data/", not os.path.exists(os.path.join(pack_dir, "scopes", "global", "data")))
        check("排除 logs/", not os.path.exists(os.path.join(pack_dir, "scopes", "global", "logs")))
        check("排除 *.bak", not os.path.exists(
            os.path.join(pack_dir, "scopes", "global", "config", "d2rloader.toml.bak")))
        check("排除 *.template", not os.path.exists(
            os.path.join(pack_dir, "scopes", "global", "patches", "example.json.template")))
        check("含 plugins dll", os.path.isfile(
            os.path.join(pack_dir, "scopes", "global", "plugins", "d2rl-ruffneckk-mapsense.dll")))
        check("插件计数写入 manifest",
              m1["scopes"]["global"]["plugin_total"] == 3,
              f"启用 {m1['scopes']['global']['plugin_enabled']} / 禁用 "
              f"{m1['scopes']['global']['plugin_disabled']}")
        check("体积 > 0", m1["totals"]["bytes"] > 0, str(m1["totals"]))

        print("\n=== 5. 档案校验 ===")
        v = statepack.verify_pack(pack_dir)
        check("校验通过", v["ok"], str({k: v[k] for k in ("missing", "hash_mismatch", "size_mismatch")}))
        # 篡改一个字节 → 校验必须失败；测完立刻还原内容，避免污染后续比对
        victim = os.path.join(pack_dir, "scopes", "global", "config", "ruffneckk-mapsense.toml")
        with open(victim, "r", encoding="utf-8") as f:
            original = f.read()
        with open(victim, "a", encoding="utf-8") as f:
            f.write("# tampered\n")
        v2 = statepack.verify_pack(pack_dir)
        check("篡改后校验失败（能发现）", not v2["ok"],
              f"size_mismatch={v2['size_mismatch']} hash_mismatch={v2['hash_mismatch']}")
        with open(victim, "w", encoding="utf-8", newline="") as f:
            f.write(original)
        check("还原被篡改文件后校验恢复通过", statepack.verify_pack(pack_dir)["ok"])

        print("\n=== 6. 切换差异清单（A11）===")
        d = statepack.diff_pack(game, ss, pack_dir)
        check("差异清单结构完整", "loader" in d and "scopes" in d and "totals" in d)
        check("自己对自己：loader 无变化",
              not d["loader"]["changed"] and not d["loader"]["added"]
              and not d["loader"]["removed"], str(d["loader"]))
        check("自己对自己：范围无变化",
              all(not i["added"] and not i["changed"] and not i["removed"]
                  for i in d["scopes"].values()),
              str({k: (len(v["added"]), len(v["changed"]), len(v["removed"]))
                   for k, v in d["scopes"].items()}))
        # 改一个文件 + 加一个文件，再看差异
        w(os.path.join(ss[0].path, "config", "ruffneckk-mapsense.toml"),
          "# MapSense\nenabled = false\nscale = 2.0\n")
        w(os.path.join(ss[0].path, "plugins", "new-plugin.dll"), "MZ new")
        d2 = statepack.diff_pack(game, ss, pack_dir)
        gi = d2["scopes"]["global"]
        check("识别出「文件指纹有变化」", "config/ruffneckk-mapsense.toml" in gi["changed"],
              str(gi["changed"]))
        check("识别出「将移除」（档案里没有的新插件）", "plugins/new-plugin.dll" in gi["removed"],
              str(gi["removed"]))

        print("\n=== 7. 悬空引用检测（A12）===")
        all_plugins = pm_mod.PluginManager(ss[0].path).scan()
        present_ids = set()
        for p in all_plugins:
            present_ids.add(p.stem)          # 文件名 stem 永远可作为 id 候选
            if p.plugin_id:
                present_ids.add(p.plugin_id)
        dg = statepack.dangling_refs(ss[0].path, present_ids)
        check("两个绑定都指向存在的插件 → 无悬空",
              dg["bindings"]["dangling"] == [], str(dg["bindings"]))
        # 把一条绑定改成指向不存在的插件
        w(os.path.join(ss[0].path, "config", "input-bindings.toml"),
          '[bindings."ruffneckk-mapsense/toggle"]\nkey = "F9"\n'
          '[bindings."ghost-plugin/toggle-panel"]\nkey = "F10"\n')
        pm2 = pm_mod.PluginManager(ss[0].path)
        present2 = set()
        for p in pm2.scan():
            present2.add(p.stem)
            if p.plugin_id:
                present2.add(p.plugin_id)
        dg1 = statepack.dangling_refs(ss[0].path, present2)
        check("指向不存在插件的绑定被判为悬空",
              dg1["bindings"]["dangling"] == ["ghost-plugin/toggle-panel"],
              str(dg1["bindings"]))
        check("存在的插件绑定不误报",
              not any("ruffneckk-mapsense/" in k for k in dg1["bindings"]["dangling"]))
        w(os.path.join(ss[0].path, "config", "d2rloader.toml"),
          "# D2RLoader settings\n[d2rcore.game_rules]\nmax_level = 99\n\n"
          "[d2rloader.plugins]\nload_order = [\"ruffneckk-mapsense\", \"ghost-plugin\", \"*\"]\n")
        dg2 = statepack.dangling_refs(ss[0].path, present2)
        check("load_order 里的幽灵插件被判为悬空",
              dg2["load_order"]["dangling"] == ["ghost-plugin"],
              str(dg2["load_order"]))
        check("load_order 里的 * 与存在的插件不误报",
              "*" not in dg2["load_order"]["dangling"])

        print("\n=== 8. 一键还原 + 切换前自动存档（A13）===")
        before = fsutil.tree_manifest(ss[0].path, with_hash=True)
        res = statepack.restore_pack(data, pack_dir, game, ss)
        check("还原成功", res["ok"], str(res.get("errors")))
        after_manifest = fsutil.tree_manifest(ss[0].path, with_hash=True)
        check("还原后与档案逐文件哈希一致",
              after_manifest == m1["scopes"]["global"]["manifest"],
              f"还原后 {len(after_manifest)} 个文件 / 档案 "
              f"{len(m1['scopes']['global']['manifest'])} 个；差异 "
              f"{[k for k in set(after_manifest) | set(m1['scopes']['global']['manifest']) if after_manifest.get(k) != m1['scopes']['global']['manifest'].get(k)]}")
        autos = [s for s in statepack.list_state_packs(data) if s["kind"] == statepack.KIND_AUTO]
        check("切换前自动存了一份完整状态包（A13）", len(autos) == 1,
              str([a["label"] for a in autos]))
        check("自动存档被标记为「自动·切换前」", autos[0]["label"] == "自动·切换前")
        # 从自动存档回退 → 应恢复到切换前的样子
        auto_dir = autos[0]["path"]
        res2 = statepack.restore_pack(data, auto_dir, game, ss)
        check("可从「自动·切换前」回退", res2["ok"], str(res2.get("errors")))
        check("回退后内容与切换前一致", fsutil.tree_manifest(ss[0].path, with_hash=True) == before,
              f"{len(before)} vs {len(fsutil.tree_manifest(ss[0].path))}")

        print("\n=== 9. 单范围快照（E1/E2）===")
        snap = statepack.create_snapshot(data, ss[1], label="ModA")
        sdir = os.path.join(statepack.snapshots_dir(data, "ModA"), snap["dir_name"])
        check("快照按范围分目录", os.path.isdir(sdir), sdir)
        check("快照内容在 content/", os.path.isdir(os.path.join(sdir, "content")))
        check("快照排除 logs/", not os.path.exists(os.path.join(sdir, "content", "logs")))
        check("快照排除 data/", not os.path.exists(os.path.join(sdir, "content", "data")))
        check("快照含 plugins", os.path.isfile(
            os.path.join(sdir, "content", "plugins", "modplugin.dll")))
        sv = statepack.verify_pack(sdir)
        check("快照校验通过", sv["ok"], str(sv))
        # 破坏模组范围后还原
        shutil.rmtree(os.path.join(ss[1].path, "config"))
        w(os.path.join(ss[1].path, "junk.txt"), "junk")
        res3 = statepack.restore_pack(data, sdir, game, ss)
        check("单范围还原成功", res3["ok"], str(res3.get("errors")))
        check("还原前自动把现状另存为一份快照（E3：现状不会丢）",
              any(s["kind"] == statepack.KIND_AUTO or s["note"] == "还原前自动存档"
                  for s in statepack.list_snapshots(data, "ModA")),
              str([(s["dir_name"], s["kind"], s["note"])
                   for s in statepack.list_snapshots(data, "ModA")]))
        check("还原后 modcfg.toml 回来了",
              os.path.isfile(os.path.join(ss[1].path, "config", "modcfg.toml")))
        check("还原清掉了垃圾文件（不会新旧混合）",
              not os.path.exists(os.path.join(ss[1].path, "junk.txt")))
        check("还原动的是本范围，未牵连全局",
              os.path.isfile(os.path.join(ss[0].path, "config", "d2rloader.toml")))

        print("\n=== 10. 基线（A4/A5）===")
        created, bpath = statepack.save_baseline(data, ss[0])
        check("首次建基线成功", created and os.path.isdir(bpath))
        created2, _ = statepack.save_baseline(data, ss[0])
        check("基线已存在时不覆盖", not created2)
        vals = statepack.baseline_values(data, "global", "ruffneckk-mapsense.toml")
        check("基线可读出键值（含 .toml）", vals and vals.get("scale") is not None, str(vals))
        jvals = statepack.baseline_values(data, "global", "BulkSkillPointAllocation.json")
        check("基线可读出键值（含 .json / JSONC）",
              jvals and jvals.get("skillPointsPerCtrlClick") == "5", str(jvals))
        check("非基线文件返回 None",
              statepack.baseline_values(data, "global", "not-there.toml") is None)

        print("\n=== 11. 已装版本识别（哈希比对）===")
        ident = statepack.identify_installed(data, game)
        check("能认出当前三件套对应哪份档案（至少 1 份）", len(ident["matched"]) >= 1,
              str([x["label"] for x in ident["matched"]]))
        w(os.path.join(game, "D2RLoader.exe"), "MZ fake exe CHANGED")
        ident2 = statepack.identify_installed(data, game)
        check("文件变了就不再匹配", len(ident2["matched"]) == 0)

        print("\n=== 12. 运行时产物隔离（快照不该被 logs 污染）===")
        check("快照目录里没有 crashes",
              not os.path.exists(os.path.join(sdir, "content", "crashes")))
        rp = os.path.join(pack_dir, "scopes", "global")
        check("状态包里没有 crashes 与 logs",
              not os.path.exists(os.path.join(rp, "crashes"))
              and not os.path.exists(os.path.join(rp, "logs")))

        print("\n=== 13. 版本字符串清洗（A1：文件版本资源带尾随 NUL）===")
        # 实测 `D2RLoader.exe` 的 FileVersion 返回 '1.3.1-beta\x00' ——
        # version.dll 的字符串资源是以 NUL 结尾的定长缓冲区，长度取不准就会
        # 把结尾 NUL 一起读出来。不洗掉的话 detect_version()['file'] 会**原样**
        # 经 API 返回给前端（界面上可能出现不可见字符），与 effective 的字符串
        # 比较也会莫名不相等。
        check("清洗：去掉尾随 NUL", versioning._clean_version_text("1.3.1-beta\x00")
              == "1.3.1-beta", repr(versioning._clean_version_text("1.3.1-beta\x00")))
        check("清洗：去掉首部 NUL",
              versioning._clean_version_text("\x001.3.1-beta") == "1.3.1-beta")
        check("清洗：去掉首尾空白",
              versioning._clean_version_text("  1.3.1-beta \r\n") == "1.3.1-beta")
        # 绝不能把有意义的字符洗掉
        check("清洗：保留 -beta / +build / . 等等有意义的字符",
              versioning._clean_version_text("1.3.1-beta+build.7") == "1.3.1-beta+build.7")
        check("清洗：只有不可见字符 → None（而不是空串）",
              versioning._clean_version_text("\x00\x00") is None)
        check("清洗：None 进 None 出", versioning._clean_version_text(None) is None)
        # read_file_version 的返回值必须是干净的 —— 用真实的 PE（有版本资源）验；
        # 沙盒里那些 "MZ fake" 不是真 PE，会返回 None，那不算验证。
        real_exe = r"H:\gamess\D2r3.29777\D2RLoader.exe"
        if os.path.isfile(real_exe):
            fv = versioning.read_file_version(real_exe)
            check("read_file_version 返回干净字符串（无 NUL/控制符）",
                  bool(fv) and not any(ord(ch) < 32 or ord(ch) == 127 for ch in fv),
                  repr(fv))
            dv = versioning.detect_version(os.path.dirname(real_exe))
            check("detect_version()['file'] 与 ['effective'] 同样干净且可比较",
                  dv["file"] == dv["file"].strip() and dv["file"] == dv["effective"],
                  f"file={dv['file']!r} effective={dv['effective']!r}")
        else:
            check(f"真实 D2RLoader.exe 不存在（{real_exe}），跳过 PE 版本资源验证",
                  True, "非 Windows/未安装环境")

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    if bad:
        print("失败项：")
        for n in bad:
            print("  -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
