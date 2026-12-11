# -*- coding: utf-8 -*-
"""发布产物自检：`release/` 里的清单与分片互相印证，别把坏包传上去。

## 为什么上传前一定要跑

包里 595 MB / 8,079 条，传上去再发现问题，代价是「删 release → 重传 595 MB」；
而这三项校验只要十几秒：

1. `pack.json` 里记的 `manifest.sha256` / `bytes` 是否与 `manifest.json` 实际一致；
2. `parts[]` 里每个分片的 `bytes` / `sha256` 是否与磁盘一致（这一步要真算 sha256）；
3. 分片个数 == `partCount`；清单 `files` 条数 == `pack.json` 的 `entries`；
4. 清单 `formatVersion` 必须是 2（官方清单是 1，客户端只认改版清单）。

任一项不符直接返回 1 —— **不上传**。

## 用法

    .venv/Scripts/python.exe tools/_verify_release.py
    .venv/Scripts/python.exe tools/_verify_release.py --release-dir release
    .venv/Scripts/python.exe tools/_verify_release.py --no-hash    # 只对大小，快速
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

PASS, FAIL = [], []


def check(cond, msg, detail=""):
    (PASS if cond else FAIL).append(msg)
    print(("  ok   " if cond else "  FAIL ") + msg + (("  -> " + detail) if detail else ""))


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv):
    rel = os.path.join(ROOT, "release")
    do_hash = True
    for i, a in enumerate(argv):
        if a == "--release-dir" and i + 1 < len(argv):
            rel = os.path.abspath(argv[i + 1])
        if a == "--no-hash":
            do_hash = False

    pj = os.path.join(rel, "pack.json")
    mj = os.path.join(rel, "manifest.json")
    print("== 发布产物自检：%s ==" % rel)

    check(os.path.isfile(pj), "有 pack.json", pj)
    check(os.path.isfile(mj), "有 manifest.json", mj)
    if FAIL:
        print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
        return 1

    with io.open(pj, encoding="utf-8") as f:
        pack = json.load(f)
    with io.open(mj, encoding="utf-8") as f:
        man = json.load(f)

    # ---- 1. 清单自身 ----
    check(man.get("formatVersion") == 2, "清单 formatVersion == 2（客户端只认改版清单）",
          str(man.get("formatVersion")))
    files = man.get("files") or []
    check(bool(files), "清单里有 files", "%d 条" % len(files))

    mi = pack.get("manifest") or {}
    real_bytes = os.path.getsize(mj)
    check(real_bytes == mi.get("bytes"), "清单字节数与 pack.json 记录一致",
          "实际 %d / 记录 %s" % (real_bytes, mi.get("bytes")))
    if do_hash:
        h = sha256_of(mj)
        check(h == (mi.get("sha256") or "").lower(), "清单 sha256 与 pack.json 记录一致",
              "实际 %s…" % h[:16])

    check(len(files) == (mi.get("entries") or -1), "清单条数与 pack.json entries 一致",
          "%d / %s" % (len(files), mi.get("entries")))

    # ---- 2. 分片 ----
    parts = pack.get("parts") or []
    check(bool(parts), "pack.json 里有 parts", "%d 个分片" % len(parts))
    check(len(parts) == (pack.get("partCount") or -1), "分片个数 == partCount",
          "%d / %s" % (len(parts), pack.get("partCount")))

    total = 0
    for p in parts:
        name = str(p.get("file") or "")
        ap = os.path.join(rel, name.replace("/", os.sep))
        if not os.path.isfile(ap):
            check(False, "分片存在：%s" % name, "缺文件")
            continue
        real = os.path.getsize(ap)
        total += real
        check(real == p.get("bytes"), "分片字节数：%s" % name,
              "实际 %d / 记录 %s" % (real, p.get("bytes")))
        if do_hash:
            h = sha256_of(ap)
            check(h == (p.get("sha256") or "").lower(), "分片 sha256：%s" % name,
                  "实际 %s…" % h[:16])

    check(total == (pack.get("totalPackedBytes") or -1),
          "分片总字节 == totalPackedBytes",
          "%d / %s" % (total, pack.get("totalPackedBytes")))

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    if not FAIL:
        print("可上传：tag 建议 v%s（patchVersion）· 单分片 %.1f MB"
              % (pack.get("patchVersion") or man.get("patchVersion"),
                 total / 1048576.0))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
