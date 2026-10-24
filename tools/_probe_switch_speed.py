# -*- coding: utf-8 -*-
"""探针：量「切页/切功能」的耗时，并拆出每个请求的耗时（2026-10-17 用户反馈）。

背景：上一轮修掉了「请求风暴 + 不取消」（在途请求不再堆积），但用户反馈
**反复切换仍然要等很久**。那问题就落在「单次加载本身有多慢 + 有没有缓存复用」。

本探针在**真实数据目录**（只读）上驱动真应用，逐个页面量：
  · 从 `switchPage(p)` 起，到该页**画完**（不再有 `.loading-state` 且有内容）的毫秒数
  · 这一窗口内发出的**每个请求**及其耗时（注入 fetch 追踪器）
并区分**首访**（冷）与**再访**（反复切换）—— 后者正是用户抱怨的场景。

用法：`./.venv/Scripts/python.exe tools/_probe_switch_speed.py`
环境变量：
  D2RL_SPEED_ROUNDS=3     每个页面访问几轮（1=只测首访）
  D2RL_SPEED_PAGES=...    逗号分隔的页面名（默认全部六个）
"""
import asyncio
import atexit
import base64                      # noqa: F401  (保持与其它探针一致的导入风格)
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as E            # noqa: E402

CHROME = E.find_chrome()
DEBUG_PORT = 13533

#: fetch 追踪器：记 url / 起止 / 耗时（装到所有 frame）
INJECT = r"""
(function () {
  if (window.__ft) return;
  window.__ft = 1;
  window.__log = [];
  window.__mark = function () { window.__log = []; };
  var orig = window.fetch ? window.fetch.bind(window) : null;
  if (!orig) return;
  window.fetch = function (u, o) {
    var rec = {u: String(u), t: performance.now(), ms: -1, err: ""};
    window.__log.push(rec);
    return orig.apply(this, arguments).then(function (r) {
      rec.ms = Math.round(performance.now() - rec.t); return r;
    }, function (e) {
      rec.ms = Math.round(performance.now() - rec.t); rec.err = String(e && e.name || e);
      throw e;
    });
  };
})();
"""

#: 切一页并等它画完；返回 {ms, reqs:[{u,ms,err}]}
SWITCH = r"""
(async () => {
  const P = %s, TO = %d;
  window.__mark();
  const t0 = performance.now();
  switchPage(P);
  let done = -1;
  for (let i = 0; i < TO / 50; i++) {
    await new Promise(r => setTimeout(r, 50));
    const el = document.getElementById("page-" + P);
    if (el && el.querySelectorAll(".loading-state").length === 0
        && el.innerHTML.length > 200) { done = Math.round(performance.now() - t0); break; }
  }
  await new Promise(r => setTimeout(r, 120));    // 让「副请求」也记上
  const reqs = (window.__log || []).filter(function (r) {
    return r.u.indexOf("/api/") >= 0;
  }).map(function (r) {
    return {u: r.u.replace(/^https?:\/\/[^/]+/, ""), ms: r.ms, err: r.err};
  });
  return JSON.stringify({ms: done, reqs: reqs});
})()
"""


async def main():
    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1
    from web import api
    api.OPEN_STUB = None
    api._running_guard = lambda action="此操作": None

    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real_data
    api.SETTINGS_PATH = os.path.join(real_data, "settings.json")
    api.state.reload()
    api.state.tabs.clear()
    print("真实数据段（只读）：%s" % real_data)

    pages = [x for x in (os.environ.get("D2RL_SPEED_PAGES")
                         or "plugins,library,editor,versions,snapshots,launch").split(",") if x]
    rounds = int(os.environ.get("D2RL_SPEED_ROUNDS", "3"))
    timeout_ms = int(os.environ.get("D2RL_SPEED_TIMEOUT", "30000"))

    prof = tempfile.mkdtemp(prefix="cv_speed_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--incognito",
         "--disable-application-cache", "--disk-cache-size=0",
         "--user-data-dir=" + prof,
         "--remote-debugging-port=%d" % DEBUG_PORT, "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)

    ws_url = None
    for _ in range(40):
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % DEBUG_PORT, timeout=2) as r:
                ps = [t for t in json.loads(r.read()) if t.get("type") == "page"]
            if ps:
                ws_url = ps[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            time.sleep(0.4)
    if not ws_url:
        print("✗ 连不上 Chrome 调试端口")
        return 1

    import websockets
    async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as c:
        n = 0

        async def cmd(m, p=None, timeout_s=120):
            nonlocal n
            n += 1
            mid = n
            await c.send(json.dumps({"id": mid, "method": m, "params": p or {}}))
            t0 = time.time()
            while True:
                msg = json.loads(await c.recv())
                if msg.get("id") == mid:
                    return msg.get("result", {})
                if time.time() - t0 > timeout_s:
                    return {"__timeout__": True}

        async def js(expr, timeout_s=120):
            r = await cmd("Runtime.evaluate",
                          {"expression": expr, "awaitPromise": True,
                           "returnByValue": True}, timeout_s=timeout_s)
            return r.get("result", {}).get("value")

        await cmd("Page.enable")
        await cmd("Runtime.enable")
        await cmd("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
        await cmd("Page.navigate", {"url": "http://127.0.0.1:%d/" % port})
        for _ in range(60):
            await asyncio.sleep(0.5)
            if await js("!!(window.App && window.switchPage && window.API)"):
                break
        await asyncio.sleep(1.0)

        rows = []
        for rnd in range(rounds):
            for p in pages:
                v = await js(SWITCH % (json.dumps(p), timeout_ms),
                             timeout_s=timeout_ms / 1000 + 30)
                if not v:
                    rows.append((p, rnd + 1, -1, []))
                    continue
                d = json.loads(v)
                rows.append((p, rnd + 1, d["ms"], d["reqs"]))

        print("\n================ 切页耗时（真实环境，无缓存改造前）================")
        print("  页面        轮次  画完耗时   请求数  明细（耗时降序）")
        for p, rnd, ms, reqs in rows:
            rs = sorted(reqs, key=lambda r: -(r["ms"] if r["ms"] >= 0 else 0))
            det = " ".join("%s=%sms%s" % (r["u"].split("?")[0], r["ms"],
                                          ("(" + r["err"] + ")") if r["err"] else "")
                           for r in rs[:4])
            print("  %-11s %d     %6dms   %2d      %s"
                  % (p, rnd, ms, len(reqs), det[:120]))

        # 汇总：首访 vs 再访
        print("\n---- 汇总：首访 vs 再访（平均）----")
        for p in pages:
            f = [m for (pp, r, m, _) in rows if pp == p and r == 1 and m >= 0]
            n_ = [m for (pp, r, m, _) in rows if pp == p and r > 1 and m >= 0]
            if f:
                print("  %-11s 首访 %5dms   再访均值 %5s"
                      % (p, f[0], ("%dms" % (sum(n_) / len(n_))) if n_ else "-"))
        print("===============================================================")
        try:
            await cmd("Browser.close", timeout_s=3)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
