# -*- coding: utf-8 -*-
"""临时诊断：清单里 files 与 configPolicy.ifMissing 的路径交集有多大。

为什么重要：`_run_writes` 会用 `os.replace` 把 staging 里的文件**移走**，
而 `_run_config` 的 ifMissing 分支又去 staging 取同一个 key。交集非空时，
全新机（该文件确实缺失）必然 FileNotFoundError —— 旧机上文件在，
ifMissing 的 op 不是 write，所以永远踩不到。这是 2026-12-12 全新机演练挖出的。
"""
import json
import os

M = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "release", "manifest.json")
d = json.load(open(M, encoding="utf-8"))


def norm(p):
    if isinstance(p, str):
        s = p
    else:
        s = (p or {}).get("path", "")
    return s.replace("\\", "/").lower()


files = {norm(f["path"]): f for f in d["files"]}
cp = d.get("configPolicy") or {}
im = [norm(x) for x in (cp.get("ifMissing") or [])]
en = [norm(x) for x in (cp.get("ensure") or [])]
print("files %d | ifMissing %d | ensure %d" % (len(files), len(im), len(en)))
ov = [p for p in im if p in files]
print("files ∩ ifMissing = %d" % len(ov))
for p in ov[:20]:
    print("   ", p)
print("files ∩ ensure = %d" % len([p for p in en if p in files]))
print("ifMissing 样例：", im[:3])
