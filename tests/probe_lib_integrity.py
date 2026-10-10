# -*- coding: utf-8 -*-
"""只读探针：核对插件库「索引条目」与「pkgs/ 实际文件夹」的一致性。

不改任何文件。回答三个问题：
1. 索引里有多少条目？pkgs/ 下有多少文件夹？两边对不上的是哪些？
2. 每个 pkg 文件夹里到底有几种文件？缺 dll 的是哪些（僵尸条目）？
3. 有没有空文件夹 / 索引指向但文件夹已不存在的情况？
"""
import json
import os
import sys

LIB = os.path.join(os.environ.get("APPDATA", ""),
                   "D2RLoader管理器", "plugin-library")
PKGS = os.path.join(LIB, "pkgs")
IDX = os.path.join(LIB, "index.json")

if not os.path.isdir(LIB):
    print("NO_LIB:", LIB)
    sys.exit(1)

with open(IDX, "r", encoding="utf-8") as f:
    idx = json.load(f)
entries = idx.get("entries", [])
print("== 索引条目数:", len(entries))

dirs = sorted(d for d in os.listdir(PKGS)
              if os.path.isdir(os.path.join(PKGS, d)))
print("== pkgs 文件夹数:", len(dirs))

# 索引里登记的 pkg_dir
idx_pkgs = [e.get("pkg_dir") for e in entries]
print("== 索引里没有 pkg_dir 的条目数(旧结构):",
      sum(1 for p in idx_pkgs if not p))

print("\n-- 有文件夹但索引没登记 --")
for d in dirs:
    if d not in idx_pkgs:
        print("   ORPHAN_DIR:", d)

print("\n-- 索引登记了但文件夹不存在 --")
for e in entries:
    p = e.get("pkg_dir")
    if p and not os.path.isdir(os.path.join(PKGS, p)):
        print("   MISSING_DIR:", p, "<-", e.get("lib_name"))

print("\n-- pkg 文件夹内容分类 --")
no_dll, empty_dir, only_dll, full = [], [], [], []
for d in dirs:
    full_dir = os.path.join(PKGS, d)
    files = []
    for dp, dn, fn in os.walk(full_dir):
        for f in fn:
            files.append(os.path.relpath(os.path.join(dp, f), full_dir))
    if not files:
        empty_dir.append(d)
        continue
    has_dll = any(f.lower().endswith(".dll") for f in files)
    if not has_dll:
        no_dll.append((d, len(files)))
    elif len(files) == 1:
        only_dll.append(d)
    else:
        full.append((d, len(files)))

print("空文件夹 (%d): %s" % (len(empty_dir), empty_dir))
print("\n缺 dll 的僵尸条目 (%d):" % len(no_dll))
for d, n in no_dll:
    print("   ", d, "文件数=", n)
print("\n只有 dll 一个文件 (%d):" % len(only_dll))
for d in only_dll:
    print("   ", d)
print("\n含 dll + 其它文件 (%d):" % len(full))
for d, n in sorted(full, key=lambda x: x[1]):
    print("   ", d, "文件数=", n)

# 库根下平铺的 dll（旧结构残留）
print("\n-- 库根下平铺的 dll（旧结构残留）--")
for fn in sorted(os.listdir(LIB)):
    if fn.lower().endswith(".dll"):
        print("   ", fn)
