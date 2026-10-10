# -*- coding: utf-8 -*-
"""反向验证：把 A4 的关键实现改坏，确认断言会变红。

⚠️ 会临时改写 configview/library_health.py，跑完一定还原（atexit 双保险）。
"""
import atexit
import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "configview", "library_health.py")

ORIG = io.open(SRC, encoding="utf-8").read()
atexit.register(lambda: io.open(SRC, "w", encoding="utf-8",
                                newline="").write(ORIG))

MUTATIONS = [
    # ★ 最要紧的一条：同名就判重复 → 会删掉用户特意留的旧版本
    ("M1 按「同名」判重复（错误做法）→ 「多版本不被判成重复」应红",
     "        s = e.get(\"sha256\")\n        if s:\n            by_sha.setdefault(s, []).append(e)",
     "        s = (e.get(\"stem\") or \"\").lower()\n        if s:\n            by_sha.setdefault(s, []).append(e)"),
    # ★ 清理变成真删
    ("M2 清理改真删（不是移走）→ 「备份目录里真的有东西」应红",
     "    shutil.move(src, dst)",
     "    (os.remove(src) if os.path.isfile(src) else shutil.rmtree(src))"),
    ("M3 把孤儿也列为可清理 → 「孤儿文件夹不可清理」应红",
     'CLEANABLE = ("zombie", "duplicate", "legacy", "empty_dir")',
     'CLEANABLE = ("zombie", "duplicate", "legacy", "empty_dir", "orphan")'),
    # ★ 绕过「先重新扫一遍」的闸门，照单全收调用方给的清单
    ("M4 不做可清理闸门（照单全收）→ 「只报告不清的类型会被拒绝」应红",
     "        if i[\"cleanable\"]:",
     "        if True:"),
]

WATCH = [
    "多版本**不被判成重复**",
    "备份目录里**真的有东西**",
    "孤儿文件夹**不可清理**",
    "选了「只报告不清」的类型会被拒绝",
    "已经不存在的项会被拒绝",
]


def run():
    p = subprocess.run([sys.executable, os.path.join(HERE, "test_library_health.py")],
                       cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return (p.stdout or "") + (p.stderr or "")


def status(out, name):
    for line in out.split("\n"):
        if name in line:
            return "红" if line.strip().startswith("FAIL") else "绿"
    return "??"


base = run()
print("== 基线（未改坏）==")
for w in WATCH:
    print("   %-38s %s" % (w, status(base, w)))
print()

for title, old, new in MUTATIONS:
    if old not in ORIG:
        print("!! 变异点没找到：%s" % title)
        continue
    io.open(SRC, "w", encoding="utf-8", newline="").write(ORIG.replace(old, new, 1))
    out = run()
    print("== %s ==" % title)
    for w in WATCH:
        print("   %-38s %s" % (w, status(out, w)))
    print()

io.open(SRC, "w", encoding="utf-8", newline="").write(ORIG)
print("已还原源码：", io.open(SRC, encoding="utf-8").read() == ORIG)
