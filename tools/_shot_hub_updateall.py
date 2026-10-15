# -*- coding: utf-8 -*-
"""截「全部更新」实景图：沙盒 + 假 Hub，装**两个**旧版包 → 工具条出现
「可更新 2 / 全部更新 2」；再点一下按钮，截应用内确认框。

沿用 `tools/_shot_hub_states.py` 的 CDP/截图机器（共用 `_probe_ui_review`）。

产出：tests/_ui_review_shots/hub_updateall.png（工具条）
      tests/_ui_review_shots/hub_updateall_confirm.png（确认框）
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

OUT_DIR = R.OUT_DIR
W, H = 1280, 860
PORT = None


async def shot():
    import websockets
    chrome = R.find_chrome()
    proc = R.subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--remote-debugging-port=13393",
         "--window-size=%d,%d" % (W, H), "about:blank"],
        stdout=R.subprocess.DEVNULL, stderr=R.subprocess.DEVNULL)
    R.atexit.register(proc.terminate)
    page_ws = None
    for _ in range(30):
        try:
            with R.urllib.request.urlopen(
                    "http://127.0.0.1:13393/json/list", timeout=2) as r:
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
            '(document.getElementById("lib-upd-chips")||{}).innerText'
            '.replace(/\\s+/g," ")')
        print("工具条上的「可更新」组：", got)

        os.makedirs(OUT_DIR, exist_ok=True)
        s = await cdp.send("Page.captureScreenshot", {"format": "png"})
        p1 = os.path.join(OUT_DIR, "hub_updateall.png")
        with open(p1, "wb") as f:
            f.write(base64.b64decode(s["data"]))
        print("已保存：", p1)

        # 点「全部更新」→ 确认框（不 await，先截框）
        await cdp.eval_js('Library.updateAllFromHub()')
        await asyncio.sleep(1.0)
        dlg = await cdp.eval_js(
            '(document.querySelector("#modal-box .modal-title")||{}).textContent'
            ' + " || " + (document.querySelector("#modal-box .confirm-msg")||{})'
            '.textContent')
        print("确认框内容：", (dlg or "").replace("\n", " ")[:160])
        s2 = await cdp.send("Page.captureScreenshot", {"format": "png"})
        p2 = os.path.join(OUT_DIR, "hub_updateall_confirm.png")
        with open(p2, "wb") as f:
            f.write(base64.b64decode(s2["data"]))
        print("已保存：", p2)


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

    # 走**真实安装路径**装两个**旧版** → 两条都可更新
    c = TestClient(api.app, raise_server_exceptions=False)
    for slug, rid in (("e2e-demo", "rel-demo-old"), ("e2e-upd2", "rel-upd2-old")):
        r = c.post("/api/hub/install",
                   json={"slug": slug, "mode": "new", "enable": False,
                         "release_id": rid}).json()
        print("install %-9s ok=%s failed=%s" % (slug, r.get("ok"), r.get("failed")))

    PORT = R.free_port()
    R.start_server(PORT)
    asyncio.run(shot())
    return 0


if __name__ == "__main__":
    sys.exit(main())
