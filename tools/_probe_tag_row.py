# -*- coding: utf-8 -*-
"""探针：插件库「标签 chip 行」到底排了几行、有没有被裁掉的不可达 chip（2026-10-31）。

## 为什么单独探这一处

审核报告 #36 说「筛选器 19 个 chip + 4 个三态占满两行，首屏先看到筛选器」。
但 `#lib-tag-scroll` 的 CSS 是「容器横向滚动（overflow-x:auto；overflow-y:hidden）」，
而它内部那个 `#lib-tag-chips` 是 `.lib-chips { flex-wrap: wrap }` ——
**两个意图互相打架**：

  · 如果内部真的换行了，多出来的那几行会被 overflow-y:hidden **裁掉**，
    而且因为纵向不可滚 —— 那些标签**永远点不到**（不只是难看）；
  · 如果内部没换行，那 19 个 chip 应该是**一行横向滚**，那「占两行」就是别的原因。

两种情况的修法完全不同，所以必须先量：

  1. `#lib-tag-scroll` 的 clientHeight / scrollHeight（内部实际多高）
  2. 内部 chip 的**不同 top 值个数** = 实际排了几行
  3. 有多少 chip 的底边超出容器可视底边（= 被裁）
  4. 被裁的那些，容器能不能纵向滚到（overflowY）

用法：`.venv/Scripts/python.exe tools/_probe_tag_row.py`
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

CHROME = E.find_chrome()
DEBUG_PORT = 13589

PROBE = r"""
(function(){
  var wrap = document.getElementById("lib-tag-scroll");
  var box  = document.getElementById("lib-tag-chips");
  if (!wrap || !box) return {missing: true};

  var wr = wrap.getBoundingClientRect();
  var chips = Array.prototype.slice.call(box.querySelectorAll(".lib-chip"));
  var tops = [];
  var clipped = 0, clippedNames = [];
  chips.forEach(function(c){
    var r = c.getBoundingClientRect();
    if (tops.indexOf(Math.round(r.top)) < 0) tops.push(Math.round(r.top));
    // 底边超出容器可视底边 → 被 overflow-y:hidden 裁掉
    if (r.bottom > wr.bottom + 1) {
      clipped++;
      if (clippedNames.length < 6) clippedNames.push((c.textContent || "").trim().slice(0, 8));
    }
  });

  var st = getComputedStyle(wrap);
  var boxSt = getComputedStyle(box);
  return {
    wrapH: Math.round(wr.height),
    wrapScrollH: wrap.scrollHeight,
    wrapScrollW: wrap.scrollWidth,
    wrapClientW: wrap.clientWidth,
    overflowX: st.overflowX, overflowY: st.overflowY,
    boxWrap: boxSt.flexWrap,
    chipCount: chips.length,
    rows: tops.length,
    clipped: clipped,
    clippedNames: clippedNames,
    // 容器能不能纵向滚到被裁的 chip（决定「点不点得到」）
    canScrollY: st.overflowY === "auto" || st.overflowY === "scroll",
    // 整个筛选条占几行 / 多高
    barH: (function(){
      var b = document.querySelector("#page-library .lib-filterbar");
      return b ? Math.round(b.getBoundingClientRect().height) : 0;
    })(),
    docScrollY: document.scrollingElement
      ? document.scrollingElement.scrollHeight : 0,
    vh: window.innerHeight,
  };
})()
"""


async def main():
    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1
    from web import api
    api.OPEN_STUB = None
    api._running_guard = lambda action="此操作": None       # 只读

    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real_data
    api.state.tabs.clear()
    print("真实数据（只读）：%s\n" % real_data)

    prof = tempfile.mkdtemp(prefix="cv_tagrow_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--incognito",
         "--disable-application-cache", "--disk-cache-size=0",
         "--window-size=1366,768",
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

        async def js(expr):
            r = await cmd("Runtime.evaluate",
                          {"expression": expr, "awaitPromise": True,
                           "returnByValue": True})
            return r.get("result", {}).get("value")

        await cmd("Runtime.enable")
        await cmd("Page.enable")
        await cmd("Page.navigate", {"url": "http://127.0.0.1:%d/" % port})
        for _ in range(60):
            if await js("!!(window.App && window.switchPage)"):
                break
            await asyncio.sleep(0.4)
        await asyncio.sleep(1.0)

        await js("switchPage('library')")
        for _ in range(40):
            if await js("!!document.getElementById('lib-tag-chips')"):
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(1.5)

        d = await js(PROBE) or {}
        print("=" * 74)
        if d.get("missing"):
            print("✗ 没找到 #lib-tag-scroll / #lib-tag-chips")
            return 1

        # ---- 第二阶段：加压。真实场景里标签会越加越多、窗口也会被拉窄 ----
        # 把现有 chip 复制一份塞进去（只是量布局，量完移除），看会不会换行被裁。
        await js("""
        (function(){
          var box = document.getElementById("lib-tag-chips");
          if (!box) return;
          var list = Array.prototype.slice.call(box.querySelectorAll(".lib-chip"));
          list.forEach(function(c){
            var n = c.cloneNode(true);
            n.setAttribute("data-probe-fake", "1");
            box.appendChild(n);
          });
        })()
        """)
        await asyncio.sleep(0.4)
        d2 = await js(PROBE) or {}
        await js("Array.prototype.forEach.call("
                 "document.querySelectorAll('[data-probe-fake]'),"
                 " function(e){ e.remove(); })")
        await asyncio.sleep(0.2)

        print("  ── 加压后（chip 数翻倍，模拟标签变多）──")
        for k in ("chipCount", "rows", "clipped", "wrapH", "wrapScrollH",
                  "overflowY", "canScrollY"):
            print("  %-14s %s" % (k, d2.get(k)))
        if d2.get("clippedNames"):
            print("  被裁的 chip    %s" % "、".join(d2["clippedNames"]))
        print("=" * 74)
        for k in ("chipCount", "rows", "clipped", "wrapH", "wrapScrollH",
                  "wrapClientW", "wrapScrollW", "overflowX", "overflowY",
                  "boxWrap", "canScrollY", "barH", "vh"):
            print("  %-14s %s" % (k, d.get(k)))
        if d.get("clippedNames"):
            print("  被裁的 chip    %s" % "、".join(d["clippedNames"]))
        print("=" * 74)

        verdict = []
        if d.get("clipped"):
            verdict.append("★ 现状就有 %d 个 chip 被裁" % d["clipped"])
        if d2.get("rows", 0) > 1:
            verdict.append("★ 加压后内部排了 %d 行（本意是单行横向滚动）—— "
                           "筛选条会随标签数量长高" % d2["rows"])
        if d2.get("wrapScrollW", 0) > d2.get("wrapClientW", 0) + 2:
            verdict.append("  · 加压后确实是横向溢出（scrollW %s > clientW %s），"
                           "说明「该横向滚」的意图成立"
                           % (d2.get("wrapScrollW"), d2.get("wrapClientW")))
        if d2.get("clipped"):
            verdict.append("★ 加压后有 %d 个 chip 底边超出可视区" % d2["clipped"])
            if not d2.get("canScrollY"):
                verdict.append("  ↑ 容器 overflow-y=%s（不可纵向滚）"
                               % d2.get("overflowY"))
        print("\n结论：")
        print("  " + ("\n  ".join(verdict) if verdict
                      else "标签行单行横向滚、加压也不变形 —— 布局是稳的"))
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
