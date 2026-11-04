# -*- coding: utf-8 -*-
"""真页面验收：玩家模式能自己选游戏目录（真 Chrome + 真点击，17271）。

验的是：
  一、没配目录时，启动页最上面就有「先选一下游戏目录」卡（选择 / 自动查找 / 手动填写）
  二、手动填一个**错的**路径 → 明确说不对，且不写进设置
  三、填**对的**路径 → 写进 settings.json、卡片切到已配置、顶栏状态跟着变
  四、已配置后点「更换…」：浏览器模式没有原生对话框时要摊开手动输入框（不能装死）
  五、全程无 JS 报错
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

PORT = 17271
DP_PORT = 9351
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-玩家模式选游戏目录.png"
SHOT0 = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-玩家模式未配置目录.png"

R = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:240]))


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def build_sandbox():
    tmp = tempfile.mkdtemp(prefix="verifygdir_")
    game = os.path.join(tmp, "我的游戏", "Diablo3.3")
    _w(os.path.join(game, "D2RLoader.exe"), "MZ sandbox")
    _w(os.path.join(game, "d2rloader.mpq"), "MPQ sandbox")
    _w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
       '[general]\ntext_locale = "zhCN"\n')
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    # 一开始**不配**游戏目录 —— 复刻"新装的玩家"
    _w(os.path.join(data, "settings.json"), json.dumps({
        "ui_mode": "player", "ui_mode_migrated": True, "game_dir": "",
    }, ensure_ascii=False, indent=1))
    return tmp, game, data


def saved_game_dir(data):
    p = os.path.join(data, "settings.json")
    if not os.path.isfile(p):
        return None
    try:
        return json.loads(io.open(p, encoding="utf-8").read()).get("game_dir")
    except ValueError:
        return "<invalid>"


async def toast_text(c):
    return await c.js("""(function(){
      var b = document.getElementById('pd-toasts');
      return b ? b.innerText.replace(/\\s+/g, ' ') : '';
    })()""")


async def click_text(c, sel, needle):
    r = await c.js("""(function(){
      var els = [].slice.call(document.querySelectorAll(%s));
      var el = els.filter(function (x) {
        return (x.innerText || '').indexOf(%s) >= 0; })[0];
      if (!el) return null;
      el.scrollIntoView({block: 'center'});
      var q = el.getBoundingClientRect();
      return {x: q.left + q.width/2, y: q.top + q.height/2};
    })()""" % (json.dumps(sel), json.dumps(needle)))
    if r:
        await c.click_at(r["x"], r["y"])
    return bool(r)


async def run(c, data, game):
    await c.call("Page.enable")
    await c.call("Runtime.enable")
    await c.js("""(function(){
      window.__ERRS__ = [];
      window.addEventListener('error', function (e) {
        window.__ERRS__.push(String(e.message)); });
      window.addEventListener('unhandledrejection', function (e) {
        window.__ERRS__.push('reject: ' + String(e.reason)); });
      return 1; })()""")
    ck("玩家页加载出来", await lib.wait_js(
        c, "!!document.getElementById('pd-home-body')"))
    ck("起点：未配置游戏目录",
       await lib.wait_js(c, "!!document.getElementById('pd-gamedir-manual')", ms=20000))

    print("\n一、未配置时那张卡")
    card = await c.js("""(function(){
      var b = document.getElementById('pd-home-body');
      var t = b ? b.innerText.replace(/\\s+/g, ' ') : '';
      var ids = [].slice.call(b.querySelectorAll('button')).map(function (x) {
        return (x.innerText || '').trim(); });
      return {text: t.slice(0, 260), buttons: ids.slice(0, 8)};
    })()""")
    print("  ", card)
    txt = (card or {}).get("text") or ""
    ck("卡片标题是「先选一下游戏目录」", "先选一下游戏目录" in txt, txt[:120])
    ck("三个入口都在（选择/自动查找/手动填写）",
       all(x in ((card or {}).get("buttons") or [])
           for x in ("选择文件夹…", "自动查找", "手动填写")), card)
    st0 = await c.js("(document.getElementById('pd-status-txt')||{}).textContent||''")
    ck("顶栏状态是「未配置游戏目录」", "未配置" in (st0 or ""), st0)

    shot0 = await c.call("Page.captureScreenshot", format="png")
    io.open(SHOT0, "wb").write(base64.b64decode(shot0["data"]))
    print("  未配置态截图:", SHOT0, os.path.getsize(SHOT0))

    print("\n二、手动填一个错的路径")
    ck("点「手动填写」", await click_text(c, "#pd-home-body button", "手动填写"))
    await asyncio.sleep(0.3)
    ck("输入框摊开了", await c.js(
        "!document.getElementById('pd-gamedir-manual').hidden"))
    await c.js("""(function(){
      var i = document.getElementById('pd-gamedir-path');
      i.focus(); i.value = %s; return 1; })()""" %
              json.dumps(os.path.join(os.path.dirname(game), "不存在的目录")))
    ck("点「确定」", await click_text(c, "#pd-home-body button", "确定"))
    await asyncio.sleep(1.6)
    t = await toast_text(c)
    print("  toast:", t)
    ck("明确说这个文件夹不对", "不对" in t, t)
    ck("错路径没被写进设置", (saved_game_dir(data) or "") == "",
       saved_game_dir(data))

    print("\n三、填对的路径")
    await c.js("""(function(){
      var i = document.getElementById('pd-gamedir-path');
      i.focus(); i.value = %s; return 1; })()""" % json.dumps(game))
    ck("再点「确定」", await click_text(c, "#pd-home-body button", "确定"))
    ck("提示游戏目录已设置", await lib.wait_js(
        c, "(document.getElementById('pd-toasts')||{}).innerText.indexOf('游戏目录已设为') >= 0",
        ms=15000))
    await asyncio.sleep(1.2)
    got = saved_game_dir(data)
    print("  设置里的 game_dir:", got)
    ck("写进了 settings.json", bool(got) and os.path.normcase(got) ==
       os.path.normcase(os.path.abspath(game)), got)
    ck("卡片切成已配置（出现「更换…」）", await lib.wait_js(
        c, """(function(){
          var b = document.getElementById('pd-home-body');
          return !!b && b.innerText.indexOf('更换') >= 0; })()""", ms=15000))
    card2 = await c.js("""(function(){
      var b = document.getElementById('pd-home-body');
      return b ? b.innerText.replace(/\\s+/g, ' ').slice(0, 300) : '';
    })()""")
    print("  ", card2)
    ck("显示的就是刚选的路径", game.replace("\\", "\\") in (card2 or "")
       or os.path.basename(game) in (card2 or ""), card2[:160])
    ck("报告找到 D2RLoader.exe", "找到 D2RLoader.exe" in (card2 or ""), card2[:160])
    st1 = await c.js("(document.getElementById('pd-status-txt')||{}).textContent||''")
    ck("顶栏状态变成「游戏未运行」", "游戏未运行" in (st1 or ""), st1)

    print("\n四、已配置后点「更换…」（浏览器模式没有原生对话框）")
    ck("找到「更换…」", await click_text(c, "#pd-home-body button", "更换"))
    ck("手动输入框自动摊开（不装死）", await lib.wait_js(
        c, "!document.getElementById('pd-gamedir-manual').hidden", ms=8000))

    print("\n五、截图 + JS 报错")
    await c.js("document.getElementById('pd-home-body').scrollIntoView(true); 1")
    await asyncio.sleep(0.4)
    shot = await c.call("Page.captureScreenshot", format="png")
    io.open(SHOT, "wb").write(base64.b64decode(shot["data"]))
    print("  截图:", SHOT, os.path.getsize(SHOT))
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
    api.state.settings["game_dir"] = ""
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

    prof = tempfile.mkdtemp(prefix="verifygdirprof_")
    proc = subprocess.Popen(
        [lib.CHROME, "--headless=new", "--remote-debugging-port=%d" % DP_PORT,
         "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--window-size=1100,1200", "--incognito",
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
            await run(lib.CDP(ws), data, game)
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
