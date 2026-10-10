# -*- coding: utf-8 -*-
"""反向验证：把 A1/A2 的关键实现改回旧行为，确认新断言会变红。

⚠️ 会临时改写 configview/plugin_library.py，跑完一定还原（atexit 双保险）。
"""
import atexit
import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "configview", "plugin_library.py")

ORIG = io.open(SRC, encoding="utf-8").read()
atexit.register(lambda: io.open(SRC, "w", encoding="utf-8",
                                newline="").write(ORIG))

MUTATIONS = [
    ("M1 目标查不到就退回 plugins\\（旧行为）→ 「未放置 / 不塞回 plugins」应红",
     "            dst_dir = td.get(tgt_name)",
     "            dst_dir = td.get(tgt_name) or plugins_dir"),
    ("M2 停用不照清单回收（旧行为：按 stem 猜）→ 「数据表被收回」应红",
     "                actions += self._reclaim_by_manifest(\n"
     "                    rec.get(\"files\") or [], td, backup_dir)",
     "                pass"),
    # ⚠️ 只把 `continue` 去掉是**不够**的：_doc 不在 target_dirs 里，
    #    照样查不到目录、照样「未放置」，断言还是绿。要真正模拟「说明文件
    #    被塞进游戏目录」，得把它改判成 plugins。
    ("M3 说明文件被塞进 plugins\\ → 「_doc 没被装进去」应红",
     "            if tgt_name == TARGET_DOC:\n                continue",
     "            if tgt_name == TARGET_DOC:\n                tgt_name = TARGET_PLUGINS"),
    ("M4 本体一律塞 plugins\\（旧行为）→ A3「补丁进 patches」「拒绝安装」应红",
     "            prim_dir = self._primary_dir(entry, target_dirs, plugins_dir,\n"
     "                                         config_dir)",
     "            prim_dir = plugins_dir"),
    # ⚠️ 复原「data 自动落盘」要连 `continue` 一起去掉，否则只是报完继续放
    ("M6 data 恢复自动落盘（旧行为）→ 「不自动落盘 / 清单 3 类」应红",
     "            if tgt_name in MANUAL_TARGETS:\n"
     "                where = td.get(tgt_name)\n"
     "                actions.append({\n"
     "                    \"file\": name,\n"
     "                    \"action\": \"未放置：%s 类文件不自动覆盖，需人工处理%s\"\n"
     "                              % (tgt_name,\n"
     "                                 \"，请自行放到 %s\" % where if where\n"
     "                                 else \"（本层没找到 mpq 覆盖目录，给不出落点）\")})\n"
     "                continue",
     "            pass"),
    # 记账但不落盘 = 停用时去删用户自己放的文件
    ("M7 data 没落盘却记进清单 → 「手工文件不被删」应红",
     "                                 else \"（本层没找到 mpq 覆盖目录，给不出落点）\")})\n"
     "                continue",
     "                                 else \"（本层没找到 mpq 覆盖目录，给不出落点）\")})\n"
     "                placed.append({\"target\": tgt_name, \"name\": name})\n"
     "                continue"),
    ("M5 sync_scope 不补非 plugins 目标 → A3「界面读得到已启用」应红",
     "            if not e[\"installed\"] and \\\n"
     "                    (e.get(\"target\") or TARGET_PLUGINS) != TARGET_PLUGINS:\n"
     "                d = self._primary_dir(e, target_dirs, plugins_dir)\n"
     "                nm = e.get(\"lib_name\") or \"\"\n"
     "                if d and nm and os.path.isfile(os.path.join(d, nm)):\n"
     "                    e[\"installed\"] = {\"enabled\": nm}",
     "            pass"),
]

WATCH = [
    "没给 data 目标时如实报「未放置」",
    "没给 patches 目标时同样不被塞进",
    "补丁进了 patches",
    "说明文件 _doc",
    "补丁被收回",
    "A3 补丁进了 patches",
    "A3 装好后界面读得到",
    "A3 目标目录没配置时拒绝安装",
    "数据表**不自动落盘**",
    "清单记了 3 类目标",
    "用户手工放的数据表",
]


def run():
    p = subprocess.run([sys.executable, os.path.join(HERE, "test_library_targets.py")],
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
