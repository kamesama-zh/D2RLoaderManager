# -*- coding: utf-8 -*-
"""截「排序 / 类型 / loader 版本」筛选项的实景图（沙盒 + 假 Hub）。

产出：tests/_ui_review_shots/lib_filters.png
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

OUT = os.path.join(R.OUT_DIR, "lib_filters.png")
W, H = 1280, 800
PORT = None


async def shot():
    import websockets
    chrome = R.find_chrome()
    proc = R.subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--remote-debugging-port=13395",
         "--window-size=%d,%d" % (W, H), "about:blank"],
        stdout=R.subprocess.DEVNULL, stderr=R.subprocess.DEVNULL)
    R.atexit.register(proc.terminate)
    page_ws = None
    for _ in range(30):
        try:
            with R.urllib.request.urlopen(
                    "http://127.0.0.1:13395/json/list", timeout=2) as r:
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
    async with websockets.connect(page_ws, max_size=64 * 1024 * 1024) as ws:
        cdp = R.CDP(ws)
        await cdp.send("Page.enable")
        await cdp.send("Emulation.setDeviceMetricsOverride",
                       {"width": W, "height": H, "deviceScaleFactor": 1,
                        "mobile": False})
        await cdp.send("Page.navigate", {"url": "http://127.0.0.1:%d/" % PORT})
        await asyncio.sleep(3.5)
        await cdp.eval_js('try{switchPage("library")}catch(e){}')
        await asyncio.sleep(2.0)
        await cdp.eval_js('Library.load()')
        await asyncio.sleep(3.0)
        await cdp.eval_js('Library._loadHub()')
        await asyncio.sleep(2.5)
        await cdp.eval_js('Library.render()')
        await asyncio.sleep(1.2)
        got = await cdp.eval_js(
            '["lib-sort","lib-type","lib-loader"].map(id => {'
            '  const e = document.getElementById(id);'
            '  return id + "=" + (e ? Array.from(e.options).map(o=>o.text).join("/")'
            '                         + "→" + e.value : "NONE"); }).join(" | ")')
        print("三个下拉：", got)
        print("meta.loaderVersions：",
              await cdp.eval_js(
                  'JSON.stringify((Library._meta||{}).loaderVersions||[])'))
        s = await cdp.send("Page.captureScreenshot", {"format": "png"})
        os.makedirs(R.OUT_DIR, exist_ok=True)
        with open(OUT, "wb") as f:
            f.write(base64.b64decode(s["data"]))
        print("已保存：", OUT)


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
    api.HUB_CLIENT_STUB = T._FakeHubForE2E()
    c = TestClient(api.app, raise_server_exceptions=False)
    for slug, rid in (("e2e-demo", "rel-demo-old"), ("e2e-same", "rel-same")):
        c.post("/api/hub/install",
               json={"slug": slug, "mode": "new", "enable": False,
                     "release_id": rid})
    PORT = R.free_port()
    R.start_server(PORT)
    asyncio.run(shot())
    return 0


if __name__ == "__main__":
    sys.exit(main())
