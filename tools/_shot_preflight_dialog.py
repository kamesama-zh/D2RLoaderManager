# -*- coding: utf-8 -*-
"""截一张「缺 WebView2/.NET 时」的真实弹框（2026-11-18 的实装证据）。

做法：用临时 `APPDATA` 隔离数据目录 + `D2RL_PREFLIGHT_FORCE=missing` 模拟
"没装运行时的机器"，启动打包好的 exe，等原生弹框出现，**只截那个窗口的矩形**
（不截整屏，避免把桌面上的别的内容拍进来），然后杀掉进程树。

用法：.venv/Scripts/python.exe tools/_shot_preflight_dialog.py
产出：docs/shots/启动自检弹框-缺WebView2-2026-11-18.png
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXE = os.path.join(ROOT, "dist", "D2RLoader管理器.exe")
APP = "D2RLoader管理器"
OUT = os.path.join(ROOT, "docs", "shots", "启动自检弹框-缺WebView2-2026-11-18.png")

user32 = ctypes.WinDLL("user32", use_last_error=True)


def find_dialog(title, timeout=30):
    """等一个标题匹配的窗口出现，返回 hwnd（找不到返回 0）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            return hwnd
        time.sleep(0.3)
    return 0


def window_rect(hwnd):
    r = wt.RECT()
    if not user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(r)):
        return None
    return r.left, r.top, r.right, r.bottom


def capture_window(hwnd):
    """用 PrintWindow 只抓**这个窗口自己的画面**。

    为什么不用 ImageGrab 截屏：截图会把压在弹框上的别的窗口一起拍进去
    （实测把用户的 Chrome 也拍进来了），既不准也可能碰到隐私内容。
    `PW_RENDERFULLCONTENT = 2` 才能抓到 DWM 合成的现代窗口。
    """
    from PIL import Image
    l, t, r, b = window_rect(hwnd)
    w, h = r - l, b - t
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    hdc_screen = user32.GetDC(None)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
    gdi32.SelectObject(hdc_mem, hbmp)
    try:
        user32.PrintWindow(wt.HWND(hwnd), hdc_mem, 2)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG),
                        ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                        ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG),
                        ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                        ("biClrImportant", wt.DWORD)]

        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth = w
        bi.biHeight = -h              # 负数 = 自上而下，省得再翻转
        bi.biPlanes = 1
        bi.biBitCount = 32
        bi.biCompression = 0          # BI_RGB
        buf = ctypes.create_string_buffer(w * h * 4)
        got = gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf,
                              ctypes.byref(bi), 0)
        if got == 0:
            return None
        return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)


def main():
    if not os.path.isfile(EXE):
        print("找不到 exe：%s（先打包）" % EXE)
        return 2
    try:
        import PIL  # noqa: F401
    except ImportError:
        print("缺 Pillow：.venv/Scripts/python.exe -m pip install pillow")
        return 2

    appdata = tempfile.mkdtemp(prefix="shot_preflight_")
    env = dict(os.environ)
    env["APPDATA"] = appdata
    env["D2RL_PREFLIGHT_FORCE"] = "missing"
    proc = subprocess.Popen([EXE], cwd=os.path.dirname(EXE), env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        hwnd = find_dialog(APP, timeout=40)
        if not hwnd:
            print("没等到弹框（可能设置里开着浏览器模式）")
            return 2
        # 把弹框提到最前，确保 PrintWindow 拿到的是"用户看到的样子"
        user32.SetForegroundWindow(wt.HWND(hwnd))
        time.sleep(1.0)
        img = capture_window(hwnd)
        if img is None:
            print("抓窗口失败")
            return 2
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        img.save(OUT)
        print("截图：%s  %dx%d" % (OUT, img.size[0], img.size[1]))
        return 0
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True)
        time.sleep(0.5)
        shutil.rmtree(appdata, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
