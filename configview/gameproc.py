# -*- coding: utf-8 -*-
"""游戏进程检测（默认值第 5 条 / E7）。

切换版本或落地写档前必须先确认游戏没在跑——文件被占用时写档会失败，
更糟的是「写了一半」造成插件与配置错配。

只用标准库：Windows 下 tasklist 太慢，改用 toolhelp32 快照 API（同进程内毫秒级）。
非 Windows 平台直接返回「未运行」（本工具只面向 Windows，但保持可测试性）。

**为什么要查两个进程名**（实测得出，不是想当然）：
D2RLoader 是启动器，它自己把游戏拉起来。实测游戏运行时，进程列表里出现的是
`H:\\gamess\\Diablo3.3\\D2RLoader.exe`（PID 35336，20:06:52 启动），
游戏窗口 `Diablo II: Resurrected` 就挂在这个进程上。
只查 `D2R.exe` 的老实现在这里返回 False ——「游戏运行中禁止写操作」
那道闸门等于没有。这是真实缺陷，不是理论风险。

零售版 D2R 也可能绕过 loader 直接起`D2R.exe`，所以两个都查。
"""
import os
import sys

GAME_PROCESS = "D2R.exe"
LOADER_PROCESS = "D2RLoader.exe"

#: 只要其中任一个在跑，就算「游戏正在运行」。名字保持官方大小写，
#: 比较时统一转小写（见 `_matches` 与 `is_game_running`）。
GAME_PROCESSES = (GAME_PROCESS, LOADER_PROCESS)


def _matches(names, wanted):
    """纯函数：进程名集合里有没有命中 wanted 的。

    `names` 是进程名的可迭代对象，`wanted` 是要查的 exe 名。
    两边都转小写再比（toolhelp 给的是原样大小写，比较前统一）。
    单独拆出来是为了能脱离 Windows 单测，见 tests/test_gameproc.py。
    """
    want = (wanted or "").lower()
    if not want:
        return False
    return any((n or "").lower() == want for n in names)


def is_game_running(exe_name=None):
    """游戏是否正在运行。返回 bool。

    `exe_name` 传 None（默认）时查 GAME_PROCESSES 里的全部；
    传字符串则只查那一个（供调用方单独区分「游戏在跑」还是「loader 在跑」）。

    **检测失败时返回 False（放行）** —— 这是刻意的：进程快照拿不到时若一律
    拦下，用户会遇到「明明没开游戏却不让改配置」，且无从判断原因。
    代价是快照失败时闸门会失效；所以另给了 `last_error()` 供排查。
    """
    return bool(_find_game_process(exe_name))


def which_game_process(exe_name=None):
    """返回当前在跑的那个进程名（`d2r.exe` / `d2rloader.exe`），都没在跑返回 ""。

    给接口层显示「到底是被谁挡住了」用——用户看到「d2rloader.exe 正在运行」
    比看到「游戏正在运行」更能对上他眼前的窗口。
    """
    return _find_game_process(exe_name)


#: 最近一次检测失败的异常文本（成功时清空）。排查「闸门为什么没拦住」用。
_LAST_ERROR = {"text": ""}


def last_error():
    """返回最近一次进程检测失败的异常描述；没失败过返回 ""。"""
    return _LAST_ERROR["text"]


def _find_game_process(exe_name=None):
    """走一遍进程快照，返回命中的进程名（小写）；没命中或失败返回 ""。

    打桩点：测试用假 kernel32 替掉 `ctypes.windll.kernel32`，
    走的是与真实运行完全相同的代码路径，见 tests/test_gameproc.py。
    """
    global _LAST_ERROR
    _LAST_ERROR["text"] = ""
    wanted = GAME_PROCESSES if exe_name is None else (exe_name,)
    want = set((w or "").lower() for w in wanted if w)
    if not want:
        return ""
    if not sys.platform.startswith("win"):
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002

        class PROCESSENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_char * 260),
            ]

        k32 = ctypes.windll.kernel32
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == -1 or snap == ctypes.c_void_p(-1).value:
            _LAST_ERROR["text"] = "CreateToolhelp32Snapshot 返回无效句柄"
            return ""
        try:
            entry = PROCESSENTRY32()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
            # 一次快照走完所有候选名，别每个名字重开一次快照。
            hit = ""
            ok = k32.Process32First(snap, ctypes.byref(entry))
            while ok:
                name = entry.szExeFile.decode("mbcs", "replace").lower()
                if name in want:
                    hit = name
                    break
                ok = k32.Process32Next(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return hit
    except Exception as e:
        # 静默失败会让「闸门没拦住」变成无头案，所以把原因记下来。
        _LAST_ERROR["text"] = "%s: %s" % (type(e).__name__, e)
        return ""


def assert_not_running(exe_name=None):
    """游戏在跑时抛 RuntimeError（供 API 层统一转换为 409 提示）。"""
    hit = _find_game_process(exe_name)
    if hit:
        raise GameRunningError(
            f"检测到 {hit} 正在运行，已拒绝改动任何文件。"
            "请先完全退出游戏再操作。")
    return True


class GameRunningError(RuntimeError):
    """游戏运行中，禁止写档。"""
