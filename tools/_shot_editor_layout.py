# -*- coding: utf-8 -*-
"""截图 + 量化对比：配置编辑页选项卡片的**布局 A/B**（2026-10-16 问题 2）。

为什么要在**真实数据目录**上跑：用户点名的 `gold-pet.toml` 就在真机配置目录里，
那里的注释长短差异最大 —— 正是布局问题最明显的地方。全程**只读**（只调
`/api/files` 与 `Editor.openFromTree`，不保存任何东西）。

做法：同一份 DOM，先用 CSS 覆盖回**旧布局**（等宽网格）量一次 + 截图，
再撤掉覆盖量**新布局** —— 两次数值一比，结论是客观的、可复现的。

用法：
  ./.venv/Scripts/python.exe tools/_shot_editor_layout.py
环境变量：
  D2RL_SHOT_FILE=gold-pet.toml   要打开哪个配置（按文件名子串匹配）
"""
import asyncio
import atexit
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as E            # noqa: E402

CHROME = E.find_chrome()
DEBUG_PORT = 13511
OUT_DIR = os.path.join(_ROOT, "tests", "_ui_review_shots")

#: 把布局「退回旧状」的覆盖样式（只改布局相关的三条，别的一律不动）
OLD_CSS = (
    "#page-editor .group-entries{display:grid !important;"
    "grid-template-columns:repeat(auto-fill,minmax(320px,1fr)) !important;"
    "column-count:auto !important;column-width:auto !important}"
    "#page-editor .entry-card{width:auto !important;max-width:none !important;"
    "margin-bottom:0 !important;break-inside:auto !important}"
)

#: 量一次布局：卡片数量、宽度分布（自适应 → 不止一种宽度）、列数（左边界去重）、
#: 以及「容器高度 / 卡片高度之和」（越接近 1 说明纵向越少空洞）
MEASURE = r"""
JSON.stringify((function () {
  var cards = Array.prototype.slice.call(
    document.querySelectorAll("#page-editor .entry-card"));
  var ws = {}, lefts = {}, sumH = 0;
  cards.forEach(function (c) {
    var r = c.getBoundingClientRect();
    ws[Math.round(r.width)] = (ws[Math.round(r.width)] || 0) + 1;
    lefts[Math.round(r.left)] = 1;
    sumH += r.height;
  });
  var cont = document.querySelector("#page-editor .group-entries");
  var contR = cont ? cont.getBoundingClientRect() : {height: 0};
  var cs = cont ? getComputedStyle(cont) : {};
  return {
    cards: cards.length,
    widths: Object.keys(ws).sort(function (a, b) { return b - a; })
              .map(function (w) { return w + "px×" + ws[w]; }),
    distinctWidths: Object.keys(ws).length,
    columns: Object.keys(lefts).length,
    contHeight: Math.round(contR.height),
    sumCardH: Math.round(sumH),
    density: contR.height ? +(sumH / contR.height).toFixed(2) : 0,
    display: cs.display || "", columnsCss: cs.columnCount || ""
  };
})())
"""


async def main():
    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1
    from web import api
    api.OPEN_STUB = None
    api._running_guard = lambda action="此操作": None      # 只读，不写盘
    want = os.environ.get("D2RL_SHOT_FILE", "gold-pet")

    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real_data
    # ⚠ 这台机器的 settings 里 `d2r_root` 指向一个**旧的** d2rloader 目录
    #   （H:\gamess\D2r3.29777\d2rloader，只有 3 个文件），而用户实际在用的配置目录
    #   是 `game_dir` 那个（H:\gamess\Diablo3.3\d2rloader\config，28 个文件，含 gold-pet.toml）。
    #   探针**不改用户设置**：把 settings 复制一份到临时目录、在副本上把 d2r_root
    #   对齐到 game_dir，再把 SETTINGS_PATH 指过去（`state.reload()` 只读这个路径）。
    import json as _json
    import ntpath
    _raw = _json.load(open(os.path.join(real_data, "settings.json"),
                           encoding="utf-8"))
    _gd = _raw.get("game_dir") or ""
    if _gd:
        _raw["d2r_root"] = ntpath.join(_gd, "d2rloader")
    _tmpcfg = tempfile_dir = __import__("tempfile").mkdtemp(prefix="cv_shot_cfg_")
    atexit.register(shutil.rmtree, _tmpcfg, ignore_errors=True)
    with open(os.path.join(_tmpcfg, "settings.json"), "w", encoding="utf-8") as _f:
        _json.dump(_raw, _f, ensure_ascii=False, indent=1)
    api.SETTINGS_PATH = os.path.join(_tmpcfg, "settings.json")
    api.state.reload()
    print("（d2r_root 已对齐到 game_dir：%s）" % _raw.get("d2r_root"))
    api.state.tabs.clear()
    print("真实数据段（只读）：%s   要看：%s" % (real_data, want))

    prof = tempfile_dir = None
    prof = __import__("tempfile").mkdtemp(prefix="cv_shot_layout_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    os.makedirs(OUT_DIR, exist_ok=True)
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--incognito",
         "--disable-application-cache", "--disk-cache-size=0",
         "--window-size=1500,1400",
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

        async def shot(name):
            r = await cmd("Page.captureScreenshot",
                          {"format": "png", "captureBeyondViewport": True})
            import base64
            data = base64.b64decode(r.get("data") or "")
            p = os.path.join(OUT_DIR, name)
            with open(p, "wb") as f:
                f.write(data)
            print("  截图：%s（%d KB）" % (p, len(data) // 1024))
            return p

        await cmd("Page.enable")
        await cmd("Runtime.enable")
        await cmd("Emulation.setDeviceMetricsOverride",
                  {"width": 1500, "height": 1400, "deviceScaleFactor": 1,
                   "mobile": False})
        await cmd("Page.navigate", {"url": "http://127.0.0.1:%d/" % port})

        for _ in range(60):
            await asyncio.sleep(0.5)
            if await js("!!(window.App && window.Editor && window.switchPage)"):
                break
        await js('switchPage("editor")')
        for _ in range(40):
            await asyncio.sleep(0.5)
            if await js("!!(Editor._tree && Editor._tree.length)"):
                break
        dbg = await js(
            'fetch("/api/files").then(function(r){return r.text();})'
            '.then(function(t){return JSON.stringify({scope:(window.App||{}).currentScope'
            '||"", game:((window.App||{}).settings||{}).game_dir||"",'
            ' tree:((window.Editor||{})._tree||[]).length, resp:t.slice(0,220)});})')
        print("诊断：%s" % dbg)
        path = await js(
            'JSON.stringify((Editor._tree||[]).map(function(f){return f.path||f.name;}))')
        files = json.loads(path or "[]")
        hit = [f for f in files if want.lower() in str(f).lower()]
        print("文件清单 %d 个，命中 %s：%s" % (len(files), want, hit[:3]))
        if not hit:
            print("✗ 没找到要打开的配置")
            return 1
        await js('Editor.openFromTree(%s)' % json.dumps(hit[0]))
        for _ in range(40):
            await asyncio.sleep(0.5)
            if await js('document.querySelectorAll("#page-editor .entry-card").length > 3'):
                break
        await asyncio.sleep(1.0)

        # ---- B：新布局 ----
        new = json.loads(await js(MEASURE))
        await shot("editor_layout_new.png")

        # ---- A：覆盖回旧布局 ----
        await js('(function(){var s=document.createElement("style");'
                 's.id="__old_layout";s.textContent=%s;'
                 'document.head.appendChild(s);})()' % json.dumps(OLD_CSS))
        await asyncio.sleep(0.8)
        old = json.loads(await js(MEASURE))
        await shot("editor_layout_old.png")
        await js('(function(){var s=document.getElementById("__old_layout");'
                 'if(s)s.remove();})()')

        print("\n================ 布局 A/B（同一份 DOM，只换 CSS）================")
        print("  打开的文件：%s" % hit[0])
        for tag, d in (("旧（等宽网格）", old), ("新（自适应+紧凑堆叠）", new)):
            print("  %-18s 卡片 %d 张 | 列 %d | 宽度种类 %d | 容器高 %d | 卡片高之和 %d | 填充率 %.2f"
                  % (tag, d["cards"], d["columns"], d["distinctWidths"],
                     d["contHeight"], d["sumCardH"], d["density"]))
            print("     宽度分布：%s" % "、".join(d["widths"][:8]))
            print("     display=%s column-count=%s" % (d["display"], d["columnsCss"]))
        print("================================================================")
        print("判据：宽度种类 > 1 = 宽度**随内容自适应**；填充率（卡片高之和 / 容器高）"
              "越接近 1 = 纵向空洞越少。")
        try:
            await cmd("Browser.close", timeout_s=3)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
