# -*- coding: utf-8 -*-
"""导入 / 升级测试（B1–B5）：包解析、配对、冲突三选、配置继承、官方包识别。

全部在临时沙盒里跑，自跑式：`python tests/test_importer.py`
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

from configview import importer, scopes, statepack  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def build_plugin_zip(path):
    """造一个「真实风格」的插件包：多层文件夹、多个插件、dll+toml 配对、metadata.json。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    files = {
        "RuffnecKk-All-Plugins-v1.3.1/README.txt": "readme",
        "RuffnecKk-All-Plugins-v1.3.1/plugins/d2rl-ruffneckk-mapsense.dll": "MZ mapsense",
        "RuffnecKk-All-Plugins-v1.3.1/plugins/d2rl-ruffneckk-floating-damage.dll": "MZ fd",
        "RuffnecKk-All-Plugins-v1.3.1/plugins/RuffnecKkMapSenseMapgen.exe": "exe",
        "RuffnecKk-All-Plugins-v1.3.1/config/ruffneckk-mapsense.toml":
            "# MapSense\nenabled = true\nscale = 1.5\nlegacy_key = 1\n",
        "RuffnecKk-All-Plugins-v1.3.1/config/ruffneckk-floating-damage.toml":
            "# FloatingDamage\nenabled = true\nfontSize = 12\nnew_key = \"x\"\n",
        "RuffnecKk-All-Plugins-v1.3.1/patches/ruffneckk-level-100-plus.json":
            '{\n  "version": 1,\n  "patches": [{"op": "nop"}]\n}\n',
        "RuffnecKk-All-Plugins-v1.3.1/metadata.json":
            json.dumps({"schemaVersion": 1,
                        "metadata": {"name": "RuffnecKk", "modVersion": "1.3.1",
                                     "author": "RuffnecKk"}}),
    }
    with zipfile.ZipFile(path, "w") as zf:
        for n, c in files.items():
            zf.writestr(n, c)
    return path


def build_release_zip(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mods/", "")
        zf.writestr("d2rloader/", "")
        zf.writestr("d2rloader/config/", "")
        zf.writestr("D2RLoader.exe", "MZ fake exe")
        zf.writestr("D2RCore.dll", "MZ fake dll")
        zf.writestr("d2rloader.mpq", "MPQ fake")
        zf.writestr("d2rloader/config/d2rloader.toml",
                    "# D2RLoader factory default\n[d2rcore.game_rules]\nmax_level = 99\n")
    return path


def build_scope(root):
    game = os.path.join(root, "game")
    g = os.path.join(game, "d2rloader")
    w(os.path.join(g, "config", "d2rloader.toml"), "# cfg\nmax_level = 99\n")
    os.makedirs(os.path.join(g, "plugins"), exist_ok=True)
    os.makedirs(os.path.join(g, "patches"), exist_ok=True)
    w(os.path.join(game, "D2RLoader.exe"), "MZ exe")
    w(os.path.join(game, "D2RCore.dll"), "MZ dll")
    w(os.path.join(game, "d2rloader.mpq"), "MPQ")
    return game


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_imp_")
    try:
        data = os.path.join(tmp, "appdata")
        os.makedirs(data)
        game = build_scope(tmp)
        ss = scopes.discover(game)
        pkg = build_plugin_zip(os.path.join(tmp, "RuffnecKk-All-Plugins-v1.3.1.zip"))

        print("=== 1. 包内容解析（B2）===")
        plan = importer.analyze(pkg, ss[0])
        check("识别为 zip", plan["kind"] == "zip")
        check("识别出 2 个插件 dll",
              sorted(p["name"] for p in plan["plugins"] if not p.get("resource"))
              == ["d2rl-ruffneckk-floating-damage.dll", "d2rl-ruffneckk-mapsense.dll"],
              str([p["name"] for p in plan["plugins"]]))
        check("多层文件夹被正确下钻（.exe 归为未识别）",
              any(m.endswith("RuffnecKkMapSenseMapgen.exe") for m in plan["unrecognized"]),
              str(plan["unrecognized"]))
        check("识别出 2 个配置文件", len(plan["configs"]) == 2)
        check("识别出 1 个 patch", len(plan["patches"]) == 1)
        check("dll ↔ toml 自动配对成功",
              all(c.get("paired_plugin") for c in plan["configs"]),
              str([(c["name"], c.get("paired_plugin")) for c in plan["configs"]]))
        check("能读 metadata.json",
              plan["metadata"]["metadata"]["name"] == "RuffnecKk",
              str(plan["metadata"]))
        check("非发行包（无三件套）", not plan["is_release"])

        print("\n=== 2. 首次安装（B1/B4）===")
        r = importer.install(plan, ss[0], data, mode="skip")
        check("安装成功", r["ok"], str(r["errors"]))
        gdir = ss[0].path
        check("dll 落到 plugins/",
              os.path.isfile(os.path.join(gdir, "plugins", "d2rl-ruffneckk-mapsense.dll")))
        check("toml 落到 config/",
              os.path.isfile(os.path.join(gdir, "config", "ruffneckk-mapsense.toml")))
        check("json 落到 patches/",
              os.path.isfile(os.path.join(gdir, "patches", "ruffneckk-level-100-plus.json")))
        check("首次安装无冲突", not plan.get("conflicts"), str(plan.get("conflicts")))

        print("\n=== 3. 冲突三选（B3）===")
        plan2 = importer.analyze(pkg, ss[0])
        check("再次解析能预判冲突", len(plan2.get("conflicts", [])) == 5,
              str(plan2.get("conflicts")))
        r_skip = importer.install(plan2, ss[0], data, mode="skip")
        check("skip：全部跳过", len(r_skip["skipped"]) == 5 and not r_skip["plugins"]
              and not r_skip["configs"], str(r_skip["skipped"]))
        r_ren = importer.install(importer.analyze(pkg, ss[0]), ss[0], data, mode="rename")
        check("rename：保留两者（新文件加序号）",
              os.path.isfile(os.path.join(gdir, "plugins", "d2rl-ruffneckk-mapsense (1).dll")),
              str(r_ren["renamed"]))
        # 把改名产生的多余文件清掉，便于后续断言
        for n in list(r_ren["renamed"].values()):
            for sub in ("plugins", "config", "patches"):
                p = os.path.join(gdir, sub, n)
                if os.path.isfile(p):
                    os.remove(p)
        w(os.path.join(gdir, "plugins", "d2rl-ruffneckk-mapsense.dll"), "MZ OLD")
        r_ow = importer.install(importer.analyze(pkg, ss[0]), ss[0], data,
                                mode="overwrite", inherit_config=False)
        with open(os.path.join(gdir, "plugins", "d2rl-ruffneckk-mapsense.dll"), "rb") as f:
            content = f.read()
        check("overwrite：内容被替换", content == b"MZ mapsense", str(content))
        bk = os.path.join(data, "backups", "plugins")
        check("覆盖前归档留痕（不丢旧文件）",
              os.path.isdir(bk) and any(os.path.isfile(os.path.join(bk, d, "d2rl-ruffneckk-mapsense.dll"))
                                        for d in os.listdir(bk)),
              str(os.listdir(bk) if os.path.isdir(bk) else "无"))

        print("\n=== 4. 配置继承（B5：改过的值不能丢）===")
        # 用户在旧配置上改过值
        w(os.path.join(gdir, "config", "ruffneckk-mapsense.toml"),
          "# MapSense\nenabled = true\nscale = 9.9\nuser_added = 42\n")
        # 新包里的配置：scale 默认 1.5，新增 new_key，删除了 legacy_key
        r_inh = importer.install(importer.analyze(pkg, ss[0]), ss[0], data,
                                 mode="overwrite", inherit_config=True)
        text = open(os.path.join(gdir, "config", "ruffneckk-mapsense.toml"),
                    encoding="utf-8").read()
        rep = [i for i in r_inh["inherited"] if i["name"] == "ruffneckk-mapsense.toml"]
        check("继承报告已生成", bool(rep), str(r_inh["inherited"]))
        check("scale 保留你改过的 9.9（没被新默认 1.5 覆盖）",
              "scale = 9.9" in text, text.replace("\n", " | "))
        check("新配置的新增键出现（legacy_key 来自新版骨架）",
              "legacy_key" in text, text.replace("\n", " | "))
        check("你手工加的 user_added 被报告为「已移除」",
              "user_added" in rep[0]["removed"], str(rep[0]["removed"]))
        check("旧文件已归档留痕（移除的键不静默消失）",
              any(a["name"] == "ruffneckk-mapsense.toml" for a in r_inh["archived"]),
              str(r_inh["archived"]))
        check("注释骨架来自新文件（首行是 # MapSense）", text.startswith("# MapSense"))

        print("\n=== 5. JSON 配置继承（含 JSONC）===")
        old_json = os.path.join(gdir, "config", "BulkSkillPointAllocation.json")
        w(old_json, '{\n  // 老注释\n  "enabled": true,\n  "skillPointsPerCtrlClick": 25,\n  "gone": 1\n}\n')
        new_bytes = ('{\n  // 新注释\n  "enabled": true,\n  "skillPointsPerCtrlClick": 5,\n'
                     '  "confirmShiftAllocation": false\n}\n').encode("utf-8")
        merged, rep2 = importer.inherit(old_json, new_bytes)
        mtxt = merged.decode("utf-8")
        check("JSON：你改过的 25 被保留", '"skillPointsPerCtrlClick": 25' in mtxt,
              mtxt.replace("\n", " | "))
        check("JSON：新键出现", "confirmShiftAllocation" in mtxt)
        check("JSON：消失的键被报告", rep2["removed"] == ["gone"], str(rep2["removed"]))
        check("JSON：注释仍是新文件的（骨架取新）", "新注释" in mtxt and "老注释" not in mtxt)

        print("\n=== 6. 官方发行包识别与建档（默认值第 1 条）===")
        rel = build_release_zip(os.path.join(tmp, "D2RLoader-1.3.1-beta.zip"))
        rplan = importer.analyze(rel)
        check("识别为官方发行包", rplan["is_release"])
        check("列出三件套", len(rplan["release"]["files"]) == 3,
              str(rplan["release"]["files"]))
        check("提示 SHA-256 不在已知列表（沙盒包是假的）",
              any("已知官方列表" in w2 for w2 in rplan["warnings"]),
              str(rplan["warnings"]))
        before_packs = len(statepack.list_state_packs(data))
        res = importer.import_release(data, rel, ss[0], ss, game_dir=game)
        after_packs = statepack.list_state_packs(data)
        check("建档成功", len(after_packs) == before_packs + 1,
              f"{before_packs} -> {len(after_packs)}")
        pack = [p for p in after_packs if p["label"] not in (None,)][0]
        pdir = pack["path"]
        check("档案里含三件套", os.path.isfile(os.path.join(pdir, "loader", "D2RLoader.exe")))
        # 第 8 轮 I4：import_release 改为「仅三件套档案」——不再把**当前配置层**打进档案。
        # 这正是旧实现把「切换版本」变成「把文件换成它自己」的根因（三份档案三件套全同）。
        check("档案不再含范围配置层（I4 起只存三件套）",
              not os.path.isdir(os.path.join(pdir, "scopes")),
              str(sorted(os.listdir(pdir))))
        pm = statepack.read_manifest(pdir) or {}
        check("档案类型是「仅三件套」（kind=loader）", pm.get("kind") == "loader",
              str(pm.get("kind")))
        check("档案 manifest 的 scopes 为空", pm.get("scopes") == {}, str(pm.get("scopes")))
        check("出厂基线已保存（A4）",
              os.path.isfile(os.path.join(statepack.baselines_dir(data, "global"),
                                          "config", "d2rloader.toml")),
              str(res["baseline_note"]))
        bvals = statepack.baseline_values(data, "global", "d2rloader.toml")
        check("基线可读出官方默认值", bvals and bvals.get("max_level") == "99", str(bvals))

        print("\n=== 7. 7z 支持（B4）===")
        try:
            import py7zr
            sz = os.path.join(tmp, "pkg.7z")
            with py7zr.SevenZipFile(sz, "w") as zf:
                # 注意 py7zr 的签名是 writestr(data, arcname)，与 zipfile 相反
                zf.writestr("a = 1\n", "cfg/config/x.toml")
                zf.writestr("MZ dll", "cfg/plugins/some.dll")
            p7 = importer.analyze(sz)
            check("7z 可解析", len(p7["plugins"]) == 1 and len(p7["configs"]) == 1,
                  f"plugins={p7['plugins']} configs={p7['configs']}")
            check("7z 成员大小可读", p7["plugins"][0]["size"] > 0,
                  str(p7["plugins"][0]["size"]))
            r7 = importer.install(p7, ss[0], data, mode="skip")
            check("7z 内容可安装", r7["ok"] and
                  os.path.isfile(os.path.join(gdir, "plugins", "some.dll")), str(r7["errors"]))
        except ImportError:
            check("7z 支持（py7zr 缺失，已跳过）", True, "py7zr 未安装")

        print("\n=== 7b. 压缩包路径穿越防护（zip-slip）===")
        evil = os.path.join(tmp, "evil.zip")
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("plugins/../../pwned.dll", "MZ evil")
            zf.writestr("plugins/ok.dll", "MZ ok")
        pe = importer.analyze(evil)
        names = [p["name"] for p in pe["plugins"]]
        check("逃逸成员被拒绝安装（只装正常那个）", names == ["ok.dll"], str(names))
        check("逃逸成员出现在未识别清单",
              any("pwned.dll" in m for m in pe["unrecognized"]), str(pe["unrecognized"]))
        check("给出了路径穿越警告",
              any("跳出目标目录" in w2 for w2 in pe["warnings"]), str(pe["warnings"]))
        importer.install(pe, ss[0], data, mode="skip")
        check("紧邻游戏目录的上层没被写入",
              not os.path.isfile(os.path.join(os.path.dirname(gdir), "pwned.dll")),
              os.path.dirname(gdir))
        check("is_suspicious_member 判定正确",
              importer.is_suspicious_member("../x")
              and importer.is_suspicious_member("a/../../x")
              and importer.is_suspicious_member("/etc/x")
              and importer.is_suspicious_member("C:/x")
              and not importer.is_suspicious_member("a/b.txt")
              and not importer.is_suspicious_member("a/./b.txt"))

        print("\n=== 8. 不支持的类型给出明确错误 ===")
        try:
            importer.analyze(os.path.join(tmp, "nope.rar"))
            check("未知类型抛 PackageError", False)
        except importer.PackageError as e:
            check("未知类型抛 PackageError", True, str(e))
        bad = os.path.join(tmp, "notazip.zip")
        with open(bad, "wb") as f:
            f.write(b"this is definitely not a zip file")
        try:
            importer.analyze(bad)
            check("坏 zip 抛 PackageError", False)
        except importer.PackageError as e:
            check("坏 zip 抛 PackageError", True, str(e))
        try:
            importer.analyze(os.path.join(tmp, "gone.zip"))
            check("不存在的文件抛 PackageError", False)
        except importer.PackageError as e:
            check("不存在的文件抛 PackageError", True, str(e))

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
