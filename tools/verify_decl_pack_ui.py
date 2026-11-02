# -*- coding: utf-8 -*-
"""导出配置包「中文名与优化界面」验收（真 Chrome + 真点击，17268）。

用户看到的是：「player-options：目录是空的，跳过了」。
真相：中文名主体在**程序自带**的 10 份声明里，数据目录那份只剩一个 .bak。

验的是：
  一、面板上「中文名与优化界面」那句说明改准了（不再说"没有它就是英文键名"）
  二、默认不勾本体 → 生成后**不再出现「目录是空的」**
  三、结果卡里写清「程序自带 10 + 你自定义 0」
  四、产出的 zip 里真有 10 份 player-options/*.json，且没有 .bak
  五、说明.txt 里没有「目录是空的」，并提醒怎么回退
  六、全程无 JS 报错
"""
import asyncio
import io
import json
import os
import re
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

PORT = 17268
DP_PORT = 9345
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-导出包声明说明.png"
WITH_EXE = "--exe" in sys.argv      # 带程序本体（用户截图里的实际勾选）
if WITH_EXE:
    SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-导出包声明说明-带本体.png"

R = []
ERRS = []


def ck(name, cond, extra=""):
    R.append(bool(cond))
    print(("  PASS " if cond else "  FAIL ") + name +
          ("" if cond else "  | " + str(extra)[:240]))


def build_sandbox():
    """数据目录里 player-options **只有一个 .bak** —— 复刻用户现场。"""
    tmp = tempfile.mkdtemp(prefix="verifydecl_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "d2rloader.mpq"):
        lib._w(os.path.join(game, n), "MZ sandbox")
    lib._w(os.path.join(g, "config", "d2rloader.toml"),
           '[general]\ntext_locale = "zhCN"\n')
    lib._w(os.path.join(g, "config", "some-plugin.toml"),
           'enabled = true\nname = "sandbox"\n')
    data = os.path.join(tmp, "data")
    po = os.path.join(data, "player-options")
    os.makedirs(po)
    lib._w(os.path.join(po, "old-decl.toml.json.bak-20261101-025420"),
           '{"version": 1}')
    return tmp, game, data


async def run(c):
    await c.call("Page.enable")
    await c.call("Runtime.enable")
    await c.js("""(function(){
      window.__ERRS__ = [];
      window.addEventListener('error', function (e) {
        window.__ERRS__.push(String(e.message));
      });
      window.addEventListener('unhandledrejection', function (e) {
        window.__ERRS__.push('reject: ' + String(e.reason));
      });
      return 1;
    })()""")
    ck("页面加载出 PD", await lib.wait_js(
        c, "!!(window.PD && document.getElementById('pd-sync-body'))"))

    await c.js("PD.goPage('sync'); 1")
    await lib.wait_js(c, "!!document.querySelector('.pd-pklist')")
    await asyncio.sleep(0.5)

    print("\n一、面板上那行说明")
    row = await c.js("""(function(){
      var l = document.querySelector('.pd-pkitem input[data-part="decls"]');
      if (!l) return null;
      var t = l.closest('.pd-pkitem').innerText.replace(/\\s+/g, ' ');
      return {text: t, checked: l.checked,
              exe: (document.querySelector('.pd-pkitem input[data-part="exe"]') || {}).checked};
    })()""")
    print("  ", row)
    ck("「中文名与优化界面」这一项在且默认勾着", bool(row) and row["checked"], row)
    ck("说明写清「对方用你发的本体就自带」",
       bool(row) and "本体就自带" in row["text"], row and row["text"])
    ck("路径标签带上「内置声明」（不再只写 player-options）",
       bool(row) and "内置声明" in row["text"], row and row["text"])
    ck("没有误导性的「没有它对方看到的是英文键名」",
       bool(row) and "英文键名" not in row["text"], row and row["text"])
    ck("默认不勾「程序本体」（这样才会走「带生效全集」那条路）",
       bool(row) and row["exe"] is False, row and row["exe"])

    if WITH_EXE:
        # 复刻用户截图：勾上「程序本体」，看文案会不会变成「随本体携带」
        r = await c.js("""(function(){
          var b = document.querySelector('.pd-pkitem input[data-part="exe"]');
          if (!b) return null;
          if (!b.checked) b.click();
          return b.checked;
        })()""")
        ck("勾上「程序本体」", r is True, r)

    print("\n二、点「生成配置包」→ 结果卡")
    r = await c.js("""(function(){
      var b = [].slice.call(document.querySelectorAll('.pd-card button'))
        .filter(function (x) { return x.innerText.indexOf('生成配置包') >= 0; })[0];
      if (!b) return null;
      b.scrollIntoView({block: 'center'});
      var r = b.getBoundingClientRect();
      return {x: r.left + r.width/2, y: r.top + r.height/2};
    })()""")
    ck("找到「生成配置包」按钮", bool(r), r)
    if not r:
        return
    await c.click_at(r["x"], r["y"])
    ok = await lib.wait_js(
        c, "!!document.querySelector('.pd-pkdone')", ms=60000)
    ck("生成了结果卡", ok)
    if not ok:
        return
    await asyncio.sleep(0.6)
    out = await c.js("""(function(){
      var d = document.querySelector('.pd-pkdone');
      return {text: d.innerText.replace(/\\s+/g, ' '),
              path: (d.querySelector('.pd-mono') || {}).textContent || ''};
    })()""")
    print("  ", out)
    txt = (out or {}).get("text") or ""
    ck("结果卡里**不再有**「目录是空的」", "目录是空的" not in txt, txt)
    ck("结果卡有「包含内容」区（不再只列没放进去的）",
       "包含内容" in txt, txt)
    if WITH_EXE:
        ck("写清「随程序本体携带（程序自带 10 份）」",
           "随「程序本体」携带" in txt and "程序自带 10 份" in txt, txt)
        ck("不再列「程序自带 X + 你自定义 Y」（那是只发 zip 时的说法）",
           "你自定义" not in txt, txt)
    else:
        ck("写清「程序自带 10 + 你自定义 0」", "程序自带 10" in txt, txt)
    ck("备份文件被点名跳过（不是静默）",
       "备份文件" in txt and "1" in txt, txt)

    print("\n三、文件复核：zip 里到底装了什么")
    out_dir = (out or {}).get("path") or ""
    zips = []
    if os.path.isdir(out_dir):
        zips = [x for x in os.listdir(out_dir) if x.endswith(".zip")]
    ck("产出目录里有 zip", bool(zips), out_dir)
    if zips:
        zp = os.path.join(out_dir, zips[0])
        names = zipfile.ZipFile(zp).namelist()
        decls = [n for n in names if n.startswith("player-options/")]
        print("   zip 内 player-options:", len(decls), "份")
        if WITH_EXE:
            ck("带本体 → zip 里不放 player-options（内置已在本体里，别钉死对方）",
               len(decls) == 0, decls[:3])
            ck("带本体 → 文件夹里有 exe",
               any(x.lower().endswith(".exe") for x in os.listdir(out_dir)),
               os.listdir(out_dir))
        else:
            ck("zip 里有 10 份中文声明", len(decls) == 10, len(decls))
        if not WITH_EXE:
            ck("含 d2rloader.toml 的中文声明",
               any(n.endswith("d2rloader.toml.json") for n in decls), decls[:3])
        ck("没有把 .bak 打进包", not any(".bak" in n for n in names),
           [n for n in names if ".bak" in n][:3])
    readme = os.path.join(out_dir, "说明.txt")
    if os.path.isfile(readme):
        rt = io.open(readme, encoding="utf-8").read()
        ck("说明.txt 里没有「目录是空的」", "目录是空的" not in rt, rt[-200:])
        if not WITH_EXE:
            ck("说明.txt 提到删掉即可回程序自带版本",
               "删掉该目录下对应文件" in rt, rt[-260:])
        ck("说明.txt 的「包含内容」里有中文名与优化界面",
           "中文名与优化界面" in rt, rt[-320:])
    else:
        ck("说明.txt 存在", False, readme)

    print("\n四、截图 + JS 报错")
    shot = await c.call("Page.captureScreenshot", format="png")
    import base64
    io.open(SHOT, "wb").write(base64.b64decode(shot["data"]))
    print("   截图:", SHOT, os.path.getsize(SHOT))
    errs = await c.js("window.__ERRS__ || []")
    ck("全程没有 JS 报错", not errs, errs)


async def main():
    tmp, game, data = build_sandbox()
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

    prof = tempfile.mkdtemp(prefix="verifydeclprof_")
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
