# -*- coding: utf-8 -*-
"""把某个使用目录（scope）里现有的插件一次性搬进插件库。

**不删、不动使用目录的任何文件** —— 入库是「复制」，迁移完使用目录照旧，
这样迁移本身零风险、可反复跑。迁移完界面上列出清单让用户核对。

安全性设计：
  - **先备份**使用目录的 plugins/ 清单与每个文件的 SHA256到
    `backups/lib-migrate-<时间戳>/`，出问题能逐字节核对
  - 逐个文件算 SHA256，迁移后**再算一次**并比对，不一致就报错
  - 幂等：已在库里的同名同内容文件跳过，不重复入库

用法：
  python tools/migrate_to_library.py --scope game_dir --dry-run
  python tools/migrate_to_library.py --scope game_dir --apply
"""
import argparse
import atexit
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview.plugin_library import PluginLibrary, library_dir  # noqa: E402
from configview.plugin_manager import (PLUGIN_EXT, author_split,  # noqa: E402
                             detect_authors, is_plugin_file)

APPDATA = os.environ.get("APPDATA", r"C:\Users\Administrator\AppData")
TOOL_DATA = os.path.join(APPDATA, "D2RLoader管理器")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scope_plugins_dir(field):
    """按设置的字段取某个 scope 的 plugins 目录。

    注意两字段语义不同（本项目的老坑）：`game_dir` 是**游戏目录本身**，
    `d2r_root` 已经是 **d2rloader 层**。
    """
    sp = os.path.join(TOOL_DATA, "settings.json")
    with open(sp, "r", encoding="utf-8") as f:
        st = json.load(f)
    p = st.get(field) or ""
    if not p:
        sys.exit("设置里没有 %s" % field)
    if os.path.basename(p.rstrip("\\/")).lower() != "d2rloader":
        p = os.path.join(p, "d2rloader")
    pd = os.path.join(p, "plugins")
    if not os.path.isdir(pd):
        sys.exit("该 scope 的 plugins 目录不存在：%s" % pd)
    return p, pd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", default="game_dir",
                    help="settings.json 里的字段名：game_dir / d2r_root")
    ap.add_argument("--apply", action="store_true", help="真正执行（默认 dry-run）")
    ap.add_argument("--mod-scope", default="", help="归属模组，缺省留空")
    a = ap.parse_args()

    scope_root, pd = scope_plugins_dir(a.scope)
    lib = PluginLibrary(library_dir(TOOL_DATA))

    # 1) 盘点：只认 plugins/ **顶层**的 .dll（不下钻，与 D2RLoader 一致）
    #
    # 关键：**目录也要收**。实测 `d2rl-auto-organize.mpq` 与
    # `d2rl-item-quality-backgrounds.mpq` 都是**目录形态**（里面放
    # organize.json / quality-backgrounds.json），不是文件。
    # 只用 os.path.isfile 过滤会把它们整个漏掉 → 附属文件配对失效。
    dlls = []
    extras = {}
    for fn in sorted(os.listdir(pd)):
        p = os.path.join(pd, fn)
        is_dir = os.path.isdir(p)
        if not (is_dir or os.path.isfile(p)):
            continue
        stem, ext = os.path.splitext(fn)
        if not is_dir and is_plugin_file(p):
            dlls.append((fn, stem, p))
        else:
            extras.setdefault(stem, []).append(p)

    if not dlls:
        print("该 scope 顶层没有插件可迁移：%s" % pd)
        return

    authors = detect_authors([s for _f, s, _p in dlls])
    print("scope：%s（%s）" % (a.scope, scope_root))
    print("plugins 目录：%s" % pd)
    print("发现 %d 个插件，附属文件组 %d 个\n" % (len(dlls), len(extras)))

    # 2) 备份清单
    stamp = time.strftime("%Y%m%d-%H%M%S")
    bk = os.path.join(TOOL_DATA, "backups", "lib-migrate-" + stamp)
    os.makedirs(bk, exist_ok=True)
    manifest = {"scope": a.scope, "scope_root": scope_root,
                "plugins_dir": pd, "items": []}
    for fn, stem, p in dlls:
        manifest["items"].append({
            "name": fn, "sha256": sha256(p), "size": os.path.getsize(p),
            "author": author_split(stem, authors)[0],
        })
    for stem, ps in extras.items():
        for p in ps:
            rel = os.path.basename(p)
            if os.path.isdir(p):
                # 目录形态 mpq：算整个目录的内容哈希（文件名+内容），
                # 这样迁移后也能逐字节核对。
                h = hashlib.sha256()
                total = 0
                for r, ds, fs in os.walk(p):
                    ds.sort()
                    for fn2 in sorted(fs):
                        fp = os.path.join(r, fn2)
                        relp = os.path.relpath(fp, p).replace("\\", "/")
                        h.update(relp.encode("utf-8"))
                        h.update(sha256(fp).encode("ascii"))
                        total += os.path.getsize(fp)
                manifest["items"].append({
                    "name": rel, "stem": stem, "is_dir": True,
                    "sha256": h.hexdigest(), "size": total,
                })
            else:
                manifest["items"].append({
                    "name": rel, "stem": stem, "is_dir": False,
                    "sha256": sha256(p), "size": os.path.getsize(p),
                })
    mpath = os.path.join(bk, "manifest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print("迁移前清单已存：%s" % mpath)

    # 3) 逐个入库（目录/附属文件另存，不进 dll 区）
    if not a.apply:
        print("\n=== DRY-RUN（未改动任何东西）===")
        for fn, stem, p in dlls:
            au = author_split(stem, authors)[0]
            ex = [os.path.basename(x) for x in extras.get(stem, [])]
            print("  将入库：%-42s 作者=%-14s 附属=%s"
                  % (fn, au or "未知", ex or "无"))
        print("\n加--apply 真正执行。")
        return

    lib.ensure_dirs()
    print("\n=== 执行 ===")
    ok = True
    for fn, stem, p in dlls:
        au = author_split(stem, authors)[0]
        before = sha256(p)
        try:
            e = lib.import_file(p, plugin_id=None, author=au,
                                mod_scope=a.mod_scope)
        except Exception as ex:      # noqa: BLE001
            print("  [失败] %s：%s" % (fn, ex))
            ok = False
            continue
        after = lib.lib_path(e["lib_name"])
        same = os.path.isfile(after) and sha256(after) == before
        if not same:
            print("  [校验失败] %s 入库后 SHA256 与原件不一致" % fn)
            ok = False
            continue
        # 附属的 mpq 记进条目（库本体区只放 dll，mpq 随使用目录走）
        exnames = [os.path.basename(x) for x in extras.get(stem, [])]
        if exnames:
            idx = lib.load_index()
            ent = lib.find_entry(idx, e["lib_name"])
            if ent is not None:
                ent["companions"] = [
                    {"name": n,
                     "is_dir": os.path.isdir(os.path.join(pd, n))}
                    for n in exnames]
                lib.save_index(idx)
        print("  [成功] %-42s -> 库 %s（SHA256 一致）" % (fn, e["lib_name"]))

    print("\n迁移后库里有 %d 个条目" % len(lib.load_index()["entries"]))
    print("清单文件：%s" % mpath)
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
