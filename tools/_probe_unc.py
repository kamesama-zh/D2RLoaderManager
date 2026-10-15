# -*- coding: utf-8 -*-
"""快速验证「未归类段高度 + 拖拽」这条链路（不跑整套 E2E，30 秒级）。"""
import asyncio, json, os, subprocess, sys, threading, socket, time, urllib.request, atexit, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHROME = next(p for p in [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
              if os.path.isfile(p))
from web import api
import uvicorn

# 用**临时数据目录**（不碰用户真实数据），并造一条未归类记录
SB = tempfile.mkdtemp(prefix="unc_probe_")
atexit.register(lambda: __import__("shutil").rmtree(SB, ignore_errors=True))
api.DATA_DIR = SB
api.SETTINGS_PATH = os.path.join(SB, "settings.json")
api.state._pm_cache.clear(); api.state.tabs.clear()
lib = api._library()
lib.add_unclassified(r"C:\Users\me\Downloads\Auto-belt-refill-v0.35.9.zip", [
    {"name": "auto_belt_refill_plugin.cpp", "reason": "规则表未能判定"},
])

port = 17713
threading.Thread(target=uvicorn.Server(uvicorn.Config(
    api.app, host="127.0.0.1", port=port, log_level="warning")).run, daemon=True).start()
for _ in range(40):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0: break
    time.sleep(0.25)

JS = r"""JSON.stringify((() => {
  const out = {};
  const rz = document.getElementById('side-unc-resizer');
  const blk = document.querySelector('#editor-side .side-unc');
  out.hasRz = !!rz; out.hasBlk = !!blk;
  if (rz) { rz.hidden = false; }
  if (blk) {
    out.h0 = parseFloat(blk.style.height) || 0;
    out.srcTxt = (blk.querySelector('.unc-src') || {}).textContent || '';
    out.renderedH = Math.round(blk.getBoundingClientRect().height);
  }
  out.sideH = (document.getElementById('editor-side') || {}).clientHeight || -1;
  if (window.Editor) {
    out.plugH = Editor.readPlugHeight();
    out.cap = Math.round(Editor.uncHeightCap());
    out.readUnc = Editor.readUncHeight();
  }
  if (rz && window.Editor && Editor.bindSideUncVResizer) {
    Editor.bindSideUncVResizer();                       // 确保绑上（探针直连页面时 renderShell 可能已跑过）
    rz.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowUp', bubbles: true}));
    out.h1 = blk ? (parseFloat(blk.style.height) || 0) : -1;
    out.saved = localStorage.getItem('d2rl.editorUncHeight');
    rz.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true}));
    out.h2 = blk ? (parseFloat(blk.style.height) || 0) : -1;
  }
  return out;
})())"""

async def main():
    import websockets
    proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu",
        "--remote-debugging-port=13395", "--window-size=1280,800", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)
    ws = None
    for _ in range(30):
        try:
            with urllib.request.urlopen("http://127.0.0.1:13395/json/list", timeout=2) as r:
                pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
            if pages: ws = pages[0]["webSocketDebuggerUrl"]; break
        except Exception: time.sleep(0.5)
    async with websockets.connect(ws, max_size=32*1024*1024) as c:
        n = 0
        async def cmd(m, p=None):
            nonlocal n; n += 1
            await c.send(json.dumps({"id": n, "method": m, "params": p or {}}))
            while True:
                msg = json.loads(await c.recv())
                if msg.get("id") == n: return msg.get("result", {})
        await cmd("Page.enable")
        await cmd("Emulation.setDeviceMetricsOverride",
                  {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
        await cmd("Page.navigate", {"url": f"http://127.0.0.1:{port}/"})
        await asyncio.sleep(3)
        await cmd("Runtime.evaluate", {"expression": "switchPage('editor')"})
        await asyncio.sleep(2.5)
        r = await cmd("Runtime.evaluate", {"expression": JS, "returnByValue": True})
        v = r["result"]["value"]
        print(json.dumps(json.loads(v), ensure_ascii=False, indent=1) if v else "NO VALUE")

asyncio.run(main())
