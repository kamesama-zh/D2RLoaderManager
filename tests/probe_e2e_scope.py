# -*- coding: utf-8 -*-
"""沙盒实测：用真实实验包，跑「扫描 -> 入库 -> 启用 -> 停用 -> 删库」全链路。

只读真实样本（复制到沙盒），不碰用户的真实库与真实游戏目录。
判据：每一步的**磁盘实况**，不看 action 文案。
"""
import atexit
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from configview import plugin_package, plugin_rules  # noqa: E402
from configview.plugin_library import PluginLibrary  # noqa: E402
from web import api  # noqa: E402

RULES = plugin_rules.load_modules(os.path.join(ROOT, "configview", "rules"))["rules"]
SAMPLE = os.path.join(ROOT, "实验用插件包", "for d2rloader")

sandbox = tempfile.mkdtemp(prefix="probe_e2e_")
atexit.register(shutil.rmtree, sandbox, ignore_errors=True)

lib = PluginLibrary(os.path.join(sandbox, "plugin-library"))
game = os.path.join(sandbox, "game")
scope = os.path.join(game, "d2rloader")
plugins_dir = os.path.join(scope, "plugins")
config_dir = os.path.join(scope, "config")
patches_dir = os.path.join(scope, "patches")
data_dir = os.path.join(game, "data")
for d in (plugins_dir, config_dir, patches_dir, data_dir):
    os.makedirs(d, exist_ok=True)

CASES = ["LvlPrestDifficultyFiles",      # dll + txt(target=data)
         "AttackSpeedUncap",             # dll + toml(target=config)
         "Disable Legacy Local Blood Censorship"]  # patches: 只有 json

print("沙盒:", sandbox)
i = 0
for case in CASES:
    i += 1
    src = os.path.join(SAMPLE, case)
    res = plugin_package.scan_package(src, RULES)
    pkg = res["packages"][0]
    print("\n" + "=" * 72)
    print("### 用例 %d: %s" % (i, case))
    print("### 扫描判定: kind=%s target=%s" % (pkg["kind"], pkg["target"]))
    for it in pkg["items"]:
        print("###   %-10s %-9s -> %s" % (it["kind"], it["target"], it["name"]))

    # 逐文件复制入库（模拟 _import_one_package 的核心动作）
    primary = pkg["items"][0]
    extras = []
    for it in pkg["items"][1:]:
        extras.append({"name": it["name"], "path": it["path"],
                       "shape": it["shape"], "target": it["target"],
                       "role": it["role"]})
    e = lib.import_file(primary["path"],
                        name_hint=os.path.splitext(primary["name"])[0],
                        extras=extras)
    idx = lib.load_index()
    ent = lib.find_entry(idx, e["lib_name"])
    ent["target"] = pkg["target"]
    ent["extras"] = [{"name": x["name"], "shape": x["shape"],
                      "target": x["target"], "role": x["role"]} for x in extras]
    lib.save_index(idx)
    print("### 库内 pkgs/%s/ :" % e.get("pkg_dir"),
          sorted(os.listdir(lib.pkg_dir(e["pkg_dir"]))))

    # 启用
    r = lib.set_installed(e["lib_name"], True, plugins_dir,
                          config_dir=config_dir)
    print("### 启用 ok=%s" % r.get("ok"))
    for a in r.get("actions", []):
        print("###   action: %s -> %s" % (a.get("file"), a.get("action")))
    print("### 启用后磁盘:")
    print("###   plugins/ :", sorted(os.listdir(plugins_dir)))
    print("###   config/  :", sorted(os.listdir(config_dir)))
    print("###   patches/ :", sorted(os.listdir(patches_dir)))
    print("###   data/    :", sorted(os.listdir(data_dir)))

    # 停用
    r2 = lib.set_installed(e["lib_name"], False, plugins_dir,
                           config_dir=config_dir)
    print("### 停用 ok=%s" % r2.get("ok"))
    print("### 停用后磁盘:")
    print("###   plugins/ :", sorted(os.listdir(plugins_dir)))
    print("###   config/  :", sorted(os.listdir(config_dir)))
    print("###   patches/ :", sorted(os.listdir(patches_dir)))
    print("###   data/    :", sorted(os.listdir(data_dir)))

    # 删库
    pkgd = lib.pkg_dir(e["pkg_dir"])
    lib.remove(e["lib_name"])
    print("### 删库后 pkgs 文件夹还在吗:", os.path.isdir(pkgd),
          "内容:", os.listdir(pkgd) if os.path.isdir(pkgd) else "-")
