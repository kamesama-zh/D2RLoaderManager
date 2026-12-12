# -*- coding: utf-8 -*-
"""T16-d：还原时「新增文件」删除后残留空目录的清理。

## 规格（需求清单 T16-d 原文）

> `restore_all` 的 `delete` 分支只 `os.remove(dest)`，不清空父目录链。
> `prune_empty_backups` 只扫**备份根**，扫不到主 mod 树里因删除而变空的目录。
> 做：删完文件后向上回溯，删掉因此变空且**在账本里没有任何同前缀记录**的
> 目录（必须带这个前提，否则会误删主 mod 本来就有但当前为空的目录）。

## 三个场景（探针实测过再固化）

1. 纯新增链 `deep/a/b/c/newfile.txt` → 整链 4 层目录清掉
2. 有占位目录：`global/` 下既有受管文件（会搬回）又有主 mod 本来的空目录
   → `global/` 保留、占位目录保留
3. 同目录混合：`global/` 里 original（搬回）+ newfile（删除）
   → `global/` 保留（original 回来了）

## 过程中的错（探针当场抓到）

第一版 `keep` 把**所有** rel 的父链都保护 —— 包括正要删的那个文件自己，
于是"它自己的父目录永远在保护名单里"，回溯第一步就 break，prune 恒返回 0。
正确口径：只有「还原后会搬回来」的文件（有 base）的父链才受保护；
被删文件的父链只能被**其它**会回来的文件保护。
"""
import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import modwall as mw      # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


def _setup(tmp, name="TestMod"):
    game = os.path.join(tmp, name, "game")
    data_dir = os.path.join(tmp, name, "state")
    os.makedirs(data_dir, exist_ok=True)
    dr = os.path.join(mw.main_mod_dir(game, name), "data")
    os.makedirs(dr, exist_ok=True)
    return game, data_dir, dr


def _deploy(game, data_dir, main, files, ts="20261213-000000"):
    """files: {rel: "new" | ("base", 原内容)}。备份有 base 的那份。"""
    dr = mw.data_root_of(mw.main_mod_dir(game, main))[0]
    bak_dir = os.path.join(mw.backup_root(game, main), ts, mw.BACKUP_FILES)
    ledger = {}
    for rel, spec in files.items():
        dest = os.path.join(dr, *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if isinstance(spec, tuple):
            # 覆盖型：先把原内容存进备份
            bak = os.path.join(bak_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(bak), exist_ok=True)
            io.open(bak, "w", encoding="utf-8").write(spec[1])
            io.open(dest, "w", encoding="utf-8").write(spec[1] + "-deployed")
            ledger[rel] = {"base": ts, "sha256": "a" * 64}
        else:
            io.open(dest, "w", encoding="utf-8").write("deployed-" + rel)
            ledger[rel] = {}
    st = mw.load_state(data_dir)
    mw.set_main(st, main)
    ent = mw.ledger_of(st, main)
    ent["files"].update(ledger)
    mw.save_state(data_dir, st)


tmp = tempfile.mkdtemp(prefix="t16d_")
try:
    # ---- 场景 1：纯新增链 ----
    game, data_dir, dr = _setup(os.path.join(tmp, "s1"))
    _deploy(game, data_dir, "TestMod",
            {"deep/a/b/c/newfile.txt": "new"})
    r = mw.restore_all(data_dir, game, "TestMod")
    check("[纯链] ok", r["ok"], str(r["failed"]))
    check("[纯链] 文件已删",
          not os.path.exists(os.path.join(dr, "deep", "a", "b", "c",
                                          "newfile.txt")))
    for seg in ("c", "b", "a", "deep"):
        check("[纯链] %s 目录已清" % seg,
              not os.path.exists(os.path.join(dr, seg)))
    check("[纯链] pruned_empty_dirs ≥ 4", r["pruned_empty_dirs"] >= 4,
          str(r["pruned_empty_dirs"]))

    # ---- 场景 2：占位目录（规格强调的"不能误删"）----
    game, data_dir, dr = _setup(os.path.join(tmp, "s2"))
    os.makedirs(os.path.join(dr, "hd", "global"))
    io.open(os.path.join(dr, "hd", "global", "existing.txt"), "w").write("orig")
    ph = os.path.join(dr, "hd", "global", "placeholder")
    os.makedirs(ph)                              # 主 mod 本来的空目录
    _deploy(game, data_dir, "TestMod",
            {"hd/global/existing.txt": ("base", "orig"),
             "hd/global/newfile.txt": "new"})
    r = mw.restore_all(data_dir, game, "TestMod")
    check("[占位] ok", r["ok"], str(r["failed"]))
    check("[占位] original 搬回",
          io.open(os.path.join(dr, "hd", "global", "existing.txt")).read()
          == "orig")
    check("[占位] ★主 mod 本来的空目录不删", os.path.isdir(ph), ph)
    check("[占位] global/ 保留（有搬回的文件 + 占位）",
          os.path.isdir(os.path.join(dr, "hd", "global")))
    check("[占位] newfile 已删",
          not os.path.exists(os.path.join(dr, "hd", "global", "newfile.txt")))

    # ---- 场景 3：纯新增链与受管文件同前缀 ----
    game, data_dir, dr = _setup(os.path.join(tmp, "s3"))
    _deploy(game, data_dir, "TestMod",
            {"hd/global/x.txt": ("base", "x"),
             "hd/global/ui/deep.txt": "new"})
    r = mw.restore_all(data_dir, game, "TestMod")
    check("[混合] ok", r["ok"], str(r["failed"]))
    check("[混合] x.txt 搬回",
          os.path.isfile(os.path.join(dr, "hd", "global", "x.txt")))
    # ui/ 整链应清（newfile 删掉后 ui 里没别的）
    check("[混合] 纯新增子链 ui/ 清掉",
          not os.path.exists(os.path.join(dr, "hd", "global", "ui")))
    check("[混合] global/ 保留", os.path.isdir(os.path.join(dr, "hd", "global")))

    # ---- 场景 4：prune 的直接调用（单元口径）----
    game, data_dir, dr = _setup(os.path.join(tmp, "s4"))
    os.makedirs(os.path.join(dr, "a", "b"))
    n = mw._prune_empty_deploy_dirs(
        game, "TestMod",
        {"a/b/gone.txt": {},                    # 删除的 → 父链可清
         "a/other.txt": {"base": "t1"}},        # 搬回的 → 保护 a/
        data_dir)
    # a/b 清掉；a 不能清（other.txt 会搬回）
    check("[单元] a/b 清掉", not os.path.exists(os.path.join(dr, "a", "b")))
    check("[单元] a 保留（有搬回文件）", os.path.isdir(os.path.join(dr, "a")))
    check("[单元] 计数 = 1", n == 1, str(n))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
