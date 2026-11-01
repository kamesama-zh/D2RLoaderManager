# -*- coding: utf-8 -*-
"""一次性：给「设置 → 启动时默认进入」截图，并把 ui_mode 还原成玩家模式。"""
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
PORT = 17290
OUT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-默认界面设置.png"

import uvicorn
import web.api as api

server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                      log_level="warning", access_log=False))
threading.Thread(target=server.run, daemon=True).start()
for _ in range(80):
    s = socket.socket()
    if s.connect_ex(("127.0.0.1", PORT)) == 0:
        s.close()
        break
    s.close()
    time.sleep(0.2)

# 1) 还原成玩家模式（e2e_exe 收尾会把 ui_mode 留在 dev）—— 顺便验证新设置项真能改
body = json.dumps({"settings": {"ui_mode": "player"}}).encode()
req = urllib.request.Request("http://127.0.0.1:%d/api/settings" % PORT, data=body,
                             headers={"Content-Type": "application/json"})
urllib.request.urlopen(req, timeout=20).read()
now = json.loads(urllib.request.urlopen(
    "http://127.0.0.1:%d/api/settings" % PORT, timeout=20).read().decode()).get("ui_mode")
print("ui_mode 现在是:", now)

# 2) 驱动页：把开发者页装进 iframe，点开设置弹窗
drv = os.path.join(ROOT, "web", "static", "_verify_settings.html")
io.open(drv, "w", encoding="utf-8", newline="\n").write("""<!doctype html><html>
<head><meta charset="utf-8"><style>html,body{margin:0;background:#111}
#f{width:1280px;height:900px;border:0}</style></head><body>
<iframe id="f" src="/index.html"></iframe>
<script>
var f = document.getElementById("f");
function go() {
  try {
    var d = f.contentDocument, w = f.contentWindow;
    if (!d) return;
    var b = d.getElementById("btn-settings");
    if (b) b.click();
    // 弹窗出来后再等一下让它填完值
    setTimeout(function () {
      try {
        var sel = d.getElementById("set-uimode");
        if (sel) sel.focus();
        var box = d.querySelector(".modal-box, .modal");
        if (box) box.scrollTop = 620;
      } catch (e) {}
    }, 800);
  } catch (e) {}
}
f.addEventListener("load", function () { setTimeout(go, 1200); });
</script></body></html>""")

chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
prof = tempfile.mkdtemp(prefix="setprof_")
try:
    subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                    "--user-data-dir=" + prof, "--window-size=1280,900",
                    "--virtual-time-budget=12000",
                    "--screenshot=" + OUT,
                    "http://127.0.0.1:%d/_verify_settings.html" % PORT],
                   capture_output=True, timeout=120)
    print("截图:", OUT, os.path.getsize(OUT) if os.path.isfile(OUT) else "失败")
finally:
    try:
        os.remove(drv)
    except OSError:
        pass
    server.should_exit = True
    time.sleep(0.3)
