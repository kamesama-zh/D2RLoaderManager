# -*- coding: utf-8 -*-
"""Capture d2rloader.net/hub network calls via CDP (find its real API + payload)."""
import asyncio, json, os, subprocess, sys, time, urllib.request, atexit

CHROME = None
for p in [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]:
    if os.path.isfile(p):
        CHROME = p
        break
assert CHROME, "no chrome"


async def main():
    import websockets
    proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu",
        "--no-first-run", "--remote-debugging-port=13392", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)
    ws = None
    for _ in range(30):
        try:
            with urllib.request.urlopen("http://127.0.0.1:13392/json/list", timeout=2) as r:
                ts = json.loads(r.read())
            pages = [t for t in ts if t.get("type") == "page"]
            if pages:
                ws = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            time.sleep(0.5)
    mids = {}
    bodies = {}
    calls = []
    async with websockets.connect(ws, max_size=128 * 1024 * 1024) as c:
        n = 0

        async def cmd(m, p=None):
            nonlocal n
            n += 1
            await c.send(json.dumps({"id": n, "method": m, "params": p or {}}))
            return n

        await cmd("Page.enable")
        await cmd("Network.enable")
        await cmd("Page.navigate", {"url": "https://d2rloader.net/hub"})
        t0 = time.time()
        while time.time() - t0 < 12:
            try:
                raw = await asyncio.wait_for(c.recv(), timeout=2)
            except asyncio.TimeoutError:
                continue
            msg = json.loads(raw)
            m = msg.get("method")
            if m == "Network.responseReceived":
                pr = msg["params"]
                url = pr["response"]["url"]
                if any(k in url for k in ("/api", "json", "extensions", "plugins", "hub")):
                    calls.append((pr["requestId"], pr["response"]["status"],
                                  pr["response"]["mimeType"], url))
            elif m == "Network.loadingFinished":
                rid = msg["params"]["requestId"]
                if any(x[0] == rid for x in calls):
                    rid2 = await cmd("Network.getResponseBody", {"requestId": rid})
                    # wait for its reply
                    while True:
                        raw2 = await asyncio.wait_for(c.recv(), timeout=5)
                        msg2 = json.loads(raw2)
                        if msg2.get("id") == rid2:
                            bodies[rid] = (msg2.get("result", {}) or {}).get("body", "")
                            break
    print("=== calls ===")
    for rid, st, mt, url in calls:
        print(st, mt, url[:150])
        b = bodies.get(rid, "")
        if b:
            print("   body[:1200]:", b[:1200].replace("\n", " "))
        print()
asyncio.run(main())
