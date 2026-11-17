# -*- coding: utf-8 -*-
"""启动前环境自检：WebView2 运行时 / .NET Framework / 系统版本。

## 为什么需要它（2026-11-18 用户报「有的人打开是一片空白」）

pywebview 在 Windows 上开窗口前会做两道判断（`pywebview/platforms/winforms.py:68-160`）：

1. `.NET Framework Release >= 394802`（4.6.2+）
2. 注册表里 WebView2 的 `pv >= 86.0.622.0`

**任一不满足就静默退回 MSHTML（IE11）内核**。而本项目前端是彻头彻尾的 ES6+
（`async/await` 101 处、`?.` 66 处、模板字符串 1300 处），IE11 在**解析阶段**
就整体报错、一行都不执行 —— 用户看到的就是「窗口在、里面一片空白、没有任何提示」。

网吧/精简系统高发：Win7 官方只支持 WebView2 到 109 且已停更，ghost 镜像常常
既没装 WebView2、.NET 也停在 4.0/4.5。

## 只做三件事：查、说、修

- **查**：注册表读 .NET Release 与 WebView2 的 `pv`，口径与 pywebview **完全一致**
  （否则我们判"有"、pywebview 判"没有"，照样白屏）；
- **说**：缺什么用原生 `MessageBoxW` 说清 —— 不依赖任何 GUI 框架，
  WebView2 缺了也能弹出来；
- **修**：可选下载官方 Evergreen Bootstrapper 并 `/silent /install`；
  装不上就退回浏览器模式（`--browser`），那条路只要有个浏览器就能用。

## 诊断开关

`D2RL_PREFLIGHT_FORCE=missing` → 强制按"缺运行时"处理（**只用于验证弹框/日志**，
不会真去装东西）。给自动化验收用，正常使用时不要设。
"""
import ctypes
import os
import platform
import subprocess
import sys
import time
import urllib.request

#: .NET Framework 4.6.2 的 Release 号（pywebview 用的同一个阈值）
DOTNET_MIN_RELEASE = 394802
#: WebView2 运行时最低版本（pywebview 用的同一个阈值）
WEBVIEW2_MIN_VERSION = "86.0.622.0"
#: 微软官方 Evergreen Bootstrapper（约 2 MB，装完才是完整运行时）
WEBVIEW2_BOOTSTRAPPER_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
WEBVIEW2_DOWNLOAD_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/"
DOTNET_DOWNLOAD_PAGE = "https://dotnet.microsoft.com/download/dotnet-framework/net48"

#: WebView2 在注册表里的四种渠道（与 pywebview 同序：稳定/测试/开发/Canary）
_WEBVIEW2_GUIDS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",   # Evergreen Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",   # Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",   # Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",   # Canary
)

_LOG_LIMIT = 400_000           # startup.log 超过这个大小就轮转一次，别无限长


# ---------------------------------------------------------------------------
# 版本比较
# ---------------------------------------------------------------------------
def ver_tuple(s):
    """"157.0.4341.46" → (157, 0, 4341, 46)（只取数字段，非法段记 0）。"""
    out = []
    for part in str(s or "").strip().split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num) if num else 0)
    return tuple(out) or (0,)


def ver_ge(a, b):
    """`a >= b`，按段比较、短的一方补 0（"157.0" >= "86.0.622.0" 为真）。"""
    x, y = ver_tuple(a), ver_tuple(b)
    n = max(len(x), len(y))
    x = x + (0,) * (n - len(x))
    y = y + (0,) * (n - len(y))
    return x >= y


# ---------------------------------------------------------------------------
# 注册表读取（非 Windows / 权限异常一律当"读不到"）
# ---------------------------------------------------------------------------
def _reg_value(root_name, path, name):
    try:
        import winreg
    except ImportError:
        return ""
    try:
        root = getattr(winreg, root_name)
        with winreg.OpenKey(root, path) as k:
            val, _typ = winreg.QueryValueEx(k, name)
        return "" if val is None else str(val)
    except Exception:                      # noqa: BLE001  读不到就是没有
        return ""


def dotnet_release():
    """本机 .NET Framework 4.x 的 Release 号；读不到返回 0。"""
    for root in ("HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER"):
        val = _reg_value(root, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full",
                         "Release")
        if val.isdigit():
            return int(val)
    return 0


def webview2_version():
    """pywebview 会认到的 WebView2 版本（口径与它一致：环境变量优先，其次注册表）。

    读不到返回 `""`。**注意**：只看注册表/环境变量，不看磁盘 —— 因为 pywebview
    也只认这两个，用别的依据会得出"有运行时"的错误结论，然后照样白屏。
    """
    forced = (os.environ.get("WEBVIEW2_RUNTIME_PATH") or "").strip()
    if forced:
        return "env"
    machine = platform.machine().lower()
    for guid in _WEBVIEW2_GUIDS:
        # pywebview 的取法：x86 或 HKCU 走不带 WOW6432Node 的路径，其余走 WOW6432Node
        for root_name, wrap in (("HKEY_CURRENT_USER", False),
                                ("HKEY_LOCAL_MACHINE", True)):
            if wrap and machine in ("amd64", "x86_64", "arm64"):
                path = r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\%s" % guid
            else:
                path = r"SOFTWARE\Microsoft\EdgeUpdate\Clients\%s" % guid
            pv = _reg_value(root_name, path, "pv")
            if pv and ver_ge(pv, WEBVIEW2_MIN_VERSION):
                return pv
    return ""


def webview2_on_disk():
    """磁盘上有没有 WebView2 程序文件（**只用于提示**，不当作"可用"的依据）。

    典型场景：注册表登记被清理过 / 用绿色版运行时 —— 文件在但 pywebview 认不到，
    仍然会退回 IE11。这种要提示"重装一次运行时"，而不是告诉用户"没问题"。
    """
    cands = [
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     "Microsoft", "EdgeWebView", "Application"),
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                     "Microsoft", "EdgeWebView", "Application"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""),
                     "Microsoft", "EdgeWebView", "Application"),
    ]
    for base in cands:
        if not base or not os.path.isdir(base):
            continue
        try:
            for name in os.listdir(base):
                exe = os.path.join(base, name, "msedgewebview2.exe") \
                    if os.path.isdir(os.path.join(base, name)) else ""
                if exe and os.path.isfile(exe):
                    return name
        except OSError:
            continue
    return ""


def windows_info():
    """`{release, build, name}`；非 Windows 返回空串。"""
    info = {"release": "", "build": "", "name": platform.platform()}
    try:
        v = sys.getwindowsversion()
    except Exception:                      # noqa: BLE001
        return info
    info["release"] = "%d.%d" % (v.major, v.minor)
    info["build"] = str(v.build)
    names = {(6, 1): "Windows 7", (6, 2): "Windows 8", (6, 3): "Windows 8.1",
             (10, 0): "Windows 10/11"}
    info["name"] = names.get((v.major, v.minor), info["name"])
    return info


# ---------------------------------------------------------------------------
# 自检
# ---------------------------------------------------------------------------
def check():
    """跑一次自检。返回 dict：

    ```
    {"ok": bool, "problems": [{code, title, detail, url}], "dotnet": int,
     "webview2": "157.0.4341.46", "webview2_on_disk": "...", "windows": {...},
     "renderer": "edgechromium" | "mshtml"}
    ```
    `renderer` 是**预计**会用到的内核：mshtml 就等于"会白屏"。
    """
    forced = (os.environ.get("D2RL_PREFLIGHT_FORCE") or "").strip().lower()
    win = windows_info()
    dn = dotnet_release()
    wv = webview2_version()
    on_disk = webview2_on_disk()
    problems = []

    if forced in ("missing", "webview2", "1", "true"):
        dn, wv = min(dn, 0), ""

    is_win = platform.system() == "Windows"
    legacy_win = is_win and win["release"] in ("6.1", "6.2", "6.3")
    if legacy_win:
        problems.append({
            "code": "windows",
            "title": "系统版本太旧（%s）" % win["name"],
            "detail": "WebView2 在 %s 上官方只支持到 109 版且已停止更新，"
                      "多数机器装不上。建议升级到 Windows 10 及以上；"
                      "现在也可以先用浏览器模式。" % win["name"],
            "url": WEBVIEW2_DOWNLOAD_PAGE,
        })
    if dn < DOTNET_MIN_RELEASE:
        problems.append({
            "code": "dotnet",
            "title": ".NET Framework 4.6.2 或更高版本缺失",
            "detail": "当前检测到 Release=%s（需要 ≥ %d）。缺它时窗口内核会退回 "
                      "IE11，新界面在 IE11 上会整片空白。" % (dn or "未安装", DOTNET_MIN_RELEASE),
            "url": DOTNET_DOWNLOAD_PAGE,
        })
    if not wv:
        hint = ""
        if on_disk:
            hint = ("（磁盘上其实有 WebView2 %s 的文件，但系统里没有登记，"
                    "重装一次运行时即可修好）" % on_disk)
        problems.append({
            "code": "webview2",
            "title": "Microsoft Edge WebView2 运行时缺失",
            "detail": "窗口内核会退回 IE11，而新界面在 IE11 上会整片空白。" + hint,
            "url": WEBVIEW2_DOWNLOAD_PAGE,
            "bootstrap": WEBVIEW2_BOOTSTRAPPER_URL,
        })

    ok = not problems
    return {
        "ok": ok,
        "problems": problems,
        "dotnet": dn,
        "webview2": wv,
        "webview2_on_disk": on_disk,
        "windows": win,
        "renderer": "edgechromium" if ok else "mshtml",
    }


def describe(res):
    """把自检结果变成一段给人看的话（弹框正文 / 日志都用它）。"""
    lines = ["检测到缺少运行组件，直接打开会是一片空白窗口。", ""]
    for i, p in enumerate(res.get("problems") or [], 1):
        lines.append("%d) %s" % (i, p["title"]))
        lines.append("   " + p["detail"])
        if p.get("url"):
            lines.append("   下载：" + p["url"])
        lines.append("")
    lines.append("可以先「自动安装」再重开；不想装的话，用浏览器模式也能正常使用"
                 "（功能和窗口里一样，只是少了原生文件选择框）。")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 原生弹框（不依赖 pywebview / tkinter；WebView2 缺了也能弹）
# ---------------------------------------------------------------------------
MB_OK, MB_OKCANCEL, MB_YESNO = 0x0, 0x1, 0x4
MB_ICONERROR, MB_ICONWARNING, MB_ICONQUESTION = 0x10, 0x30, 0x20
#: ★ 无属主的 MessageBox 可能被别的窗口压住（实测：弹框被启动器窗口盖掉一半），
#: 这条"必须让用户看到"的提示一律置顶。
MB_TOPMOST = 0x00040000
IDOK, IDCANCEL, IDYES, IDNO = 1, 2, 6, 7


def message_box(text, title="D2RLoader管理器",
                flags=MB_OK | MB_ICONWARNING | MB_TOPMOST):
    """弹一个系统原生框，返回按钮 ID；非 Windows / 调用失败返回 IDCANCEL。

    默认带 `MB_TOPMOST`：这类提示是"不看到就没法继续"，被窗口压住等于没提示。
    """
    if platform.system() != "Windows":
        print("[%s] %s" % (title, text))
        return IDCANCEL
    try:
        return int(ctypes.windll.user32.MessageBoxW(None, str(text), str(title),
                                                    int(flags) | MB_TOPMOST))
    except Exception:                      # noqa: BLE001
        print("[%s] %s" % (title, text))
        return IDCANCEL


# ---------------------------------------------------------------------------
# 自动安装
# ---------------------------------------------------------------------------
def download_bootstrapper(dest_dir, timeout=90):
    """下载 WebView2 Evergreen Bootstrapper。返回 (路径, 错误文案)。"""
    try:
        os.makedirs(dest_dir, exist_ok=True)
    except OSError as e:
        return "", "建不了临时目录：%s" % e
    dest = os.path.join(dest_dir, "MicrosoftEdgeWebview2Setup.exe")
    try:
        req = urllib.request.Request(
            WEBVIEW2_BOOTSTRAPPER_URL,
            headers={"User-Agent": "D2RLoaderManager/WebView2Bootstrap"})
        with urllib.request.urlopen(req, timeout=timeout) as r, \
                open(dest, "wb") as f:
            while True:
                chunk = r.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
        if os.path.getsize(dest) < 500_000:      # 真正的安装器约 1.8 MB
            return "", "下载到的文件不完整（%d 字节），可能被网络拦截了" % \
                os.path.getsize(dest)
        return dest, ""
    except Exception as e:                 # noqa: BLE001  网络错误一律如实报
        return "", "下载失败：%s" % e


def run_bootstrapper(path, timeout=600):
    """静默安装 WebView2。返回 (ok, 说明)。

    装机需要管理员权限；非管理员时安装器会自己弹 UAC —— 网吧/受控电脑上
    可能直接失败，此时由调用方退回浏览器模式。
    """
    if not (path and os.path.isfile(path)):
        return False, "安装器不存在"
    try:
        r = subprocess.run([path, "/silent", "/install"],
                           capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "安装超时（%d 秒）" % timeout
    except OSError as e:
        return False, "启动安装器失败：%s" % e
    if r.returncode == 0:
        return True, "安装器返回成功"
    tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
    return False, "安装器返回码 %s%s" % (r.returncode, ("：" + tail[-200:]) if tail else "")


# ---------------------------------------------------------------------------
# 编排：弹框 → 可选安装 → 返回下一步
# ---------------------------------------------------------------------------
def handle_missing(res, title="D2RLoader管理器", ask=None, install=None,
                   open_url=None, sleep=None):
    """缺组件时的交互编排。返回 `"installed"` / `"browser"` / `"exit"`。

    三个可注入的参数（`ask` / `install` / `open_url`）只为单测：默认就是
    原生弹框、下载安装、打开下载页。

    流程：
      1. 弹框说清缺什么（附下载地址），问"要现在自动安装吗"；
      2. 是 → 下载 + 静默安装 → 成功则 `"installed"`（调用方重新自检）；
      3. 否 / 装失败 → 问"改用浏览器模式打开吗" → `"browser"`；再拒绝 → `"exit"`
         （并把下载页打开，省得用户还要自己搜）。
    """
    _ask = ask or message_box
    _install = install or _install_webview2
    _open = open_url or (lambda u: _safe_open(u))
    _sleep = sleep or time.sleep

    codes = {p["code"] for p in (res.get("problems") or [])}
    text = describe(res)
    only_dotnet = codes == {"dotnet"}
    if only_dotnet:
        _ask("本机缺少 .NET Framework 4.6.2 或更高版本。\n\n"
             "把它装上后重开即可；也可以现在改用浏览器模式（不需要这个组件）。\n\n"
             "下载：" + DOTNET_DOWNLOAD_PAGE,
             title, MB_OKCANCEL | MB_ICONWARNING)
        _open(DOTNET_DOWNLOAD_PAGE)
        return "browser"

    if "webview2" not in codes:
        # 只剩系统版本太旧之类：装不了，只能提示 + 浏览器模式
        _ask(text, title, MB_OK | MB_ICONWARNING)
        return "browser"

    ans = _ask(text + "\n\n现在自动下载并安装 WebView2 吗？（约 2 MB，需要管理员权限）",
               title, MB_YESNO | MB_ICONQUESTION)
    if ans == IDYES:
        ok, why = _install()
        if ok:
            _sleep(0.5)
            again = check()
            if again.get("ok"):
                return "installed"
            _ask("安装器说成功了，但系统里还是没检测到 WebView2。\n\n"
                 + describe(again), title, MB_OK | MB_ICONWARNING)
        else:
            _ask("自动安装没有成功：" + why + "\n\n"
                 "可以手动装一次（下载页已打开），或者改用浏览器模式。",
                 title, MB_OK | MB_ICONWARNING)
            _open(WEBVIEW2_DOWNLOAD_PAGE)

    ans = _ask("改用浏览器模式打开吗？\n\n"
               "功能和窗口里完全一样，只是文件/目录选择要用「粘贴路径」。",
               title, MB_YESNO | MB_ICONQUESTION)
    return "browser" if ans == IDYES else "exit"


def _install_webview2():
    """下载 + 静默安装 WebView2（默认实现）。返回 (ok, 说明)。"""
    import tempfile
    path, err = download_bootstrapper(tempfile.gettempdir())
    if not path:
        return False, err
    return run_bootstrapper(path)


def _safe_open(url):
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:                      # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# 启动日志
# ---------------------------------------------------------------------------
def log_path(data_dir):
    return os.path.join(data_dir, "startup.log")


def write_log(data_dir, msg, res=None, extra=None):
    """往 `<数据目录>/startup.log` 追加一块带时间戳的记录。失败绝不抛异常。

    为什么要日志：白屏时用户什么也说不清、我们也复现不了。把「系统版本 /
    .NET / WebView2 / 预计内核 / 端口 / 异常」落在持久目录，让用户直接把文件发来。
    """
    lines = ["=" * 68,
             "时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"),
             "说明：%s" % msg]
    if res is not None:
        win = res.get("windows") or {}
        lines.append("系统：%s（%s build %s）" % (win.get("name", ""),
                                                 win.get("release", ""),
                                                 win.get("build", "")))
        lines.append(".NET Framework Release：%s" % (res.get("dotnet") or 0))
        lines.append("WebView2（pywebview 口径）：%s" % (res.get("webview2") or "未检测到"))
        if res.get("webview2_on_disk"):
            lines.append("WebView2（磁盘文件）：%s" % res["webview2_on_disk"])
        lines.append("预计内核：%s" % res.get("renderer", ""))
        for p in res.get("problems") or []:
            lines.append("问题[%s]：%s —— %s" % (p.get("code"), p.get("title"),
                                                p.get("detail")))
    for k, v in (extra or {}).items():
        lines.append("%s：%s" % (k, v))
    text = "\n".join(lines) + "\n"
    try:
        os.makedirs(data_dir, exist_ok=True)
        p = log_path(data_dir)
        if os.path.isfile(p) and os.path.getsize(p) > _LOG_LIMIT:
            try:
                os.replace(p, p + ".1")
            except OSError:
                pass
        with open(p, "a", encoding="utf-8") as f:
            f.write(text)
        return p
    except Exception:                      # noqa: BLE001  日志失败不能影响启动
        return ""
