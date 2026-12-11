# -*- coding: utf-8 -*-
"""生成对齐计划（T5）：`manifest.json` + 磁盘扫描 → 三段动作 + 两组删除候选。

**只读**：不写游戏目录、不动 `state/remoteignore.json`（除非显式 `--keep-all`
或 `--clear-keep`）。执行（staging / rename / 回滚）属 T7。

## 用法

```
.venv/Scripts/python.exe tools/build_plan.py
.venv/Scripts/python.exe tools/build_plan.py --mode size        # 只比大小，快
.venv/Scripts/python.exe tools/build_plan.py --json plan.json   # 落盘给界面/工单
.venv/Scripts/python.exe tools/build_plan.py --keep-all         # 把候选全记为保留
.venv/Scripts/python.exe tools/build_plan.py --clear-keep       # 清空保留记忆
```

游戏目录与清单的默认来源：
- 游戏目录：`settings.json` 的 `game_dir`（没有就报错，不猜）
- 清单：`release/manifest.json`
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_manifest as rm  # noqa: E402
from configview import remote_plan as rp  # noqa: E402


def _settings_game_dir():
    path = os.path.join(ROOT, "settings.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return (json.load(f) or {}).get("game_dir") or ""
    except (OSError, ValueError):
        return ""


def _mb(n):
    return "%.1f MB" % (n / 1048576.0)


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成 D2R 改版对齐计划（只读）")
    ap.add_argument("--game", default="", help="游戏根目录（默认取 settings.json）")
    ap.add_argument("--manifest", default=os.path.join(ROOT, "release",
                                                       "manifest.json"))
    ap.add_argument("--mode", choices=("hash", "size"), default="hash",
                    help="hash=逐文件算哈希（慢但准）；size=只比大小")
    ap.add_argument("--json", default="", help="把完整计划写到这个路径")
    ap.add_argument("--keep-all", action="store_true",
                    help="把本次所有候选记为「保留」（模拟玩家点「全部保留」）")
    ap.add_argument("--clear-keep", action="store_true", help="清空保留记忆")
    ap.add_argument("--top", type=int, default=8, help="每组最多展示几条")
    args = ap.parse_args(argv)

    game = args.game or _settings_game_dir()
    if not game:
        print("✗ 没有游戏目录：用 --game 指定，或在 settings.json 里配 game_dir")
        return 2
    game = os.path.abspath(game)
    if not os.path.isdir(game):
        print("✗ 游戏目录不存在：%s" % game)
        return 2

    if args.clear_keep:
        got = rp.clear_ignore()
        print("已清空保留记忆：%d 项（%s）" % (got["removed"], got["path"]))

    doc, sha = rp.manifest_fingerprint(args.manifest)
    mod_name = (doc.get("mod") or {}).get("name") or ""
    if not mod_name:
        print("✗ 清单里没有 mod.name，无法确定受管子树")
        return 2

    roots = rm.managed_roots(mod_name)
    print("游戏目录：%s" % game)
    print("清单：%s（%s / %d 条 / sha256 %s…）"
          % (os.path.basename(args.manifest), doc.get("patchVersion") or "?",
             len(doc.get("files") or []), sha[:16]))
    print("受管子树：%s" % ", ".join(roots))
    print("扫描中（mode=%s）…" % args.mode)

    t0 = time.time()
    disk = rp.scan_disk(game, roots, with_hash=(args.mode != "size"))
    t_scan = time.time() - t0
    print("扫描完成：受管 %d 个文件，残留 %d 个，失败 %d 个，用时 %.1f 秒"
          % (len(disk["managed"]), len(disk["residue"]), len(disk["errors"]), t_scan))

    plan = rp.build_plan(doc, disk, manifest_sha=sha, game_dir=game,
                         ignore=rp.load_ignore(), mode=args.mode,
                         manifest_file=args.manifest)

    seg = plan["segments"]
    c = plan["counts"]
    print("")
    print("── 三段动作（执行顺序即列出顺序）──")
    print("  ① 基线补齐 %d 个（%s）"
          % (len(seg[rp.SEG_BASELINE]), _mb(sum(a["size"] for a in seg[rp.SEG_BASELINE]))))
    for a in seg[rp.SEG_BASELINE][:args.top]:
        print("     %-8s %s  ← %s" % (a["op"], a["path"], a["reason"]))
    print("  ② 增量写入 %d 个（%s）"
          % (len(seg[rp.SEG_DELTA]), _mb(sum(a["size"] for a in seg[rp.SEG_DELTA]))))
    for a in seg[rp.SEG_DELTA][:args.top]:
        print("     %-8s %s  ← %s" % (a["op"], a["path"], a["reason"]))
    print("  ③ 禁用表强制 %d 个" % len(seg[rp.SEG_DISABLED]))
    for a in seg[rp.SEG_DISABLED][:args.top]:
        print("     %-10s %s  ← %s" % (a["op"], a["path"], a["reason"]))

    print("")
    print("── 已就位：%d / %d 个文件（%.1f%%）──"
          % (c["upToDate"], c["files"],
             100.0 * c["upToDate"] / max(1, c["files"])))
    print("── 删除候选（共 %d 项 / %s；已按保留记忆隐藏 %d 项）──"
          % (c["candidates"], _mb(c["candidateBytes"]), c["ignoredByMemory"]))
    groups = {g["key"]: g for g in plan["deleteGroups"]}
    for key in (rp.GROUP_DECLARED, rp.GROUP_RESIDUE, rp.GROUP_EXTRA):
        g = groups[key]
        mark = "默认勾选" if g["defaultSelected"] else "默认不勾"
        print("  %-10s %3d 项 / %s（%s）" % (g["label"], g["count"],
                                            _mb(g["bytes"]), mark))
        for item in [x for x in plan["deleteCandidates"] if x["group"] == key][:args.top]:
            kind = "目录" if item.get("kind") == "dir" else "文件"
            print("     [%s] %s（%s）← %s" % (kind, item["path"],
                                             _mb(item.get("bytes") or 0),
                                             item["reason"]))

    cfg = plan["config"]
    need_if = [x for x in cfg["ifMissing"] if x["op"] == "write"]
    keep_if = [x for x in cfg["ifMissing"] if x["op"] == "keep"]
    need_ensure = [x for x in cfg["ensure"] if x["op"] == "set"]
    print("")
    print("── 配置 ──")
    print("  只缺时写 %d 个（已存在保留 %d 个），必须校准 %d 个"
          % (len(need_if), len(keep_if), len(need_ensure)))
    for x in need_ensure:
        print("     %s [%s] %s：%r → %r"
              % (x["path"], x["table"], x["key"], x["current"], x["value"]))

    if plan["warnings"]:
        print("")
        print("── 警告 %d 条 ──" % len(plan["warnings"]))
        for w in plan["warnings"][:args.top]:
            print("  [%s] %s %s" % (w["code"], w.get("path") or "", w["message"]))

    print("")
    print("结论：%s（需写 %d 个 / %s；可选清理候选 %d 项 / %s）"
          % ("无需对齐，零写操作" if plan["clean"] else "需要对齐",
             c["write"], _mb(c["bytesToWrite"]),
             c["candidates"], _mb(c["candidateBytes"])))

    if args.keep_all and plan["deleteCandidates"]:
        got = rp.remember_keep([x["path"] for x in plan["deleteCandidates"]],
                               manifest_sha=sha)
        print("已把 %d 项记为「保留」（%d 项在库里）"
              % (len(plan["deleteCandidates"]), len(got["entries"])))

    if args.json:
        out = os.path.abspath(args.json)
        parent = os.path.dirname(out)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            json.dump(plan, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print("计划已写入：%s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
