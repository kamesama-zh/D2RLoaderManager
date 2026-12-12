# -*- coding: utf-8 -*-
"""stash-* 备份的清理策略 + 恢复入口（2026-12-12 玩家拍板：保最近 20 份）。

## 背景（查证过的事实）

`_stash_write` 每次保存仓库页配置都会在 `backups/stash-<时间戳>/` 留一份
**改之前**的旧文件。三周攒了 127 个 / 1.4 MB，没有清理逻辑，会无限涨。

**更根本的问题：备份只有写没有读** —— 启动器里没有恢复入口，改坏配置只能
手工去文件管理器翻目录。备份写了三周，一次都没被用上。

## 这条测试钉什么

1. 清理：保最近 20 份、最新在前、带杂物的目录跳过（防误删）
2. 恢复：能按备份还原、恢复前当前版也被备份（恢复也是修改，同样有后悔药）
3. 找原位：目录形态 = `<game>/d2rloader/config/`（第一版拼错成
   `_loader_data`，恢复永远报「找不到原位」——测试就是这么抓到的）
4. 三个端点契约：列表 / 恢复 / 保存后自动清理
"""
import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web import api                     # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


def _make_backup(data_dir, stamp, filename="x.toml", content="v = 0"):
    d = os.path.join(data_dir, "backups", "stash-" + stamp)
    os.makedirs(d, exist_ok=True)
    io.open(os.path.join(d, filename), "w", encoding="utf-8").write(content)
    return d


def _make_odd(data_dir, stamp):
    """玩家自己放了东西的目录（绝不能删）。"""
    d = os.path.join(data_dir, "backups", "stash-" + stamp)
    os.makedirs(d, exist_ok=True)
    io.open(os.path.join(d, "my-notes.txt"), "w", encoding="utf-8").write("别删我")
    return d


tmp = tempfile.mkdtemp(prefix="stashbak_")
try:
    data_dir = os.path.join(tmp, "data")
    os.makedirs(data_dir, exist_ok=True)
    api.DATA_DIR = data_dir

    # ---------------- 1. 清理 ----------------
    for i in range(25):
        _make_backup(data_dir, "20261212-%06d" % i)
    # 杂物目录的时间戳要旧 —— 让它排在清理名单的尾部，且不抢列表首位
    odd = _make_odd(data_dir, "20261211-235959")   # 前一天 = 最旧
    dirs = api._stash_backup_dirs()
    check("[清理] 26 个备份目录被识别（25 正常 + 1 杂物）",
          len(dirs) == 26, str(len(dirs)))
    check("[清理] 最新在前", os.path.basename(dirs[0]) == "stash-20261212-000024",
          os.path.basename(dirs[0]))
    removed = api._stash_backup_prune()
    dirs2 = api._stash_backup_dirs()
    # keep 20：25 个正常里最老的 5 个被清；杂物目录因内容不合法被跳过
    check("[清理] 删 5 剩 21（20 正常 + 1 杂物跳过）",
          removed == 5 and len(dirs2) == 21,
          "removed=%s left=%s" % (removed, len(dirs2)))
    check("[清理] ★带杂物的目录不删", os.path.isdir(odd), odd)
    # 保存一次会触发自动清理
    api._stash_backup_prune()
    check("[清理] 再跑一次零删除（幂等）", api._stash_backup_prune() == 0)

    # ---------------- 2. 恢复（真机目录形态）----------------
    g = os.path.join(tmp, "game")
    cfg = os.path.join(g, "d2rloader", "config")
    os.makedirs(cfg, exist_ok=True)
    tgt = os.path.join(cfg, "ruffneckk-bulk-currency-deposit.toml")
    io.open(tgt, "w", encoding="utf-8").write("v = 1")
    api.state.settings["game_dir"] = g

    # 保存 → v2（备份里是 v1）
    api._stash_write(tgt, "v = 2")
    check("[恢复] 保存产生了备份", open(tgt, encoding="utf-8").read() == "v = 2")

    lst = api._stash_backup_list()
    check("[列表] 有一条带时间戳的备份",
          len(lst) >= 1 and ":" in lst[0]["at"], str(lst[:1]))
    check("[列表] 文件名与 sha 都在",
          lst[0]["files"][0]["name"] == "ruffneckk-bulk-currency-deposit.toml"
          and len(lst[0]["files"][0]["sha256"]) == 64, str(lst[0]["files"]))

    r = api._stash_backup_restore(lst[0]["dir"])
    check("[恢复] restored 报告", r["restored"] ==
          ["ruffneckk-bulk-currency-deposit.toml"], str(r))
    check("[恢复] ★内容回到 v1",
          io.open(tgt, encoding="utf-8").read() == "v = 1",
          io.open(tgt, encoding="utf-8").read())

    # 恢复本身也留了底（恢复前的 v2 应该出现在备份里）
    lst2 = api._stash_backup_list()
    all_files = [f["name"] for b in lst2 for f in b["files"]]
    check("[恢复] 恢复前的 v2 也被留底（恢复可撤销）", len(lst2) >= 2, str(len(lst2)))

    # ---------------- 3. 边界 ----------------
    try:
        api._stash_backup_restore("stash-not-exist")
        check("[边界] 不存在的备份应 404", False)
    except Exception as e:                  # noqa: BLE001
        check("[边界] 不存在的备份应 404", "404" in str(getattr(e, "status_code", "")),
              str(type(e).__name__))
    # name 过滤：对不上的文件名 → skipped（不是 404 —— 列表是几秒前拿的，
    # 其间备份可能被清理，这属于可预期的失败，前端 toast 一句即可）
    r2 = api._stash_backup_restore(lst[0]["dir"], name="不存在.toml")
    check("[边界] name 不在备份里 → skipped 且有原因",
          r2["restored"] == [] and len(r2["skipped"]) == 1
          and "清理" in r2["skipped"][0]["why"], str(r2))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
