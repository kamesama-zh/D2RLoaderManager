# -*- coding: utf-8 -*-
"""「关闭游戏进程」（2026-10-11）。

跑：.venv/Scripts/python.exe tests/test_close_game.py

⚠️ 本脚本**不会真的杀任何游戏进程**：
  · 后端能力层用**假 kernel32** 打桩，走的是与真实运行同一条代码路径；
  · 接口层只测「没确认就拒绝」和「没有进程时的如实反馈」——
    真杀进程那条留给你在自己机器上手动验证。
"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import gameproc        # noqa: E402

PASS, FAIL = [], []


def check(cond, msg, detail=""):
    (PASS if cond else FAIL).append(msg)
    print(("PASS " if cond else "FAIL ") + msg + (("  -> " + detail) if detail else ""))


# ---------------------------------------------------------------- 打桩
class _Api:
    """模拟 kernel32 导出的函数。

    必须**允许给属性赋值**（`restype` / `argtypes`）—— 生产代码就是这么声明
    函数签名的，64 位下少了 restype 会把句柄截断。用普通 Python 函数做桩
    会在这里直接 AttributeError，属于「桩不像真家伙」。
    """

    def __init__(self, fn):
        self._fn = fn
        self.restype = None
        self.argtypes = None

    def __call__(self, *a):
        return self._fn(*a)


class _FakeK32:
    """模拟 kernel32：受控的进程表 + 可配置的失败。"""

    def __init__(self):
        self.procs = []           # [{pid, name}]
        self.terminated = []      # [(handle, pid)]
        self.open_fail = {}       # pid -> error_code
        self.terminate_fail = set()
        self._h = 100

    # —— 快照 ——
    def CreateToolhelp32Snapshot(self, flags, pid):
        return 999

    def Process32First(self, snap, entry_ptr):
        # ⚠️ 必须把游标**归零** —— 不归零的话上一轮枚举留下的 _idx 会让
        #    本轮直接从中间开始，扫不到第一个进程（实测漏掉整个列表）。
        self._idx = 0
        self._fill(entry_ptr, 0)
        return bool(self.procs)

    def Process32Next(self, snap, entry_ptr):
        self._idx += 1
        self._fill(entry_ptr, self._idx)
        return self._idx < len(self.procs)

    def _fill(self, ptr, i):
        e = ptr._obj
        if i >= len(self.procs):
            return
        p = self.procs[i]
        e.th32ProcessID = p["pid"]
        e.szExeFile = p["name"].encode("mbcs")
        # 活进程至少有主线程；2026-11-02 起检测按线程数剔掉「已退出的幽灵」
        e.cntThreads = 1

    def CloseHandle(self, h):
        return True

    #——结束进程 ——
    def OpenProcess(self, access, inherit, pid):
        if pid in self.open_fail:
            self._last = self.open_fail[pid]
            return 0
        self._h += 1
        self._last_pid = pid
        return self._h

    def TerminateProcess(self, h, code):
        pid = getattr(self, "_last_pid", None)
        if pid in self.terminate_fail:
            self._last = 5
            return 0
        self.terminated.append((h, pid))
        # 真的从进程表里摘掉（这样「复查」那一步能过）
        self.procs = [p for p in self.procs if p["pid"] != pid]
        return 1

    def WaitForSingleObject(self, h, ms):
        # ms == 0 = 「现在就问它在不在」（检测用）：活进程 → WAIT_TIMEOUT(258)
        # ms > 0  = 结束之后等它退干净：这里当它退了 → WAIT_OBJECT_0(0)
        # 2026-11-02 起 `gameproc._exited()` 就靠这个把「已退出的幽灵」剔掉，
        # 桩如果一律回 0，所有活进程都会被当幽灵过滤掉（实测 6 条断言全红）。
        return 258 if ms == 0 else 0

    def GetLastError(self):
        return getattr(self, "_last", 0)


def _install_fake(monkey_target="ctypes.windll"):
    import ctypes
    from ctypes import wintypes
    fake = _FakeK32()

    for _n in ("OpenProcess", "TerminateProcess", "WaitForSingleObject",
               "CloseHandle", "GetLastError"):
        setattr(fake, _n, _Api(getattr(fake, _n)))
    for _n in ("CreateToolhelp32Snapshot", "Process32First", "Process32Next",
               "CloseHandle"):
        setattr(fake, _n, _Api(getattr(fake, _n)))

    class _WinDLL:
        kernel32 = fake
    ctypes.windll = _WinDLL()
    return fake, ctypes, wintypes


def main():
    if not sys.platform.startswith("win"):
        print("非 Windows：只做结构自检，跳过打桩")
        #结构自检：报告字段齐全
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "configview", "gameproc.py"),
            encoding="utf-8").read()
        for k in ("found", "killed", "failed", "reason"):
            check('"%s"' % k in src, "报告含 %s 字段" % k)
        print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
        sys.exit(1 if FAIL else 0)

    real_windll = __import__("ctypes").windll
    fake, ctypes, wintypes = _install_fake()
    try:
        # ---------- 没有任何游戏进程 ----------
        fake.procs = []
        rep = gameproc.terminate_game_processes()
        check(rep["ok"] and not rep["killed"] and not rep["failed"],
              "★ 没有进程时：如实报「本来就没在跑」，不算失败",
              rep.get("reason"))
        check("本来" in (rep.get("reason") or ""),
              "★ 原因文案说清了「本来就没运行」", rep.get("reason"))

        # ---------- 一个进程：结束它 ----------
        fake.procs = [{"pid": 4242, "name": "D2RLoader.exe"}]
        rep = gameproc.terminate_game_processes()
        check(rep["ok"], "★ 结束单个进程：ok=True", str(rep)[:150])
        check(len(rep["killed"]) == 1 and rep["killed"][0]["pid"] == 4242,
              "★ killed 里有它，pid 对得上", str(rep["killed"]))
        check(not rep["failed"], "没有失败项", str(rep["failed"]))

        # ---------- 只该杀游戏相关的 ----------
        fake.procs = [{"pid": 1, "name": "System"},
                      {"pid": 555, "name": "d2r.exe"},
                      {"pid": 777, "name": "explorer.exe"}]
        rep = gameproc.terminate_game_processes()
        check([k["pid"] for k in rep["killed"]] == [555],
              "★ 只杀 D2R.exe，不碰 System / explorer", str(rep["killed"]))

        # ---------- 权限不足：失败必须带原因 ----------
        fake.procs = [{"pid": 888, "name": "D2R.exe"}]
        fake.open_fail = {888: 5}
        rep = gameproc.terminate_game_processes()
        check(not rep["ok"], "★ 权限不足 → ok=False")
        check(rep["failed"] and "权限" in rep["failed"][0]["reason"],
              "★ 失败带**可读原因**（不是干巴巴的 error 5）",
              str(rep["failed"])[:120])
        check(bool(rep.get("reason")), "整体也有说明", rep.get("reason"))

        # ---------- TerminateProcess 本身失败 ----------
        fake.procs = [{"pid": 999, "name": "D2R.exe"}]
        fake.open_fail = {}
        fake.terminate_fail = {999}
        rep = gameproc.terminate_game_processes()
        check(not rep["ok"] and rep["failed"],
              "TerminateProcess 失败会被如实报出", str(rep["failed"])[:120])

        # ---------- 混合：一成一败 ----------
        fake.procs = [{"pid": 1001, "name": "D2R.exe"},
                      {"pid": 1002, "name": "D2RLoader.exe"}]
        fake.open_fail = {1002: 5}
        fake.terminate_fail = set()
        rep = gameproc.terminate_game_processes()
        check(len(rep["killed"]) == 1 and len(rep["failed"]) == 1 and not rep["ok"],
              "★ 部分成功：如实报一成一败，整体 ok=False",
              "killed=%s failed=%s" % (rep["killed"], rep["failed"])[:150])

        # ---------- 结果字段形状固定 ----------
        fake.procs = []
        rep = gameproc.terminate_game_processes()
        check(all(k in rep for k in ("ok", "found", "killed", "failed", "reason")),
              "报告字段齐全，前端不会因为缺字段崩")
    finally:
        __import__("ctypes").windll = real_windll

    # ---------- 接口层：confirm 兜底（这条是安全底线）----------
    from fastapi.testclient import TestClient      # noqa: E402
    from web import api                            # noqa: E402

    client = TestClient(api.app)
    called = {"n": 0}
    _real_term = gameproc.terminate_game_processes

    def _stub(*a, **k):
        called["n"] += 1
        return {"ok": True, "found": [], "killed": [], "failed": [],
                "reason": "（桩）"}
    api.gameproc.terminate_game_processes = _stub
    try:
        r = client.post("/api/launch/close", json={})
        check(not r.json().get("ok"),
              "★ 接口：没 confirm 直接拒绝", str(r.json())[:120])
        check(called["n"] == 0,
              "★ 接口：没 confirm 时**根本没去杀进程**",
              "调用了 %d 次" % called["n"])
        r2 = client.post("/api/launch/close", json={"confirm": True})
        check(r2.json().get("ok") and called["n"] == 1,
              "★ 接口：confirm=true 才执行", "调用了 %d 次" % called["n"])
    finally:
        api.gameproc.terminate_game_processes = _real_term

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
