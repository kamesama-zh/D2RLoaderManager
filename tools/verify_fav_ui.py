# -*- coding: utf-8 -*-
"""真页面验收：导出面板里「常用配置与收藏」这一项（真 Chrome + 真点击，17269）。

验的是：
  一、面板上有这一项、默认勾着、说明写的是"侧栏书签 + 收藏种子"
  二、点「生成配置包」→ 结果卡「包含内容」里写明条数
  三、产出的 zip 里真有 favorites.json，且里面没有本机绝对路径
  四、全程无 JS 报错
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
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import verify_page_save_cdp as lib               # noqa: E402

PORT = 17269
DP_PORT = 9347
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-导出包常用配置.png"

R = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:240]))


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def build_sandbox():
    tmp = tempfile.mkdtemp(prefix="verifyfav_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader", "config")
    for n in ("a.toml", "b.json", "c.toml"):
        _w(os.path.join(g, n), "enabled = true\n")
    for n in ("D2RLoader.exe", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    sv = {
        "ui_mode": "player", "ui_mode_migrated": True,
        "game_dir": game,
        "player_quick_configs": [
            {"path": os.path.join(g, "a.toml"), "label": "甲配置"},
            {"path": os.path.join(g, "b.json"), "label": "乙配置"},
            {"path": os.path.join(g, "c.toml"), "label": "丙配置"},
        ],
        "seed_favorites": [{"value": "446413409", "at": "2026-11-02T15:52:52"},
                           {"value": "123456", "at": "2026-11-01T10:00:00"}],
    }
    _w(os.path.join(data, "settings.json"),
       json.dumps(sv, ensure_ascii=False, indent=1))
    return tmp, game, data


async def run(c):
    await c.call("Page.enable")
    await c.call("Runtime.enable")
    await c.js("""(function(){
      window.__ERRS__ = [];
      window.addEventListener('error', function (e) {
        window.__ERRS__.push(String(e.message)); });
      window.addEventListener('unhandledrejection', function (e) {
        window.__ERRS__.push('reject: ' + String(e.reason)); });
      return 1; })()""")
    ck("页面加载出 PD", await lib.wait_js(
        c, "!!(window.PD && document.getElementById('pd-sync-body'))"))

    await c.js("PD.goPage('sync'); 1")
    await lib.wait_js(c, "!!document.querySelector('.pd-pklist')")
    await asyncio.sleep(0.5)

    print("\n一、面板上的「常用配置与收藏」")
    row = await c.js("""(function(){
      var l = document.querySelector('.pd-pkitem input[data-part="favorites"]');
      if (!l) return null;
      return {text: l.closest('.pd-pkitem').innerText.replace(/\\s+/g, ' '),
              checked: l.checked};
    })()""")
    print("  ", row)
    ck("这一项在", bool(row), row)
    ck("默认勾着（常用配置默认跟着走）", bool(row) and row["checked"] is True, row)
    ck("说明写的是「侧栏书签 + 收藏的固定种子」",
       bool(row) and "常用配置" in row["text"] and "种子" in row["text"],
       row and row["text"])
    ck("路径标签是 favorites.json",
       bool(row) and "favorites.json" in row["text"], row and row["text"])

    print("\n二、点「生成配置包」")
    r = await c.js("""(function(){
      var b = [].slice.call(document.querySelectorAll('.pd-card button'))
        .filter(function (x) { return x.innerText.indexOf('生成配置包') >= 0; })[0];
      if (!b) return null;
      b.scrollIntoView({block: 'center'});
      var q = b.getBoundingClientRect();
      return {x: q.left + q.width/2, y: q.top + q.height/2};
    })()""")
    ck("找到按钮", bool(r), r)
    if not r:
        return
    await c.click_at(r["x"], r["y"])
    ck("生成了结果卡", await lib.wait_js(
        c, "!!document.querySelector('.pd-pkdone')", ms=60000))
    await asyncio.sleep(0.6)
    out = await c.js("""(function(){
      var d = document.querySelector('.pd-pkdone');
      return {text: d.innerText.replace(/\\s+/g, ' '),
              path: (d.querySelector('.pd-mono') || {}).textContent || ''};
    })()""")
    print("  ", out)
    txt = (out or {}).get("text") or ""
    ck("包含内容里写明 3 条常用配置 + 2 个收藏种子",
       "3 条常用配置" in txt and "2 个收藏种子" in txt, txt)

    print("\n三、文件复核")
    out_dir = (out or {}).get("path") or ""
    zips = [x for x in os.listdir(out_dir) if x.endswith(".zip")] \
        if os.path.isdir(out_dir) else []
    ck("产出目录里有 zip", bool(zips), out_dir)
    if zips:
        zp = os.path.join(out_dir, zips[0])
        names = zipfile.ZipFile(zp).namelist()
        ck("zip 里有 favorites.json", "favorites.json" in names, names[:6])
        raw = zipfile.ZipFile(zp).read("favorites.json").decode("utf-8")
        d = json.loads(raw)
        ck("3 条书签 + 2 个种子", len(d.get("quick_configs") or []) == 3
           and len(d.get("seed_favorites") or []) == 2, raw[:200])
        ck("里面没有本机绝对路径（对方能用）",
           ":" not in "".join(x["rel"] for x in d["quick_configs"]), raw[:200])
        ck("标签是中文（对方的侧栏同样好认）",
           {x["label"] for x in d["quick_configs"]} == {"甲配置", "乙配置", "丙配置"},
           d["quick_configs"])

    print("\n四、截图 + JS 报错")
    shot = await c.call("Page.captureScreenshot", format="png")
    io.open(SHOT, "wb").write(base64.b64decode(shot["data"]))
    print("   截图:", SHOT, os.path.getsize(SHOT))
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

    prof = tempfile.mkdtemp(prefix="verifyfavprof_")
    proc = subprocess.Popen(
        [lib.CHROME, "--headless=new", "--remote-debugging-port=%d" % DP_PORT,
         "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--window-size=1100,1300", "--incognito",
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
            await run(lib.CDP(ws))
    finally:
        proc.terminate()
        try:
            srv.should_exit = True
        except Exception:                          # noqa: BLE001
            pass
        api.DATA_DIR = real_data
        api.SETTINGS_PATH = real_sp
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
