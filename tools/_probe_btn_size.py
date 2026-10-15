# -*- coding: utf-8 -*-
"""量「启动」按钮的实际尺寸（改前 / 改后各跑一次，核对 1.4 倍是否成立）。

用法：./.venv/Scripts/python.exe tools/_probe_btn_size.py
输出：1024×680 与 480×720 两个视口下 #btn-launch 的
      宽 / 高 / padding / 字号 / 圆角 / 与相邻元素的间距，
      以及顶部栏高度与是否溢出。
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
import atexit

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as E     # noqa: E402

CHROME = E.find_chrome()
PORT = 17801
JS = r"""JSON.stringify((function () {
  var b = document.getElementById('btn-launch');
  var nb = b ? b.nextElementSibling : null;
  var pb = b ? b.previousElementSibling : null;
  var bar = document.getElementById('global-launch');
  var mb = document.getElementById('menubar');
  function rect(el) {
    if (!el) return null;
    var r = el.getBoundingClientRect();
    return {w: Math.round(r.width * 10) / 10, h: Math.round(r.height * 10) / 10,
            x: Math.round(r.left), y: Math.round(r.top)};
  }
  var cs = b ? getComputedStyle(b) : null;
  return {
    btn: rect(b),
    prev: rect(pb), next: rect(nb),
    bar: rect(bar), menubar: rect(mb),
    padding: cs ? cs.padding : '',
    fontSize: cs ? cs.fontSize : '',
    radius: cs ? cs.borderTopLeftRadius : '',
    gapToNext: (b && nb) ? Math.round(nb.getBoundingClientRect().left - b.getBoundingClientRect().right) : null,
    barOverflow: bar ? (bar.scrollWidth > bar.clientWidth + 1) : null,
    docOverflow: document.documentElement.scrollWidth > window.innerWidth + 1
  };
})())"""


async def main():
    import socket
    import threading
    import uvicorn
    from web import api

    cfg = uvicorn.Config(api.app, host="127.0.0.1", port=PORT, log_level="warning")
    threading.Thread(target=uvicorn.Server(cfg).run, daemon=True).start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.25)

    proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu",
                             "--remote-debugging-port=13401", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)
    ws = None
    for _ in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:13401/json/list", timeout=2) as r:
                pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
            if pages:
                ws = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            time.sleep(0.4)

    import websockets
    async with websockets.connect(ws, max_size=32 * 1024 * 1024) as c:
        n = 0

        async def cmd(m, p=None):
            nonlocal n
            n += 1
            await c.send(json.dumps({"id": n, "method": m, "params": p or {}}))
            while True:
                msg = json.loads(await c.recv())
                if msg.get("id") == n:
                    return msg.get("result", {})

        await cmd("Page.enable")
        for w, h in ((1024, 680), (480, 720)):
            await cmd("Emulation.setDeviceMetricsOverride",
                      {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
            await cmd("Page.navigate", {"url": "http://127.0.0.1:%d/" % PORT})
            await asyncio.sleep(3.5)
            r = await cmd("Runtime.evaluate", {"expression": JS, "returnByValue": True})
            v = r.get("result", {}).get("value")
            print("--- %dx%d ---" % (w, h))
            if v:
                d = json.loads(v)
                for k in ("btn", "prev", "next", "bar", "menubar"):
                    print("  %-8s %s" % (k, d.get(k)))
                print("  padding=%s  fontSize=%s  radius=%s" %
                      (d["padding"], d["fontSize"], d["radius"]))
                print("  gapToNext=%s  barOverflow=%s  docOverflow=%s" %
                      (d["gapToNext"], d["barOverflow"], d["docOverflow"]))
            else:
                print("  读不到")


if __name__ == "__main__":
    asyncio.run(main())
