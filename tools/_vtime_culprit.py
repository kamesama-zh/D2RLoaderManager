# -*- coding: utf-8 -*-
"""最小页面变量二分：找出「哪一项会让 `--virtual-time-budget` + `--dump-dom` 卡住」。

已验证的否证：
  · 极简页 + 常驻 WebSocket → **1.2s 正常 dump**（不是 WS）
  · `--virtual-time-budget=120000` 对沙盒段够用（能产出完整 368 项）

做法：临时放一个极简页（跑完即删），按 `?v=` 逐个变量组合跑一遍，看谁卡。
变量：anim=无限 CSS 动画 / interval=常驻定时器 / fetchloop=定时 fetch /
      ws=常驻 WebSocket / 组合
"""
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as E     # noqa: E402

PROBE = "_vtime_culprit.html"
PROBE_PATH = os.path.join(_ROOT, "web", "static", PROBE)

HTML = """<!DOCTYPE html><html><head><meta charset="UTF-8">
<style>
@keyframes sp { to { transform: rotate(360deg); } }
.spin { width:20px; height:20px; border-radius:50%;
        border:3px solid #ccc; border-top-color:#08f;
        animation: sp .8s linear infinite; }
</style></head><body>
<div id="out">running</div><div id="box"></div>
<script>
const q = new URLSearchParams(location.search);
const v = q.get("v") || "plain";
const sleep = ms => new Promise(r => setTimeout(r, ms));
(async () => {
  try {
    if (v.indexOf("anim") >= 0)
      document.getElementById("box").innerHTML = '<div class="spin"></div>';
    if (v.indexOf("interval") >= 0) setInterval(() => {}, 8000);
    if (v.indexOf("fetchloop") >= 0)
      setInterval(() => { fetch("/api/meta").catch(() => {}); }, 2000);
    if (v.indexOf("ws") >= 0) {
      try {
        const ws = new WebSocket((location.protocol === "https:" ? "wss:" : "ws:")
                                 + "//" + location.host + "/ws/translate");
        window.__ws = ws;
        await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
      } catch (e) { window.__wsErr = String(e && e.message || e); }
    }
    await sleep(600);
    document.getElementById("out").textContent =
      "RESULT||v=" + v
      + "||wsState=" + (window.__ws ? window.__ws.readyState : -1)
      + "||wsErr=" + (window.__wsErr || "-");
  } catch (e) {
    document.getElementById("out").textContent = "RESULT||err=" + e;
  }
})();
</script></body></html>
"""

VARIANTS = ["interval", "interval+ws", "interval+fetchloop", "anim+interval+ws"]


def main():
    from web import api
    sb = tempfile.mkdtemp(prefix="vtc_")
    api.DATA_DIR = sb
    api.SETTINGS_PATH = os.path.join(sb, "settings.json")
    port = E.free_port()
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1",
                                           port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(40):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.25)

    with open(PROBE_PATH, "w", encoding="utf-8", newline="") as f:
        f.write(HTML)
    chrome = E.find_chrome()
    print("budget=120000，每个变体最多等 20s\n")
    try:
        for v in VARIANTS:
            reps = int(os.environ.get("VTC_REPEAT", "1"))
            for r_i in range(reps):
                prof = tempfile.mkdtemp(prefix="vtc_prof_")
                cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
                       "--user-data-dir=" + prof, "--incognito",
                       "--virtual-time-budget=120000", "--dump-dom",
                       "http://127.0.0.1:%d/%s?v=%s" % (port, PROBE, v)]
                t0 = time.time()
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", timeout=25)
                    dt = time.time() - t0
                    out = r.stdout or ""
                    m = re.search(r"RESULT\|\|(.*?)</div>", out, re.S)
                    detail = ""
                    if m:
                        detail = m.group(1).replace("<br>", " ")[:60]
                    print("  %-26s %5.1fs  %s   %s"
                          % (v + ("#%d" % r_i if reps > 1 else ""), dt,
                             "OK" if m else "无 RESULT", detail))
                except subprocess.TimeoutExpired:
                    print("  %-26s ✗✗ 卡死（25s 未退出）"
                          % (v + ("#%d" % r_i if reps > 1 else "")))
    finally:
        try:
            os.remove(PROBE_PATH)
        except OSError:
            pass
        server.should_exit = True
        shutil.rmtree(sb, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
