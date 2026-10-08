# -*- coding: utf-8 -*-
"""C4（2026-10-07）：临时文件清理。

## 为什么要清

实测数据目录 1.1 GB，其中 `.tmp_upload` 堆了 **56 MB / 6 个文件**
（`AttackSpeedUncap.dll`、`D2RL-yin-Junk-Room-main.zip`、`d2rloader.zip`…）。
那些是历次「上传 dll / zip 导入」留下的**副本** —— 导入早完成了，文件没人删。
`versions` 561 MB + `backups` 447 MB 之外，这是**纯垃圾**。

## 护栏

- 只碰三个临时目录（`.tmp_upload` / `.tmp_import` / zip 解压残留），**路径写死**，不接受外部传入
- `older_than_days=0` 全清；大于 0 只删超期的（启动自检走后者）
- 删不掉的文件**跳过并计入 kept**，不让一次失败整个接口报错
- 库本体、档案、备份**一个都不动**
"""
import io
import os
import shutil
import sys
import tempfile
import time
import asyncio
import atexit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web import api                                    # noqa: E402
from fastapi.testclient import TestClient              # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="c4_tmp_")
atexit.register(shutil.rmtree, TMP, True)

UP = os.path.join(TMP, ".tmp_upload")
IM = os.path.join(TMP, ".tmp_import")
EX = os.path.join(TMP, ".tmp_extract")
os.makedirs(UP)
os.makedirs(IM)
os.makedirs(EX)
# 重要：放在这两个目录**之外**的哨兵文件，任何时候都不该被删
KEEP_DIR = os.path.join(TMP, "plugin-library")
os.makedirs(KEEP_DIR)
sentinel = os.path.join(KEEP_DIR, "keep.dll")
with io.open(sentinel, "wb") as f:
    f.write(b"MZ" + b"\0" * 500)


def mk(path, size):
    with io.open(path, "wb") as f:
        f.write(b"x" * size)


mk(os.path.join(UP, "a.dll"), 1000)
mk(os.path.join(UP, "b.zip"), 2000)
os.makedirs(os.path.join(UP, "subdir"))
mk(os.path.join(UP, "subdir", "c.dll"), 3000)
mk(os.path.join(IM, "d.toml"), 500)
# zip 解压残留目录（2026-10-08：曾漏出启动自检清单 → 长期累积）
mk(os.path.join(EX, "e.bin"), 700)
# 一个 10 天前的旧文件（用于验证按天数筛）
old = os.path.join(UP, "old.dll")
mk(old, 1000)
ts = time.time() - 10 * 86400
os.utime(old, (ts, ts))

# 把端点指向沙盒
api.TMP_UPLOAD_DIR = UP
api.TMP_IMPORT_DIR = IM
api.TMP_EXTRACT_DIR = EX
client = TestClient(api.app)

# =============== 1. usage 报得出占用 ===============
u = client.post("/api/tmp/usage").json()
check("[C4] usage 报出总占用 > 0", u["total_bytes"] > 0, str(u))
check("[C4] usage 文件数含目录里的文件（4 个上传 + 1 个导入）",
      u["upload"]["files"] == 4, str(u["upload"]))
check("[C4] ★usage 也覆盖 zip 解压残留目录（extract）",
      u.get("extract", {}).get("files") == 1, str(u.get("extract")))
check("[C4] usage 报 MB 字段", isinstance(u.get("total_mb"), (int, float)))

# =============== 2. 按天数筛：只删超期的 ===============
r = client.post("/api/tmp/clean?older_than_days=7").json()
check("[C4] 按天数清理删掉了 1 个旧文件", r["removed"] == 1, str(r))
check("[C4] 旧文件确实没了", not os.path.exists(old))
check("[C4] 新的文件被保留（kept>0）", r["kept"] >= 4, str(r))
check("[C4] 新的文件还在",
      os.path.isfile(os.path.join(UP, "a.dll"))
      and os.path.isfile(os.path.join(UP, "b.zip")))
check("[C4] ★库本体哨兵没被碰", os.path.isfile(sentinel))

# =============== 3. 全清 ===============
r2 = client.post("/api/tmp/clean").json()
check("[C4] 全清删掉剩下 5 项（上传 3 + 导入 1 + 解压残留 1）",
      r2["removed"] == 5, str(r2))
check("[C4] ★上传目录空了", os.listdir(UP) == [], str(os.listdir(UP)))
check("[C4] ★导入目录空了", os.listdir(IM) == [], str(os.listdir(IM)))
check("[C4] ★解压残留目录也空了（本轮修复：zip 残留进清理清单）",
      os.listdir(EX) == [], str(os.listdir(EX)))
check("[C4] 报告了释放的字节数", r2["freed_bytes"] > 0, str(r2))
check("[C4] ★库本体哨兵仍然在（全程未被碰）", os.path.isfile(sentinel))

# =============== 4. 重复清理不报错（幂等）===============
r3 = client.post("/api/tmp/clean").json()
check("[C4] 重复清理返回 removed=0 而非报错",
      r3["ok"] and r3["removed"] == 0, str(r3))

# =============== 5. 边界 ===============
r4 = client.post("/api/tmp/clean?older_than_days=-5").json()
check("[C4] 负数天数按 0 处理（当全清）不崩", r4["ok"], str(r4))
u2 = client.post("/api/tmp/usage").json()
check("[C4] 清完usage 报 0", u2["total_bytes"] == 0, str(u2))

# 目录整个不存在时也不能崩
shutil.rmtree(UP)
r5 = client.post("/api/tmp/clean").json()
check("[C4] 目录不存在时清理不崩", r5["ok"], str(r5))
u3 = client.post("/api/tmp/usage").json()
check("[C4] 目录不存在时 usage 不崩且报 0", u3["total_bytes"] == 0, str(u3))

# =============== 6. _dir_size 本身 ===============
check("[C4] _dir_size 对文件返回其大小",
      api._dir_size(sentinel) == 502, str(api._dir_size(sentinel)))
check("[C4] _dir_size 对不存在路径返回 0", api._dir_size("Z:\\不存在") == 0)

# =============== 7. 启动自检也清解压残留（本轮修复核心）===============
# 本轮修复：`_startup_autoclean_tmp`（启动自检）原清单漏了 `TMP_EXTRACT_DIR`
# → zip 解压残留不在清理范围、长期累积。这里**直接调用启动钩子**证明它确实清了。
SC = tempfile.mkdtemp(prefix="c4_selfcheck_")
atexit.register(shutil.rmtree, SC, True)
sc_up = os.path.join(SC, ".tmp_upload")
sc_im = os.path.join(SC, ".tmp_import")
sc_ex = os.path.join(SC, ".tmp_extract")
for _p in (sc_up, sc_im, sc_ex):
    os.makedirs(_p)
# 8 天前的解压残留目录（目录年龄看**内层最新文件** → 放一个 8 天前的文件）
old_ex = os.path.join(sc_ex, "old_extract")
os.makedirs(old_ex)
mk(os.path.join(old_ex, "x.dll"), 1234)
ts8 = time.time() - 8 * 86400
os.utime(os.path.join(old_ex, "x.dll"), (ts8, ts8))
os.utime(old_ex, (ts8, ts8))
# 刚生成的解压残留目录（必须保留，证明不是无脑清）
new_ex = os.path.join(sc_ex, "fresh_extract")
os.makedirs(new_ex)
mk(os.path.join(new_ex, "y.dll"), 10)

api.TMP_UPLOAD_DIR = sc_up
api.TMP_IMPORT_DIR = sc_im
api.TMP_EXTRACT_DIR = sc_ex
api.CLIENT_LOG = os.path.join(SC, "client.log")   # 别往用户真实日志里写

check("[C4] ★_tmp_clean_dirs() 是单一来源：三处清理同一份清单（含 extract）",
      set(api._tmp_clean_dirs()) == {sc_up, sc_im, sc_ex},
      str(api._tmp_clean_dirs()))
asyncio.run(api._startup_autoclean_tmp())
check("[C4] ★启动自检清掉了 8 天前的解压残留（本轮修复：原清单漏了它）",
      not os.path.exists(old_ex),
      str(os.listdir(sc_ex)) if os.path.isdir(sc_ex) else "GONE")
check("[C4] 启动自检保留新解压残留（不误删正在用的）", os.path.isdir(new_ex))

# `_cleanup_tmp`（按天在线清理）同样覆盖解压残留（同源清单）
old2 = os.path.join(sc_ex, "old2")
os.makedirs(old2)
mk(os.path.join(old2, "z.dll"), 50)
ts3 = time.time() - 3 * 86400
os.utime(os.path.join(old2, "z.dll"), (ts3, ts3))
api._cleanup_tmp(days=1)
check("[C4] ★_cleanup_tmp（按天）也清解压残留（与自检同源）",
      not os.path.exists(old2), str(os.listdir(sc_ex)))

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)
