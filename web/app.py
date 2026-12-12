# -*- coding: utf-8 -*-
"""D2RLoader管理器 WebUI 入口：pywebview 嵌入式 WebView2 或浏览器打开。
启动 FastAPI 后端 → 创建桌面窗口 / 打开浏览器。

原生能力（文件/目录选择）通过 pywebview js_api 暴露给前端：
`window.pywebview.api.pick_config_file()` 等。浏览器模式下该 API 不存在，
前端自动降级为"粘贴路径"输入。
"""
import json
import os
import sys
import threading
import time
import webbrowser

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
if _PARENT not in sys.path:
    sys.path.insert(0, _PARENT)

import uvicorn  # noqa: E402
from web.api import app as api_app, state as api_state  # noqa: E402
from configview import paths as app_paths  # noqa: E402

SETTINGS_PATH = app_paths.data_path("settings.json")
CRASH_LOG = app_paths.data_path("crash.log")

# D2：窗口标题与 exe 名统一为「D2RLoader管理器」。
# 与 configview/paths.py 的 APP_NAME 保持同一个字符串，避免两处各写一份再漂移。
APP_TITLE = app_paths.APP_NAME

DEFAULT_SETTINGS = {
    "engine": "baidu", "target_lang": "zh",
    "baidu_appid": "", "baidu_secret": "",
    "ai_base_url": "", "ai_api_key": "", "ai_model": "",
    "d2r_root": "", "plugin_config_map": {},
    "use_browser": False,
}

CONFIG_FILTERS = ("配置文件 (*.toml;*.cfg;*.config;*.ini;*.conf)", "所有文件 (*.*)")


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            return {**DEFAULT_SETTINGS, **json.load(f)}
    except Exception:
        return dict(DEFAULT_SETTINGS)


def find_free_port(start=17260, end=17300):
    import socket
    for port in range(start, end):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return start


class NativeApi:
    """暴露给前端的原生对话框能力。方法名即 JS 端 `pywebview.api.<name>`。"""

    def __init__(self):
        self._window = None

    def attach(self, window):
        self._window = window

    def _dialog(self, kind, **kw):
        import webview
        if self._window is None:
            return None
        return self._window.create_file_dialog(kind, **kw)

    def pick_config_file(self):
        """选择要编辑的配置文件，返回绝对路径字符串或 None。"""
        import webview
        res = self._dialog(webview.OPEN_DIALOG, allow_multiple=False,
                           file_types=CONFIG_FILTERS)
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else res

    def pick_folder(self):
        """选择目录（D2RLoader 根目录），返回绝对路径字符串或 None。"""
        import webview
        res = self._dialog(webview.FOLDER_DIALOG)
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else res

    def pick_plugin_files(self):
        """选择要添加的插件文件（.dll/.mpq/.zip），返回路径列表。"""
        import webview
        res = self._dialog(
            webview.OPEN_DIALOG, allow_multiple=True,
            file_types=("插件文件 (*.dll;*.mpq;*.zip)", "所有文件 (*.*)"))
        if not res:
            return []
        return list(res) if isinstance(res, (list, tuple)) else [res]

    def pick_plugin_package(self):
        """选择一个插件**包**（文件夹或 zip），返回路径。

        为什么要有这个（A12）：真实的插件包是**整个文件夹**
        （dll + mpq 目录 + README + 配置），只让用户逐个勾文件既费劲又
        容易漏。原生对话框的 `FOLDER_DIALOG` 能选目录，选不上的用户
        可以用「＋ 导入进库」走 zip/多选。

        返回 `{kind, path}`；`kind` 为 `folder` / `file` / ""（取消）。
        """
        import webview
        res = self._dialog(webview.FOLDER_DIALOG)
        if res:
            p = res[0] if isinstance(res, (list, tuple)) else res
            return {"kind": "folder", "path": p}
        # 文件夹对话框被取消时，再给一次选 zip 的机会（Windows 的
        # FOLDER_DIALOG 不能选文件，所以单独走OPEN_DIALOG）
        res2 = self._dialog(
            webview.OPEN_DIALOG, allow_multiple=False,
            file_types=("插件包 (*.zip)", "所有文件 (*.*)"))
        if not res2:
            return {"kind": "", "path": ""}
        p2 = res2[0] if isinstance(res2, (list, tuple)) else res2
        return {"kind": "file", "path": p2}

    def pick_save_path(self, default_name=""):
        """另存为：返回目标文件绝对路径或 None。"""
        import webview
        res = self._dialog(webview.SAVE_DIALOG, save_filename=default_name,
                           file_types=CONFIG_FILTERS)
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else res

    def pick_filter_file(self):
        """选择一个掉落过滤器文件（*.json），返回绝对路径或 None。

        P2「导入过滤器」用。**只能选单个文件**（ESR 的 `OpenFileDialog`
        也是 `allow_multiple=False` + `*.json` 过滤）。

        返回**路径**而不是文件内容 —— 因为过滤器的音效 / 图标资源
        （`sounds/` `icons/`）在**源文件旁边**，只有拿到路径才能一并搬过来。
        """
        import webview
        res = self._dialog(webview.OPEN_DIALOG, allow_multiple=False,
                           file_types=("过滤器文件 (*.json)", "所有文件 (*.*)"))
        if not res:
            return None
        return res[0] if isinstance(res, (list, tuple)) else res

    def quit(self):
        """菜单「退出」：由前端确认未保存后调用，优雅关窗。"""
        if self._window is not None:
            self._window.destroy()
        return True

    def env(self):
        """告知前端当前是否具备原生能力，以及数据目录位置。"""
        return {
            "native": True,
            "data_dir": app_paths.data_dir(),
            "frozen": app_paths.is_frozen(),
            "frozen_executable": sys.executable if app_paths.is_frozen() else None,
        }

    def has_unsaved(self):
        """供窗口关闭前询问用：是否存在未保存修改的标签页。"""
        try:
            return any(t.modified for t in api_state.tabs.values())
        except Exception:
            return False


def _start_server(port):
    server = uvicorn.Server(uvicorn.Config(
        api_app, host="127.0.0.1", port=port,
        log_level="warning", access_log=False,
        log_config=None,
    ))
    threading.Thread(target=server.run, daemon=True).start()
    import urllib.request
    for _ in range(80):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=0.5)
            return server, True
        except Exception:
            time.sleep(0.1)
    # ★ 2026-11-18：以前这里超时后仍然继续开窗口 → 指向一个死端口 =
    #   用户看到一片空白且什么提示都没有。现在把"没起来"如实交回调用方。
    return server, False


def _argv_flags():
    """命令行开关（拖 zip 启动时 sys.argv 里还有路径，所以只认精确匹配）。"""
    low = [a.lower() for a in sys.argv[1:] if isinstance(a, str)]
    return {
        "browser": any(a in ("--browser", "-browser", "/browser") for a in low),
        "disable_gpu": any(a in ("--disable-gpu", "-disable-gpu") for a in low),
    }


def _apply_disable_gpu():
    """老显卡驱动会让 WebView2 渲染进程崩溃（窗口在、内容全白）→ 用 --disable-gpu 兜底。

    WebView2 会读 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` 这个环境变量，
    所以必须在 `webview.start()` 之前设好（这里是启动最早期，安全）。
    """
    cur = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
    if "--disable-gpu" in cur:
        return
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (cur + " --disable-gpu").strip()


def main():
    # PyInstaller --noconsole 打包后 sys.stdout/stderr 为 None，
    # uvicorn 日志 formatter 访问 .isatty() 会崩溃。重定向到空设备兜底。
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    # ★ 2026-10-25：清掉历史遗留的 `_MEI*`（PyInstaller onefile 的解包目录）。
    #   实测这台机器上积了 127 个、2.3 GB —— 退出时删不掉是因为句柄还没释放，
    #   只能在**下次启动**时清历史。后台线程跑，不挡首屏。
    try:
        from configview import tmp_cleanup
        tmp_cleanup.sweep_async()
    except Exception:                       # noqa: BLE001  清理失败绝不影响启动
        pass

    # ★ 2026-12-13：客户端自升级「应用」这一步。
    #   必须在**最早时机**做 —— 此刻当前进程刚起、还没被大量句柄占住，
    #   把上次下载好的新 exe 换到原位成功率最高。放在建窗口之后做，
    #   失败的形态会变成「界面已经起来了但版本没变」，很难解释。
    #   失败一律只记日志不阻断启动：旧 exe 始终保留到替换成功之后才删。
    try:
        from configview import client_update as _cu
        _res = _cu.apply_pending(
            app_paths.data_dir(),
            sys.executable if app_paths.is_frozen() else "",
            log=lambda m: print("[update] " + m))
        if _res.get("applied"):
            print("[update] 客户端已升级到 %s（旧版备份：%s）"
                  % (_res.get("version"), _res.get("backup")))
    except Exception as _e:                 # noqa: BLE001
        print("[update] 应用更新失败（不影响启动）：%s" % _e)

    settings = load_settings()
    flags = _argv_flags()
    if flags["disable_gpu"]:
        _apply_disable_gpu()

    # ★ 2026-11-18（用户报「有的人打开是一片空白」）：开窗口前先自检。
    #   pywebview 在缺 .NET 4.6.2 / WebView2 时会**静默退回 IE11**，而本项目前端
    #   是 ES6+（async/await、?.、模板字符串），IE11 解析阶段就整体报错 →
    #   窗口里一片空白且没有任何提示。这里把"缺什么"用原生弹框说清，并给两条出路：
    #   自动装一次运行时，或改用浏览器模式（--browser）。
    from web import preflight
    data_dir = app_paths.data_dir()
    browser_mode = flags["browser"] or bool(settings.get("use_browser"))
    pre = preflight.check()
    preflight.write_log(data_dir, "启动自检", pre,
                        {"入口": "浏览器模式" if browser_mode else "桌面窗口"})
    if not pre["ok"] and not browser_mode:
        action = preflight.handle_missing(pre, APP_TITLE)
        preflight.write_log(data_dir, "缺组件处理结果", None, {"结果": action})
        if action == "installed":
            pre = preflight.check()
            preflight.write_log(data_dir, "装完复检", pre)
            if not pre["ok"]:
                browser_mode = True          # 装了还是不行 → 浏览器模式兜底
        elif action == "browser":
            browser_mode = True
        else:
            return

    port = find_free_port()
    url = f"http://127.0.0.1:{port}"
    server, ready = _start_server(port)
    preflight.write_log(data_dir, "后端服务", None,
                        {"端口": port, "就绪": ready,
                         "WebView2 额外参数": os.environ.get(
                             "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")})
    if not ready:
        preflight.message_box(
            "后端服务没能启动（端口 %d 一直没有应答）。\n\n"
            "常见原因：杀毒软件拦截了本机回环端口，或上一次的实例还没退干净"
            "（可先在任务管理器里结束「%s.exe」再重开）。\n\n"
            "排查日志：%s" % (port, APP_TITLE, preflight.log_path(data_dir)),
            APP_TITLE, preflight.MB_OK | preflight.MB_ICONERROR)
        server.should_exit = True
        return

    # ★ 2026-11-01：把配置包 zip **拖到 exe 图标上**启动时，Windows 会把它当
    #   命令行参数传进来。这里在服务起来之后直接导入（用户是主动拖的，不再多问
    #   一次），结果存进 state._pack_flash，页面加载时弹一条提示。
    packs = [a for a in sys.argv[1:]
             if a.lower().endswith(".zip") and os.path.isfile(a)]
    if packs:
        try:
            import web.api as api_mod
            res = api_mod.import_pack_from_zip(packs[0]) or {}
            res["name"] = os.path.basename(packs[0])
            api_state._pack_flash = res
        except Exception as e:               # noqa: BLE001  自动导入失败不挡住启动
            api_state._pack_flash = {"name": os.path.basename(packs[0]),
                                     "ok": False, "error": str(e)}

    if browser_mode:
        print(f"{APP_TITLE} 已在浏览器打开: {url}")
        preflight.write_log(data_dir, "已用浏览器模式打开", None, {"URL": url})
        return _hold_with_browser(url, server)

    import webview
    native = NativeApi()
    window = webview.create_window(
        APP_TITLE,
        url,
        width=1280,
        height=860,
        # ★ 问题 2（2026-10-11「插件窗口过小」）：以前 min_size 是 900×600，
        #   而左栏最小 200 + 主区最小 320 + 工具条/边距约 40 → 900 宽时两边
        #   都被钳到最小值，按钮挤成一团（用户截图）。
        #   现在把**下限抬到 1024×680**：这个宽度下左栏能拿回 260px、
        #   主区还剩 700px+，四个行内按钮不必换行也不必缩小。
        #   ⚠ 别再往下降了 —— 低于 1024 时 CSS 侧的钳制会比这里更早生效，
        #   用户看到的就是「窗口能拖小但界面已经挤坏」。
        min_size=(1024, 680),
        text_select=True,
        js_api=native,
    )
    native.attach(window)

    def on_closing():
        """有未保存修改时拦一次窗口关闭，由前端弹确认框。"""
        try:
            if not native.has_unsaved():
                return True
            keep = window.evaluate_js(
                "confirm('有未保存的修改，确定退出吗？\\n选择“取消”返回程序保存。')")
            return bool(keep)
        except Exception:
            return True

    try:
        window.events.closing += on_closing
    except Exception:
        pass

    try:
        webview.start()
    except Exception as e:                   # noqa: BLE001  内核起不来别静默退出
        # 典型：pythonnet/.NET 缺失导致 winforms 后端 import 失败。以前这里是
        # 直接抛到 __main__ → 写 crash.log 后进程消失，用户只看到"点了没反应"。
        import traceback
        preflight.write_log(data_dir, "桌面窗口没能创建：" + repr(e), pre,
                            {"traceback": traceback.format_exc()[-1500:]})
        preflight.message_box(
            "桌面窗口没能创建（内核不可用）：\n%s\n\n已改为用浏览器打开，"
            "功能一样。\n日志：%s" % (e, preflight.log_path(data_dir)),
            APP_TITLE, preflight.MB_OK | preflight.MB_ICONERROR)
        server.should_exit = True
        return _hold_with_browser(url, server)
    server.should_exit = True


def _hold_with_browser(url, server):
    """浏览器模式常驻：打开页面 + 托盘（关掉标签页后进程不会变孤儿）。"""
    webbrowser.open(url)
    # ★ 2026-11-01：网页模式没有窗口，只有浏览器标签页 —— 标签页一关，
    #   进程就变成一个「任务管理器里看不见名字的孤儿」。所以常驻一个托盘
    #   图标：双击/菜单打开页面，菜单里能正常退出。
    quit_evt = threading.Event()
    try:
        from web import tray
        tray_ok = tray.start(url, title=APP_TITLE,
                             on_quit=lambda: quit_evt.set())
    except Exception:                       # noqa: BLE001  托盘不可用不该挡住启动
        tray_ok = False
    if tray_ok:
        print("已驻留托盘图标：双击打开页面，右键可退出启动器")
        try:
            while not quit_evt.is_set():
                quit_evt.wait(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            try:
                tray.stop()
            except Exception:               # noqa: BLE001
                pass
        server.should_exit = True
        time.sleep(0.2)
        return
    # 托盘不可用（精简系统 / 非 Windows）：退回原来的行为，
    # 至少别让「关不掉」变成关闭按钮之外的一个新问题
    print("托盘不可用：关掉进程请用任务管理器结束 " + APP_TITLE + ".exe")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    server.should_exit = True


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # --noconsole 下无控制台，崩溃信息写入持久目录便于排查
        import traceback
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write("=" * 60 + "\n" + traceback.format_exc() + "\n")
        except Exception:
            pass
        raise
