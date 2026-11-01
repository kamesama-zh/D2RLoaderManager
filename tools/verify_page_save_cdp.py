# -*- coding: utf-8 -*-
"""页号输入「真的被保存」验收：真 Chrome + 真键盘鼠标（CDP），17264。

用户反馈（2026-11-01）：在「分类对应的页」的箱子页里输入的数值没有被真正
保存 —— 界面上弹了「已保存」，可数字又变回原来的，重新加载后还是旧值。

根因（已复现）：保存成功后 `renderConfigView` **整块重建**表格 DOM。
重建把正在编辑的输入框连根拔掉 —— 焦点掉到 body，接着敲的数字没人接收；
已经敲进去但还没提交的值也一起被旧数据盖回去。实测：改起始页 → 按 Tab
→ 焦点落到 body → 再敲结束页的数字，文件里只存下起始页那一半。

为什么用 CDP 而不是合成事件：`el.value = x; dispatchEvent("change")` 不会
走浏览器的焦点/脏值机制，正好绕开这个 bug（合成事件的版本全绿，但用户是
真的丢值）。这里全部是 Input.dispatchMouseEvent / dispatchKeyEvent。

验的是：
  一、改起始页 → Tab → 焦点必须落到**同一行的结束页**（不再掉到 body）
  二、接着敲的数字真的进了框、也真的写进了文件（3~8）
  三、连改两行都落盘
  四、整页重新加载后值仍然是新的（真持久化）
  五、全程没有 JS 报错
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

PORT = 17264
REAL_GAME = r"H:\gamess\Diablo3.3"
CFG_NAME = "d2rl-auto-organize.json"

CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break


def _w(p, s):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    io.open(p, "w", encoding="utf-8", newline="\n").write(s)


def build_sandbox():
    """临时游戏目录 + 真实配置副本 + 插件的物品库（不改玩家任何文件）。"""
    tmp = tempfile.mkdtemp(prefix="verifypagesave_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    _w(os.path.join(g, "config", "d2rloader.toml"),
       '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", CFG_NAME)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", CFG_NAME), cfg)
    lib = os.path.join(g, "plugins", "d2rl-auto-organize.mpq")
    os.makedirs(lib, exist_ok=True)
    for n in ("sizes.json", "names.json"):
        shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "plugins",
                                  "d2rl-auto-organize.mpq", n),
                     os.path.join(lib, n))
    _w(os.path.join(g, "plugins", "d2rl-auto-organize.dll"), "MZ sandbox")
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    src_no = os.path.join(REAL_GAME, "D2RLoader管理器", "name_overrides.json")
    if os.path.isfile(src_no):
        shutil.copy2(src_no, os.path.join(data, "name_overrides.json"))
    return tmp, game, cfg, data


DP_PORT = 9339
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-页号真保存.png"
JS_BTN = "(function(){\n      var b = document.querySelector('.pd-savebar .pd-btn.primary');\n      if (!b) return null;\n      var r = b.getBoundingClientRect();\n      return {x: r.left + r.width/2, y: r.top + r.height/2, t: b.innerText};\n    })()"

R = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:200]))


def _ws_connect(url):
    import websockets
    return websockets.connect(url, max_size=64 * 1024 * 1024)


class CDP:
    def __init__(self, ws):
        self.ws = ws
        self.n = 0
        self.errs = []

    async def call(self, method, **params):
        self.n += 1
        mid = self.n
        await self.ws.send(json.dumps({"id": mid, "method": method,
                                       "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("%s -> %s" % (method, msg["error"]))
                return msg.get("result") or {}
            ev = msg.get("method") or ""
            if ev == "Runtime.exceptionThrown":
                d = msg.get("params", {}).get("exceptionDetails", {})
                self.errs.append(str(d.get("text") or d.get("exception", ""))[:160])

    async def js(self, expr):
        r = await self.call("Runtime.evaluate", expression=expr,
                            returnByValue=True)
        if r.get("exceptionDetails"):
            raise RuntimeError(json.dumps(r["exceptionDetails"])[:300])
        return (r.get("result") or {}).get("value")

    async def key(self, text):
        for ch in text:
            await self.call("Input.dispatchKeyEvent", type="keyDown", text=ch,
                            unmodifiedText=ch, key=ch)
            await self.call("Input.dispatchKeyEvent", type="keyUp", key=ch)

    async def press(self, key, vk):
        await self.call("Input.dispatchKeyEvent", type="rawKeyDown", key=key,
                        windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)
        await self.call("Input.dispatchKeyEvent", type="keyUp", key=key,
                        windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)

    async def select_all(self):
        await self.call("Input.dispatchKeyEvent", type="rawKeyDown", key="a",
                        modifiers=2, windowsVirtualKeyCode=65)
        await self.call("Input.dispatchKeyEvent", type="keyUp", key="a",
                        modifiers=2, windowsVirtualKeyCode=65)

    async def click_at(self, x, y):
        for t in ("mousePressed", "mouseReleased"):
            await self.call("Input.dispatchMouseEvent", type=t, x=x, y=y,
                            button="left", clickCount=1)


async def wait_js(c, expr, ms=25000):
    t0 = time.time()
    while (time.time() - t0) * 1000 < ms:
        try:
            if await c.js(expr):
                return True
        except Exception:                          # noqa: BLE001
            pass
        await asyncio.sleep(0.15)
    return False


SEL0 = 'input.pd-pagein[data-end="0"]'
SEL1 = 'input.pd-pagein[data-end="1"]'


def rect_js(sel, idx):
    return """(function(){
      var el = document.querySelectorAll(%s)[%d];
      if (!el) return null;
      el.scrollIntoView({block: 'center', inline: 'center'});
      var r = el.getBoundingClientRect();
      return {x: r.left + r.width/2, y: r.top + r.height/2, v: el.value};
    })()""" % (json.dumps(sel), idx)


def active_js():
    return """(function(){
      var a = document.activeElement;
      if (!a) return 'none';
      return (a.tagName || '') + '|' + (a.className || '') + '|' +
             (a.getAttribute ? (a.getAttribute('data-row') + '/' +
                                a.getAttribute('data-end')) : '') +
             '|' + (a.value === undefined ? '' : a.value);
    })()"""


def vals_js(idx):
    return """(function(){
      var a = document.querySelectorAll(%s)[%d];
      var b = document.querySelectorAll(%s)[%d];
      return (a ? a.value : '?') + '~' + (b ? b.value : '?');
    })()""" % (json.dumps(SEL0), idx, json.dumps(SEL1), idx)


def file_rows(cfg):
    d = json.loads(io.open(cfg, encoding="utf-8").read())
    return {x["key"]: (x["first"], x["last"]) for x in d["categoryPages"]}


async def run(c, cfg):
    # ⚠ 不要写死任何页号：用户随时会改这份配置（本轮就撞上了）。
    #   开跑前先读一遍当前值，所有期望都由它算出来。
    init = file_rows(cfg)
    order = list(init.items())                 # [(key, (first, last)), ...]

    def plan(i):
        """给第 i 行挑一个「改得动」的新起始页，以及它应得的结束页。"""
        key, (f, l) = order[i]
        if f + 1 <= l:
            return key, f + 1, l
        if f - 1 >= 1:
            return key, f - 1, l
        return key, f, l

    k13, s13, e13 = plan(13)
    k14, s14, e14 = plan(14)
    k15, s15, e15 = plan(15)
    k16, s16, e16 = plan(16)
    k17, s17, e17 = plan(17)
    k18, s18, e18 = plan(18)
    print("起始值:", {k: init[k] for k in (k13, k14, k15, k16, k17, k18)})

    await c.call("Page.enable")
    await c.call("Runtime.enable")
    ck("页面加载出 PD", await wait_js(
        c, "!!(window.PD && document.getElementById('pd-config-body'))"))
    await c.js("PD._quickInject = {path: %s, label: '自动整理背包'};"
               "PD.goPage('config'); 1" % json.dumps(cfg.replace("\\", "/")))
    ck("配置页渲染出长表格", await wait_js(
        c, "(function(){var t=document.querySelector('.pd-tablescroll');"
           "return !!(t && t.clientHeight > 100);})()"))
    await asyncio.sleep(0.6)

    print("\n一、改起始页 → Tab → 焦点该落在同一行的结束页")
    r = await c.js(rect_js(SEL0, 13))
    await c.click_at(r["x"], r["y"])
    await asyncio.sleep(0.15)
    await c.select_all()
    await c.key(str(s13))
    await asyncio.sleep(0.1)
    ck("起点框里敲进 %d" % s13, (await c.js(rect_js(SEL0, 13)))["v"] == str(s13),
       await c.js(rect_js(SEL0, 13)))
    await c.press("Tab", 9)
    await asyncio.sleep(0.45)
    act = await c.js(active_js())
    ck("Tab 之后焦点仍在表格里（不再掉到 body）",
       act.split("|")[1].find("pd-pagein") >= 0, act)
    ck("焦点正好落在同一行的结束页框（第 14 行 / data-end=1）",
       "13/1" in act and "pd-pagein" in act, act)

    print("\n二、接着敲的数字要进框、也要进文件")
    await c.select_all()
    await c.key(str(s13))
    await asyncio.sleep(0.1)
    ck("结束框里是 %d（没被重建抹掉）" % s13,
       (await c.js(rect_js(SEL1, 13)))["v"] == str(s13),
       await c.js(rect_js(SEL1, 13)))
    await c.press("Tab", 9)                      # 离开 = 提交
    await asyncio.sleep(2.0)
    want = "%d~%d" % (s13, s13)
    ck("界面回显 %s" % want, await c.js(vals_js(13)) == want,
       await c.js(vals_js(13)))
    rows = file_rows(cfg)
    ck("文件里 %s 真是 %s" % (k13, want), rows.get(k13) == (s13, s13),
       rows.get(k13))

    print("\n三、连改两行都要落盘")
    for idx, val in ((14, s14), (15, s15)):
        rr = await c.js(rect_js(SEL0, idx))
        await c.click_at(rr["x"], rr["y"])
        await asyncio.sleep(0.12)
        await c.select_all()
        await c.key(str(val))
        await c.press("Tab", 9)
        await asyncio.sleep(0.25)
    await asyncio.sleep(2.0)
    rows = file_rows(cfg)
    ck("%s 改成 %d~%d 并落盘" % (k14, s14, e14), rows.get(k14) == (s14, e14),
       rows.get(k14))
    ck("%s 改成 %d~%d 并落盘" % (k15, s15, e15), rows.get(k15) == (s15, e15),
       rows.get(k15))
    ck("界面回显跟文件一致",
       (await c.js(vals_js(14))) == "%d~%d" % (s14, e14) and
       (await c.js(vals_js(15))) == "%d~%d" % (s15, e15),
       (await c.js(vals_js(14))) + " / " + (await c.js(vals_js(15))))

    print("\n四、整页重新加载后值还在")
    url = await c.js("location.origin")
    await c.call("Page.navigate", url=url + "/player.html")
    await asyncio.sleep(1.2)
    await wait_js(c, "!!(window.PD && document.getElementById('pd-config-body'))")
    await c.js("PD._quickInject = {path: %s, label: '自动整理背包'};"
               "PD.goPage('config'); 1" % json.dumps(cfg.replace("\\", "/")))
    await wait_js(c, "!!document.querySelector('.pd-tablescroll')")
    await asyncio.sleep(0.8)
    ck("重载后第 14 行仍是 %d~%d" % (s13, s13),
       await c.js(vals_js(13)) == "%d~%d" % (s13, s13), await c.js(vals_js(13)))
    ck("重载后第 15/16 行仍是 %d~%d / %d~%d" % (s14, e14, s15, e15),
       (await c.js(vals_js(14))) == "%d~%d" % (s14, e14) and
       (await c.js(vals_js(15))) == "%d~%d" % (s15, e15),
       (await c.js(vals_js(14))) + " / " + (await c.js(vals_js(15))))

    print("\n五、回车提交")
    rr = await c.js(rect_js(SEL0, 16))
    await c.click_at(rr["x"], rr["y"])
    await asyncio.sleep(0.12)
    await c.select_all()
    await c.key(str(s16))
    await c.press("Enter", 13)
    await asyncio.sleep(1.8)
    rows = file_rows(cfg)
    ck("在框里按回车就落盘（%s %d~%d）" % (k16, s16, e16),
       rows.get(k16) == (s16, e16), rows.get(k16))

    print("\n六、保存不许换掉 DOM 节点（换了就会丢焦点、丢正在敲的字）")
    rr = await c.js(rect_js(SEL0, 17))
    await c.click_at(rr["x"], rr["y"])
    await asyncio.sleep(0.12)
    await c.js("document.querySelectorAll('%s')[17].__probe = 'kept'; 1" % SEL0)
    await c.select_all()
    await c.key(str(s17))
    await c.press("Enter", 13)
    await asyncio.sleep(1.6)
    kept = await c.js("document.querySelectorAll('%s')[17].__probe" % SEL0)
    ck("保存后还是同一个输入框节点（没有整块重建）", kept == "kept",
       "probe=" + str(kept))
    act = await c.js(active_js())
    ck("保存后焦点还留在那一格（回车提交不打断输入）",
       "17/0" in act and "pd-pagein" in act, act)
    rows = file_rows(cfg)
    ck("%s 落盘 %d~%d" % (k17, s17, e17), rows.get(k17) == (s17, e17),
       rows.get(k17))

    print("\n七、改完立刻点底部「保存」，不许把刚落的改动盖回去")
    rr = await c.js(rect_js(SEL0, 18))
    await c.click_at(rr["x"], rr["y"])
    await asyncio.sleep(0.1)
    await c.select_all()
    await c.key(str(s18))
    btn = await c.js(JS_BTN)
    ck("找到底部「保存」按钮", bool(btn) and "保存" in (btn or {}).get("t", ""), btn)
    if btn:
        await c.click_at(btn["x"], btn["y"])     # 敲完立刻点（不等提交）
        await asyncio.sleep(2.2)
    rows = file_rows(cfg)
    ck("%s 落盘 %d~%d（没被缓存盖回去）" % (k18, s18, e18),
       rows.get(k18) == (s18, e18), rows.get(k18))

    ck("全程没有 JS 异常", not c.errs, " ; ".join(c.errs[:3]))

    # 截图（停在改过的行上）
    await c.js(rect_js(SEL0, 13))
    await asyncio.sleep(0.3)


async def main():
    tmp, game, cfg, data = build_sandbox()
    print("沙盒:", tmp)
    before = json.loads(io.open(cfg, encoding="utf-8").read())

    import uvicorn
    import web.api as api
    real_data = api.DATA_DIR
    api.DATA_DIR = data
    api.state.settings["game_dir"] = game
    try:
        api.state._pm_cache.clear()
    except Exception:                              # noqa: BLE001
        pass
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
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", DP_PORT)) == 0:
            raise SystemExit("调试端口 %d 被占用" % DP_PORT)

    prof = tempfile.mkdtemp(prefix="cdp_prof_")
    proc = subprocess.Popen(
        [CHROME, "--headless=new", "--remote-debugging-port=%d" % DP_PORT,
         "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--window-size=1000,1500", "--incognito",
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
        async with _ws_connect(target["webSocketDebuggerUrl"]) as ws:
            c = CDP(ws)
            await run(c, cfg)
            # 截图
            try:
                await c.call("Page.captureScreenshot", format="png")
                shot = await c.call("Page.captureScreenshot", format="png")
                import base64
                io.open(SHOT, "wb").write(base64.b64decode(shot["data"]))
                print("\n截图:", SHOT, os.path.getsize(SHOT))
            except Exception as e:                 # noqa: BLE001
                print("截图失败:", e)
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

    print("\n=== 文件复核 ===")
    # 沙盒已删，复核靠最后一段的 file_rows（已在断言里做过）
    print("  浏览器断言 %d 项，失败 %d 项" % (len(R), R.count(False)))
    return 0 if all(R) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
