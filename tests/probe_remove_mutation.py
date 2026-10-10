# -*- coding: utf-8 -*-
"""反向验证：把 remove() 的三处改动分别改回旧行为，确认新断言会变红。

⚠️ 会临时改写 configview/plugin_library.py，跑完一定还原（atexit + try/finally 双保险）。
"""
import atexit
import io
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "configview", "plugin_library.py")

ORIG = io.open(SRC, encoding="utf-8").read()


def _restore():
    io.open(SRC, "w", encoding="utf-8", newline="").write(ORIG)


atexit.register(_restore)

MUTATIONS = [
    ("M1 只删 dll 不删整包目录（旧行为）→ 「不留空文件夹」应红",
     "            shutil.rmtree(pkg)\n            removed_pkg = True",
     "            removed_pkg = True"),
    ("M2 备份只拷 dll（旧行为）→ 「整包备份」应红",
     "                shutil.copytree(pkg, dest)",
     "                pass"),
    ("M3 删库条目不清安装清单 → 「清单不留记录」应红",
     '        dropped = self._manifest_drop_all(entry["lib_name"])',
     "        dropped = 0"),
]

WATCH = [
    "删除前已**整包**备份",
    "删除后整包目录也没了",
    "删除后安装清单里也不留该插件的记录",
]


def run_test():
    p = subprocess.run([sys.executable, os.path.join(HERE, "test_plugin_library.py")],
                       cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return (p.stdout or "") + (p.stderr or "")


def status(out, name):
    for line in out.split("\n"):
        if name in line:
            return "红" if line.strip().startswith("FAIL") else "绿"
    return "??"


# 先跑一遍未改坏的，确认三条都是绿（否则反向验证本身没意义）
base = run_test()
print("== 基线（未改坏）==")
for w in WATCH:
    print("   %-40s %s" % (w, status(base, w)))
print()

ok = True
for title, old, new in MUTATIONS:
    if old not in ORIG:
        print("!! 变异点没找到：%s" % title)
        ok = False
        continue
    io.open(SRC, "w", encoding="utf-8", newline="").write(ORIG.replace(old, new, 1))
    out = run_test()
    print("== %s ==" % title)
    for w in WATCH:
        st = status(out, w)
        print("   %-40s %s" % (w, st))
    print()

_restore()
print("已还原源码：", io.open(SRC, encoding="utf-8").read() == ORIG)
