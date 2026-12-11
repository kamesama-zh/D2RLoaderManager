# -*- coding: utf-8 -*-
"""只读：打印某台机器当前的对齐计划里「删除候选」的明细。

用途：D4 验证前先看清「要删的到底是什么」——是文件还是目录、多大、在哪。
**只读**：不执行、不写盘、不改任何东西。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_manifest as rm   # noqa: E402
from configview import remote_plan as rp      # noqa: E402


def main(argv):
    game = argv[1] if len(argv) > 1 else "H:/gamess/Diablo3.3"
    mpath = os.path.join(ROOT, "release", "manifest.json")
    doc, sha = rp.manifest_fingerprint(mpath)
    mod = (doc.get("mod") or {}).get("name") or ""
    disk = rp.scan_disk(game, rm.managed_roots(mod), with_hash=False)
    plan = rp.build_plan(doc, disk, manifest_sha=sha, game_dir=game,
                         ignore=rp.load_ignore(rp.ignore_path(
                             os.path.join(ROOT, "state"))),
                         mode="size", manifest_file=mpath)
    cands = plan.get("deleteCandidates") or []
    print("游戏目录：%s" % os.path.abspath(game))
    print("候选 %d 项，合计 %.1f MB" % (
        len(cands), sum(c.get("bytes") or 0 for c in cands) / 1048576.0))
    for c in cands:
        abs_p = os.path.join(game, c["path"].replace("/", os.sep))
        real = ("目录" if os.path.isdir(abs_p) else
                "文件" if os.path.isfile(abs_p) else "不存在")
        print("  [%-8s] %-7s %-8s %10.1f KB  %s"
              % (c.get("group"), c.get("kind"), real,
                 (c.get("bytes") or 0) / 1024.0, c["path"]))
        print("            默认勾选=%s  说明：%s"
              % (c.get("defaultSelected"), c.get("reason")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
