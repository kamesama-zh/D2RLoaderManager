# -*- coding: utf-8 -*-
"""真页面验收：点「新增」→ 改新按钮的文字 → 保存 → 重载后还在（17264 + CDP）。

对应用户反馈（2026-11-01）：仓库快捷页里用「新增」加的条目改不动，点保存报
「行索引越界」，而且保存后新增的那一段还会被抹掉。

这里全程真鼠标键盘：点「＋ 新增」按钮 → 切到新出现的那一行 → 敲文字 → 离开
焦点（触发 change）→ 看 toast 是不是「已保存」→ 整页重载再看一遍。
"""
import asyncio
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

import verify_page_save_cdp as lib               # CDP 客户端 + 沙盒工具

REAL = r"H:\gamess\Diablo3.3\d2rloader\config\d2rl-stash-quick-pages.toml"
NAME = "d2rl-stash-quick-pages.toml"
PORT = 17265
DP_PORT = 9341

R = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:200]))


def build_sandbox():
    tmp = tempfile.mkdtemp(prefix="verifyrowadd_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        lib._w(os.path.join(game, n), "MZ sandbox")
    lib._w(os.path.join(g, "config", "d2rloader.toml"),
           '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", NAME)
    shutil.copy2(REAL, cfg)
    lib._w(os.path.join(g, "plugins", "d2rl-stash-quick-pages.dll"), "MZ sandbox")
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    src_no = os.path.join(r"H:\gamess\Diablo3.3\D2RLoader管理器",
                          "name_overrides.json")
    if os.path.isfile(src_no):
        shutil.copy2(src_no, os.path.join(data, "name_overrides.json"))
    return tmp, game, cfg, data


def btn_sections(path):
    import tomllib
    d = tomllib.loads(io.open(path, encoding="utf-8").read())
    bs = d.get("buttons") or {}
    return {k: v for k, v in bs.items()}


async def run(c, cfg):
    await c.call("Page.enable")
    await c.call("Runtime.enable")
    # 把所有 toast 文案留一份 —— 它 3.6 秒就自己删掉，事后查不到
    await c.js("""(function(){
      window.__TOASTS__ = [];
      var box = document.getElementById('pd-toasts');
      if (!box || !window.MutationObserver) return;
      new MutationObserver(function (ms) {
        ms.forEach(function (m) {
          Array.prototype.forEach.call(m.addedNodes, function (n) {
            if (n.textContent && window.__TOASTS__.length < 30)
              window.__TOASTS__.push(n.textContent);
          });
        });
      }).observe(box, {childList: true});
    })()""")
    ck("页面加载出 PD", await lib.wait_js(
        c, "!!(window.PD && document.getElementById('pd-config-body'))"))
    await c.js("PD._quickInject = {path: %s, label: '仓库快捷页'};"
               "PD.goPage('config'); 1" % json.dumps(cfg.replace("\\", "/")))
    await lib.wait_js(c, "!!document.getElementById('pd-cfg-view')")
    await asyncio.sleep(1.0)

    before = btn_sections(cfg)
    n0 = len(before)
    print("\n初始按钮数:", n0)

    # 滚到「每个按钮」那一组，找「＋ 新增」按钮
    info = await c.js("""(function(){
      var btns = [].slice.call(document.querySelectorAll('.pd-subadd button'));
      for (var i = 0; i < btns.length; i++) {
        if ((btns[i].dataset.table || '') === 'buttons') {
          btns[i].scrollIntoView({block: 'center'});
          var r = btns[i].getBoundingClientRect();
          return {x: r.left + r.width/2, y: r.top + r.height/2,
                  t: btns[i].innerText};
        }
      }
      return null;
    })()""")
    ck("找到「＋ 新增」按钮（表=buttons）", bool(info), info)
    if not info:
        return
    await c.click_at(info["x"], info["y"])
    await asyncio.sleep(2.5)

    after = btn_sections(cfg)
    ck("文件里多了一个按钮（%d → %d）" % (n0, n0 + 1), len(after) == n0 + 1,
       len(after))
    newkey = str(n0 + 1)
    ck("新段是 [buttons.%s]" % newkey, newkey in after, list(after))

    # 新加的那一行要出现在界面上
    shown = await c.js("""(function(){
      var rows = [].slice.call(document.querySelectorAll('#pd-cfg-view .pd-row'));
      var hit = rows.filter(function (r) {
        var n = r.querySelector('.r-name');
        return n && n.innerText.indexOf('第 %s 个按钮') >= 0;
      });
      if (!hit.length) return null;
      var inp = hit[0].querySelector('input.pd-input');
      if (!inp) return null;
      inp.scrollIntoView({block: 'center'});
      var r = inp.getBoundingClientRect();
      return {x: r.left + r.width/2, y: r.top + r.height/2, v: inp.value,
              label: hit[0].innerText.replace(/\\s+/g, ' ').slice(0, 40)};
    })()""" % newkey)
    ck("界面上出现「第 %s 个按钮 · 文字」" % newkey, bool(shown), shown)

    if shown:
        await c.click_at(shown["x"], shown["y"])
        await asyncio.sleep(0.15)
        await c.select_all()
        await c.key("矿石是")
        await asyncio.sleep(0.1)
        await c.press("Tab", 9)              # 离开 = 提交
        await asyncio.sleep(2.5)

    # toast 3.6 秒会自己消失；顶栏那条保存状态是常驻的，配合录下来的文案一起看
    state = await c.js("""(function(){
      var box = document.getElementById('pd-toasts');
      var chip = document.getElementById('pd-save-txt');
      return {now: box ? box.innerText.replace(/\\s+/g, ' ') : '',
              chip: chip ? chip.textContent : '',
              seq: window.__TOASTS__ || []};
    })()""")
    print("  保存状态:", state)
    joined = ((state or {}).get("now") or "") + " | " + \
             ((state or {}).get("chip") or "") + " | " + \
             " ".join((state or {}).get("seq") or [])
    ck("没有出现「行索引越界」", "越界" not in joined, joined)
    ck("保存状态是「已保存」", "已保存" in joined, joined)

    b = btn_sections(cfg)
    ck("文件里第 %s 个按钮还在" % newkey, newkey in b, list(b))
    ck("文字真的写进去了", (b.get(newkey) or {}).get("label") == "矿石是",
       (b.get(newkey) or {}).get("label"))
    ck("总数没变（没被保存抹掉）", len(b) == n0 + 1, len(b))

    # 存一张「刚保存完」的图（顶栏是「已保存」）
    try:
        import base64
        await asyncio.sleep(0.3)
        shot = await c.call("Page.captureScreenshot", format="png")
        out = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-新增按钮条目可保存.png"
        io.open(out, "wb").write(base64.b64decode(shot["data"]))
        print("  截图(刚保存):", out)
    except Exception as e:                         # noqa: BLE001
        print("  截图失败:", e)

    # 整页重载再看一遍
    url = await c.js("location.origin")
    await c.call("Page.navigate", url=url + "/player.html")
    await asyncio.sleep(1.2)
    await lib.wait_js(c, "!!(window.PD && document.getElementById('pd-config-body'))")
    await c.js("PD._quickInject = {path: %s, label: '仓库快捷页'};"
               "PD.goPage('config'); 1" % json.dumps(cfg.replace("\\", "/")))
    await lib.wait_js(c, "!!document.getElementById('pd-cfg-view')")
    await asyncio.sleep(1.0)
    v = await c.js("""(function(){
      var rows = [].slice.call(document.querySelectorAll('#pd-cfg-view .pd-row'));
      var hit = rows.filter(function (r) {
        var n = r.querySelector('.r-name');
        return n && n.innerText.indexOf('第 %s 个按钮') >= 0;
      });
      if (!hit.length) return null;
      var inp = hit[0].querySelector('input.pd-input');
      inp.scrollIntoView({block: 'center'});
      return inp.value;
    })()""" % newkey)
    ck("重载后第 %s 个按钮还在、文字仍是「矿石是」" % newkey, v == "矿石是", v)

    ck("全程没有 JS 异常", not c.errs, " ; ".join(c.errs[:3]))


async def main():
    tmp, game, cfg, data = build_sandbox()
    print("沙盒:", tmp)
    import uvicorn
    import web.api as api
    real_data = api.DATA_DIR
    api.DATA_DIR = data
    api.state.settings["game_dir"] = game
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

    prof = tempfile.mkdtemp(prefix="rowaddprof_")
    proc = subprocess.Popen(
        [lib.CHROME, "--headless=new", "--remote-debugging-port=%d" % DP_PORT,
         "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--window-size=1000,1400", "--incognito",
         url + "/player.html"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rc = 1
    try:
        target = None
        for _ in range(120):
            try:
                import urllib.request
                with urllib.request.urlopen("http://127.0.0.1:%d/json" % DP_PORT,
                                            timeout=1) as r:
                    tabs = json.loads(r.read().decode("utf-8"))
                for t in tabs:
                    if t.get("type") == "page" and "player.html" in (t.get("url") or ""):
                        target = t
                        break
                if target:
                    break
            except Exception:                      # noqa: BLE001
                pass
            time.sleep(0.2)
        if not target:
            raise SystemExit("连不上 devtools")
        async with lib._ws_connect(target["webSocketDebuggerUrl"]) as ws:
            c = lib.CDP(ws)
            await run(c, cfg)
    finally:
        proc.terminate()
        try:
            srv.should_exit = True
        except Exception:                          # noqa: BLE001
            pass
        api.DATA_DIR = real_data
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
