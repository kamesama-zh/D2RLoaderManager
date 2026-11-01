# -*- coding: utf-8 -*-
"""游戏进程检测的测试（第 0.9 节记的缺陷回归）。

**背景**：原实现 `is_game_running()` 默认只查 `D2R.exe`，漏了 `D2RLoader.exe`。
实测游戏在跑时进程是 `H:\\gamess\\Diablo3.3\\D2RLoader.exe`（PID 35336），
游戏窗口就挂在它上面 —— 于是 `web/api.py` 里 16 处 `_running_guard`
（保存配置 / 切换版本 / 建快照 / 插件启停 / 导入…）**全部形同虚设**：
游戏正跑着也照样改文件。

本脚本用**打桩快照**测，不启动真游戏、不碰真实目录。

运行：.venv/Scripts/python.exe tests/test_gameproc.py
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from configview import gameproc  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


# ---------- 打桩：伪造一次进程快照 ----------

class _FakeK32:
    """模拟 kernel32 的三个 API。names 是快照里存在的进程名。

    `dead` 里的名字会被伪装成「已退出但还留在快照里」的幽灵（线程数 0）——
    2026-11-02 真实踩到的就是这种：D2RLoader.exe 启动即崩溃，记录留了一整晚，
    启动器据此一直显示「已在运行」。
    """

    def __init__(self, names, dead=()):
        self.names = list(names)
        self.dead = {n.lower() for n in dead}
        self._i = 0
        self.close_calls = 0
        self.snap_calls = 0

    def CreateToolhelp32Snapshot(self, flags, pid):
        self.snap_calls += 1
        return 1234

    def Process32First(self, snap, entry_ptr):
        self._i = 0
        return self._step(entry_ptr)

    def Process32Next(self, snap, entry_ptr):
        self._i += 1
        return self._step(entry_ptr)

    def _step(self, entry_ptr):
        if self._i >= len(self.names):
            return False
        name = self.names[self._i]
        entry_ptr._obj.szExeFile = name.encode("mbcs")
        # 活进程至少有一个线程；幽灵（已退出）是 0
        entry_ptr._obj.cntThreads = 0 if name in self.dead else 1
        return True

    def CloseHandle(self, h):
        self.close_calls += 1
        return 1


class _FakeKernel32Module:
    """`ctypes.windll.kernel32` 的替身：把四个 API 转发给同一个 fake 实例。"""

    def __init__(self, fake):
        self._fake = fake

    def CreateToolhelp32Snapshot(self, flags, pid):
        return self._fake.CreateToolhelp32Snapshot(flags, pid)

    def Process32First(self, snap, entry_ptr):
        return self._fake.Process32First(snap, entry_ptr)

    def Process32Next(self, snap, entry_ptr):
        return self._fake.Process32Next(snap, entry_ptr)

    def CloseHandle(self, h):
        return self._fake.CloseHandle(h)


def with_names(names, fn, dead=()):
    """在伪造的进程列表下跑 fn(fake)，返回 fn 的结果。

    注意：这里替换的是 `ctypes.windll` 整个对象，且必须让
    `windll.kernel32` 真的转发到 fake —— 第一版写成
    `class _WinDLL: def __getattr__(self, a): return getattr(fake, a)`
    转发不到（`kernel32` 会被 `__getattr__` 吃掉然后 AttributeError），
    而 gameproc 里`except Exception: return ""` 把异常吞成「没在跑」，
    表现为一堆断言莫名 FAIL、看不出真实原因。
    """
    import ctypes
    fake = _FakeK32([n.lower() for n in names], dead=[n.lower() for n in dead])

    class _FakeWinDLL:
        kernel32 = _FakeKernel32Module(fake)

    old_platform = sys.platform
    had_windll = hasattr(ctypes, "windll")
    old_windll = getattr(ctypes, "windll", None)
    sys.platform = "win32"
    ctypes.windll = _FakeWinDLL()
    try:
        return fn(fake)
    finally:
        sys.platform = old_platform
        if had_windll:
            ctypes.windll = old_windll
        else:
            del ctypes.windll


# ---------- 1. 纯函数层 ----------

check("候选名单含 D2R.exe 与 D2RLoader.exe 两个",
      set(n.lower() for n in gameproc.GAME_PROCESSES) == {"d2r.exe", "d2rloader.exe"},
      str(gameproc.GAME_PROCESSES))

check("_matches：完全相等才算命中（不前缀误判）",
      gameproc._matches(["d2rloader.exe", "notepad.exe"], "d2r.exe") is False)

check("_matches：loader 进程能命中 D2RLoader.exe",
      gameproc._matches(["d2rloader.exe"], "d2rloader.exe") is True)

check("_matches：空名单不算命中",
      gameproc._matches([], "d2r.exe") is False)

check("_matches：空目标名不算命中（防 None 误判）",
      gameproc._matches(["d2r.exe"], None) is False)

check("_matches：大小写不敏感（两边都会转小写）",
      gameproc._matches(["D2RLOADER.EXE"], "d2rloader.exe") is True)


# ---------- 2. is_game_running（打桩） ----------

r = with_names(["d2rloader.exe", "notepad.exe"], lambda k: gameproc.is_game_running())
check("★只有 D2RLoader.exe 在跑时 is_game_running() 也返回 True（原缺陷的正面回归）",
      r is True, f"得到 {r}")

r = with_names(["d2r.exe"], lambda k: gameproc.is_game_running())
check("只有 D2R.exe 在跑返回 True", r is True, f"得到 {r}")

r = with_names(["notepad.exe", "explorer.exe"], lambda k: gameproc.is_game_running())
check("都没有在跑返回 False", r is False, f"得到 {r}")

r = with_names(["d2r.exe"], lambda k: gameproc.is_game_running("D2RLoader.exe"))
check("显式只查 loader 时，D2R.exe 不算命中", r is False, f"得到 {r}")

r = with_names(["d2rloader.exe"], lambda k: gameproc.is_game_running("D2R.exe"))
check("显式只查 D2R.exe 时，D2RLoader.exe 不算命中", r is False, f"得到 {r}")

r = with_names(["d2r.exe", "d2rloader.exe"], lambda k: gameproc.is_game_running())
check("两个都在跑返回 True", r is True, f"得到 {r}")

# 快照句柄必须释放，漏了会泄漏内核句柄
holder = {}
with_names(["d2r.exe"], lambda k: (holder.update(k=k), gameproc.is_game_running())[1])
check("检测到命中后仍关闭了快照句柄（不泄漏）", holder["k"].close_calls == 1,
      f"close_calls={holder['k'].close_calls}")

holder2 = {}
with_names(["notepad.exe"], lambda k: (holder2.update(k=k), gameproc.is_game_running())[1])
check("未命中时也关闭了快照句柄", holder2["k"].close_calls == 1,
      f"close_calls={holder2['k'].close_calls}")

# 只开一次快照（不为每个候选名各开一次）
holder3 = {}
with_names(["notepad.exe", "d2rloader.exe"],
           lambda k: (holder3.update(k=k), gameproc.is_game_running())[1])
check("两个候选名共用一次快照（不是每个名字开一次）",
      holder3["k"].snap_calls == 1, f"snap_calls={holder3['k'].snap_calls}")


# ---------- 2b. 幽灵进程（已退出但残留）不算「在跑」----------
#
# 2026-11-02 实机：D2RLoader.exe 启动即崩（0xc0000409 / ucrtbase.dll），
# 崩掉的那条记录一直留在进程快照里（线程 0、句柄 0、任务管理器不显示）。
# 旧实现按名字一撞就返回 True → 界面永远显示「已在运行」。

r = with_names(["d2rloader.exe"], lambda k: gameproc.is_game_running(),
               dead=["d2rloader.exe"])
check("★幽灵进程（线程 0）不算在运行（「一直显示已在运行」的正面回归）",
      r is False, f"得到 {r}")

r = with_names(["d2rloader.exe"], lambda k: gameproc.list_game_processes(),
               dead=["d2rloader.exe"])
check("★list_game_processes 不把幽灵算进运行列表", r == [], f"得到 {r}")

r = with_names(["d2rloader.exe"], lambda k: gameproc.ghost_processes(),
               dead=["d2rloader.exe"])
check("ghost_processes 单独把幽灵报出来（供排查，不参与判断）",
      len(r) == 1 and r[0]["name"] == "d2rloader.exe" and r[0]["threads"] == 0,
      f"得到 {r}")

r = with_names(["d2rloader.exe"], lambda k: gameproc.which_game_process(),
               dead=["d2rloader.exe"])
check("which_game_process 也不会被幽灵顶成「d2rloader.exe 在跑」", r == "",
      f"得到 {r!r}")

# 混合：真在跑 + 一条幽灵 → 仍然判「在跑」，但幽灵要能单独报出来
r = with_names(["d2rloader.exe", "d2r.exe"], lambda k: gameproc.is_game_running(),
               dead=["d2rloader.exe"])
check("真进程 + 幽灵并存时，判为在跑（不能被幽灵误带的规则误伤）",
      r is True, f"得到 {r}")

raised = False
try:
    with_names(["d2rloader.exe"], lambda k: gameproc.assert_not_running(),
               dead=["d2rloader.exe"])
except gameproc.GameRunningError:
    raised = True
check("★幽灵进程不能挡住写操作（assert_not_running 放行）", raised is False)


# ---------- 3. which_game_process ----------

r = with_names(["notepad.exe", "d2rloader.exe"], lambda k: gameproc.which_game_process())
check("which_game_process 报出实际挡路的进程名", r == "d2rloader.exe", f"得到 {r!r}")

r = with_names(["notepad.exe"], lambda k: gameproc.which_game_process())
check("which_game_process 无命中返回空串", r == "", f"得到 {r!r}")


# ---------- 4. assert_not_running ----------

raised = False
try:
    with_names(["d2rloader.exe"], lambda k: gameproc.assert_not_running())
except gameproc.GameRunningError as e:
    raised = True
    msg = str(e)
check("★assert_not_running 在 loader 在跑时抛 GameRunningError", raised)
check("异常信息里含真实进程名（用户能对上眼前的窗口）",
      raised and "d2rloader.exe" in msg, msg if raised else "")

no_raise = True
try:
    with_names(["notepad.exe"], lambda k: gameproc.assert_not_running())
except gameproc.GameRunningError:
    no_raise = False
check("都没在跑时 assert_not_running 正常返回", no_raise)


# ---------- 4b. 失败要留痕，不能静默 ----------

gameproc._find_game_process()          # 先把上一次的错误清干净
check("上一次检测成功后 last_error() 为空", gameproc.last_error() == "",
      repr(gameproc.last_error()))

# 让 ctypes.windll.kernel32 一取就抛错，模拟快照拿不到
import ctypes  # noqa: E402


class _ExplodingWinDLL:
    @property
    def kernel32(self):
        raise OSError("模拟 kernel32 不可用")


old_platform = sys.platform
old_windll = getattr(ctypes, "windll", None)
sys.platform = "win32"
ctypes.windll = _ExplodingWinDLL()
try:
    got = gameproc._find_game_process()
    err = gameproc.last_error()
finally:
    sys.platform = old_platform
    ctypes.windll = old_windll

check("检测抛异常时按「没在跑」处理（不误拦用户）", got == "", f"得到 {got!r}")
check("★但失败原因被记进 last_error()（不再是无头案）",
      "模拟 kernel32 不可用" in err, repr(err))

# 恢复正常后 last_error 要被清空，不能留着旧的误导排查
gameproc._find_game_process()
check("后续检测成功后 last_error() 被清空", gameproc.last_error() == "",
      repr(gameproc.last_error()))


# ---------- 5. web/api.py 的闸门真的接上了 ----------

from fastapi import HTTPException  # noqa: E402
from web import api  # noqa: E402

def _guard_with(names):
    return with_names(names, lambda k: api._running_guard("测试动作"))

raised2 = False
try:
    _guard_with(["d2rloader.exe"])
except HTTPException as e:
    raised2 = e.status_code == 409
check("★API 层 _running_guard 在 D2RLoader.exe 在跑时返回 409", raised2)

raised3 = False
msg3 = ""
try:
    _guard_with(["d2rloader.exe"])
except HTTPException as e:
    raised3 = True
    msg3 = str(e.detail)
check("409 提示里点名了是哪个进程在挡路",
      raised3 and "d2rloader.exe" in msg3, msg3)

ok = True
try:
    _guard_with(["notepad.exe"])
except HTTPException:
    ok = False
check("没人在跑时 _running_guard 放行", ok)

# 打桩必须是显式的：真实环境此刻游戏没在跑
#
# ⚠ 2026-10-18：这条原来写成**断言**，于是「玩家正在玩游戏时跑全量单测」
#   必然假红（实测：`真实 is_game_running()=True`）。它的本意是**证明前面的
#   断言用的是打桩值**，而这个证明在打桩那一刻就已经成立了 ——
#   所以真实环境在跑时改成**跳过并说明**，别拿环境状态冒充回归。
real_running = gameproc.is_game_running()
if real_running:
    print("  SKIP 真实环境此刻游戏在跑（is_game_running()=True）："
          "跳过这条前置检查；上面各条用的确实是打桩值（打桩处已断言）。")
else:
    check("真实环境此刻游戏没在跑（保证上面用的是打桩不是真值）",
          real_running is False, f"真实 is_game_running()={real_running}")


def main():
    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
