# -*- coding: utf-8 -*-
"""探针：左侧栏「已打开 / 底部块」到底吃掉多少高度（2026-10-31，待办 #45）。

## 为什么要量

审核时 #45 是**看截图估**出来的（"左栏底部两块压成一行"），随后被延期，
理由就是"没量过，而且「游戏目录路径」是有用信息"。这次先量再决定改不改：

  1. `.nav-section-label`（已打开 + ＋打开）多高
  2. `#tab-list` 拿到的可视高度 / 能一眼看到几行（可滚动 ≠ 看得见）
  3. `.sidebar-footer` 三块（导入到库 / 游戏目录路径 / 设置）各多高、合计占比
  4. 把 footer 改成"一行"能省多少 → 换成"多看见几个标签"

用法：`.venv/Scripts/python.exe tools/_probe_sidebar_bottom.py`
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
DEBUG_PORT = 13591

PROBE = r"""
(function(){
  function R(el){ return el ? el.getBoundingClientRect() : null; }
  var side = document.getElementById("sidebar") ||
             document.querySelector(".sidebar");
  if (!side) return {missing: true};
  var sr = R(side);

  function box(sel){
    var el = side.querySelector(sel);
    if (!el) return null;
    var r = R(el);
    return {
      h: Math.round(r.height),
      w: Math.round(r.width),
      // 元素底部相对侧栏顶部的偏移 —— 用来看"谁把谁挤下去"
      top: Math.round(r.top - sr.top),
      text: (el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40),
      display: getComputedStyle(el).display,
    };
  }

  var label = box(".nav-section-label");
  var tabList = side.querySelector("#tab-list");
  var footer = box(".sidebar-footer");
  var rows = 0, rowH = 0;
  if (tabList) {
    var r0 = R(tabList.querySelector(".tab-item, .tab-row, [class*=tab]"));
    rowH = r0 ? Math.round(r0.height) : 0;
    rows = tabList.querySelectorAll(".tab-item, .tab-row").length;
  }
  var tabListVis = tabList ? Math.floor(tabList.clientHeight / (rowH || 1)) : 0;

  // footer 里的每一块
  var kids = [];
  var f = side.querySelector(".sidebar-footer");
  if (f) {
    Array.prototype.forEach.call(f.children, function(el){
      var r = R(el);
      kids.push({
        cls: (el.className || "").toString().slice(0, 28),
        h: Math.round(r.height),
        top: Math.round(r.top - sr.top),
        w: Math.round(r.width),
      });
    });
  }

  return {
    sideH: Math.round(sr.height), sideW: Math.round(sr.width),
    label: label, footer: footer,
    // 侧栏**直接子元素**的分布 —— 「标签列表只有几像素」时要能立刻看出是谁吃掉的
    kids: Array.prototype.map.call(side.children, function(el){
      var r = R(el);
      return {
        cls: (el.id ? "#" + el.id : "") + " " + (el.className || "").toString().slice(0, 24),
        h: Math.round(r.height), top: Math.round(r.top - sr.top),
      };
    }),
    tabList: tabList ? {
      h: Math.round(tabList.clientHeight),
      scrollH: Math.round(tabList.scrollHeight),
      rows: rows, rowH: rowH, visRows: tabListVis,
      top: Math.round(R(tabList).top - sr.top),
    } : null,
    footerKids: kids,
  };
})()
"""


async def main():
    real_data = os.path.join(os.environ.get("APPDATA"), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1
    from web import api
    api.OPEN_STUB = None
    api._running_guard = lambda action="此操作": None

    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real_data
    api.state.tabs.clear()
    print("真实数据（只读）：%s\n" % real_data)

    prof = tempfile.mkdtemp(prefix="cv_sidefoot_")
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
        await asyncio.sleep(1.5)
        # 打开两个文件，让 tab-list 里有真实内容（空列表看不出"能看见几行"）
        await js("(async()=>{try{"
                 "const r=await API.get('/api/tree');"
                 "const f=(r.files||r.items||[])[0];"
                 "if(f) await window.openFile(f.path||f);}catch(e){}})()")
        await asyncio.sleep(2.0)

        d = await js(PROBE) or {}
        if d.get("missing"):
            print("✗ 没找到侧栏容器")
            return 1
        print("=" * 78)
        print("  侧栏 %s×%s" % (d["sideW"], d["sideH"]))
        lb = d.get("label") or {}
        tl = d.get("tabList") or {}
        ft = d.get("footer") or {}
        print("  已打开标签行 高 %-4s 顶 %-4s 「%s」"
              % (lb.get("h"), lb.get("top"), lb.get("text")))
        print("  标签列表     高 %-4s 顶 %-4s 行数 %s（单行 %s → 可见 %s 行）"
              % (tl.get("h"), tl.get("top"), tl.get("rows"),
                 tl.get("rowH"), tl.get("visRows")))
        print("  底部块       高 %-4s 顶 %-4s （占侧栏 %s%%）"
              % (ft.get("h"), ft.get("top"),
                 round((ft.get("h") or 0) / max(1, d["sideH"]) * 100)))
        print("  ── 底部块内部 ──")
        print("  %-30s %6s %6s %6s" % ("class", "高", "顶", "宽"))
        for k in d.get("footerKids") or []:
            print("  %-30s %6s %6s %6s" % (k["cls"] or "(无名)", k["h"], k["top"], k["w"]))
        print("  ── 侧栏直接子元素（谁把「标签列表」挤成几像素）──")
        print("  %-34s %6s %6s" % ("元素", "高", "顶"))
        for k in d.get("kids") or []:
            print("  %-34s %6s %6s" % (k["cls"], k["h"], k["top"]))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
