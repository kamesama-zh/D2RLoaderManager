# -*- coding: utf-8 -*-
"""探针：验证「CSS 页面作用域」是否**真的匹配上了、且真的隔离了**（2026-10-31，P0-5）。

## 为什么需要这个探针

把 `.plugin-row { display:flex; … }` 改写成 `#page-plugins .plugin-row { … }` 之后，
有两种失败方式是**看不见的**：

  · `#page-plugins` 不是它的祖先（行实际渲染在别的容器里）→ 规则**不再匹配**，
    样式静默丢失，行不再横排、间距没了；
  · 反过来，如果没加前缀，那它又会在别的页面里生效（10-16 那次 `.group-entries`
    串页事故就是这么来的）。

两种情况下 **E2E 全绿、页面还能点**，只是变难看。静态扫描抓不到，E2E 也抓不到
（它只查结构/数值，不查计算样式）—— 只有**量 `getComputedStyle`** 能。

## 做法

不依赖真实元素（很多类只在特定状态下才出现，比如 `.launch-seed-row` 要先勾 `-seed`、
`.mini-table` 要有版本档案）。改为**注入一个假元素**：

  1. 把 `<div class="<类名>">` 塞进**它应该归属的页面容器** → 读计算样式，必须命中；
  2. 再塞进**别的页面容器**（`#page-library`）→ 必须**不**命中（证明隔离生效）。

只读：只 `switchPage` + 读写 DOM 里自己插入的节点，不点任何写操作、不落盘。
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
DEBUG_PORT = 13577

#: (归属页, 类名, 判据属性, 命中时应有的值)
CHECKS = [
    ("plugins",  "plugin-row",      "display",         "flex"),
    ("editor",   "editor-side",     "display",         "flex"),
    ("launch",   "launch-seed-row", "display",         "flex"),
    ("versions", "mini-table",      "border-collapse", "collapse"),
]

#: 用来验证「隔离」的对照页（不属于上面任何一个类的归属页）
CTRL_PAGE = "library"


async def main():
    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1
    from web import api
    api.OPEN_STUB = None
    api._running_guard = lambda action="此操作": None     # 只读

    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real_data
    api.state.tabs.clear()
    print("真实数据（只读）：%s" % real_data)

    prof = tempfile.mkdtemp(prefix="cv_scope_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--incognito",
         "--disable-application-cache", "--disk-cache-size=0",
         "--window-size=1400,900",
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
    bad = 0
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

        await cmd("Page.enable")
        await cmd("Page.navigate", {"url": "http://127.0.0.1:%d/" % port})
        for _ in range(60):
            if await js("!!(window.App && window.App.switchPage)"):
                break
            await asyncio.sleep(0.4)
        await asyncio.sleep(1.5)

        PROBE = (
            "(function(){\n"
            "  function read(hostId, cls, prop){\n"
            "    var host = document.getElementById(hostId);\n"
            "    if(!host) return '__NOHOST__';\n"
            "    var el = document.createElement('div');\n"
            "    el.className = cls;\n"
            "    host.appendChild(el);\n"
            "    var v = getComputedStyle(el).getPropertyValue(prop);\n"
            "    host.removeChild(el);\n"
            "    return v;\n"
            "  }\n"
            "  return {own: read(%r, %r, %r), ctrl: read(%r, %r, %r)};\n"
            "})()"
        )

        for page, cls, prop, want in CHECKS:
            await js("App.switchPage(%r)" % page)
            await asyncio.sleep(1.6)
            got = await js(PROBE % ("page-" + page, cls, prop,
                                    "page-" + CTRL_PAGE, cls, prop))
            print("\n[%s] .%s   (%s)" % (page, cls, prop))
            if not isinstance(got, dict):
                print("  ✗ 探针没返回结果：%r" % (got,))
                bad += 1
                continue
            own, ctrl = got.get("own"), got.get("ctrl")
            print("  归属页 #page-%-9s → %-12s（期望 %s）" % (page, own, want))
            print("  对照页 #page-%-9s → %-12s（应≠%s）" % (CTRL_PAGE, ctrl, want))
            if own == "__NOHOST__" or ctrl == "__NOHOST__":
                print("  ✗ 页面容器不存在")
                bad += 1
                continue
            ok_own = own == want
            ok_ctrl = ctrl != want
            if not ok_own:
                print("  ✗ 作用域没命中 —— 规则可能被写坏，或祖先不是 #page-%s" % page)
            if not ok_ctrl:
                print("  ✗ 隔离失效 —— 在 #page-%s 里也生效了（正是 10-16 那类串页）"
                      % CTRL_PAGE)
            if ok_own and ok_ctrl:
                print("  ✓ 命中且已隔离")
            if not (ok_own and ok_ctrl):
                bad += 1

    print("\n" + "=" * 60)
    print("作用域探针：%d 个类，%d 个异常" % (len(CHECKS), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
