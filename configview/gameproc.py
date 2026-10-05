# -*- coding: utf-8 -*-
"""游戏进程检测（默认值第 5 条 / E7）。

切换版本或落地写档前必须先确认 D2R.exe 没在跑——文件被占用时写档会失败，
更糟的是「写了一半」造成插件与配置错配。

只用标准库：Windows 下 tasklist 太慢，改用 toolhelp32 快照 API（同进程内毫秒级）。
非 Windows 平台直接返回「未运行」（本工具只面向 Windows，但保持可测试性）。
"""
import os
import sys

GAME_PROCESS = "D2R.exe"


def is_game_running(exe_name=GAME_PROCESS):
    """游戏是否正在运行。返回 bool。检测失败时返回 False（不误拦用户操作）。"""
    if not sys.platform.startswith("win"):
        return False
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
            return False
        try:
            entry = PROCESSENTRY32()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
            want = exe_name.lower()
            ok = k32.Process32First(snap, ctypes.byref(entry))
            while ok:
                name = entry.szExeFile.decode("mbcs", "replace").lower()
                if name == want:
                    return True
                ok = k32.Process32Next(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
        return False
    except Exception:
        return False


def assert_not_running(exe_name=GAME_PROCESS):
    """游戏在跑时抛 RuntimeError（供 API 层统一转换为 409 提示）。"""
    if is_game_running(exe_name):
        raise GameRunningError(
            f"检测到 {exe_name} 正在运行，已拒绝改动任何文件。"
            "请先完全退出游戏再操作。")
    return True


class GameRunningError(RuntimeError):
    """游戏运行中，禁止写档。"""
