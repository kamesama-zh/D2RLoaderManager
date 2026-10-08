# -*- coding: utf-8 -*-
"""C4 补充：启动自检（`_startup_autoclean_tmp`）。

## 为什么单独测

这个钩子的第一版有**两个静默失败**：

1. `except Exception: pass` 把 `NameError` 吃掉 → 表现是「自检悄悄不清理」，
   没有任何线索。改成写 `client.log` 后立刻暴露。
2. 它调了 `datadir_migrate._dir_size`（那个函数在 `api.py` 里）→ `AttributeError`
   同样被 pass 吃掉。日志改成记录后一眼看出。

所以这里断言的核心是：**失败必须留痕迹**，而不是「失败时静默放过」。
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

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="c4_startup_")
atexit.register(shutil.rmtree, TMP, True)

UP = os.path.join(TMP, "up")
IM = os.path.join(TMP, "im")
EX = os.path.join(TMP, "ex")
os.makedirs(UP)
os.makedirs(IM)
os.makedirs(EX)
api.TMP_UPLOAD_DIR = UP
api.TMP_IMPORT_DIR = IM
api.TMP_EXTRACT_DIR = EX
# 日志写到沙盒，不污染真实 client.log
api.CLIENT_LOG = os.path.join(TMP, "client.log")


def mk(path, size, age_days):
    with open(path, "wb") as f:
        f.write(b"x" * size)
    ts = time.time() - age_days * 86400
    os.utime(path, (ts, ts))


# =============== 1. 只清超期的 ===============
old_f = os.path.join(UP, "old.dll")
mk(old_f, 1000, 10)
old_d = os.path.join(UP, "olddir")
os.makedirs(old_d)
mk(os.path.join(old_d, "in.dll"), 2000, 9)
old_imp = os.path.join(IM, "old.zip")
mk(old_imp, 500, 8)
# ★2026-10-08：zip 解压残留目录（本轮修复：原启动自检清单漏了它）
old_ex = os.path.join(EX, "old_extract")
os.makedirs(old_ex)
mk(os.path.join(old_ex, "x.dll"), 2000, 9)

new_f = os.path.join(UP, "fresh.dll")
mk(new_f, 100, 0)          # 刚落下，正在导入中
recent = os.path.join(UP, "recent.dll")
mk(recent, 100, 3)         # 3 天前，还在 7 天窗口内

asyncio.run(api._startup_autoclean_tmp())

check("[C4] ★8天前的文件被清", not os.path.exists(old_f))
check("[C4] ★9天前的目录被清（含其中内容）",
      not os.path.exists(old_d))
check("[C4] ★导入目录里 8 天前的也清了", not os.path.exists(old_imp))
check("[C4] ★★解压残留目录里 9 天前的也清了（本轮修复）",
      not os.path.exists(old_ex))
check("[C4] ★刚落下的文件保留（不能删正在导入的）",
      os.path.exists(new_f))
check("[C4] ★3天前的保留（7 天窗口内）", os.path.exists(recent))

# =============== 2. 成功时留下日志记录 ===============
log = io.open(api.CLIENT_LOG, encoding="utf-8").read() if os.path.isfile(api.CLIENT_LOG) else ""
check("[C4] ★清理动作写进了 client.log（可查）",
      "启动自检" in log and "清理" in log, log[-120:])

# =============== 3. ★失败必须留痕迹（不能静默 pass）===============
# ⚠️ 造异常的方法很讲究：必须让**循环体真的跑起来**，异常才会发生。
#   第一版把 TMP_UPLOAD_DIR 指到不存在的目录 → 循环体一次都不执行 →
#   没有任何异常 → 日志当然是空的 → 断言红了，但那不是代码的错。
#   正确做法：目录存在、里面有超期文件，再把 `os.stat` 打成抛异常的桩。
api.TMP_UPLOAD_DIR = UP
api.TMP_IMPORT_DIR = IM
api.CLIENT_LOG = os.path.join(TMP, "client2.log")
mk(os.path.join(UP, "boom.dll"), 50, 20)     # 超期文件，保证会进循环体
_real_stat = os.stat


def boom_stat(*a, **k):
    raise RuntimeError("模拟的异常")


os.stat = boom_stat
try:
    asyncio.run(api._startup_autoclean_tmp())     # 不该崩，也不该静默
finally:
    os.stat = _real_stat
log2 = io.open(api.CLIENT_LOG, encoding="utf-8").read() if os.path.isfile(api.CLIENT_LOG) else ""
check("[C4] ★★异常被写进 client.log 而不是静默 pass",
      "启动自检失败" in log2, log2[-140:] or "（日志是空的 → 异常被吞了）")
check("[C4] ★★异常信息里带真实原因（不是空话）",
      "模拟的异常" in log2, log2[-140:])

# =============== 4. 边界 ===============
api.CLIENT_LOG = os.path.join(TMP, "client3.log")
shutil.rmtree(UP)
asyncio.run(api._startup_autoclean_tmp())
check("[C4] 目录不存在时自检不崩", True)

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)
