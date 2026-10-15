# -*- coding: utf-8 -*-
"""UI review probe: multi-viewport screenshots + horizontal-overflow metrics.

Read-only: points DATA_DIR at the real data dir (same as e2e_ui "real" segment),
never writes anything except screenshots under tests/_ui_review_shots/.

Run: .venv/Scripts/python.exe tests/_probe_ui_review.py
"""
import asyncio
import atexit
import base64
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

OUT_DIR = os.path.join(_HERE, "_ui_review_shots")
VIEWPORTS = [(1024, 680), (1280, 800), (1600, 900), (800, 600), (480, 720)]
PAGES = ["editor", "plugins", "library", "versions", "snapshots", "launch"]

OVERFLOW_JS = """
(() => {
  const vw = window.innerWidth, doc = document.documentElement;
  const bad = [];
  document.querySelectorAll('#content .page.active *, #menubar, #sidebar, #statusbar').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.right > vw + 1 && !el.closest('.scroll-area') && !el.closest('.side-list')
        && !el.closest('.tab-list') && !el.closest('[data-scroll]')) {
      bad.push({tag: el.tagName.toLowerCase(), cls: (el.className||'').toString().slice(0,60),
                right: Math.round(r.right), w: Math.round(r.width)});
    }
  });
  return JSON.stringify({
    vw: vw, vh: window.innerHeight,
    docScrollW: doc.scrollWidth, docClientW: doc.clientWidth,
    bodyScrollW: document.body.scrollWidth,
    overflowEls: bad.slice(0, 8), overflowCount: bad.length
  });
})()
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    raise RuntimeError("no chrome/edge found")


def start_server(port):
    import uvicorn
    from web.api import app as api_app
    cfg = uvicorn.Config(api_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return server
        time.sleep(0.25)
    raise RuntimeError("server not ready")


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.mid = 0

    async def send(self, method, params=None):
        self.mid += 1
        await self.ws.send(json.dumps({"id": self.mid, "method": method,
                                       "params": params or {}}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == self.mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    async def eval_js(self, expr):
        r = await self.send("Runtime.evaluate",
                            {"expression": expr, "returnByValue": True})
        return r.get("result", {}).get("value")


async def drive(chrome, port, results):
    import websockets
    proc = subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--remote-debugging-port=13390",
         "--window-size=1280,900", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)
    page_ws = None
    for _ in range(30):
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:13390/json/list", timeout=2) as r:
                targets = json.loads(r.read())
            pages = [t for t in targets if t.get("type") == "page"
                     and t.get("webSocketDebuggerUrl")]
            if pages:
                page_ws = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            time.sleep(0.5)
    if not page_ws:
        raise RuntimeError("cdp page target not ready")
    async with websockets.connect(page_ws, max_size=64 * 1024 * 1024) as ws:
        cdp = CDP(ws)
        await cdp.send("Page.enable")
        for (w, h) in VIEWPORTS:
            await cdp.send("Emulation.setDeviceMetricsOverride",
                           {"width": w, "height": h, "deviceScaleFactor": 1,
                            "mobile": False})
            for page in PAGES:
                await cdp.send("Page.navigate",
                               {"url": f"http://127.0.0.1:{port}/?vp={w}x{h}&p={page}"})
                await asyncio.sleep(2.5)
                await cdp.eval_js(f'try{{switchPage("{page}")}}catch(e){{}}')
                await asyncio.sleep(1.2)
                metrics = await cdp.eval_js(OVERFLOW_JS)
                shot = await cdp.send("Page.captureScreenshot", {"format": "png"})
                fname = f"{page}_{w}x{h}.png"
                with open(os.path.join(OUT_DIR, fname), "wb") as f:
                    f.write(base64.b64decode(shot["data"]))
                m = json.loads(metrics) if metrics else {}
                m["shot"] = fname
                results.append(m)
                print(f"[{w}x{h}] {page}: overflow={m.get('overflowCount')} "
                      f"docW={m.get('docScrollW')}/{m.get('docClientW')}")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for f in glob.glob(os.path.join(OUT_DIR, "*.png")):
        os.remove(f)
    from web import api
    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    api.DATA_DIR = real_data
    api.SETTINGS_PATH = os.path.join(real_data, "settings.json")
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    port = free_port()
    start_server(port)
    chrome = find_chrome()
    results = []
    asyncio.run(drive(chrome, port, results))
    with open(os.path.join(OUT_DIR, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print(f"=== done: {len(results)} shots in {OUT_DIR} ===")


if __name__ == "__main__":
    sys.exit(main())
