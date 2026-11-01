# -*- coding: utf-8 -*-
"""实验：Windows 上「已退出但句柄没关」的进程会不会继续被 toolhelp 列出来。

这决定了「任务管理器里没有、启动器却说在运行」到底是不是这个原因。

运行：.venv/Scripts/python.exe tools/_exp_zombie.py
"""
import gc
import subprocess
import sys
import time

sys.path.insert(0, ".")
from configview import gameproc


def raw_snapshot(pid):
    """直接问 toolhelp（不过我们的检测函数，避免它顺手打开/关闭句柄影响实验）。"""
    import ctypes
    k32 = gameproc._k32()
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    E = gameproc._entry_type()
    e = E()
    e.dwSize = ctypes.sizeof(E)
    ok = k32.Process32First(snap, ctypes.byref(e))
    hit = None
    while ok:
        if e.th32ProcessID == pid:
            hit = (e.szExeFile.decode("mbcs", "replace"), e.cntThreads)
        ok = k32.Process32Next(snap, ctypes.byref(e))
    k32.CloseHandle(snap)
    return hit


def main():
    print("=== A. 端着 Popen 句柄（不 poll / 不 wait）===")
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.3)"])
    print("   pid =", p.pid, "| 刚起来:", raw_snapshot(p.pid))
    time.sleep(1.5)
    print("   子进程已退出（只活 0.3s），句柄还端着 →", raw_snapshot(p.pid))
    p.wait()
    time.sleep(0.2)
    print("   wait() 之后 →", raw_snapshot(p.pid))

    print("\n=== B. 丢掉 Popen 对象（会被 __del__ 收掉吗）===")
    q = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.3)"])
    qpid = q.pid
    time.sleep(1.5)
    print("   句柄还端着 →", raw_snapshot(qpid))
    del q
    gc.collect()
    time.sleep(0.3)
    print("   del + gc 之后 →", raw_snapshot(qpid))

    print("\n=== 现在的检测函数怎么说 ===")
    print("   list_game_processes():", gameproc.list_game_processes())


if __name__ == "__main__":
    main()
