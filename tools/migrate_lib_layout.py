# -*- coding: utf-8 -*-
"""B3 迁移脚本：**先备份，再把库改成按插件建文件夹 + 清掉历史残留副本**。

安全约束（都是实测驱动，不是想当然）：
1. **只删「确认是副本」的文件** —— 判定：同名 stem 下 `.dll` 与无后缀文件
   MD5 **完全相同**才删。不相同的一律保留并报出来（宁可留着也不能删错）。
2. **先备份**：删之前把要动的文件复制到 `plugins/backup/`，
   库的改动则复制整个库目录到 `plugin-library.bak-<时间戳>/`。
3. **默认 dry-run**：加 `--go` 才真正动手。防止误跑。

用法：
    python tools/migrate_lib_layout.py         # 只看清单，不动手
    python tools/migrate_lib_layout.py --go     # 真动手
"""
import hashlib
import json
import os
import shutil
import sys
import time

DRY = "--go" not in sys.argv
LIB = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器",
                   "plugin-library")
#实测使用目录（先从设置里读，读不到用这个）
GAME = r"H:\gamess\Diablo3.3"
PLUGINS = os.path.join(GAME, "d2rloader", "plugins")


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def plan_scope_cleanup():
    """规划「使用目录里同名两份 dll」的清理。只认 MD5 相同的副本。"""
    items = []
    if not os.path.isdir(PLUGINS):
        return items
    by_stem = {}
    for fn in os.listdir(PLUGINS):
        p = os.path.join(PLUGINS, fn)
        if not os.path.isfile(p):
            continue
        by_stem.setdefault(os.path.splitext(fn)[0], []).append(fn)
    for stem, names in sorted(by_stem.items()):
        if len(names) < 2:
            continue
        # 只处理 `.dll` 与无后缀这一对（真正的「一开一关两条」形态）
        has_dll = [n for n in names if n.lower().endswith(".dll")]
        no_ext = [n for n in names if "." not in n]
        if len(has_dll) != 1 or len(no_ext) != 1:
            items.append({"stem": stem, "names": sorted(names),
                          "action": "跳过",
                          "why": "不是「.dll + 无后缀」这一对，不自动处理"})
            continue
        d, n = has_dll[0], no_ext[0]
        dp, np_ = os.path.join(PLUGINS, d), os.path.join(PLUGINS, n)
        same = md5(dp) == md5(np_)
        items.append({
            "stem": stem, "names": sorted(names),
            "action": "删无后缀那份（它是停用副本）" if same else "**不动**",
            "why": "MD5 相同，确认是同一份 dll 的副本" if same
                   else "★MD5 不同，不敢删 —— 内容不一样，可能是不同版本！",
            "md5_same": same,
            "del": n if same else None,
        })
    return items


def plan_lib_migration():
    """规划「库里 dll 平铺 → 每个插件一个文件夹」的迁移。"""
    idx_path = os.path.join(LIB, "index.json")
    if not os.path.isfile(idx_path):
        return []
    with open(idx_path, "r", encoding="utf-8") as f:
        idx = json.load(f)
    out = []
    for e in idx.get("entries", []):
        if e.get("pkg_dir"):
            continue                       # 已经是新结构
        name = e.get("lib_name")
        stem = e.get("stem") or ""
        src = os.path.join(LIB, name)
        out.append({
            "lib_name": name, "stem": stem,
            "exists": os.path.isfile(src),
            "target": os.path.join("pkgs", stem, name),
        })
    return out


def main():
    print("=== B3 迁移：%s ===" % ("预演（不动手）" if DRY else "**真动手**"))
    print()

    # ---------- 1) 备份库 ----------
    if not DRY:
        bak = LIB + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
        if os.path.isdir(LIB):
            shutil.copytree(LIB, bak)
            print("① 已备份整个库 -> %s" % bak)

    # ---------- 2) 使用目录残留清理 ----------
    scope_items = plan_scope_cleanup()
    print("\n--- 使用目录「一开一关两条」处理清单 ---")
    if not scope_items:
        print("（没有这类残留）")
    for it in scope_items:
        print("  [%s] %s" % (it["action"], it["stem"]))
        print("      文件：%s" % "、".join(it["names"]))
        print("      理由：%s" % it["why"])

    to_del = [it for it in scope_items if it.get("del")]
    if to_del and not DRY:
        bkp = os.path.join(PLUGINS, "backup")
        os.makedirs(bkp, exist_ok=True)
        for it in to_del:
            src = os.path.join(PLUGINS, it["del"])
            dst = os.path.join(bkp, it["del"])
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(bkp, "%s (%d)" % (it["del"], n))
                n += 1
            shutil.copy2(src, dst)
            os.remove(src)
            print("  已删 %s（备份到 %s）" % (it["del"],
                                          os.path.relpath(dst, PLUGINS)))

    # ---------- 3) 库目录迁移 ----------
    lib_items = plan_lib_migration()
    print("\n--- 库目录「平铺 -> 每插件一文件夹」迁移清单 ---")
    if not lib_items:
        print("（库里没有需要迁移的条目，或已经是新结构）")
    for it in lib_items:
        print("  %s -> %s%s" % (it["lib_name"], it["target"],
                                "" if it["exists"] else "  ★文件不存在！"))

    if not DRY and lib_items:
        idx_path = os.path.join(LIB, "index.json")
        with open(idx_path, "r", encoding="utf-8") as f:
            idx = json.load(f)
        for it in lib_items:
            if not it["exists"]:
                continue
            stem = it["stem"]
            dst_dir = os.path.join(LIB, "pkgs", stem)
            os.makedirs(dst_dir, exist_ok=True)
            shutil.copy2(os.path.join(LIB, it["lib_name"]),
                         os.path.join(dst_dir, it["lib_name"]))
        for e in idx.get("entries", []):
            if not e.get("pkg_dir"):
                e["pkg_dir"] = e.get("stem") or ""
        with open(idx_path, "w", encoding="utf-8", newline="") as f:
            json.dump(idx, f, ensure_ascii=False, indent=2)
        print("\n  已把 %d 个 dll 归进 pkgs/<名>/ 并更新索引"
              % len([x for x in lib_items if x["exists"]]))

    print()
    if DRY:
        print("=== 这是预演。确认无误后加 --go 真动手 ===")
        return 0
    print("=== 完成 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())