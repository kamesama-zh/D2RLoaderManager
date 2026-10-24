# -*- coding: utf-8 -*-
"""索引「读-改-写」必须串行（2026-10-17 并行化暴露的竞态）。

## 背景（真实事故，不是假想）

把只读端点从 `async def` 改到线程池（为了并行）之后，8 并发 `GET /api/library`
必现：

    PermissionError: [WinError 32] 另一个程序正在使用此文件，进程无法访问。
    '…\\plugin-library\\index.json.tmp' -> '…\\plugin-library\\index.json'

因为那个「只读」端点里其实会写索引：
`list_entries() → sync_scope()`（load → 改 `installed` → `save_index()`）。
以前所有端点跑在**事件循环**上（串行），这个竞态被**意外掩盖**了。

## 为什么不靠「撞出 WinError」来判

`os.replace` 撞车是**概率性**的（实测要 8 线程 × 半秒级的窗口才稳定复现），
靠它做断言会时红时绿。这里直接**探写入是否重叠**：把 `json.dump` 换成
「登记并发数 → 睡一会儿 → 真写 → 注销」。

  · 有锁 → 8 个线程的写入**依次**发生 → 观察到的最多并发数 == 1；
  · 没锁 → 至少两个线程同时在写 → 并发数 > 1。

两条都是**确定性**的（末尾还拿掉锁跑一遍做反向对照，证明这测试有牙齿）。
"""
import os
import shutil
import sys
import tempfile
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from configview import plugin_library as pl          # noqa: E402

FAILS = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def _run_concurrent(lib, plugins_dir, tries=8):
    """并发跑 `list_entries`（会写索引），返回「观察到的最大同时写入数」。"""
    import json
    real_dump = json.dump
    st = {"cur": 0, "max": 0, "lock": threading.Lock()}

    def watching_dump(obj, fp, *a, **kw):
        with st["lock"]:
            st["cur"] += 1
            st["max"] = max(st["max"], st["cur"])
        try:
            time.sleep(0.02)                   # 把写入窗口撑开，重叠才看得出来
            return real_dump(obj, fp, *a, **kw)
        finally:
            with st["lock"]:
                st["cur"] -= 1

    errs = []
    pl.json.dump = watching_dump
    try:
        ths = [threading.Thread(
            target=lambda: _safe(lib, plugins_dir, errs)) for _ in range(tries)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
    finally:
        pl.json.dump = real_dump
    return st["max"], errs


def _safe(lib, plugins_dir, errs):
    try:
        # ⚠ 必须传**真实的** plugins 目录：`list_entries(None)` 会跳过磁盘同步，
        #   也就不会写索引（实测「最大同时写入数 = 0」就是这么来的）。
        lib.list_entries(plugins_dir, [plugins_dir])
    except Exception as e:                             # noqa: BLE001
        errs.append("%s: %s" % (type(e).__name__, e))


def main():
    tmp = tempfile.mkdtemp(prefix="cv_idxlock_")
    try:
        lib = pl.PluginLibrary(tmp)
        lib.ensure_dirs()
        idx = {"version": 1, "entries": []}
        for i in range(1500):
            idx["entries"].append({"lib_name": "p%04d" % i, "stem": "p%04d" % i,
                                   "target": "plugins", "installed": {}})
        lib.save_index(idx)
        # 一个真实的使用目录（sync_scope 要靠它盘点「装了没有」，随后写索引）
        plug = os.path.join(tmp, "use", "plugins")
        os.makedirs(plug, exist_ok=True)
        with open(os.path.join(plug, "p0000.dll"), "w", encoding="utf-8") as f:
            f.write("x")

        mx, errs = _run_concurrent(lib, plug)
        check(not errs, "8 线程并发跑 list_entries 无一异常：%s"
              % (errs[:2] if errs else "OK"))
        check(mx == 1,
              "★ 写索引**从不重叠**（观察到最大同时写入数 = %d，应为 1）" % mx)
        back = pl.PluginLibrary(tmp).load_index()
        check(isinstance(back.get("entries"), list) and len(back["entries"]) == 1500,
              "并发之后索引仍完好（%d 条）" % len(back.get("entries") or []))

        # ---- 反向对照：拿掉锁，同一个探针必须看到重叠 ----
        lib2 = pl.PluginLibrary(os.path.join(tmp, "nolock"))
        lib2.ensure_dirs()
        lib2.save_index({"version": 1, "entries": [
            {"lib_name": "p0000", "stem": "p0000", "target": "plugins",
             "installed": {}}]})
        old_lk = pl._index_lock
        pl._index_lock = lambda path: threading.RLock()   # 每次给新锁 = 等于没锁
        try:
            mx2, _errs2 = _run_concurrent(lib2, plug)
        finally:
            pl._index_lock = old_lk
        check(mx2 > 1,
              "反向对照：拿掉锁后**必须**看到重叠（实测最大同时写入数 = %d）" % mx2)

        # ================= 读也要拿同一把锁（2026-10-18）=================
        #
        # 起因：exe 验收里「6 并发读 /api/library」出现过 1/6 的 500，
        # client.log 里是
        #   PermissionError [WinError 5] 拒绝访问: '…index.json.tmp' -> '…index.json'
        # —— `os.replace` 在 Windows 上要求**目标文件没有别的读者**（CPython 的
        # `open()` 不带 FILE_SHARE_DELETE）。只锁写者不够，**读也要进锁**。
        #
        # 判据（确定性）：另一个线程拿着锁不放时，`load_index()` **必须等**。
        lib3 = pl.PluginLibrary(os.path.join(tmp, "readlock"))
        lib3.ensure_dirs()
        lib3.save_index({"version": 1, "entries": []})
        held = threading.Event()

        def _holder():
            # 固定占用 0.3s（**别**用「等 release 事件」——那样 load_index 要等
            #   到超时才返回，判据虽然对但白等 3 秒）
            with pl._index_lock(lib3.index_path):
                held.set()
                time.sleep(0.3)

        th = threading.Thread(target=_holder)
        th.start()
        held.wait(2)
        t0 = time.time()
        lib3.load_index()
        waited = time.time() - t0
        th.join()
        check(0.2 <= waited < 2.0,
              "★读索引也会等锁（说明 load_index 拿了同一把锁；实测等了 %.0fms）"
              % (waited * 1000))

        # 外部程序短暂占着索引 → replace 第一次必失败，**重试**要能救回来
        fh = open(lib3.index_path, "r", encoding="utf-8")

        def _closer():
            time.sleep(0.06)
            try:
                fh.close()
            except OSError:
                pass

        threading.Thread(target=_closer).start()
        ok_retry, err_retry = True, None
        try:
            lib3.save_index({"version": 1, "entries": [
                {"lib_name": "x", "stem": "x"}]})
        except Exception as e:                     # noqa: BLE001
            ok_retry, err_retry = False, e
        check(ok_retry,
              "★外部短暂占用索引时 save_index 靠重试成功（%r）" % (err_retry,))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILS:
        print("失败 %d 项：%s" % (len(FAILS), FAILS))
        return 1
    print("索引并发写：全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
