# -*- coding: utf-8 -*-
"""ConfigView WebUI 入口：pywebview 嵌入式 WebView2 或浏览器打开。
启动 FastAPI 后端 → 创建桌面窗口 / 打开浏览器。"""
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
from web.api import app as api_app  # noqa: E402

SETTINGS_PATH = os.path.join(_PARENT, "settings.json")
DEFAULT_SETTINGS = {
    "engine": "baidu", "target_lang": "zh",
    "baidu_appid": "", "baidu_secret": "",
    "ai_base_url": "", "ai_api_key": "", "ai_model": "",
    "d2r_root": "", "plugin_config_map": {},
    "use_browser": False,
}


def load_settings():
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            loaded = json.load(f)
            return {**DEFAULT_SETTINGS, **loaded}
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


def main():
    # PyInstaller --noconsole 打包后 sys.stdout/stderr 为 None，
    # uvicorn 日志 formatter 访问 .isatty() 会崩溃。重定向到空设备兜底。
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    settings = load_settings()
    port = find_free_port()
    url = f"http://127.0.0.1:{port}"

    # 启动 uvicorn 后台线程（log_config=None 跳过日志 dictConfig，双保险）
    server = uvicorn.Server(uvicorn.Config(
        api_app, host="127.0.0.1", port=port,
        log_level="warning", access_log=False,
        log_config=None,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    # 等待服务就绪
    import urllib.request
    for _ in range(50):
        try:
            urllib.request.urlopen(url, timeout=0.5)
            break
        except Exception:
            time.sleep(0.1)

    use_browser = settings.get("use_browser", False)
    if use_browser:
        webbrowser.open(url)
        # 保持进程运行
        print(f"ConfigView 已在浏览器打开: {url}")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    else:
        import webview
        webview.create_window(
            "ConfigView",
            url,
            width=1200,
            height=800,
            min_size=(800, 500),
            text_select=True,
        )
        webview.start()
        # 窗口关闭后退出
        server.should_exit = True


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # --noconsole 下无控制台，崩溃信息写入日志文件便于排查
        import traceback
        try:
            with open(os.path.join(_PARENT, "crash.log"), "a", encoding="utf-8") as f:
                f.write("=" * 60 + "\n" + traceback.format_exc() + "\n")
        except Exception:
            pass
        raise
