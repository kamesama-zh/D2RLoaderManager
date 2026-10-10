# -*- coding: utf-8 -*-
"""在**真实游戏目录**上核对 target_dirs() / find_mpq_dir() 的解析结果（只读）。

不写任何文件，只打印。用来确认「模组层 data 目标」和「全局层没有 data 目标」
这两条是磁盘事实，不是我拍脑袋推的。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview.plugin_manager import PluginManager, find_mpq_dir  # noqa: E402

GAME = r"H:\gamess\Diablo3.3"
CASES = [
    ("全局层", os.path.join(GAME, "d2rloader")),
    ("模组层 ESR", os.path.join(GAME, "Mods", "Eastern_Sun_Resurrected", "d2rloader")),
    ("模组层 副本（mpq 名 ≠ 文件夹名）",
     os.path.join(GAME, "Mods", "Eastern_Sun_Resurrected - 副本", "d2rloader")),
]

for label, root in CASES:
    print("=== %s ===" % label)
    print("  范围目录存在：%s" % os.path.isdir(root))
    pm = PluginManager(root)
    td = pm.target_dirs()
    for k in ("plugins", "config", "patches", "data"):
        v = td.get(k)
        if v is None:
            print("  %-8s → （无目标）" % k)
        else:
            print("  %-8s → %s   存在=%s" % (k, v, os.path.isdir(v)))
            if k == "data" and os.path.isdir(v):
                n = len([f for f in os.listdir(v) if f.lower().endswith(".txt")])
                print("           txt 文件数 = %d" % n)
    print("  find_mpq_dir(上一层) = %s"
          % find_mpq_dir(os.path.dirname(root)))
    print()
