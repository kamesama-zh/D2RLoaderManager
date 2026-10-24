# -*- coding: utf-8 -*-
"""清理 PyInstaller onefile 留下的 `_MEI*` 临时目录（2026-10-25）。

## 为什么需要

我们打成 **onefile**：每次启动会把整个运行时解到
`%TEMP%\\_MEIxxxxxxx\\`，退出时由 PyInstaller 删掉。
只要**有一个文件还被人拿着句柄**（原生 DLL 未释放、子进程没退干净……），
删除就失败，并在退出时弹一个框：

> Failed to remove temporary directory: C:\\Users\\…\\Temp\\_MEI00008efc2

实测这台机器上已经积了 **127 个**目录、**2.3 GB** —— 这不是"丑一下"，
而是**每次运行都可能漏几十 MB**。

## 做法

启动时（后台线程，不挡首屏）扫 `%TEMP%` 下的 `_MEI*`：

- **跳过自己的**（`sys._MEIPASS`，同时跑着的那个实例正在用）；
- **跳过太新的**（默认 10 分钟内）—— 刚启动的另一个实例可能正在解包；
- 其余尽力删除，删不掉就记一笔（不报错、不阻断）。

## 为什么不做成"退出时再删一次"

已经试过的路：一次删不掉的下次仍删不掉（句柄还在）。**开机清历史**是唯一
稳定有效的位置 —— 那时上一个进程早就没了。
"""
import os
import shutil
import sys
import tempfile
import threading
import time

STALE_SECS = 3600         # 1 小时内的不动（另一个实例可能正在用）
#: 判定"这个 `_MEI` 是我们的"用的标记文件（我们的包一定带它）。
OUR_MARK = ("web", "static", "index.html")


def _my_dir():
    """当前进程自己的解包目录（只有 frozen 态才有）。"""
    return os.path.abspath(getattr(sys, "_MEIPASS", "") or "")


def _size(path):
    n = 0
    for base, _dirs, files in os.walk(path):
        for f in files:
            try:
                n += os.path.getsize(os.path.join(base, f))
            except OSError:
                pass
    return n


def _is_ours(path):
    """靠**内容**认领：我们的 onefile 包里一定有 `web/static/index.html`。

    ⚠️ 为什么必须认领，不能见 `_MEI*` 就删：Temp 里可能有**别的 PyInstaller 程序**
    的解包目录（实测本机 127 个里只有 29 个带我们的标记），删别人的等于删正在跑的程序。
    """
    return os.path.isfile(os.path.join(path, *OUR_MARK))


def sweep(tmproot=None, stale_secs=STALE_SECS, mine=None):
    """删掉**我们自己的**、陈旧的 `_MEI*` 目录。

    返回 `{scanned, removed, freed, skipped, foreign, failed}`。
    `foreign` = 不认领（不是我们的）而没动的数量 —— 如实报出来，绝不悄悄删别人的。
    """

    root = tmproot or tempfile.gettempdir()
    mine = os.path.abspath(mine) if mine is not None else _my_dir()
    now = time.time()
    out = {"scanned": 0, "removed": 0, "freed": 0, "skipped": 0,
           "foreign": 0, "failed": []}
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for name in names:
        if not name.startswith("_MEI"):
            continue
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        out["scanned"] += 1
        ap = os.path.abspath(p)
        if mine and (ap == mine or mine.startswith(ap + os.sep)):
            out["skipped"] += 1
            continue
        if not _is_ours(p):
            # 不是我们的包 → **一律不动**（可能属于别的 PyInstaller 程序）
            out["foreign"] += 1
            continue
        try:
            age = now - os.path.getmtime(p)
        except OSError:
            age = 0
        if age < stale_secs:
            out["skipped"] += 1
            continue
        size = _size(p)
        shutil.rmtree(p, ignore_errors=True)
        if os.path.isdir(p):
            out["failed"].append(name)
        else:
            out["removed"] += 1
            out["freed"] += size
    return out


def sweep_async(log=None):
    """后台清一次（不挡启动）。`log` 可以传一个 `callable(str)` 记到 client.log。"""
    def _run():
        try:
            r = sweep()
        except Exception as ex:                 # noqa: BLE001
            if log:
                log("清理 _MEI 失败：%s: %s" % (type(ex).__name__, ex))
            return
        if (r["removed"] or r["failed"]) and log:
            log("清理 PyInstaller 临时目录：删 %d 个、回收 %.1f MB、失败 %d 个"
                "（另有 %d 个不属于本程序，未动）%s"
                % (r["removed"], r["freed"] / 1048576.0, len(r["failed"]),
                   r["foreign"],
                   ("；失败：%s" % "、".join(r["failed"][:3])) if r["failed"] else ""))
    t = threading.Thread(target=_run, name="mei-sweep", daemon=True)
    t.start()
    return t
