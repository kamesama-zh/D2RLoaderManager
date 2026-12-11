# -*- coding: utf-8 -*-
"""命令行：按改版清单对齐游戏目录（T5 计划 + T7 执行）。

## 用法

```
# 只看要做什么（不写盘，最安全）
.venv/Scripts/python.exe tools/align.py

# 真执行（会改游戏目录；建议先跑一次不带 --yes 的，看清计划再执行）
.venv/Scripts/python.exe tools/align.py --yes

# 顺手把「备份/日志」那组候选也清掉（默认不动玩家自己的东西）
.venv/Scripts/python.exe tools/align.py --yes --delete-group residue

# 只比大小（快，但会漏「大小相同内容被改」的文件）
.venv/Scripts/python.exe tools/align.py --mode size
```

## 设计要点

- **默认只出计划**。执行是破坏性动作，必须显式 `--yes`，且执行前把计划摘要打出来
  让人有机会 Ctrl+C。
- 退出码：0 成功 / 1 有动作但没执行（dry-run 且不 clean）/ 2 出错。
  这样 CI 或脚本能分辨「没事要做」和「有活没干」。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import paths as app_paths  # noqa: E402
from configview import remote_exec as rx  # noqa: E402
from configview import remote_manifest as rm  # noqa: E402
from configview import remote_plan as rp  # noqa: E402


def _load_settings():
    import json
    p = os.path.join(app_paths.data_dir(), "settings.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _find_manifest(argv_manifest=""):
    if argv_manifest:
        return os.path.abspath(argv_manifest)
    for cand in (os.path.join(app_paths.bundle_dir(), "release", "manifest.json"),
                 os.path.join(app_paths.exe_dir(), "release", "manifest.json")):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise SystemExit("找不到改版清单：请用 --manifest 指定 release/manifest.json")


def _mb(n):
    return (n or 0) / 1048576.0


def print_plan(plan):
    c = plan["counts"]
    m = plan["manifest"]
    print("清单：%s  patch=%s  esr=%s  条目=%d"
          % (m.get("file"), m.get("patchVersion"), m.get("esrVersion"),
             m.get("entries") or 0))
    print("游戏目录：%s" % plan["gameDir"])
    print("扫描：%d 个受管文件，已就位 %d"
          % (c["scanned"], c["upToDate"]))
    print("① 基线补齐 %d  ② 增量写入 %d  ③ 禁用表强制 %d"
          % (c["baseline"], c["delta"], c["disabled"]))
    print("   待写入 %.1f MB" % _mb(c["bytesToWrite"]))
    if c.get("avoidedDownloadBytes"):
        print("   其中 %.1f MB 靠「.dll 改名」省下（内容已一致，不必重下）"
              % _mb(c["avoidedDownloadBytes"]))
    if c.get("editsPreserved"):
        print("   另有 %d 个玩家改过的配置按「存在即保留」跳过" % c["editsPreserved"])
    for g in plan["deleteGroups"]:
        if g["count"]:
            print("候选[%s] %s：%d 项 / %.1f MB（默认%s勾选）"
                  % (g["key"], g["label"], g["count"], _mb(g["bytes"]),
                     "" if g["defaultSelected"] else "不"))
    if c.get("ignoredByMemory"):
        print("   另有 %d 项按「保留记忆」不再提示" % c["ignoredByMemory"])
    cfg = plan["config"]
    n_if = len([x for x in cfg["ifMissing"] if x["op"] == "write"])
    n_en = len([x for x in cfg["ensure"] if x["op"] == "set"])
    print("配置：缺 %d 个待写，%d 个键待校准" % (n_if, n_en))
    for w in plan["warnings"][:10]:
        print("  ⚠ %s%s" % (w.get("message", ""),
                            ("（%s）" % w.get("path")) if w.get("path") else ""))
    if len(plan["warnings"]) > 10:
        print("  ⚠ ……另有 %d 条提醒" % (len(plan["warnings"]) - 10))
    print("结论：%s" % ("无需对齐（零写操作）" if plan["clean"] else "需要对齐"))


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--game", default="")
    ap.add_argument("--manifest", default="")
    ap.add_argument("--mode", default="hash", choices=("hash", "size"))
    ap.add_argument("--yes", action="store_true", help="真的执行（会改游戏目录）")
    ap.add_argument("--mode-hash", dest="mode", action="store_const", const="hash",
                    help=argparse.SUPPRESS)
    ap.add_argument("--delete-group", action="append", default=[],
                    choices=(rp.GROUP_DECLARED, rp.GROUP_RESIDUE, rp.GROUP_EXTRA),
                    help="把这些组的候选也一并删掉（搬进隔离区）")
    ap.add_argument("--json", action="store_true", help="输出计划 JSON")
    args = ap.parse_args(argv)

    settings = _load_settings()
    game = args.game or str(settings.get("game_dir") or "")
    if not game:
        raise SystemExit("没有游戏目录：用 --game 指定，或先在启动器里设置")
    game = os.path.abspath(game)
    if not os.path.isdir(game):
        raise SystemExit("游戏目录不存在：%s" % game)

    manifest = _find_manifest(args.manifest)
    doc, sha = rp.manifest_fingerprint(manifest)
    mod_name = (doc.get("mod") or {}).get("name") or ""
    if not mod_name:
        raise SystemExit("清单里没有 mod.name")

    t0 = time.time()
    print("扫描中（%d 个文件的哈希，请稍候）……" % 0, end="\r")
    disk = rp.scan_disk(game, rm.managed_roots(mod_name),
                        with_hash=(args.mode != "size"),
                        on_progress=lambda n, rel: print(
                            "扫描中：%d 个文件（%s）      " % (n, rel[-40:]),
                            end="\r"))
    plan = rp.build_plan(doc, disk, manifest_sha=sha, game_dir=game,
                         ignore=rp.load_ignore(rp.ignore_path()),
                         mode=args.mode, manifest_file=manifest)
    print(" " * 78, end="\r")
    if args.json:
        import json as _json
        print(_json.dumps({k: v for k, v in plan.items() if k != "config"},
                          ensure_ascii=False, indent=1))
        return 0
    print_plan(plan)
    print("扫描耗时 %.1f 秒" % (time.time() - t0))

    if not args.yes:
        if plan["clean"]:
            return 0
        print("\n（以上只是计划，未写入任何文件。确认后加 --yes 执行）")
        return 1

    # 勾选的删除候选：只取被点名的组
    selected = [c["path"] for c in plan["deleteCandidates"]
                if c["group"] in args.delete_group]
    try:
        parts, pack_doc, why = rx.find_pack_parts(manifest)
    except rx.ExecError as e:
        raise SystemExit(str(e))
    need = bool(plan["counts"]["write"]) or bool(
        [x for x in plan["config"]["ifMissing"] if x["op"] == "write"])
    if need and not parts:
        raise SystemExit(why)
    print("\n开始执行（%d 个包，勾选删除 %d 项）……"
          % (len(parts), len(selected)))

    def _prog(**kw):
        if kw.get("phase") in ("write", "extract"):
            print("%s %s/%s %s" % (kw.get("phase"), kw.get("done"),
                                   kw.get("total"), ""), end="\r")

    ex = rx.Executor(game, plan, pack_paths=parts, data_dir=app_paths.data_dir(),
                     on_progress=_prog, manifest_sha=sha)
    try:
        report = ex.run(selected_candidates=selected)
    except rx.ExecError as e:
        print("\n执行失败：%s" % e)
        print("（已完成的部分已按逆序还原；详情见 state/reports/）")
        return 2
    print(" " * 78, end="\r")
    print("完成：写入 %d / 改名 %d / 删除 %d / 配置 %d，耗时 %.1f 秒"
          % (report["counts"]["write"], report["counts"]["rename"],
             report["counts"]["delete"], report["counts"]["config"],
             report.get("elapsedSec") or 0))
    print("报告：%s" % rx.report_path(app_paths.data_dir(), report["txid"]))
    print("原文件（被覆盖/删除的）都在：%s" % report["quarantine"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
