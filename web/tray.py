# -*- coding: utf-8 -*-
"""系统托盘图标（Windows，纯 ctypes，不加依赖）。

## 为什么需要它

网页模式（`settings.use_browser = true`）下没有 pywebview 窗口：进程在后台
跑 uvicorn，只有一个浏览器标签页。标签页一关，进程还在；任务管理器里那个
`D2RLoader管理器.exe` 对普通玩家来说既不敢杀也不知道该杀哪个。

所以网页模式启动后常驻一个托盘图标：

- 双击 / 菜单「打开配置页面」→ 用默认浏览器打开当前端口
- 菜单「退出启动器」→ 正常退出（后台线程置位，由 main 收尾关服务）

## 实现

没有用 pystray（要装依赖、还要 PIL 生成图标）。这里直接走 Win32：
注册一个隐藏窗口类 → `Shell_NotifyIconW` 加图标 → 自己 pump 消息。
菜单用 `TrackPopupMenu` + `TPM_RETURNCMD`（同步返回选中项，不用处理 WM_COMMAND）。

任何一步失败都**只返回 False**，由调用方退回「无托盘」的老行为 ——
托盘是便利功能，不该因为它在某些精简系统上不可用就让启动器退不出去。
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_COMMAND = 0x0111
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202

NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
IDI_APPLICATION = 32512
MF_STRING = 0x0000
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
SM_CXSMICON = 49
SM_CYSMICON = 50

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_shell = ctypes.WinDLL("shell32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _NID(ctypes.Structure):
    """NOTIFYICONDATAW（完整版：cbSize 必须是完整结构大小，V1 尺寸在部分系统上会被拒）。"""
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
                ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT),
                ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
                ("szInfo", wt.WCHAR * 256), ("uVersion", wt.UINT),
                ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", _GUID), ("hBalloonIcon", wt.HICON)]


class _WNDCLASSEX(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
                ("hIconSm", wt.HICON)]


class _POINT(ctypes.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG)]


_u32.CreateWindowExW.restype = wt.HWND
_u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE,
                                 wt.LPVOID]
_u32.DefWindowProcW.restype = LRESULT
_u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.RegisterClassExW.restype = wt.ATOM
_u32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEX)]
_u32.CreatePopupMenu.restype = wt.HMENU
_u32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
_u32.TrackPopupMenu.restype = ctypes.c_int
_u32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wt.HWND, wt.LPVOID]
_u32.SetForegroundWindow.argtypes = [wt.HWND]
_u32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
_u32.LoadImageW.restype = wt.HANDLE
_u32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT,
                            ctypes.c_int, ctypes.c_int, wt.UINT]
_u32.LoadIconW.restype = wt.HICON
_u32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPVOID]
_u32.GetSystemMetrics.restype = ctypes.c_int
_u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_u32.GetMessageW.restype = ctypes.c_int
_u32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_u32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_u32.DispatchMessageW.restype = LRESULT
_u32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_u32.DestroyWindow.argtypes = [wt.HWND]
_u32.DestroyMenu.argtypes = [wt.HMENU]
_u32.PostQuitMessage.argtypes = [ctypes.c_int]
_shell.Shell_NotifyIconW.restype = wt.BOOL
_shell.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NID)]


class _Tray:
    def __init__(self, url, title, on_open, on_quit):
        self.url = url
        self.title = title
        self.on_open = on_open or (lambda: None)
        self.on_quit = on_quit or (lambda: None)
        self.hwnd = None
        self.hicon = None
        self._ready = threading.Event()
        self._ok = False
        self._wndproc = None          # 必须持有引用，否则回调被 GC 掉会崩
        self._cls = "D2RLoaderTrayWnd"

    # ---------------------------------------------------------- 图标
    def _load_icon(self):
        try:
            from configview.paths import bundle_dir
            p = os.path.join(bundle_dir(), "assets", "icon.ico")
            if os.path.isfile(p):
                cx = _u32.GetSystemMetrics(SM_CXSMICON) or 16
                cy = _u32.GetSystemMetrics(SM_CYSMICON) or 16
                h = _u32.LoadImageW(None, p, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
                if h:
                    return h
        except Exception:                      # noqa: BLE001
            pass
        return _u32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wt.LPVOID))

    # ---------------------------------------------------------- 菜单
    def _popup(self):
        menu = _u32.CreatePopupMenu()
        if not menu:
            return
        _u32.AppendMenuW(menu, MF_STRING, 1, "打开配置页面")
        _u32.AppendMenuW(menu, MF_STRING, 2, "退出启动器")
        pt = _POINT()
        _u32.GetCursorPos(ctypes.byref(pt))
        _u32.SetForegroundWindow(self.hwnd)
        cmd = _u32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD,
                                  pt.x, pt.y, 0, self.hwnd, None)
        _u32.DestroyMenu(menu)
        if cmd == 1:
            self._safe(self.on_open)
        elif cmd == 2:
            self._safe(self.on_quit)
            _u32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def _safe(self, fn):
        try:
            fn()
        except Exception:                      # noqa: BLE001  托盘回调永不抛出
            pass

    # ---------------------------------------------------------- 窗口过程
    def _proc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                low = int(lparam) & 0xFFFF
                if low == WM_RBUTTONUP:
                    self._popup()
                    return 0
                if low in (WM_LBUTTONDBLCLK, WM_LBUTTONUP):
                    self._safe(self.on_open)
                    return 0
            if msg == WM_COMMAND:
                return 0
            if msg == WM_CLOSE:
                # ★ 关窗口 = 退出启动器：必须在这里也叫一次 on_quit。
                #   只 DestroyWindow 的话消息循环会结束，但主线程还卡在
                #   quit_evt.wait() 上 —— 托盘没了、进程还在，正是要修的病。
                self._safe(self.on_quit)
                _u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                _u32.PostQuitMessage(0)
                return 0
        except Exception:                      # noqa: BLE001
            pass
        return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # ---------------------------------------------------------- 线程
    def _run(self):
        try:
            self._wndproc = WNDPROC(self._proc)
            wc = _WNDCLASSEX()
            wc.cbSize = ctypes.sizeof(_WNDCLASSEX)
            wc.lpfnWndProc = self._wndproc
            wc.lpszClassName = self._cls
            if not _u32.RegisterClassExW(ctypes.byref(wc)):
                err = ctypes.get_last_error()
                if err not in (0, 1410):       # 1410 = 类已注册（重入）
                    self._ready.set()
                    return
            # 只建一个隐藏窗口：托盘回调需要 hwnd，但不需要任何可见 UI
            self.hwnd = _u32.CreateWindowExW(0, self._cls, self.title, 0,
                                             0, 0, 0, 0, None, None, None, None)
            if not self.hwnd:
                self._ready.set()
                return
            self.hicon = self._load_icon()
            nid = _NID()
            nid.cbSize = ctypes.sizeof(_NID)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAY
            nid.hIcon = self.hicon
            nid.szTip = (self.title or "")[:120]
            if not _shell.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                self._ready.set()
                return
            self._nid = nid
            self._ok = True
            self._ready.set()

            msg = wt.MSG()
            while _u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                _u32.TranslateMessage(ctypes.byref(msg))
                _u32.DispatchMessageW(ctypes.byref(msg))
            try:
                _shell.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
            except Exception:                  # noqa: BLE001
                pass
        except Exception:                      # noqa: BLE001
            self._ready.set()

    # ---------------------------------------------------------- 对外
    def start(self, timeout=4.0):
        t = threading.Thread(target=self._run, name="tray", daemon=True)
        t.start()
        self._ready.wait(timeout)
        return self._ok

    def stop(self):
        try:
            if self.hwnd:
                _u32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        except Exception:                      # noqa: BLE001
            pass


_current = None


def start(url, title="D2RLoader管理器", on_open=None, on_quit=None):
    """加托盘图标。成功返回 True；任何失败返回 False（调用方退回旧行为）。"""
    global _current
    if os.name != "nt":
        return False
    if _current is not None:
        return True
    if on_open is None:
        def on_open():
            import webbrowser
            webbrowser.open(url)
    tr = _Tray(url, title, on_open, on_quit)
    if not tr.start():
        return False
    _current = tr
    return True


def stop():
    global _current
    if _current is not None:
        _current.stop()
        _current = None
