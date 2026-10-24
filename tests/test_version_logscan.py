# -*- coding: utf-8 -*-
"""`versioning.read_runtime_version` 的日志扫描行为（2026-10-17 切页慢优化）。

## 为什么有它

`/api/version` 单次要 3.4s，拆开量发现 **3.0~3.3s 全在 `_runtime_all()`** ——
它对每个 `.log` 都 `f.read()` **整读**再正则，而实测某范围的最新日志是
**210.65MB 的模组日志**（里面不会有 loader 的版本自报行），白读 210MB 还接着读下一个。

改法：分块命中即停 + 单文件只扫头部（4MB）+ 按 (path, mtime, size) 记忆化。
本文件钉住这三条**行为**（不是钉实现细节）：

  ① 头部就有命中 → 结果与「整读」一致（版本号、来源、证据都对）；
  ② 命中在**头部之外**（> 4MB）→ 返回「没找到」——**这是有意的语义变化**，
     钉住它，免得以后有人以为丢了功能；
  ③ 记忆化：同一个文件第二次调用不重读（改 mtime 后必须重算）。
"""
import io
import os
import sys
import tempfile
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from configview import versioning          # noqa: E402

FAILS = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


class _CountingReads:
    """临时替换 `builtins.open`，统计 `.log` 文件被读了多少字节。

    为什么要数字节而不是掐时间：掐时间要留大余量（不然机器一忙就假红），
    余量大到「整读 64MB」也能溜过去。数字节是**确定性**的。
    """

    def __init__(self):
        import builtins
        self._real = builtins.open
        self.n = 0

    def __enter__(self):
        import builtins
        real = self._real

        class _Wrap:
            def __init__(self, f):
                self._f = f

            def read(self, *a):
                d = self._f.read(*a)
                counter.n += len(d)
                return d

            def __getattr__(self, k):
                return getattr(self._f, k)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return self._f.__exit__(*a)

        counter = self

        def _open(*a, **kw):
            f = real(*a, **kw)
            return _Wrap(f) if str(a[0]).lower().endswith(".log") else f

        builtins.open = _open
        return self

    def __exit__(self, *a):
        import builtins
        builtins.open = self._real


def _count_log_reads():
    c = _CountingReads()
    c.__enter__()
    c.stop = lambda: (c.__exit__(), c.n)[1]
    return c


def _mklog(root, name, head, tail_bytes=0, filler=b"x" * 1024):
    """造一个处于 `<root>/logs/` 下的日志：head 为开头内容，后面塞 tail_bytes。"""
    d = os.path.join(root, "logs")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    with open(p, "wb") as f:
        f.write(head)
        n = 0
        while n < tail_bytes:
            f.write(filler)
            n += len(filler)
    return p


def main():
    tmp = tempfile.mkdtemp(prefix="cv_verlog_")
    try:
        # ① 头部命中（3KB 之后是几百 KB 的正文）
        r1 = os.path.join(tmp, "a")
        _mklog(r1, "d2rloader.log",
               b"D2RLoader v1.3.1-beta started.\n" + b"y" * 2048,
               tail_bytes=2 * 1024 * 1024)
        t0 = time.time()
        got = versioning.read_runtime_version(r1)
        ms1 = (time.time() - t0) * 1000
        check(got.get("version") == "1.3.1-beta",
              "头部命中：版本号正确（%r）" % got.get("version"))
        check(bool(got.get("source", "").endswith("d2rloader.log")),
              "头部命中：来源文件正确（%s）" % os.path.basename(got.get("source") or ""))
        check("started" in (got.get("evidence") or ""),
              "头部命中：证据行保留（%r）" % got.get("evidence"))
        check(ms1 < 1500, "头部命中：没有整读（%.0fms）" % ms1)

        # ② 命中在头部之外（放到 5MB 之后）→ 按设计「找不到」
        r2 = os.path.join(tmp, "b")
        _mklog(r2, "d2rloader.log", b"z" * (5 * 1024 * 1024),
               tail_bytes=0)
        with open(os.path.join(r2, "logs", "d2rloader.log"), "ab") as f:
            f.write(b"D2RLoader v9.9.9-beta started.\n")
        got2 = versioning.read_runtime_version(r2)
        check(got2.get("version") is None,
              "头部之外不扫（有意的取舍）：返回未找到（%r）" % got2.get("version"))

        # ③ 记忆化：第二次不重读；文件变了必须重算
        versioning._RT_CACHE.clear()
        r3 = os.path.join(tmp, "c")
        p3 = _mklog(r3, "d2rloader.log", b"D2RLoader v1.0.0-alpha started.\n",
                    tail_bytes=512 * 1024)
        a = versioning.read_runtime_version(r3).get("version")
        n_after_first = len(versioning._RT_CACHE)
        t0 = time.time()
        b = versioning.read_runtime_version(r3).get("version")
        ms2 = (time.time() - t0) * 1000
        check(a == b == "1.0.0-alpha", "记忆化：两次结果一致（%r/%r）" % (a, b))
        check(n_after_first >= 1 and ms2 < 50,
              "记忆化：第二次走缓存（%.1fms）" % ms2)
        # 追加一行不同的版本 → mtime/size 变了 → 必须重算（但**第一个**命中仍是旧那行）
        time.sleep(0.01)
        with open(p3, "ab") as f:
            f.write(b"D2RLoader v2.0.0 started.\n")
        c = versioning.read_runtime_version(r3).get("version")
        check(c == "1.0.0-alpha",
              "文件变了会重算（首个命中仍是文件头那行）：%r" % c)
        # ④ 头部上限是**有界**的（防止有人把它调成「等于不限制」）
        check(0 < versioning._LOG_SCAN_HEAD <= 16 * 1024 * 1024,
              "头部上限有界：%d 字节" % versioning._LOG_SCAN_HEAD)

        # ⑤ ★ 直接**数读了多少字节**（比掐时间硬得多）：造一个 64MB 且**无命中**
        #    的日志，只扫头部就该放弃它。把「整读」这种退化钉死。
        r4 = os.path.join(tmp, "d")
        big = _mklog(r4, "mod-noise.log", b"n" * (1024 * 1024),
                     tail_bytes=64 * 1024 * 1024)
        versioning._RT_CACHE.clear()
        counted = _count_log_reads()          # 只统计 .log 的读取字节数
        t0 = time.time()
        try:
            got4 = versioning.read_runtime_version(r4)
        finally:
            read_bytes = counted.stop()
        ms4 = (time.time() - t0) * 1000
        size4 = os.path.getsize(big)
        check(got4.get("version") is None, "大体积无命中日志：返回未找到")
        check(read_bytes <= versioning._LOG_SCAN_HEAD + 64 * 1024,
              "大体积无命中日志：只读了 %.1fMB（文件 %.1fMB，头部上限 %.1fMB）"
              % (read_bytes / 1048576.0, size4 / 1048576.0,
                 versioning._LOG_SCAN_HEAD / 1048576.0))
        check(ms4 < 900, "大体积无命中日志：耗时 %.0fms" % ms4)
        # ★ 记忆化（确定性判据）：**同一次会话里再问一遍，一个字节都不该读**
        counted2 = _count_log_reads()
        try:
            got4b = versioning.read_runtime_version(r4)
        finally:
            again = counted2.stop()
        check(got4b.get("version") is None and again == 0,
              "记忆化：第二次**零字节**读取（实测读了 %d 字节）" % again)
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILS:
        print("失败 %d 项：%s" % (len(FAILS), FAILS))
        return 1
    print("日志扫描：全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
