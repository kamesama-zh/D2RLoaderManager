# -*- coding: utf-8 -*-
"""生成改版清单（formatVersion 2）。

用法：
    .venv\\Scripts\\python.exe tools\\build_manifest.py --game-dir "H:\\gamess\\Diablo3.3"
    .venv\\Scripts\\python.exe tools\\build_manifest.py --game-dir ... --patch-version 1.0.1
    .venv\\Scripts\\python.exe tools\\build_manifest.py --game-dir ... --dry-run

做四件事，顺序固定：
1. 读 mod 的 `modinfo.json` 取 mod 名（**不写死**，mod 改名后脚本仍然对）；
2. 读随 mod 发布的官方清单 `esr_launcher_manifest.json` 作基线；
3. 按受管子树白名单扫磁盘、算 sha256，做四类差集，并从「.dll ↔ 去扩展名」自动识别禁用态插件；
4. 组装并原子写入 `formatVersion: 2` 清单。

只读游戏目录，不写任何游戏内文件。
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

DEFAULT_OUT = os.path.join(ROOT, "release", "manifest.json")


def _find_mod_dir(game_dir, mod_name=None):
    """定位主 mod 目录：`<游戏>/Mods/<name>/`。不给名字时只有一个候选才自动选。"""
    mods_root = os.path.join(game_dir, "Mods")
    if not os.path.isdir(mods_root):
        raise SystemExit("找不到 Mods 目录：%s" % mods_root)
    if mod_name:
        target = os.path.join(mods_root, mod_name)
        if not os.path.isdir(target):
            raise SystemExit("找不到指定的主 mod：%s" % target)
        return target
    cands = []
    for name in sorted(os.listdir(mods_root)):
        d = os.path.join(mods_root, name)
        # `d2rloader` 是**目录**（mod 作用域插件/配置都在里面）；用 isfile 判会一律落空
        if os.path.isdir(d) and os.path.isdir(os.path.join(d, "d2rloader")):
            cands.append(d)
    if len(cands) == 1:
        return cands[0]
    if not cands:
        raise SystemExit("Mods 下没有含 d2rloader 的目录，无法判断主 mod")
    raise SystemExit(
        "Mods 下有多个候选主 mod，请用 --mod 指定其一：\n  "
        + "\n  ".join(os.path.basename(c) for c in cands))


def _read_mod_name(mod_dir):
    """从 `<mod>/<mod>.mpq/modinfo.json` 或 `<mod>/modinfo.json` 读 name。"""
    base = os.path.basename(os.path.normpath(mod_dir))
    for rel in ("%s.mpq/modinfo.json" % base, "modinfo.json"):
        p = os.path.join(mod_dir, rel.replace("/", os.sep))
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8-sig") as f:
                    doc = json.load(f)
            except (OSError, ValueError) as e:
                raise SystemExit("读不了 %s：%s" % (p, e))
            name = (doc.get("name") or "").strip()
            version = (doc.get("version") or "").strip()
            if name:
                return name, version
    raise SystemExit("mod 目录下找不到可用的 modinfo.json：%s" % mod_dir)


def _find_official(mod_dir):
    """官方清单在 `<mod>/<mod>.mpq/esr_launcher_manifest.json`。"""
    base = os.path.basename(os.path.normpath(mod_dir))
    p = os.path.join(mod_dir, "%s.mpq" % base, "esr_launcher_manifest.json")
    if os.path.isfile(p):
        return p
    # 兜底：深度 2 内搜一次，避免 mpq 目录改名后硬失败
    for parent, dirnames, filenames in os.walk(mod_dir):
        depth = os.path.relpath(parent, mod_dir).count(os.sep)
        if depth > 1:
            dirnames[:] = []
            continue
        if "esr_launcher_manifest.json" in filenames:
            return os.path.join(parent, "esr_launcher_manifest.json")
    raise SystemExit("找不到官方清单 esr_launcher_manifest.json（在 %s 下）" % mod_dir)


def main(argv=None):
    ap = argparse.ArgumentParser(description="生成改版清单 formatVersion 2")
    ap.add_argument("--game-dir", required=True, help="游戏根目录（含 D2RLoader.exe）")
    ap.add_argument("--mod", help="主 mod 目录名；Mods 下只有一个候选时可省略")
    ap.add_argument("--patch-version", default=None,
                    help="改版版本号；省略时用 modinfo.json 的 version")
    ap.add_argument("--out", default=DEFAULT_OUT, help="输出路径")
    ap.add_argument("--official", default=None, help="官方清单路径；省略时自动定位")
    ap.add_argument("--extra-root", action="append", default=[],
                    help="额外纳入的受管子树（相对游戏根），可重复")
    ap.add_argument("--deleted", default=None,
                    help="声明删除清单（JSON 文件：数组，元素为路径字符串或 {path,reason}）")
    ap.add_argument("--no-hash", action="store_true",
                    help="只算 size 不算 sha256（只用于预演，必须配 --dry-run）")
    ap.add_argument("--write-suggested-deleted", default=None,
                    help="把「官方有、改版没有、且非改名禁用」的项写成声明删除建议稿")
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    ap.add_argument("--verbose", action="store_true", help="打印各分类样例")
    args = ap.parse_args(argv)

    if args.no_hash and not args.dry_run:
        # 不算 sha256 的清单会让下载端每次都判「需要重下」，只能用于预演
        raise SystemExit("--no-hash 必须与 --dry-run 一起用")

    game_dir = os.path.abspath(args.game_dir)
    if not os.path.isdir(game_dir):
        raise SystemExit("游戏目录不存在：%s" % game_dir)

    mod_dir = _find_mod_dir(game_dir, args.mod)
    mod_name, mod_version = _read_mod_name(mod_dir)
    official_path = args.official or _find_official(mod_dir)
    patch_version = args.patch_version or mod_version or "0.0.0"

    print("游戏目录 : %s" % game_dir)
    print("主 mod   : %s（modinfo version=%s）" % (mod_name, mod_version))
    print("官方清单 : %s" % official_path)
    print("改版版本 : %s" % patch_version)

    t0 = time.time()
    official = rm.load_official(official_path)
    print("基线      : %d 条文件，esrVersion=%s，formatVersion=%s"
          % (len(official["files"]), official["esrVersion"], official["formatVersion"]))

    roots = rm.managed_roots(mod_name, args.extra_root)
    print("扫描根    : %s" % ", ".join(roots))

    def _tick(n, rel):
        sys.stdout.write("\r扫描中… %d 个文件  %s" % (n, rel[-60:].ljust(60)))
        sys.stdout.flush()

    scan = rm.scan_roots(game_dir, roots, with_hash=not args.no_hash,
                         on_progress=_tick if not args.dry_run else None)
    if not args.dry_run:
        sys.stdout.write("\r" + " " * 90 + "\r")
    print("磁盘      : %d 个文件（%.1fs，读失败 %d 条）"
          % (scan["scanned"], time.time() - t0, len(scan["errors"])))
    for rel, why in scan["errors"][:10]:
        print("   ! %s —— %s" % (rel, why))
    if len(scan["errors"]) > 10:
        print("   …… 另有 %d 条" % (len(scan["errors"]) - 10))

    diff = rm.diff(official["files"], scan["files"], hash_aware=not args.no_hash)
    disabled = rm.detect_disabled(official["files"], scan["files"])
    print("差集      : %s" % rm.summarize(diff, disabled))

    if args.verbose:
        for label in ("changed", "added", "removed"):
            items = diff[label]
            print("\n-- %s（%d）前 15 条 --" % (label, len(items)))
            shown = 0
            for key in sorted(items)[:15]:
                if label == "changed":
                    b, d = items[key]
                    print("   %s  %d→%d 字节" % (d["path"], b["size"], d["size"]))
                else:
                    v = items[key]
                    print("   %s  %d 字节" % (v["path"], v["size"]))
                shown += 1
            if len(items) > shown:
                print("   …… 另有 %d 条" % (len(items) - shown))

    both = [d for d in disabled if d.get("bothPresent")]
    if disabled:
        print("\n禁用态插件（%d）：" % len(disabled))
        for d in disabled:
            print("   %s   ← %s%s" % (d["path"], d["dll"],
                                       "  【双份共存，需人工确认】" if d.get("bothPresent") else ""))
    if both:
        print("   ! 有 %d 个插件同时存在启用态与禁用态两份，对齐前需先决定保留哪一份" % len(both))

    deleted = []
    if args.deleted:
        with open(args.deleted, "r", encoding="utf-8") as f:
            deleted = json.load(f)
        print("声明删除  : %d 条（来自 %s）" % (len(deleted), args.deleted))

    cls = rm.classify_removed(diff["removed"], disabled, deleted)
    print("\n缺失分类  : 改名禁用 %d / 已声明删除 %d / 待确认 %d"
          % (len(cls["renamed"]), len(cls["declared"]), len(cls["unexpected"])))
    for key in sorted(cls["unexpected"]):
        print("   ? %s   %d 字节" % (cls["unexpected"][key]["path"],
                                     cls["unexpected"][key]["size"]))
    if cls["unexpected"]:
        print("   以上既没改成禁用态、也没在 --deleted 里声明：")
        print("   · 若确是改版不需要 → 写进删除声明（否则每次对齐都会被重下补回）")
        print("   · 若是一次性损坏 → 直接重新部署，不要写进声明")

    if args.write_suggested_deleted:
        sug = rm.suggest_deleted(diff["removed"], disabled,
                                 reason_default="改版不需要该文件")
        dest = rm.write_manifest(sug, args.write_suggested_deleted)
        print("\n建议稿    : %s（%d 条，审阅后用 --deleted 传入）" % (dest, len(sug)))

    doc = rm.build_manifest(
        official, diff,
        mod_name=mod_name,
        patch_version=patch_version,
        disabled=disabled,
        deleted=deleted,
        extra_roots=args.extra_root,
        allow_incomplete=args.no_hash,
    )

    print("\n清单终态  : files=%d deleted=%d disabled=%d packs=%d"
          % (len(doc["files"]), len(doc["deleted"]), len(doc["disabled"]), len(doc["packs"])))
    print("            排除(备份/日志)=%d，条件写入配置=%d，强制校准键=%d"
          % (doc["stats"]["excluded"], len(doc["configPolicy"]["ifMissing"]),
             len(doc["configPolicy"]["ensure"])))
    print("            stats=%s" % json.dumps(doc["stats"], ensure_ascii=False))

    if args.dry_run:
        print("\n[dry-run] 未写文件。")
        return 0

    dest = rm.write_manifest(doc, args.out)
    print("\n已写入    : %s（%d 字节）" % (dest, os.path.getsize(dest)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
