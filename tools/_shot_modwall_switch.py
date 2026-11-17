# -*- coding: utf-8 -*-
"""截一张「换过主 mod 版本之后」的模组页实装图（2026-11-08 修复的验收证据）。

场景（正是用户报的那条）：
  1. 沙箱里把从 mod 叠进 MainA → 界面「已经是最新状态」
  2. 把 MainA 里的叠加文件换成「新版本自带的内容」（= 玩家解压了新版本）
  3. 再打开模组页：必须显示「本次将：换来源 N」+ 换版本提示，而不是「已经是最新状态」

用法：.venv/Scripts/python.exe tools/_shot_modwall_switch.py
产出：docs/shots/模组页-换主mod后重新部署-2026-11-08.png
"""
import io
import os
import re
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

PORT = 17263
OUT = os.path.join(ROOT, "docs", "shots",
                   "模组页-换主mod后重新部署-2026-11-08.png")
CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break

DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:#12151a}#f{width:1280px;height:900px;border:0}</style>
</head><body><iframe id="f" src="/index.html"></iframe>
<script>
function D() { return document.getElementById("f").contentDocument; }
function W() { return document.getElementById("f").contentWindow; }
var t0 = Date.now();
var iv = setInterval(function () {
  try {
    if (W() && W().Mods && D() && D().getElementById("nav-mods")) {
      var nav = D().getElementById("nav-mods");
      if (nav && !nav.dataset.clicked) { nav.dataset.clicked = "1"; nav.click(); }
    }
  } catch (e) {}
  if (Date.now() - t0 > 12000) clearInterval(iv);
}, 300);
</script></body></html>
"""


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main():
    if not CHROME:
        raise SystemExit("找不到 Chrome/Edge")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("端口 %d 已被占用" % PORT)

    tmp = tempfile.mkdtemp(prefix="mw_shot_")
    game = os.path.join(tmp, "game")
    a_root = os.path.join(game, "Mods", "Eastern_Sun_Resurrected",
                          "Eastern_Sun_Resurrected.mpq", "data")
    _w(os.path.join(a_root, "global", "excel", "inventory.txt"), "ORIG-INV")
    _w(os.path.join(a_root, "global", "ui", "layouts", "bank.json"), "ORIG-BANK")
    _w(os.path.join(game, "Mods", "Eastern_Sun_Resurrected",
                    "Eastern_Sun_Resurrected.mpq", "modinfo.json"),
       '{"name": "Eastern_Sun_Resurrected", "version": "3.3.93847"}')
    fr = os.path.join(tmp, "仓库背包符文符咒替换", "data")
    _w(os.path.join(fr, "global", "excel", "inventory.txt"), "OVERLAY-INV")
    _w(os.path.join(fr, "global", "ui", "layouts", "bank.json"), "OVERLAY-BANK")
    _w(os.path.join(fr, "global", "ui", "layouts", "vault.json"), "OVERLAY-VAULT")
    _w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
       '[d2rloader]\ndefault_mod = "Eastern_Sun_Resurrected"\n')
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)

    import uvicorn
    import web.api as api
    from configview import modwall

    before = dict(api.state.settings)
    api.state.settings["game_dir"] = game
    api.state.settings["d2r_root"] = ""
    api.state._pm_cache.clear()
    data_before = api.DATA_DIR
    api.DATA_DIR = data

    st = modwall.load_state(data)
    modwall.set_main(st, "Eastern_Sun_Resurrected")
    modwall.add_from(st, os.path.join(tmp, "仓库背包符文符咒替换"),
                     "仓库背包符文符咒替换")
    for rec in st["from"]:
        rec["enabled"] = True
    modwall.save_state(data, st)
    rep = modwall.deploy(data, game)
    print("先部署一次：", rep.get("counts"))

    # 模拟「解压了主 mod 的新版本」：主 mod 里的文件被新版本自己的内容覆盖
    _w(os.path.join(a_root, "global", "excel", "inventory.txt"), "NEW-VERSION-INV")
    _w(os.path.join(a_root, "global", "ui", "layouts", "bank.json"), "NEW-VERSION-BANK")

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)

    drv = os.path.join(ROOT, "web", "static", "_shot_modwall_switch.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(DRIVER)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    try:
        prof = tempfile.mkdtemp(prefix="mwshot_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disk-cache-size=0", "--hide-scrollbars",
                            "--window-size=1280,900",
                            "--virtual-time-budget=14000",
                            "--screenshot=" + OUT,
                            "http://127.0.0.1:%d/_shot_modwall_switch.html" % PORT],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180)
        print("截图:", OUT, os.path.getsize(OUT) if os.path.isfile(OUT) else "失败")
        if not os.path.isfile(OUT):
            print((r.stdout or "")[-500:], (r.stderr or "")[-500:])
            return 2
    finally:
        try:
            os.remove(drv)
        except OSError:
            pass
        server.should_exit = True
        time.sleep(0.3)
        api.DATA_DIR = data_before
        api.state.settings.clear()
        api.state.settings.update(before)
        api.state._pm_cache.clear()
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
