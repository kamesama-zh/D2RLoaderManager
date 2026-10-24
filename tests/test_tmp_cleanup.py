# -*- coding: utf-8 -*-
"""清 `_MEI*` 遗留目录（2026-10-25）。用户截图里那个退出弹窗就是它带来的。

判据三句话：
  1. 陈旧（> stale_secs）的 `_MEI*` 被删掉，并报回回收了多少字节；
  2. **自己的**目录（frozen 态的 sys._MEIPASS）绝不动；
  3. **太新的**（可能是另一个正在启动的实例）绝不动；
  4. 不是 `_MEI*` 的东西一律不碰（别把 Temp 里别人的东西删了）。
"""
import io
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview import tmp_cleanup as tc   # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="meisweep-")


def mk(name, size=1024, age=3600, ours=True):
    """造一个假的 `_MEI*` 目录。`ours=True` 会放上我们的标记文件（`web/static/index.html`）。"""
    d = os.path.join(ROOT, name)
    os.makedirs(d, exist_ok=True)
    with io.open(os.path.join(d, "payload.bin"), "wb") as f:
        f.write(b"x" * size)
    if ours:
        mark = os.path.join(d, "web", "static")
        os.makedirs(mark, exist_ok=True)
        with io.open(os.path.join(mark, "index.html"), "w", encoding="utf-8") as f:
            f.write("<html></html>")
    t = time.time() - age
    os.utime(d, (t, t))
    return d


mine = mk("_MEI0000mine", 100, 7200)          # 自己的（假装是 frozen 态）
old1 = mk("_MEI0000old1", 2048, 7200)         # 陈旧 → 该删
old2 = mk("_MEI0000old2", 4096, 7200)         # 陈旧 → 该删
fresh = mk("_MEI0000fresh", 512, 5)           # 刚建的 → 不动
other = mk("别人的目录", 777, 7200)            # 不是 _MEI* → 不动
foreign = mk("_MEI0000foreign", 8192, 7200, ours=False)   # 别的程序 → **绝不动**

r = tc.sweep(tmproot=ROOT, stale_secs=600, mine=mine)
check("[清理] 扫到 5 个 _MEI*（不含非 _MEI 的）", r["scanned"] == 5, str(r))
check("[清理] ★★ 不是我们的 `_MEI`（别的程序）一个都没动",
      os.path.isdir(foreign) and r["foreign"] == 1, str(r))
check("[清理] ★删掉 2 个陈旧目录", r["removed"] == 2, str(r))
# 两个目录里各有 payload(2048/4096) + 标记 index.html(13) → 用区间比，别把标记大小钉死
check("[清理] 回收字节数 ≈ 两个目录的实际大小",
      2048 + 4096 <= r["freed"] <= 2048 + 4096 + 200, str(r["freed"]))
check("[清理] ★自己的目录没被动", os.path.isdir(mine))
check("[清理] ★刚建的目录没被动（可能是另一个实例）", os.path.isdir(fresh))
check("[清理] 非 _MEI 的东西没被动", os.path.isdir(other))
check("[清理] 陈旧的那两个确实没了",
      not os.path.isdir(old1) and not os.path.isdir(old2))
check("[清理] skipped 计数对（自己 + 新的 = 2）", r["skipped"] == 2, str(r["skipped"]))

# 子目录归属：mine 传成子路径时，父 _MEI 也不能删
sub = os.path.join(mine, "sub")
os.makedirs(sub, exist_ok=True)
r2 = tc.sweep(tmproot=ROOT, stale_secs=600, mine=sub)
check("[清理] mine 是子目录时，其父 _MEI 也保护住", os.path.isdir(mine), str(r2))

shutil.rmtree(ROOT, ignore_errors=True)

print("=" * 60)
bad = 0
for name, ok, detail in _res:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> " + str(detail)) if (detail and not ok) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - bad, bad))
sys.exit(0 if bad == 0 else 1)
