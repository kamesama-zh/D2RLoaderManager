# -*- coding: utf-8 -*-
"""真页面验收：点「切换到开发者模式」后，设置里的默认界面**没被改**。

流程完全照用户的操作走（真 Chrome + 真点击，17270）：
  1. 设置里定好「启动时默认进入 = 玩家模式」，打开玩家页；
  2. 点左下角「切换到开发者模式」→ 真的跳到开发者页；
  3. 在开发者页打开「设置」→ 读「启动时默认进入」下拉；
     期望：仍是**玩家模式**（用户报的就是这里被改成了开发者模式）；
  4. 磁盘 settings.json 里 ui_mode 仍是 player；
  5. 回到玩家页再切一次，重复确认不漂移。
"""
import asyncio
import base64
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import verify_page_save_cdp as lib               # noqa: E402

PORT = 17270
DP_PORT = 9349
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-切模式不改默认界面.png"

R = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:240]))


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def build_sandbox():
    tmp = tempfile.mkdtemp(prefix="verifymode_")
    game = os.path.join(tmp, "game")
    _w(os.path.join(game, "d2rloader", "config", "a.toml"), "a = 1\n")
    for n in ("D2RLoader.exe", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    _w(os.path.join(data, "settings.json"), json.dumps({
        "ui_mode": "player", "ui_mode_migrated": True, "game_dir": game,
    }, ensure_ascii=False, indent=1))
    return tmp, game, data


def read_ui_mode(data):
    p = os.path.join(data, "settings.json")
    if not os.path.isfile(p):
        return None
    try:
        return json.loads(io.open(p, encoding="utf-8").read()).get("ui_mode")
    except ValueError:
        return "<invalid>"


async def run(c, data):
    await c.call("Page.enable")
    await c.call("Runtime.enable")
    await c.js("""(function(){
      window.__ERRS__ = [];
      window.addEventListener('error', function (e) {
        window.__ERRS__.push(String(e.message)); });
      return 1; })()""")
    ck("玩家页加载出来", await lib.wait_js(
        c, "!!document.getElementById('btn-dev-mode')"))
    ck("起步是玩家页（默认玩家模式）",
       await c.js("!!document.getElementById('pd-app')"))

    print("\n一、点「切换到开发者模式」")
    r = await c.js("""(function(){
      var b = document.getElementById('btn-dev-mode');
      if (!b) return null;
      b.scrollIntoView({block: 'center'});
      var q = b.getBoundingClientRect();
      return {x: q.left + q.width/2, y: q.top + q.height/2,
              t: (b.innerText || '').trim()};
    })()""")
    ck("找到那个按钮", bool(r) and "开发者" in (r or {}).get("t", ""), r)
    if r:
        await c.click_at(r["x"], r["y"])
    ck("真的跳到了开发者页", await lib.wait_js(
        c, "!!document.getElementById('sidebar')", ms=20000))
    await asyncio.sleep(0.8)

    print("\n二、开发者页 → 设置 → 看「启动时默认进入」")
    r = await c.js("""(function(){
      var b = document.getElementById('btn-settings');
      if (!b) b = [].slice.call(document.querySelectorAll('.menu-btn'))
        .filter(function (x) { return x.innerText.indexOf('设置') >= 0; })[0];
      if (!b) return null;
      b.scrollIntoView({block: 'center'});
      var q = b.getBoundingClientRect();
      return {x: q.left + q.width/2, y: q.top + q.height/2};
    })()""")
    ck("找到「设置」入口", bool(r), r)
    if r:
        await c.click_at(r["x"], r["y"])
    ck("设置弹窗打开", await lib.wait_js(
        c, "!!document.getElementById('set-uimode')", ms=15000))
    await asyncio.sleep(0.5)
    got = await c.js("""(function(){
      var s = document.getElementById('set-uimode');
      if (!s) return null;
      return {value: s.value,
              label: (s.options[s.selectedIndex] || {}).textContent || ''};
    })()""")
    print("  ", got)
    ck("「启动时默认进入」仍是玩家模式（用户报的那条）",
       (got or {}).get("value") == "player", got)
    ck("下拉显示的文字也是玩家模式",
       "玩家" in ((got or {}).get("label") or ""), got)
    disk = read_ui_mode(data)
    ck("磁盘 settings.json 的 ui_mode 仍是 player", disk == "player", disk)

    # 截图前把「启动时默认进入」滚到中间 —— 它在弹窗下半部分，
    # 不滚的话截出来只有上面几项，看不到证据
    await c.js("""(function(){
      var s = document.getElementById('set-uimode');
      if (s) s.scrollIntoView({block: 'center'});
      return 1; })()""")
    await asyncio.sleep(0.4)
    shot = await c.call("Page.captureScreenshot", format="png")
    io.open(SHOT, "wb").write(base64.b64decode(shot["data"]))
    print("  截图:", SHOT, os.path.getsize(SHOT))

    print("\n三、关掉弹窗 → 切回玩家页 → 再切一次（不漂移）")
    await c.js("""(function(){
      var b = [].slice.call(document.querySelectorAll('.modal-close, .modal button'))
        .filter(function (x) { return (x.innerText || '').trim() === '取消'; })[0];
      if (b) b.click();
      return 1; })()""")
    await asyncio.sleep(0.3)
    await c.js("App.switchToPlayer(); 1")
    ck("回到玩家页", await lib.wait_js(
        c, "!!document.getElementById('btn-dev-mode')", ms=20000))
    await asyncio.sleep(0.5)
    ck("第二次切之前，磁盘 ui_mode 仍是 player",
       read_ui_mode(data) == "player", read_ui_mode(data))
    r = await c.js("""(function(){
      var b = document.getElementById('btn-dev-mode');
      if (!b) return null;
      var q = b.getBoundingClientRect();
      return {x: q.left + q.width/2, y: q.top + q.height/2};
    })()""")
    if r:
        await c.click_at(r["x"], r["y"])
    ck("再次进开发者页", await lib.wait_js(
        c, "!!document.getElementById('sidebar')", ms=20000))
    await asyncio.sleep(0.6)
    ck("两次切换后磁盘 ui_mode 仍是 player（不累积漂移）",
       read_ui_mode(data) == "player", read_ui_mode(data))
    # 注意：CDP 的 evaluate 不会自动 await Promise，先把结果写进全局再读
    await c.js("fetch('/api/mode').then(r=>r.json()).then(d=>{window.__M__=d;}); 1")
    await asyncio.sleep(0.6)
    mode = await c.js("window.__M__")
    print("   /api/mode:", mode)
    ck("/api/mode 报当前=dev、默认=player",
       (mode or {}).get("mode") == "dev" and (mode or {}).get("default") == "player",
       mode)

    errs = await c.js("window.__ERRS__ || []")
    ck("全程没有 JS 报错", not errs, errs)


async def main():
    tmp, game, data = build_sandbox()
    print("沙盒:", tmp)
    import uvicorn
    import web.api as api
    real_data, real_sp = api.DATA_DIR, api.SETTINGS_PATH
    api.DATA_DIR = data
    api.SETTINGS_PATH = os.path.join(data, "settings.json")
    api.state.reload()
    api.state.settings["game_dir"] = game
    api.state.set_session_mode(None)
    try:
        api.state._pm_cache.clear()
    except Exception:                              # noqa: BLE001
        pass
    import configview.gameproc as gp
    gp.is_game_running = lambda *a, **k: False
    gp.which_game_process = lambda *a, **k: ""
    gp.assert_not_running = lambda *a, **k: True
    srv = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                       log_level="warning", access_log=False))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    url = "http://127.0.0.1:%d" % PORT
    print("服务:", url)

    prof = tempfile.mkdtemp(prefix="verifymodeprof_")
    proc = subprocess.Popen(
        [lib.CHROME, "--headless=new", "--remote-debugging-port=%d" % DP_PORT,
         "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--window-size=1180,900", "--incognito",
         url + "/player.html"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        target = None
        for _ in range(120):
            try:
                import urllib.request
                with urllib.request.urlopen("http://127.0.0.1:%d/json" % DP_PORT,
                                            timeout=1) as r:
                    for t in json.loads(r.read().decode("utf-8")):
                        if t.get("type") == "page" and "player.html" in (t.get("url") or ""):
                            target = t
                if target:
                    break
            except Exception:                      # noqa: BLE001
                pass
            time.sleep(0.2)
        if not target:
            raise SystemExit("连不上 devtools")
        async with lib._ws_connect(target["webSocketDebuggerUrl"]) as ws:
            await run(lib.CDP(ws), data)
    finally:
        proc.terminate()
        try:
            srv.should_exit = True
        except Exception:                          # noqa: BLE001
            pass
        api.DATA_DIR = real_data
        api.SETTINGS_PATH = real_sp
        api.state.set_session_mode(None)
        try:
            api.state.reload()
        except Exception:                          # noqa: BLE001
            pass
        time.sleep(0.4)
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(prof, ignore_errors=True)

    print("\n浏览器断言 %d 项，失败 %d 项" % (len(R), R.count(False)))
    return 0 if all(R) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
