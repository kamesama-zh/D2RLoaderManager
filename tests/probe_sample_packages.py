# -*- coding: utf-8 -*-
"""把「实验用插件包/for d2rloader」下每个包交给程序自己的扫描器，看识别结果。

只读。回答：
- 每个包被判成什么 kind / target（本体走哪、附属走哪）
- 哪些是 patches 类（json）
- 哪些包有「未识别」项
- 哪些包当前会被"当成本体入库"但其实没有 dll
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from configview import plugin_package, plugin_rules  # noqa: E402

RULES_DIR = os.path.join(ROOT, "configview", "rules")
SAMPLE = os.path.join(ROOT, "实验用插件包", "for d2rloader")

mods = plugin_rules.load_modules(RULES_DIR)
rules = mods["rules"]
print("== 已加载规则模块:", [m["module"] for m in mods["modules"]])
print("== 规则条数:", len(rules))
print("== 被跳过:", mods.get("skipped"))
print()

dirs = sorted(d for d in os.listdir(SAMPLE)
              if os.path.isdir(os.path.join(SAMPLE, d)))
print("== 共 %d 个样本包 ==\n" % len(dirs))

stat = {"primary": 0, "patches": 0, "none": 0}
for d in dirs:
    res = plugin_package.scan_package(os.path.join(SAMPLE, d), rules)
    pkgs = res["packages"]
    unm = res.get("unmatched") or []
    if not pkgs:
        stat["none"] += 1
        print("[%s] 未识别出包；unmatched=%s"
              % (d, [(u["name"], u["reason"]) for u in unm]))
        continue
    for p in pkgs:
        kind = p["kind"]
        stat["patches" if kind != plugin_rules.KIND_PRIMARY else "primary"] += 1
        items = [(it["name"], it["kind"], it["target"]) for it in p["items"]]
        print("[%s] kind=%s target=%s readme=%s"
              % (d, kind, p["target"], bool(p.get("readme"))))
        for n, k, t in items:
            print("      %-14s %-12s -> %s" % (k, t, n))
        for u in (p.get("unmatched") or []):
            print("      未识别: %s (%s)" % (u["name"], u["reason"]))

print("\n== 汇总 ==")
print("  识别为 primary:", stat["primary"])
print("  识别为非 primary(patches 等):", stat["patches"])
print("  完全没识别出包:", stat["none"])
