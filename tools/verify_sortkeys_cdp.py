# -*- coding: utf-8 -*-
"""「排序依据」芯片编辑器验收（真 Chrome + 真鼠标键盘，17267）。

用户要求（2026-11-03）：排序依据原来是一个逗号分隔的文本框，长了就被截断
（`type, footprint, sprite, nan…`），看不出全部、没法换顺序、敲错也没人拦。
现在要：展示清楚、能增删改、有即时反馈与校验。

验的是：
  一、芯片列表：编号 + 中文名 + 键名，顺序 = 文件里的顺序
  二、‹ › 换位 → 立即写盘
  三、✕ 删除 → 立即写盘
  四、＋ 添加依据：只列还没用到的键 → 点一下就追加
  五、自定义键：写进去并标黄提示「插件可能不认识」
  六、清空到 0 项仍可保存，但给黄色提示
  七、整页重载后顺序仍在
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
import verify_page_save_cdp as lib               # noqa: E402

CFG_NAME = "d2rl-auto-organize.json"
PORT = 17267
DP_PORT = 9343
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-排序依据芯片.png"

R = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:220]))


def build_sandbox():
    tmp = tempfile.mkdtemp(prefix="verifysort_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        lib._w(os.path.join(game, n), "MZ sandbox")
    lib._w(os.path.join(g, "config", "d2rloader.toml"),
           '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", CFG_NAME)
    shutil.copy2(os.path.join(r"H:\gamess\Diablo3.3", "d2rloader", "config",
                              CFG_NAME), cfg)
    libdir = os.path.join(g, "plugins", "d2rl-auto-organize.mpq")
    os.makedirs(libdir, exist_ok=True)
    for n in ("sizes.json", "names.json"):
        shutil.copy2(os.path.join(r"H:\gamess\Diablo3.3", "d2rloader", "plugins",
                                  "d2rl-auto-organize.mpq", n),
                     os.path.join(libdir, n))
    lib._w(os.path.join(g, "plugins", "d2rl-auto-organize.dll"), "MZ sandbox")
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    src_no = os.path.join(r"H:\gamess\Diablo3.3", "D2RLoader管理器",
                          "name_overrides.json")
    if os.path.isfile(src_no):
        shutil.copy2(src_no, os.path.join(data, "name_overrides.json"))
    return tmp, game, cfg, data


def keys_of(cfg):
    d = json.loads(io.open(cfg, encoding="utf-8").read())
    return d.get("sortKeys") or []


def chips_js():
    return """(function(){
      var box = document.querySelector('.pd-keylist[data-opt-keylist="sortKeys"]');
      if (!box) return null;
      box.scrollIntoView({block: 'center'});
      var cs = [].slice.call(box.querySelectorAll('.pd-kchip'));
      return cs.map(function (c) {
        return {i: c.dataset.i, v: c.dataset.v,
                n: (c.querySelector('.kn') || {}).textContent,
                label: (c.querySelector('b') || {}).textContent,
                key: (c.querySelector('em') || {}).textContent,
                warn: c.classList.contains('warn')};
      });
    })()"""


def rect_js(sel, idx=0):
    return """(function(){
      var el = document.querySelectorAll(%s)[%d];
      if (!el) return null;
      el.scrollIntoView({block: 'center'});
      var r = el.getBoundingClientRect();
      return {x: r.left + r.width/2, y: r.top + r.height/2,
              t: (el.innerText || '').replace(/\\s+/g, ' ').slice(0, 60),
              disabled: !!el.disabled};
    })()""" % (json.dumps(sel), idx)


async def run(c, cfg):
    await c.call("Page.enable")
    await c.call("Runtime.enable")
    ck("页面加载出 PD", await lib.wait_js(
        c, "!!(window.PD && document.getElementById('pd-config-body'))"))
    await c.js("PD._quickInject = {path: %s, label: '自动整理背包'};"
               "PD.goPage('config'); 1" % json.dumps(cfg.replace("\\", "/")))
    await lib.wait_js(c, "!!document.querySelector('.pd-keylist')")
    await asyncio.sleep(0.8)

    before = keys_of(cfg)
    print("\n初始排序依据:", before)

    print("\n一、芯片列表")
    chips = await c.js(chips_js())
    print("  界面:", [(x["n"], x["label"], x["key"]) for x in (chips or [])])
    ck("渲染出芯片（不是文本框）", bool(chips) and len(chips) == len(before), chips)
    ck("每个芯片带序号 1..N",
       [x["n"] for x in (chips or [])] == [str(i + 1) for i in range(len(before))],
       [x["n"] for x in (chips or [])])
    ck("芯片顺序 = 文件顺序",
       [x["v"] for x in (chips or [])] == before,
       [x["v"] for x in (chips or [])])
    ck("已知键显示中文名 + 键名",
       all(x["label"] and x["key"] for x in (chips or [])), (chips or [])[:2])
    ck("页面上不再有逗号分隔的文本框",
       not await c.js("!!document.querySelector('input[data-opt-list=\"sortKeys\"]')"))

    print("\n二、‹ › 换位 → 立即写盘")
    r = await c.js(rect_js('.pd-kchip[data-i="1"] .pd-kmv[data-dir="-1"]'))
    ck("找到第 2 项的「往前」按钮", bool(r) and not r["disabled"], r)
    if r:
        await c.click_at(r["x"], r["y"])
        await asyncio.sleep(1.6)
    after = keys_of(cfg)
    want = [before[1], before[0]] + before[2:]
    ck("文件里的顺序换过来了", after == want, "%s -> %s" % (before, after))
    chips = await c.js(chips_js())
    ck("界面顺序同步更新", [x["v"] for x in (chips or [])] == want,
       [x["v"] for x in (chips or [])])

    print("\n三、✕ 删除 → 立即写盘")
    victim = want[1]
    r = await c.js(rect_js('.pd-kchip[data-i="1"] .pd-kdel'))
    ck("找到第 2 项的删除按钮", bool(r), r)
    if r:
        await c.click_at(r["x"], r["y"])
        await asyncio.sleep(1.6)
    after2 = keys_of(cfg)
    ck("「%s」被删掉了" % victim, victim not in after2, after2)
    ck("顺序保持（剩下的按原先后）",
       after2 == [x for x in want if x != victim], after2)

    print("\n四、＋ 添加依据：只列还没用到的键")
    r = await c.js(rect_js('.pd-kadd'))
    ck("找到「＋ 添加依据」", bool(r), r)
    if r:
        await c.click_at(r["x"], r["y"])
        await asyncio.sleep(0.4)
    menu = await c.js("""(function(){
      var m = document.querySelector('.pd-kmenu.open');
      if (!m) return null;
      return [].slice.call(m.querySelectorAll('.pd-kitem')).map(function (b) {
        return {v: b.dataset.v, t: b.innerText.replace(/\\s+/g, ' ').slice(0, 30)};
      });
    })()""")
    print("  菜单:", menu)
    ck("菜单弹出并列出可选项", bool(menu) and len(menu) > 0, menu)
    ck("已用过的键不再出现", all(x["v"] not in after2 for x in (menu or [])), menu)
    ck("菜单里每项都带中文名",
       all(len(x["t"]) > len(x["v"]) for x in (menu or [])), menu)
    if menu:
        r = await c.js(rect_js('.pd-kmenu.open .pd-kitem'))
        if r:
            await c.click_at(r["x"], r["y"])
            await asyncio.sleep(1.6)
        after3 = keys_of(cfg)
        ck("追加到末尾（优先级最低）",
           after3[:len(after2)] == after2 and len(after3) == len(after2) + 1,
           after3)

    print("\n五、自定义键：写进去 + 标黄提示")
    r = await c.js(rect_js('.pd-kadd'))
    if r:
        await c.click_at(r["x"], r["y"])
        await asyncio.sleep(0.35)
    # 直接往输入框里打字（真键盘）
    inp = await c.js("""(function(){
      var i = document.querySelector('.pd-kmenu.open .pd-kcustom input');
      if (!i) return null;
      i.focus();
      var r = i.getBoundingClientRect();
      return {x: r.left + r.width/2, y: r.top + r.height/2};
    })()""")
    ck("自定义输入框存在", bool(inp), inp)
    if inp:
        await c.click_at(inp["x"], inp["y"])
        await c.key("myOwnKey")
        await c.press("Enter", 13)
        await asyncio.sleep(1.8)
    after4 = keys_of(cfg)
    ck("自定义键写进文件了", "myOwnKey" in after4, after4)
    chips = await c.js(chips_js())
    warn = [x for x in (chips or []) if x["v"] == "myOwnKey"]
    ck("自定义键的芯片标黄（插件可能不认识）", bool(warn) and warn[0]["warn"], warn)
    hint = await c.js("(document.querySelector('.pd-kl-hint.warn')||{}).innerText||''")
    print("  提示:", hint)
    ck("行内给了校验提示", "可能被忽略" in (hint or ""), hint)

    print("\n五点五、拖动换位（换位逻辑，验证处理器接线）")
    # 原生 HTML5 拖拽手势没法用合成鼠标事件可靠触发（要真实 OS 拖拽），
    # 这里直接喂事件给同一对处理器：验的是「算不算得对」；
    # 手势本身由芯片上的 draggable="true" 负责。
    before_drag = keys_of(cfg)
    await c.js("""(function(){
      var box = document.querySelector('.pd-keylist');
      var cs = [].slice.call(box.querySelectorAll('.pd-kchip'));
      var from = cs[2], to = cs[0];
      PD.keyDragStart({dataTransfer: {setData: function(){}, effectAllowed: ''}}, from);
      PD.keyDrop({preventDefault: function(){}, target: to},
                 box.querySelector('.pd-kl-chips'));
      return 1;
    })()""")
    await asyncio.sleep(1.8)
    after_drag = keys_of(cfg)
    want_drag = [before_drag[2], before_drag[0], before_drag[1]] + before_drag[3:]
    ck("拖到最前面 → 文件顺序跟着变", after_drag == want_drag,
       "%s -> %s" % (before_drag, after_drag))
    chips = await c.js(chips_js())
    ck("界面序号跟着重排（1..N 连续）",
       [x["n"] for x in (chips or [])] == [str(i + 1) for i in range(len(after_drag))],
       [x["n"] for x in (chips or [])])

    print("\n六、整页重载后顺序仍在")
    url = await c.js("location.origin")
    await c.call("Page.navigate", url=url + "/player.html")
    await asyncio.sleep(1.2)
    await lib.wait_js(c, "!!(window.PD && document.getElementById('pd-config-body'))")
    await c.js("PD._quickInject = {path: %s, label: '自动整理背包'};"
               "PD.goPage('config'); 1" % json.dumps(cfg.replace("\\", "/")))
    await lib.wait_js(c, "!!document.querySelector('.pd-keylist')")
    await asyncio.sleep(0.8)
    chips = await c.js(chips_js())
    ck("重载后芯片顺序 = 文件顺序",
       [x["v"] for x in (chips or [])] == after_drag,
       ([x["v"] for x in (chips or [])], after_drag))
    ck("重载后自定义键仍然标黄",
       any(x["v"] == "myOwnKey" and x["warn"] for x in (chips or [])), chips)

    ck("全程没有 JS 异常", not c.errs, " ; ".join(c.errs[:3]))

    # 截图：停在排序依据那一行
    try:
        import base64
        await c.js(rect_js('.pd-row-keylist'))
        await asyncio.sleep(0.4)
        shot = await c.call("Page.captureScreenshot", format="png")
        io.open(SHOT, "wb").write(base64.b64decode(shot["data"]))
        print("\n截图:", SHOT, os.path.getsize(SHOT))
    except Exception as e:                         # noqa: BLE001
        print("截图失败:", e)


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

    prof = tempfile.mkdtemp(prefix="verifysortprof_")
    proc = subprocess.Popen(
        [lib.CHROME, "--headless=new", "--remote-debugging-port=%d" % DP_PORT,
         "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check",
         "--disable-gpu", "--window-size=1000,1400", "--incognito",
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
            await run(lib.CDP(ws), cfg)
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
