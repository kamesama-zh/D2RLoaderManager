# -*- coding: utf-8 -*-
"""探针：配置编辑页「左栏 vs 右栏」的实际空间分配（2026-10-31）。

## 为什么量这一处

审核报告 #37 说「左栏塞两个滚动列表、图标按钮仅 16px、右栏 2/3 是空态」。
其中「16px」读代码就知道是错的（`.btn-icon` 是 22×22）—— 说明那一条是**看截图估的**。
这次不估，直接量：

  1. 左栏实际宽度、右栏占比
  2. 插件段 / 文件段 各占多少高度、各自能看到几行（可滚动≠能一眼看到）
  3. 插件行右侧那个「打开配置」按钮的实际命中尺寸（点击区大小）
  4. 右栏在「没打开文件」时的空态占比

用法：`.venv/Scripts/python.exe tools/_probe_editor_side.py`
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
DEBUG_PORT = 13590

PROBE = r"""
(function(){
  function R(el){ return el ? el.getBoundingClientRect() : null; }
  var side = document.getElementById("editor-side");
  var main = document.getElementById("editor-main");
  var page = document.getElementById("page-editor");
  if (!side || !main || !page) return {missing: true};

  var sr = R(side), mr = R(main), pr = R(page);
  var blocks = Array.prototype.slice.call(
    side.querySelectorAll(".side-block, #side-unc")).map(function(b){
      var r = R(b);
      var list = b.querySelector(".side-list, .scroll-area");
      var items = list ? list.querySelectorAll(".side-item, .file-row").length : 0;
      // 列表区里「能一眼看到几行」：可视高 / 单行高
      var rowH = 0, visRows = 0;
      if (list && items) {
        var first = list.querySelector(".side-item, .file-row");
        rowH = first ? Math.round(R(first).height) : 0;
        visRows = rowH ? Math.floor(list.clientHeight / rowH) : 0;
      }
      return {
        cls: (b.className || "").replace("side-block", "").trim(),
        h: Math.round(r.height),
        items: items,
        rowH: rowH,
        visRows: visRows,
        scrolls: list ? (list.scrollHeight > list.clientHeight + 2) : false,
      };
    });

  var openBtns = side.querySelectorAll(".side-open");
  var ob = openBtns.length ? R(openBtns[0]) : null;

  return {
    pageW: Math.round(pr.width),
    sideW: Math.round(sr.width),
    sideShare: Math.round(sr.width / pr.width * 1000) / 10,
    mainW: Math.round(mr.width),
    mainShare: Math.round(mr.width / pr.width * 1000) / 10,
    sideH: Math.round(sr.height),
    blocks: blocks,
    openBtn: ob ? {w: Math.round(ob.width), h: Math.round(ob.height)} : null,
    openBtnN: openBtns.length,
    mainEmpty: !!main.querySelector(".empty-state"),
    mainEmptyH: main.querySelector(".empty-state")
      ? Math.round(R(main.querySelector(".empty-state")).height) : 0,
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
    api._running_guard = lambda action="此操作": None

    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real_data
    api.state.tabs.clear()
    print("真实数据（只读）：%s\n" % real_data)

    prof = tempfile.mkdtemp(prefix="cv_edside_")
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
        await js("switchPage('editor')")
        for _ in range(40):
            if await js("!!document.getElementById('editor-side')"):
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(2.0)

        d = await js(PROBE) or {}
        if d.get("missing"):
            print("✗ 没找到 #editor-side / #editor-main")
            return 1
        print("=" * 76)
        print("  页面宽 %s  左栏 %s (%s%%)  右栏 %s (%s%%)  左栏高 %s"
              % (d["pageW"], d["sideW"], d["sideShare"],
                 d["mainW"], d["mainShare"], d["sideH"]))
        print("  右栏空态：%s（高 %s）"
              % ("是" if d["mainEmpty"] else "否", d["mainEmptyH"]))
        print("  「打开配置」按钮：%s 个，尺寸 %s"
              % (d["openBtnN"], d["openBtn"]))
        print("  ── 左栏各段 ──")
        print("  %-12s %7s %7s %7s %7s %6s" % ("段", "高", "条目", "单行高",
                                              "可见行", "可滚"))
        for b in d["blocks"]:
            print("  %-12s %7s %7s %7s %7s %6s"
                  % (b["cls"] or "(无名)", b["h"], b["items"], b["rowH"],
                     b["visRows"], "是" if b["scrolls"] else "否"))

        # ---- 折叠插件段之后再量一遍（#37 的正解：把高度让给文件段）----
        ok = await js("!!document.getElementById('side-tgl-plugins')")
        if ok:
            await js("document.getElementById('side-tgl-plugins').click()")
            await asyncio.sleep(0.5)
            d2 = await js(PROBE) or {}
            print("  ── 折叠插件段后 ──")
            for b in d2.get("blocks") or []:
                print("  %-12s %7s %7s %7s %7s %6s"
                      % (b["cls"] or "(无名)", b["h"], b["items"], b["rowH"],
                         b["visRows"], "是" if b["scrolls"] else "否"))
            # 复原（探针不该改用户看到的状态；会话级所以刷新也行，这里点回去）
            await js("document.getElementById('side-tgl-plugins').click()")
            await asyncio.sleep(0.3)
        else:
            print("  ✗ 没找到 #side-tgl-plugins（折叠开关没渲染出来）")
        print("=" * 76)
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
