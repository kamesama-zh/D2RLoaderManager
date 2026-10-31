# -*- coding: utf-8 -*-
"""UI 布局审计探针（2026-10-31）：量每页的**真实几何**与**运行时错误**。

## 为什么必须实测

「布局位置是否合理」这件事，读代码看不出来：

  · 工具条塞了 12 个按钮 → 在 1400 宽下可能刚好一行、在 1280 下换两行、在 1100 下换三行，
    而**高度是在变**的，主内容区被挤压多少只能量；
  · 某个 `min-width` 写成固定值 → 窄窗口下出现**水平溢出**（内容被截断，且浏览器不给滚动条以外
    的任何提示）；
  · 页面容器忘了 `min-height: 0` → flex 子项撑破父容器，底部被裁掉。

这些在 E2E 里都抓不到（E2E 只断言"元素存在/文案对"，不量尺寸也不量溢出）。

## 量什么

| 指标 | 含义 | 不合理的样子 |
|---|---|---|
| `tbH` | 工具条高度 | 明显大于单行按钮高 → 换行了 |
| `tbRows` | 工具条估算行数 | > 2 → 按钮太多，该收进「⋯」 |
| `hOverflow` | 水平溢出像素 | > 2 → 内容被截断 |
| `vOverflow` | 页面纵向溢出 | > 0 通常是忘了 `min-height:0` |
| `mainH` | 主内容区高度 | 相对视口太小 → 工具条吃太多 |
| `clickable` | 可点元素数 | 过多 → 首屏认知负担 |
| `errs` | 运行时 console 错误 | 任何一条都是真问题 |

只读：只切页 + 量尺寸，不点任何业务按钮（切页本身会触发各页 load，那也是只读的）。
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
DEBUG_PORT = 13588

PAGES = [
    ("mods", "#mods-list"),
    ("plugins", "#plugin-list"),
    ("library", "#lib-list"),
    ("editor", "#editor-main"),
    ("packs", ".packs-groups"),
    # ★ 2026-10-31（#39）：原来是 `#page-launch form` —— 启动页**没有 form**，
    #   mainH 恒为 0，等于这一项一直在空转。改成真正的主内容容器。
    ("launch", "#launch-toml-view"),
]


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
    print("真实数据（只读）：%s" % real_data)

    prof = tempfile.mkdtemp(prefix="cv_ui_audit_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--incognito",
         "--disable-application-cache", "--disk-cache-size=0",
         "--window-size=1366,768",          # 最常见的笔记本分辨率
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
    rows = []
    console_errs = []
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
                # 顺手收集运行时错误（不阻塞等待）
                if msg.get("method") == "Runtime.consoleAPICalled":
                    p2 = msg.get("params") or {}
                    if p2.get("type") in ("error", "assert"):
                        txt = " ".join(
                            str(a.get("value") or a.get("description") or "")
                            for a in (p2.get("args") or []))
                        console_errs.append(txt[:200])
                elif msg.get("method") == "Runtime.exceptionThrown":
                    d = (msg.get("params") or {}).get("exceptionDetails") or {}
                    console_errs.append(
                        (d.get("text") or "") + " "
                        + str((d.get("exception") or {}).get("description") or "")[:160])
                if msg.get("id") == mid:
                    return msg.get("result", {})
                if time.time() - t0 > timeout_s:
                    return {"__timeout__": True}

        async def js(expr):
            r = await cmd("Runtime.evaluate",
                          {"expression": expr, "awaitPromise": True,
                           "returnByValue": True})
            return r.get("result", {}).get("value")

        async def shot(name):
            r = await cmd("Page.captureScreenshot", {"format": "png"})
            import base64
            out = os.path.join(_ROOT, "tests", "ui_audit")
            os.makedirs(out, exist_ok=True)
            fp = os.path.join(out, name + ".png")
            with open(fp, "wb") as f:
                f.write(base64.b64decode(r.get("data") or ""))
            return fp

        await cmd("Runtime.enable")
        await cmd("Page.enable")
        await cmd("Page.navigate", {"url": "http://127.0.0.1:%d/" % port})
        for _ in range(60):
            if await js("!!(window.App && window.switchPage)"):
                break
            await asyncio.sleep(0.4)
        await asyncio.sleep(1.5)

        PROBE = r"""
        (function(P, SEL){
          var page = document.getElementById("page-" + P);
          if (!page) return {missing:true};
          var tb = page.querySelector(".toolbar");
          var btn = page.querySelector(".btn");
          var btnH = btn ? Math.round(btn.getBoundingClientRect().height) : 0;
          var tbH = tb ? Math.round(tb.getBoundingClientRect().height) : 0;
          // 估算工具条行数：高度 / 单行高（含 gap 余量）
          var rowsN = (tbH && btnH) ? Math.max(1, Math.round(tbH / (btnH + 4))) : 0;
          // 主内容区：工具条之后的那块（优先 .packs-groups / .mods-list / #lib-list 等）
          var main = SEL ? page.querySelector(SEL) : null;
          var mainH = main ? Math.round(main.getBoundingClientRect().height) : 0;
          var mainScrolls = main ? (main.scrollHeight > main.clientHeight + 2) : false;
          // ★ 关键：.page 是 overflow:hidden —— 如果内容比页面高、又没有内部滚动容器，
          //   超出的部分就**永远看不到也滚不到**（内容不可达）。
          var scrollables = 0, hasScrollable = 0, overflowing = 0;
          Array.prototype.forEach.call(page.querySelectorAll("*"), function(el){
            var st = getComputedStyle(el);
            if (st.overflowY === "auto" || st.overflowY === "scroll") {
              hasScrollable++;
              if (el.scrollHeight > el.clientHeight + 4) { scrollables++; overflowing++; }
            }
          });
          var contentH = 0;
          Array.prototype.forEach.call(page.children, function(el){
            contentH += el.getBoundingClientRect().height;
          });
          return {
            vw: window.innerWidth, vh: window.innerHeight,
            contentH: Math.round(contentH),
            scrollables: scrollables, hasScrollable: hasScrollable,
            // 内容比页面高却没有可滚容器 → 下方内容不可达
            unreachable: (contentH > page.getBoundingClientRect().height + 4
                          && scrollables === 0),
            pageH: Math.round(page.getBoundingClientRect().height),
            tbH: tbH, tbRows: rowsN,
            hOverflow: Math.max(0, page.scrollWidth - page.clientWidth),
            vOverflow: Math.max(0, page.scrollHeight - page.clientHeight),
            mainH: mainH, mainScrolls: mainScrolls,
            clickable: page.querySelectorAll("button, a, input, select").length,
            // 首屏（工具条）里的可点元素 —— 认知负担的主要来源
            clickableInToolbar: tb ? tb.querySelectorAll("button, input, select").length : 0,
          };
        })(%r, %r)
        """

        for p, sel in PAGES:
            await js("switchPage(%r)" % p)
            await asyncio.sleep(1.8)
            d = await js(PROBE % (p, sel))
            fp = await shot(p)
            rows.append((p, d or {}))
            print("  %-9s %s" % (p, d))
            print("          截图 → %s" % fp)

    print("")
    print("=" * 96)
    print("%-9s %6s %6s %5s %7s %7s %6s %6s %5s %6s"
          % ("页面", "工具条", "行数", "溢出X", "溢出Y", "主区高", "滚动",
             "内容高", "可滚", "不可达"))
    print("-" * 96)
    problems = []
    for p, d in rows:
        if not d or d.get("missing"):
            print("%-9s  ✗ 页面不存在" % p)
            problems.append("%s：页面容器不存在" % p)
            continue
        print("%-9s %6s %6s %5s %7s %7s %6s %6s %8s %6s"
              % (p, d.get("tbH"), d.get("tbRows"), d.get("hOverflow"),
                 d.get("vOverflow"), d.get("mainH"),
                 "是" if d.get("mainScrolls") else "否",
                 d.get("contentH"),
                 "%s/%s" % (d.get("scrollables"), d.get("hasScrollable")),
                 "★是" if d.get("unreachable") else "否"))
        if d.get("hOverflow", 0) > 2:
            problems.append("%s：水平溢出 %dpx（内容被截断）" % (p, d["hOverflow"]))
        if d.get("vOverflow", 0) > 4:
            problems.append("%s：纵向溢出 %dpx（多半是忘了 min-height:0）"
                            % (p, d["vOverflow"]))
        if d.get("tbRows", 0) > 2:
            problems.append("%s：工具条 %d 行（按钮太多，该收进「⋯」）"
                            % (p, d["tbRows"]))
        if d.get("clickableInToolbar", 0) > 9:
            problems.append("%s：工具条内 %d 个可点元素（首屏认知负担）"
                            % (p, d["clickableInToolbar"]))
        if d.get("unreachable"):
            problems.append("%s：★内容 %dpx 超过页面高度但**没有可滚动容器** —— 下方内容不可达"
                            % (p, d.get("contentH", 0)))
        if d.get("vh") and d.get("mainH", 0) and d["mainH"] < d["vh"] * 0.45:
            problems.append("%s：主内容区只占视口 %.0f%%"
                            % (p, 100.0 * d["mainH"] / d["vh"]))

    print("\n── 运行时错误 ──")
    if console_errs:
        for e in console_errs[:10]:
            print("  ✗ " + e.replace("\n", " ")[:150])
    else:
        print("  （无）")

    print("\n── 发现的问题 ──")
    if problems:
        for x in problems:
            print("  · " + x)
    else:
        print("  （无）")
    print("\n共 %d 条可疑项，%d 条运行时错误" % (len(problems), len(console_errs)))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
