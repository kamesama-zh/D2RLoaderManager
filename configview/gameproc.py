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

#: OpenProcess 的访问权（win32 常量；`_exited` 与关闭流程共用）
_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000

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


_PROCESSENTRY32_FIELDS = None


def _k32():
    """取 kernel32 并**显式声明签名**。

    ★ 为什么必须设 restype（2026-11-01）：`CreateToolhelp32Snapshot` 返回 HANDLE，
    64 位下是 8 字节；不设 restype 时 ctypes 默认按 `c_int`（4 字节）解释，
    句柄被截断 —— 拿一个错位的句柄去 Process32First，轻则快照读不出来
    （表现为「明明在跑却说没跑」），重则命中别的句柄。
    同一个文件里 `terminate_game_processes` 早就为 OpenProcess 写了这条警告，
    这里当年漏了。

    不缓存 lib：单测用假 kernel32 替换 `ctypes.windll.kernel32`，
    缓存会把第一份钉死，后面几条用例就测不到真实路径了。
    """
    import ctypes
    from ctypes import wintypes

    lib = ctypes.windll.kernel32
    try:
        lib.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        lib.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        lib.Process32First.restype = wintypes.BOOL
        lib.Process32First.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        lib.Process32Next.restype = wintypes.BOOL
        lib.Process32Next.argtypes = (wintypes.HANDLE, ctypes.c_void_p)
        lib.CloseHandle.restype = wintypes.BOOL
        lib.CloseHandle.argtypes = (wintypes.HANDLE,)
    except Exception:                       # noqa: BLE001  假 kernel32 上设不上就算了
        pass
    return lib


def _entry_type():
    """PROCESSENTRY32 结构（只算一次）。"""
    global _PROCESSENTRY32_FIELDS
    import ctypes
    from ctypes import wintypes
    if _PROCESSENTRY32_FIELDS is None:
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
        _PROCESSENTRY32_FIELDS = PROCESSENTRY32
    return _PROCESSENTRY32_FIELDS


def _snapshot_processes():
    """走一遍进程快照 → ``[(pid, 名字, 线程数), ...]``；失败返回 [] 并记 `last_error()`。

    两个调用方（找第一个命中 / 列出全部命中）共用这一份，避免一个有 argtypes
    一个没有这种「修了一半」的状态。

    ★ 为什么要带线程数（2026-11-02）：Windows 上**已经退出**的进程只要内核对象
      还被谁引用着，就仍然会出现在这个快照里 —— 而且线程数是 0。
      任务管理器不显示这类「幽灵」，于是用户看到「任务管理器里没有，
      启动器却说在运行」。实测就是这么来的：D2RLoader.exe 启动即崩溃
      （0xc0000409），崩溃后那条记录留了一整晚。
    """
    global _LAST_ERROR
    _LAST_ERROR["text"] = ""
    import ctypes

    TH32CS_SNAPPROCESS = 0x00000002
    k32 = _k32()
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    invalid = (-1, ctypes.c_void_p(-1).value)
    if snap in invalid or not snap:
        _LAST_ERROR["text"] = "CreateToolhelp32Snapshot 返回无效句柄"
        return []
    out = []
    try:
        E = _entry_type()
        entry = E()
        entry.dwSize = ctypes.sizeof(E)
        ok = k32.Process32First(snap, ctypes.byref(entry))
        while ok:
            name = entry.szExeFile.decode("mbcs", "replace")
            out.append((int(entry.th32ProcessID), name, int(entry.cntThreads)))
            ok = k32.Process32Next(snap, ctypes.byref(entry))
    finally:
        try:
            k32.CloseHandle(snap)
        except Exception:                   # noqa: BLE001
            pass
    return out


def _exited(pid):
    """这个 PID 对应的进程是不是**已经退出**了（但内核对象还被人拿着）。

    返回 True=已退出，False=还在跑，None=打不开（权限不足等，不敢乱判）。

    判据用 `WaitForSingleObject(h, 0)`：进程退出后句柄变「已触发」。
    比 `GetExitCodeProcess()` 靠谱 —— 后者返回 259 时既可能是 STILL_ACTIVE，
    也可能是一个真的以 259 退出的进程。
    """
    try:
        import ctypes
        from ctypes import wintypes

        k32 = _k32()
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL,
                                    wintypes.DWORD)
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        h = k32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE,
                            False, int(pid))
        if not h:
            return None
        try:
            return k32.WaitForSingleObject(h, 0) == 0     # WAIT_OBJECT_0
        finally:
            k32.CloseHandle(h)
    except Exception:                        # noqa: BLE001  打桩环境没有这些 API
        return None


def is_live_entry(pid, threads):
    """快照里这一条是**活着的进程**吗？

    1. 线程数 0 ⇒ 一定是已退出（活进程至少有一个主线程）—— 这就是幽灵；
    2. 线程数 > 0 时再用 `_exited()` 确认一次（极少数进程正在退出途中）。
    """
    try:
        if threads is not None and int(threads) <= 0:
            return False
    except (TypeError, ValueError):
        pass
    return _exited(pid) is not True


def _find_game_process(exe_name=None):
    """走一遍进程快照，返回命中的进程名（小写）；没命中或失败返回 ""。

    打桩点：测试用假 kernel32 替掉 `ctypes.windll.kernel32`，
    走的是与真实运行完全相同的代码路径，见 tests/test_gameproc.py。

    ★ 2026-11-02：已退出但残留的条目（线程数 0）不算「在跑」，见 `is_live_entry`。
    """
    wanted = GAME_PROCESSES if exe_name is None else (exe_name,)
    want = set((w or "").lower() for w in wanted if w)
    if not want:
        return ""
    if not sys.platform.startswith("win"):
        return ""
    try:
        for pid, name, threads in _snapshot_processes():
            if (name or "").lower() in want and is_live_entry(pid, threads):
                return name.lower()
        return ""
    except Exception as e:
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


# ==========================================================================
# 关闭游戏进程（2026-10-11）
# ==========================================================================
#
# 「启动游戏」的反向操作。**杀伤力大**，所以：
#   · 必须先在界面弹二次确认（前端负责，后端只提供能力 + 再校验一次）
#   · 进程不存在不是错误 —— 直接如实报「本来就没在跑」
#   · 失败要带**原因**（权限不足 / 进程已退出 / 快照失败），不许闷掉
#   · 结束后**复查**一遍，避免「报告成功但进程还在」

#: 等多久确认进程真的退出（毫秒）。TerminateProcess 是异步的，
#: 不等一下就会「报告成功、进程其实还在」。
_TERMINATE_WAIT_MS = 3000


def list_game_processes(exe_name=None):
    """列出在跑的游戏相关进程：`[{"pid": int, "name": str}, ...]`。

    与 `which_game_process` 同源（同一套 toolhelp 快照），
    但返回**全部命中**而不是第一个 —— 关闭时要一次关干净，
    界面显示「谁在跑 + PID」时也靠它。
    """
    if not sys.platform.startswith("win"):
        return []
    wanted = GAME_PROCESSES if exe_name is None else (exe_name,)
    want = set((w or "").lower() for w in wanted if w)
    if not want:
        return []
    try:
        return [{"pid": pid, "name": name}
                for pid, name, threads in _snapshot_processes()
                if (name or "").lower() in want and is_live_entry(pid, threads)]
    except Exception as e:
        global _LAST_ERROR
        _LAST_ERROR["text"] = "%s: %s" % (type(e).__name__, e)
        return []


def ghost_processes(exe_name=None):
    """列出**已退出但还留在快照里**的同名条目（幽灵）。

    界面/日志用它解释「为什么以前会一直显示在运行」：这些条目线程数是 0，
    不占文件、不影响写盘，但它们会让「按名字找进程」的检测误判。
    """
    if not sys.platform.startswith("win"):
        return []
    wanted = GAME_PROCESSES if exe_name is None else (exe_name,)
    want = set((w or "").lower() for w in wanted if w)
    if not want:
        return []
    try:
        return [{"pid": pid, "name": name, "threads": threads}
                for pid, name, threads in _snapshot_processes()
                if (name or "").lower() in want and not is_live_entry(pid, threads)]
    except Exception:                        # noqa: BLE001
        return []


def terminate_game_processes(exe_name=None, wait_ms=_TERMINATE_WAIT_MS):
    """结束在跑的游戏进程。返回一份**如实**的结果报告：

    ```
    {"ok": bool,            # 全部结束掉才算 True
     "found": [{"pid","name"}],   # 开始前在跑的
     "killed": [{"pid","name"}],  # 确实结束的
     "failed": [{"pid","name","reason"}],
     "reason": str}         # 没找到进程 / 整体失败时的说明
    ```

    ⚠️ **先开后杀**：调用方（API 层）必须先确认用户已二次确认。
    这里不做确认——它是能力层，确认是调用方的责任。

    ⚠️ 结束进程是**不可逆**的：未保存的存档会丢。所以前端必须把风险说清楚。
    """
    found = list_game_processes(exe_name)
    rep = {"ok": False, "found": found, "killed": [], "failed": [],
           "reason": ""}
    if not sys.platform.startswith("win"):
        rep["reason"] = "只支持 Windows"
        return rep
    if not found:
        #不是错误：本来就没在跑，如实说
        rep["ok"] = True
        rep["reason"] = "游戏本来就没有在运行"
        return rep

    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.windll.kernel32
        # ⚠️⚠️ 64 位下句柄是 64 位宽，**不设 restype 会被默认按 c_int 截断**，
        #    拿着一个错位的句柄去 TerminateProcess 可能关掉**别的进程**。
        #    这不是理论风险 —— 这是本文件里最危险的一行。
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL,
                                    wintypes.DWORD)
        k32.TerminateProcess.restype = wintypes.BOOL
        k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        k32.GetLastError.restype = wintypes.DWORD

        for p in found:
            pid, name = p["pid"], p["name"]
            h = k32.OpenProcess(_PROCESS_TERMINATE | _PROCESS_QUERY_LIMITED_INFORMATION
                                | _SYNCHRONIZE, False, pid)
            if not h:
                err = k32.GetLastError()
                # 5 = ERROR_ACCESS_DENIED，87 = ERROR_INVALID_PARAMETER
                why = {5: "权限不足（游戏可能以管理员身份运行）",
                       87: "参数无效（进程可能刚好已退出）"}.get(
                           err, "OpenProcess 失败，错误码 %d" % err)
                rep["failed"].append({"pid": pid, "name": name, "reason": why})
                continue
            try:
                if not k32.TerminateProcess(h, 1):
                    err = k32.GetLastError()
                    rep["failed"].append({
                        "pid": pid, "name": name,
                        "reason": "TerminateProcess 失败，错误码 %d" % err})
                    continue
                # 等它真的退干净（TerminateProcess 是异步的）
                k32.WaitForSingleObject(h, wait_ms)
                rep["killed"].append({"pid": pid, "name": name})
            finally:
                k32.CloseHandle(h)
    except Exception as e:
        rep["reason"] = "%s: %s" % (type(e).__name__, e)
        rep["ok"] = bool(rep["killed"]) and not rep["failed"]
        return rep

    #复查一遍：别「报告成功、进程其实还在」（比如有守护进程把它拉起来了）
    still = [x for x in list_game_processes(exe_name)
             if x["pid"] in {k["pid"] for k in rep["killed"]}]
    for x in still:
        rep["killed"] = [k for k in rep["killed"] if k["pid"] != x["pid"]]
        rep["failed"].append({"pid": x["pid"], "name": x["name"],
                              "reason": "结束后仍在运行（可能被其他进程拉起）"})
    rep["ok"] = bool(rep["killed"]) and not rep["failed"]
    if not rep["ok"] and not rep["reason"]:
        rep["reason"] = ("有一个游戏进程结束后仍在运行"
                         if not rep["failed"] else
                         "%d 个进程没能关闭" % len(rep["failed"]))
    return rep
