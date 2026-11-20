# -*- coding: utf-8 -*-
"""声明口径的界面验收：金宠「存到第几页」必须做到 0–255 或 499（2026-11-21）。

为什么要在界面上验：`min/max` 与 `allow` 都是**前端**护栏（后端是通用写行接口），
所以只在 Python 里断言字段存在是不够的 —— 必须真的敲进去、看看拦没拦、文件变没变。

场景（临时沙箱，真实配置一个字节都不动）：
  1. 输入 `300`（原生页越界、也不是哨兵）→ 必须弹提示「0 – 255 或 499」，
     且配置里的值**仍是 499**（没写进去）；
  2. 输入 `4`（合法的材料页）→ 正常写入；
  3. 输入 `499`（哨兵）→ 正常写入（不能被 min/max 拦掉）。

用法：.venv/Scripts/python.exe tools/_verify_stash_decl_ui.py
"""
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

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PORT = 17265
CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break

DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:#12151a}#f{width:1280px;height:900px;border:0}
#out{position:fixed;left:-9999px;top:0}</style></head>
<body><div id="out">RUNNING</div><iframe id="f" src="/player.html"></iframe>
<script>
var CFG = "__CFG__";
var R = [];
function ck(n, c, extra) { R.push((c ? "PASS " : "FAIL ") + n + ((c || !extra) ? "" : " | " + extra)); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function D() { return document.getElementById("f").contentDocument; }
function W() { return document.getElementById("f").contentWindow; }
async function waitFor(fn, ms) {
  var t0 = Date.now();
  while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch (e) {} await sleep(120); }
  return false;
}
async function curVal() {
  var r = await fetch("/api/player/options?path=" + encodeURIComponent(CFG));
  var d = await r.json();
  for (var i = 0; i < (d.groups || []).length; i++) {
    var os = d.groups[i].options || [];
    for (var j = 0; j < os.length; j++) if (os[j].key === "deposit_page") return os[j].value;
  }
  return "(没找到)";
}
function toasts() {
  var box = D().getElementById("pd-toasts");
  return box ? (box.textContent || "") : "";
}
async function typeNum(inp, v) {
  inp.value = String(v);
  inp.dispatchEvent(new (W().Event)("input", {bubbles: true}));
  inp.dispatchEvent(new (W().Event)("change", {bubbles: true}));
  await sleep(700);
}
(async function () {
  try {
    var ok = await waitFor(function () { return W() && W().PD && D(); }, 25000);
    ck("玩家页初始化", ok);
    if (!ok) { document.getElementById("out").textContent = "RESULT||" + R.join("||"); return; }
    // 直接注入这一份配置（沙箱里没有插件目录，走选择器列不出来）
    W().PD.openFav(CFG, "金宠自动拾取");
    var got = await waitFor(function () {
      return D().querySelector('input[data-opt-num="deposit_page"]');
    }, 20000);
    ck("★ 配置页渲染出「存到第几页」输入框", got);
    if (!got) { document.getElementById("out").textContent = "RESULT||" + R.join("||"); return; }
    var inp = D().querySelector('input[data-opt-num="deposit_page"]');
    ck("声明把上限压到 255", inp.dataset.max === "255", inp.dataset.max);
    ck("声明带例外值 499", inp.dataset.allow === "499", inp.dataset.allow);
    ck("声明带区间说明（含 499）", (inp.dataset.hint || "").indexOf("499") >= 0,
       inp.dataset.hint);
    ck("当前值就是 499", inp.value.trim() === "499", inp.value);

    // ① 300 → 必须拦住
    await typeNum(inp, 300);
    var t = toasts();
    ck("★ 输入 300 弹出提示", t.indexOf("数值需在") >= 0, t.slice(0, 120));
    ck("★ 提示文案说清「0 – 255 或 499」",
       t.indexOf("0 – 255") >= 0 && t.indexOf("499") >= 0, t.slice(0, 120));
    ck("★ 300 没有被写进文件（值仍是 499）", (await curVal()) === "499", await curVal());

    // ② 4（合法的材料页）→ 写入
    await typeNum(inp, 4);
    ck("★ 输入 4 能正常写入", (await curVal()) === "4", await curVal());

    // ③ 499（哨兵）→ 也要能写
    await typeNum(inp, 499);
    ck("★ 输入 499 不被 min/max 拦（哨兵合法）", (await curVal()) === "499", await curVal());
  } catch (e) {
    ck("脚本异常", false, String((e && e.stack) || e));
  }
  document.getElementById("out").textContent = "RESULT||" + R.join("||");
})();
</script></body></html>
"""


def main():
    if not CHROME:
        print("找不到 Chrome/Edge")
        return 2
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print("端口 %d 被占用" % PORT)
            return 2

    tmp = tempfile.mkdtemp(prefix="decl_ui_")
    game = os.path.join(tmp, "game")
    cfg_dir = os.path.join(game, "d2rloader", "config")
    os.makedirs(cfg_dir, exist_ok=True)
    io.open(os.path.join(cfg_dir, "d2rloader.toml"), "w", encoding="utf-8",
            newline="\n").write("[d2rcore.stash]\nadd_shared_tabs = 995\n")
    gold = os.path.join(cfg_dir, "gold-pet.toml")
    io.open(gold, "w", encoding="utf-8", newline="\n").write(
        "deposit_to_stash = false\ndeposit_page = 499\n")
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)

    import uvicorn
    import web.api as api
    before = dict(api.state.settings)
    api.state.settings["game_dir"] = game
    api.state.settings["d2r_root"] = ""
    api.state._pm_cache.clear()
    data_before = api.DATA_DIR
    api.DATA_DIR = data

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    print("沙箱:", cfg_dir)

    drv = os.path.join(ROOT, "web", "static", "_verify_stash_decl.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(
        DRIVER.replace("__CFG__", gold.replace("\\", "\\\\")))
    rc = 2
    try:
        prof = tempfile.mkdtemp(prefix="decl_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disable-cache", "--disk-cache-size=0",
                            "--virtual-time-budget=60000", "--dump-dom",
                            "http://127.0.0.1:%d/_verify_stash_decl.html" % PORT],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180)
        m = re.search(r"RESULT\|\|(.*?)</div>", r.stdout or "", re.S)
        if not m:
            print("没取到结果：", (r.stdout or "")[-800:])
            return 2
        lines = [x.strip() for x in m.group(1).split("||") if x.strip()]
        for x in lines:
            print("  " + x)
        fails = [x for x in lines if x.startswith("FAIL")]
        body = io.open(gold, encoding="utf-8").read()
        ok_file = "deposit_page = 499" in body
        print("  %s 收尾核对：文件里最终是 499" % ("PASS" if ok_file else "FAIL"))
        if not ok_file:
            fails.append("文件")
        print("\n共 %d 项，失败 %d 项" % (len(lines) + 1, len(fails)))
        rc = 0 if not fails else 1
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
    return rc


if __name__ == "__main__":
    sys.exit(main())
