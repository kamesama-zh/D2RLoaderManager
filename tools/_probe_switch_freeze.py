# -*- coding: utf-8 -*-
"""探针：复现「加载过程中来回切页 → 页面卡死」（2026-10-16 用户反馈问题 1）。

## 为什么不能用现成的那两套

- `tests/e2e_ui.py` 跑在 `--virtual-time-budget` 下，而**有未决 fetch 时虚拟时钟会
  冻住**（本项目的老坑，见《测试与验收经验》第 21 节）—— 本问题恰恰发生在
  「加载在途」那一瞬间，虚拟时钟下根本复现不出真实时序。
- 所以这里照 `tools/_e2e_live.py` 的路子：**CDP + 真实时钟**，并且驱动的是
  **真应用**（导航到 `/`），不是 `_e2e.html` 夹具 —— 夹具自己会 `switchPage`，
  会掩盖真实交互。

## 为什么给 API 加延迟

本地后端太快（几毫秒），「加载在途」的窗口小到几乎撞不上。探针给 `/api/*`
加 250ms 延迟，把窗口撑开（模拟慢磁盘 / 大配置目录 / 真机上的实际耗时），
这样「切页时前一次加载还没回来」就是**必然**而不是碰运气。

## 怎么看结果

- `同步耗时` 那一列：单击导航按钮时**主线程被占住**多久。>100ms 就是卡；
  >1000ms 基本就是用户说的「卡死」。
- `心跳` 那一列：点击后主线程还能不能按时跑 `setTimeout(4ms)`。正常≈4~8ms；
  几十上百 ms = 主线程被占住（界面点不动）。
- `卡在加载态的页`：收尾后仍有 `.loading-state` 的页面 = 加载永远没结束。
- `在途请求`：迟迟不返回的请求（后端挂住）还是「前端没处理完」。

用法：
  ./.venv/Scripts/python.exe tools/_probe_switch_freeze.py
环境变量：
  D2RL_PROBE_DELAY=250   给 /api/* 加的延迟（毫秒）
  D2RL_PROBE_CLICKS=30   切页次数
  D2RL_PROBE_GAP=30      两次点击之间等多久（毫秒）
"""
import asyncio
import atexit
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
import tools._e2e_live as LIVE           # noqa: E402

CHROME = E.find_chrome()
DEBUG_PORT = 13487

#: 注入到每个 frame：记录 fetch 的起止（应用在 iframe 里，也要覆盖）。
INJECT = LIVE.INJECT


def add_delay_middleware(ms):
    """给 /api/* 加固定延迟，把「加载在途」的窗口撑开。"""
    from web import api
    from fastapi.responses import JSONResponse   # noqa: F401  (仅为对称，实际未用)
    if ms <= 0:
        return None

    @api.app.middleware("http")
    async def _slow(request, call_next):
        if request.url.path.startswith("/api/"):
            await asyncio.sleep(ms / 1000.0)
        return await call_next(request)

    return _slow


def _sandbox(port):
    """复用 `_e2e_live` 的沙盒配置（它要 `LIVE._PORT` 才拼得出 URL —— 我们不用那个
    URL，但函数里会读它，所以先塞进去）。"""
    LIVE._PORT = port
    return LIVE._setup_sandbox()


def backend_bench(port):
    """量后端本身：单个请求多久？N 个并发是「并行」还是「串行」？

    判据：若 N 并发 ≈ 单请求 × N，说明**事件循环被阻塞**（`async def` 里做
    阻塞式文件 I/O 的典型症状）—— 那前端再怎么优化也只是少发点请求。
    """
    import threading
    import urllib.error
    paths = ["/api/version", "/api/plugins?scope=global", "/api/snapshots"]

    def one(p, out, i):
        t0 = time.time()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, p),
                                        timeout=60) as r:
                r.read()
            out[i] = ("ok", round((time.time() - t0) * 1000))
        except Exception as e:                       # noqa: BLE001
            out[i] = (type(e).__name__, round((time.time() - t0) * 1000))

    print("\n---- 后端微基准 ----")
    for p in paths:
        o = {}
        one(p, o, 0)
        print("  单个  %-28s %s" % (p, o[0]))
    for p in paths:
        N = 8
        o = {}
        ths = [threading.Thread(target=one, args=(p, o, i)) for i in range(N)]
        t0 = time.time()
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        wall = round((time.time() - t0) * 1000)
        ms = [o[i][1] for i in sorted(o)]
        print("  %d 并发 %-24s 墙钟=%dms  各请求=%s  状态=%s"
              % (N, p, wall, ms, sorted({o[i][0] for i in o})))


HAMMER = r"""
(async () => {
  const out = {sw: [], hb: [], errs: [], stuck: {}, counts: {},
               finalPage: "", scanning: null, inflight: [], flights: 0};
  const origErr = window.onerror;
  window.onerror = function (m) { out.errs.push(String(m).slice(0, 140)); };
  const PAGES = ["plugins", "library", "editor", "versions", "snapshots"];
  const nav = p => document.querySelector('.nav-btn[data-page="' + p + '"]');
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  for (let i = 0; i < CLICKS; i++) {
    const p = PAGES[i % PAGES.length];
    const b = nav(p);
    const t0 = performance.now();
    try { if (b) b.click(); else out.errs.push("no-nav:" + p); }
    catch (e) { out.errs.push("click:" + String(e).slice(0, 80)); }
    out.sw.push([p, Math.round(performance.now() - t0)]);
    const h0 = performance.now();
    await sleep(GAP);
    out.hb.push(Math.round(performance.now() - h0));
  }
  // 收尾观测：每秒看一次「在途请求数 + 各页是否还停在加载态」
  // 目的：区分「排队慢」（会自己排空）与「永远不回来」（真卡死）。
  out.timeline = [];
  for (let s = 0; s < SETTLE; s++) {
    await sleep(1000);
    const row = {t: s + 1, inflight: (window.__inflight || []).length, stuck: {}};
    for (const p of PAGES) {
      const el = document.getElementById("page-" + p);
      row.stuck[p] = el ? el.querySelectorAll(".loading-state").length : -1;
    }
    row.rows = {
      plugins: document.querySelectorAll("#page-plugins .plugin-row").length,
      library: document.querySelectorAll("#page-library .lib-row").length,
      versions: document.querySelectorAll("#page-versions .card").length,
      snapshots: document.querySelectorAll("#page-snapshots .card, #page-snapshots .snap-row").length,
    };
    out.timeline.push(row);
    if (row.inflight === 0) break;     // 排空了就不用再看
  }
  for (const p of PAGES) {
    const el = document.getElementById("page-" + p);
    out.stuck[p] = el ? el.querySelectorAll(".loading-state").length : -1;
  }
  out.counts = {
    plugins: document.querySelectorAll("#page-plugins .plugin-row").length,
    library: document.querySelectorAll("#page-library .lib-row").length,
    versions: document.querySelectorAll("#page-versions .card").length,
    snapshots: document.querySelectorAll("#page-snapshots .card, #page-snapshots .snap-row").length,
  };
  out.finalPage = (window.App && App.currentPage) || "?";
  out.scanning = window.Editor ? !!Editor._scanning : null;
  out.inflight = (window.__inflight || []).map(r => r.url);
  out.flights = (window.__fetchLog || []).length;
  return JSON.stringify(out);
})()
"""


async def main():
    port = E.free_port()
    delay = int(os.environ.get("D2RL_PROBE_DELAY", "250"))
    clicks = int(os.environ.get("D2RL_PROBE_CLICKS", "30"))
    gap = int(os.environ.get("D2RL_PROBE_GAP", "30"))
    settle = int(os.environ.get("D2RL_PROBE_SETTLE", "20"))

    sb, _unused = _sandbox(port)
    # ⚠ 中间件必须在**服务起来之前**加（Starlette：启动后再 add_middleware 会抛
    #   `Cannot add middleware after an application has started`）—— 所以先加后起。
    add_delay_middleware(delay)
    E.start_server(port)
    url = "http://127.0.0.1:%d/" % port          # ★ 真应用，不是 _e2e.html
    print("真应用地址：%s   （/api/* 延迟 %dms，切页 %d 次，间隔 %dms）"
          % (url, delay, clicks, gap))

    prof = tempfile.mkdtemp(prefix="cv_switch_probe_prof_")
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
                pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
            if pages:
                ws_url = pages[0]["webSocketDebuggerUrl"]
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

        await cmd("Page.enable")
        await cmd("Runtime.enable")
        await cmd("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})

        # ★ 干净基线模式：不跑浏览器轰炸，只量后端本身（隔离污染）
        if os.environ.get("D2RL_PROBE_NO_HAMMER") == "1":
            print("（跳过浏览器轰炸，只量后端基线）")
            backend_bench(port)
            try:
                await cmd("Browser.close", timeout_s=3)
            except Exception:
                pass
            shutil.rmtree(sb["tmp"], ignore_errors=True)
            return 0

        await cmd("Page.navigate", {"url": url})

        # 等应用就绪
        ready = False
        for _ in range(60):
            await asyncio.sleep(0.5)
            r = await cmd("Runtime.evaluate", {
                "expression": "!!(window.App && window.Library && window.Plugins"
                              " && window.Editor && document.querySelector('.nav-btn'))",
                "returnByValue": True})
            if r.get("result", {}).get("value"):
                ready = True
                break
        if not ready:
            print("✗ 应用没起来（60×0.5s 内没等到 App/Library/Plugins/Editor）")
            return 1
        print("应用已就绪，开始高速切页…")

        js = ("const CLICKS=%d, GAP=%d, SETTLE=%d;\n%s"
              % (clicks, gap, settle, HAMMER))
        t0 = time.time()
        r = await cmd("Runtime.evaluate",
                      {"expression": js, "awaitPromise": True,
                       "returnByValue": True}, timeout_s=180)
        wall = time.time() - t0
        v = r.get("result", {}).get("value")
        if not v:
            print("✗ 探针脚本没返回（页面可能已经卡死）：%r" % (r,))
            return 1
        d = json.loads(v)

        print("\n================= 结果 =================")
        print("总墙钟耗时：%.1fs" % wall)
        sw = d["sw"]
        mx = max(sw, key=lambda x: x[1]) if sw else None
        print("切页同步耗时（ms）：min=%d  max=%d  平均=%.1f"
              % (min(x[1] for x in sw), mx[1], sum(x[1] for x in sw) / len(sw)))
        print("  最慢的一次：%s" % (mx,))
        print("  全部：%s" % [x[1] for x in sw])
        hb = d["hb"]
        print("心跳抖动（ms）：min=%d  max=%d  平均=%.1f"
              % (min(hb), max(hb), sum(hb) / len(hb)))
        print("  全部：%s" % hb)
        print("卡在加载态的页：%s" % d["stuck"])
        print("\n---- 收尾时间线（每秒一次）----")
        print("  t(s)  在途  库加载态/行数  版本加载态  快照加载态  插件行数")
        for row in d.get("timeline", []):
            print("   %2d    %2d      %d / %d        %d          %d        %d"
                  % (row["t"], row["inflight"],
                     row["stuck"]["library"], row["rows"]["library"],
                     row["stuck"]["versions"], row["stuck"]["snapshots"],
                     row["rows"]["plugins"]))
        print("各页渲染出的行数：%s" % d["counts"])
        print("最终页：%s   Editor._scanning=%s" % (d["finalPage"], d["scanning"]))
        print("在途未返回的请求（%d）：%s" % (len(d["inflight"]), d["inflight"][:12]))
        print("fetch 总次数：%d" % d["flights"])
        print("JS 错误：%s" % (d["errs"][:8] or "无"))
        print("========================================")

        # 关键对照：**锤完之后**后端还答不答得上来（区分「后端被堵」与「前端没处理」）
        t0 = time.time()
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/api/version" % port, timeout=30) as r:
                r.read()
            print("锤完后直连后端 /api/version：%dms（后端还活着）"
                  % round((time.time() - t0) * 1000))
        except Exception as e:                        # noqa: BLE001
            print("锤完后直连后端 /api/version：**失败** %s：%s"
                  % (type(e).__name__, e))
        backend_bench(port)

        try:
            await cmd("Browser.close", timeout_s=3)
        except Exception:
            pass
    shutil.rmtree(sb["tmp"], ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
