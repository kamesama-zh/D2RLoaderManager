# -*- coding: utf-8 -*-
"""量编辑页左栏插件行的横向溢出（探针按设计排除了 .side-list，这里专门查）。"""
import asyncio, json, os, subprocess, sys, threading, socket, time, urllib.request, atexit
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHROME = next(p for p in [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
              if os.path.isfile(p))
from web import api
import uvicorn
port = 17711
threading.Thread(target=uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port,
                                                     log_level="warning")).run, daemon=True).start()
for _ in range(40):
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0: break
    time.sleep(0.25)

JS = """JSON.stringify((() => {
  const row = document.querySelector('.file-search-row');
  const out = {};
  if (row) {
    out.row = {cw: row.clientWidth, sw: row.scrollWidth,
               style: getComputedStyle(row).flexWrap + "/" + getComputedStyle(row).overflowX};
    out.kids = Array.from(row.children).map(c => ({
      cls: (c.className||'').toString().slice(0,22),
      w: Math.round(c.getBoundingClientRect().width),
      minW: getComputedStyle(c).minWidth, flex: getComputedStyle(c).flex,
      ws: getComputedStyle(c).whiteSpace
    }));
    const inp = row.querySelector('input');
    if (inp) out.input = {w: Math.round(inp.getBoundingClientRect().width),
                          minW: getComputedStyle(inp).minWidth};
  }
  return out;
})())"""

async def main():
    import websockets
    proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu",
        "--remote-debugging-port=13393", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)
    ws = None
    for _ in range(30):
        try:
            with urllib.request.urlopen("http://127.0.0.1:13393/json/list", timeout=2) as r:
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
        for w, h in ((1024, 680), (1280, 800)):
            await cmd("Emulation.setDeviceMetricsOverride",
                      {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
            await cmd("Page.navigate", {"url": f"http://127.0.0.1:{port}/"})
            await asyncio.sleep(3)
            await cmd("Runtime.evaluate", {"expression": "switchPage('editor')"})
            await asyncio.sleep(2)
            r = await cmd("Runtime.evaluate", {"expression": JS, "returnByValue": True})
            print(f"--- {w}x{h} ---")
            print(r["result"]["value"])
asyncio.run(main())
