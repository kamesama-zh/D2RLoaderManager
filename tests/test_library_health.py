# -*- coding: utf-8 -*-
"""A4 库健康检查单测。全部在临时沙盒里跑，**不碰用户真实库**。

沙盒用 `atexit.register(shutil.rmtree, ...)` 清理——`try/finally` 在抛异常
或提前 return 时不执行，会把垃圾留在磁盘上。

## 要夹住的三条

1. 五类问题**各造一个**，扫描能分类型、带路径、带判据地报出来
2. ★ **同名 ≠ 重复**：sha256 不同的多版本**不能**被判成可清理的重复
   （用户要的就是同名多版本共存，判错等于删掉他特意留的旧版本）
3. ★ **清理 = 移走不是删除**：备份目录里必须真的有东西，原位置没了，
   且索引条目同步摘掉
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview import library_health                          # noqa: E402
from configview.plugin_library import PluginLibrary, library_dir  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def listdir_or(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def exists(p):
    return os.path.exists(p)


ROOT = tempfile.mkdtemp(prefix="libhealth-")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

DATA = os.path.join(ROOT, "appdata")
os.makedirs(DATA, exist_ok=True)
LIB = PluginLibrary(library_dir(DATA))
LIB.ensure_dirs()
BACKUPS = os.path.join(DATA, "backups")


def mkpkg(name, body=b"MZ" + b"\x00" * 40, extra=None):
    """造一个待入库的插件包（文件夹形态）。"""
    d = os.path.join(ROOT, "src", name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".dll"), "wb") as f:
        f.write(body)
    if extra:
        with open(os.path.join(d, extra), "wb") as f:
            f.write(b"x")
    return os.path.join(d, name + ".dll")


def types_of(res):
    return sorted({i["type"] for i in res["issues"]})


def find(res, kind, key=None):
    for i in res["issues"]:
        if i["type"] == kind and (key is None or i["key"] == key):
            return i
    return None


# =============== 1. 造五类问题 ===============
# 1a 正常条目（不该被报）
good = LIB.import_file(mkpkg("good"), name_hint="good")
# 1b 真重复：内容完全相同的两份（sha256 一样）
dup_a = LIB.import_file(mkpkg("dupone", b"MZ" + b"\x01" * 40), name_hint="dupone")
dup_b = LIB.import_file(mkpkg("dupone", b"MZ" + b"\x01" * 40), name_hint="dupone")
# 1c 同名多版本：内容不同（**合法共存，不能被判成重复**）
mv_a = LIB.import_file(mkpkg("multi", b"MZ" + b"\x02" * 40), name_hint="multi")
mv_b = LIB.import_file(mkpkg("multi", b"MZ" + b"\x03" * 40), name_hint="multi")
# 1d 空文件夹
empty_dir = LIB.pkg_dir("emptyone")
os.makedirs(empty_dir, exist_ok=False) if False else os.makedirs(empty_dir)
# 1e 孤儿文件夹：有文件，但索引里没这条
orphan_dir = LIB.pkg_dir("orphanone")
os.makedirs(orphan_dir, exist_ok=True)
with open(os.path.join(orphan_dir, "orphanone.dll"), "wb") as f:
    f.write(b"MZ" + b"\x04" * 40)
# 1f 旧结构残留：直接往库根扔一个 dll（不进索引）
with open(os.path.join(LIB.payload_dir, "legacy-one.dll"), "wb") as f:
    f.write(b"MZ" + b"\x05" * 40)
# 1g 僵尸条目：入库后把本体文件删掉
zom = LIB.import_file(mkpkg("zombie"), name_hint="zombie")
os.remove(LIB.lib_path(zom["lib_name"], zom))

res = library_health.scan(LIB)
check("扫描返回 ok", res.get("ok"), str(res)[:200])
check("★ 五类问题都报出来了（僵尸/重复/旧结构/空目录/孤儿）",
      set(["zombie", "duplicate", "legacy", "empty_dir", "orphan"]
          ).issubset(types_of(res)), str(types_of(res)))
check("★ 正常条目**没有**被误报",
      not [i for i in res["issues"] if i["key"] == good["lib_name"]],
      str([i["key"] for i in res["issues"]]))

# =============== 2. ★ 同名 ≠ 重复（最要紧的一条）===============
mv_issues = [i for i in res["issues"]
             if i["type"] == "duplicate" and i["key"] == mv_a["lib_name"]]
check("★ 同名但内容不同的多版本**不被判成重复**（不会删掉你留的旧版本）",
      not mv_issues, str(mv_issues))
check("★ 多版本被当成提示（notes）报出来，而不是问题",
      any("multi" in (n or "") for n in res.get("notes") or []),
      str(res.get("notes")))
dup_issue = find(res, "duplicate")
check("★ 真重复（sha256 相同）确实被判成可清理",
      dup_issue is not None and dup_issue["cleanable"], str(dup_issue))

# =============== 3. 判据与路径齐全（界面要能逐条核对）===============
check("★ 每条都带了路径与判据（不是只给个名字）",
      all(i.get("path") and i.get("reason") for i in res["issues"]),
      str([i for i in res["issues"] if not (i.get("path") and i.get("reason"))]))
check("★ 孤儿文件夹**不可清理**（可能有人手工放的东西）",
      find(res, "orphan", "orphanone") is not None
      and not find(res, "orphan", "orphanone")["cleanable"])
check("★ 空文件夹可清理",
      find(res, "empty_dir", "emptyone") is not None
      and find(res, "empty_dir", "emptyone")["cleanable"])

# =============== 4. 清理 = 移走，不是删除 ================
before_entries = len(LIB.load_index()["entries"])
picks = [
    {"type": "duplicate", "key": dup_b["lib_name"]},
    {"type": "empty_dir", "key": "emptyone"},
    {"type": "legacy", "key": "legacy-one.dll"},
    {"type": "zombie", "key": zom["lib_name"]},
]
r = library_health.clean(LIB, picks, BACKUPS)
check("清理返回 ok（没有失败项）", r.get("ok"), str(r))
check("★ 备份目录里**真的有东西**（清理=移走，不是删除）",
      bool(r.get("backup_dir")) and os.path.isdir(r["backup_dir"])
      and any(listdir_or(os.path.join(r["backup_dir"], d))
              for d in listdir_or(r["backup_dir"])),
      str(r.get("backup_dir")))
check("★ 原位置没了：空目录已移走", not exists(empty_dir), str(empty_dir))
check("★ 原位置没了：库根的旧结构文件已移走",
      not exists(os.path.join(LIB.payload_dir, "legacy-one.dll")))
# ⚠️ 只有「真重复」和「僵尸」会摘索引：旧结构残留与空目录本来就不在索引里。
#    所以是 -2 不是 -4（我第一版写成 -3，是我自己数错了，不是实现错）。
check("★ 索引条目被同步摘掉（真重复 + 僵尸 = 2 条）",
      len(LIB.load_index()["entries"]) == before_entries - 2,
      "%d -> %d" % (before_entries, len(LIB.load_index()["entries"])))
check("★ 写了 report.json，记着移了什么",
      os.path.isfile(os.path.join(r["backup_dir"], "report.json")),
      str(listdir_or(r["backup_dir"])))
check("★ 库本体没被误删（good 还在）",
      exists(LIB.lib_path(good["lib_name"], good)))
check("★ 多版本两份都还在（清理没伤及无辜）",
      exists(LIB.lib_path(mv_a["lib_name"], mv_a))
      and exists(LIB.lib_path(mv_b["lib_name"], mv_b)))
check("★ 孤儿文件夹没被动（只报告不清）",
      exists(orphan_dir) and exists(os.path.join(orphan_dir, "orphanone.dll")))

# =============== 5. 清理后再扫：问题应减少 ================
res2 = library_health.scan(LIB)
check("★ 清理后：僵尸/重复/空目录/旧结构都不再报",
      not [i for i in res2["issues"]
           if i["type"] in ("zombie", "duplicate", "legacy", "empty_dir")],
      str([(i["type"], i["key"]) for i in res2["issues"]]))
check("★ 清理后：孤儿仍在（本来就不清它）",
      find(res2, "orphan", "orphanone") is not None)

# =============== 6. 不信任调用方给的清单 ================
r3 = library_health.clean(LIB, [{"type": "orphan", "key": "orphanone"}],
                          BACKUPS)
check("★ 选了「只报告不清」的类型会被拒绝（不是照单全收）",
      r3.get("failed") and not r3.get("done"), str(r3))
r4 = library_health.clean(LIB, [{"type": "empty_dir", "key": "根本不存在"}],
                          BACKUPS)
check("★ 已经不存在的项会被拒绝（界面显示旧列表也不误伤）",
      r4.get("failed") and not r4.get("done"), str(r4))

bad = 0
for name, ok, detail in _results:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> %s" % detail) if (detail and not ok) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), len(_results) - bad, bad))
sys.exit(1 if bad else 0)
