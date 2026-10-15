# -*- coding: utf-8 -*-
"""截一张「Hub 下载进度条 + 取消」实景图。

做法：沙盒 + 假 Hub 的**慢速包**（把每块等待调大到 0.6s → 约 2.4s 窗口），
在下载中途拍一张。注意这里**不用** `--virtual-time-budget`（走 CDP + 真实时间），
所以进度轮询能正常刷新，能拍到「下载中 x%」那一帧。

产出：tests/_ui_review_shots/hub_progress.png
"""
import asyncio
import base64
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as T  # noqa: E402
from tests import _probe_ui_review as R  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

OUT = os.path.join(R.OUT_DIR, "hub_progress.png")
W, H = 1280, 720
PORT = None


async def shot():
    import websockets
    chrome = R.find_chrome()
    proc = R.subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--remote-debugging-port=13392",
         "--window-size=%d,%d" % (W, H), "about:blank"],
        stdout=R.subprocess.DEVNULL, stderr=R.subprocess.DEVNULL)
    R.atexit.register(proc.terminate)
    page_ws = None
    for _ in range(30):
        try:
            with R.urllib.request.urlopen(
                    "http://127.0.0.1:13392/json/list", timeout=2) as r:
                targets = json.loads(r.read())
            pages = [t for t in targets if t.get("type") == "page"
                     and t.get("webSocketDebuggerUrl")]
            if pages:
                page_ws = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            R.time.sleep(0.5)
    if not page_ws:
        raise RuntimeError("cdp page target not ready")
    async with websockets.connect(page_ws,
                                  max_size=64 * 1024 * 1024) as ws:
        cdp = R.CDP(ws)
        await cdp.send("Page.enable")
        await cdp.send("Emulation.setDeviceMetricsOverride",
                       {"width": W, "height": H, "deviceScaleFactor": 1,
                        "mobile": False})
        await cdp.send("Page.navigate", {"url": "http://127.0.0.1:%d/" % PORT})
        await asyncio.sleep(3.5)
        await cdp.eval_js('try{switchPage("library")}catch(e){}')
        await asyncio.sleep(2.5)
        await cdp.eval_js('Library.load()')
        await asyncio.sleep(3.0)
        # ★ 不 await：让它在后台下，我们趁下载中途拍
        await cdp.eval_js(
            'window.__p = Library.hubInstallWithProgress('
            '"e2e-slow", "new", false, "rel-slow", "E2E Slow 插件"); "started"')
        await asyncio.sleep(0.75)         # 中途：应有「下载中 x%」与「取消」
        # （4 块 × 0.6s；0.75s 时刚写完第 1 块 → 约 33%）
        seen = await cdp.eval_js(
            '(() => { const b = document.querySelector("#lib-hub-progress");'
            ' return b ? b.textContent.replace(/\\s+/g, " ").trim() : "NONE"; })()')
        print("进度条文本：", seen)
        s = await cdp.send("Page.captureScreenshot", {"format": "png"})
        os.makedirs(R.OUT_DIR, exist_ok=True)
        with open(OUT, "wb") as f:
            f.write(base64.b64decode(s["data"]))
        print("已保存：", OUT)
        # 收尾：点一次取消，别让后台请求悬着
        await cdp.eval_js(
            'try{document.querySelector("#lib-hub-progress button").click()}'
            'catch(e){}; "ok"')
        await asyncio.sleep(1.2)


def main():
    global PORT
    from web import api
    sb = T.build_sandbox()
    api.DATA_DIR = sb["data"]
    api.SETTINGS_PATH = os.path.join(sb["data"], "settings.json")
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": sb["game"],
                          "current_scope": "global", "theme": "dark"}
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    hub = T._FakeHubForE2E()
    hub.SLOW_CHUNK_DELAY = 0.6        # 拉长窗口，好拍到「下载中」
    api.HUB_CLIENT_STUB = hub
    api.HUB_PROGRESS.clear()
    api._HUB_CANCEL.clear()
    api._HUB_CANCEL_EARLY.clear()
    c = TestClient(api.app, raise_server_exceptions=False)
    print("rules ok:", c.get("/api/hub/meta").json().get("ok"))

    PORT = R.free_port()
    R.start_server(PORT)
    asyncio.run(shot())
    return 0


if __name__ == "__main__":
    sys.exit(main())
