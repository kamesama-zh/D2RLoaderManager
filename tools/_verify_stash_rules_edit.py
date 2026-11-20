# -*- coding: utf-8 -*-
"""规则总表的**写入**验收：改一行页段，只动那一行（2026-11-21）。

为什么必须沙箱：这一页现在真的会写配置。验收不能在真实配置上做 —— 把
`H:\\gamess\\...\\d2rloader\\config` 整份复制到临时目录，改完核对：
  1. 目标行按新值落地（仍是字符串区间形态，插件照旧能读）；
  2. **其它行一字节不变**（行数、其它 `page =` 行、auto 的 JSON 全部原样）;
  3. 「收什么」的标签面板能打开（同一套 chips 编辑器，写盘走同一条 table-cell）。

用法：.venv/Scripts/python.exe tools/_verify_stash_rules_edit.py
"""
import hashlib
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

PORT = 17266
CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break

FILES = ("d2rloader.toml", "d2rl-auto-organize.json",
         "ruffneckk-bulk-currency-deposit.toml", "gold-pet.toml",
         "d2rl-stash-quick-pages.toml")

DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:#12151a}#f{width:1280px;height:900px;border:0}
#out{position:fixed;left:-9999px;top:0}</style></head>
<body><div id="out">RUNNING</div><iframe id="f" src="/player.html"></iframe>
<script>
var R = [];
function ck(n, c, extra) { R.push((c ? "PASS " : "FAIL ") + n + ((c || !extra) ? "" : " | " + extra)); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function D() { return document.getElementById("f").contentDocument; }
function W() { return document.getElementById("f").contentWindow; }
async function waitFor(fn, ms) {
  var t0 = Date.now();
  while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch (e) {} await sleep(150); }
  return false;
}
(async function () {
  try {
    var ok = await waitFor(function () { return W() && W().PD && D(); }, 25000);
    ck("玩家页初始化", ok);
    if (!ok) { document.getElementById("out").textContent = "RESULT||" + R.join("||"); return; }
    var nav = D().querySelector('.pd-nav[data-page="stash"]');
    if (nav) nav.click();
    var got = await waitFor(function () {
      var b = D().getElementById("pd-stash-body");
      return b && b.querySelector('table.pd-table tbody tr');
    }, 25000);
    ck("★ 规则总表渲染出来", got);
    var tbl = D().querySelector('#pd-stash-body table.pd-table');
    var rows = tbl ? tbl.querySelectorAll("tbody tr") : [];
    ck("★ 行数 = auto + bulk 合并（38 条）", rows.length === 38, String(rows.length));
    ck("表格容器带 data-tagsets（标签面板要用）",
       !!tbl && (tbl.dataset.tagsets || "").length > 10);

    // 找 bulk 的第一行（页段 505~506）：它的「收什么」是有 ＋ 的可编辑格子
    var target = null;
    for (var i = 0; i < rows.length; i++) {
      var inputs = rows[i].querySelectorAll(".pd-pagein");
      if (inputs.length === 2 && inputs[0].value === "505" && inputs[1].value === "506") {
        target = rows[i]; break;
      }
    }
    ck("★ 找到 bulk 的 505~506 那一行", !!target);

    // ① 标签面板能打开（同一个 chips 编辑器）
    if (target) {
      var add = target.querySelector(".pd-chip-add");
      ck("该行「收什么」有 ＋ 按钮", !!add);
      // 沙箱里没有插件的物品库（sizes.json/names.json），所以 ＋ 按钮按预期禁用。
      // 「点开面板能不能选到中文标签」放到只读验收工具里验（真实目录、只开不写）。
      ck("沙箱无物品库 → ＋ 按钮按预期禁用（不会误导玩家）",
         !!add && add.disabled === true,
         add ? String(add.disabled) + " / " + (add.title || "") : "");
    }

    // ② 改页段：505~506 → 505~507（仍是区间，保持字符串形态）
    if (target) {
      var ins = target.querySelectorAll(".pd-pagein");
      var end = ins[1];
      end.value = "507";
      end.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(1200);
      var saveTxt = (D().getElementById("pd-save-txt") || {}).textContent || "";
      ck("保存状态不再是失败（" + saveTxt + "）", saveTxt.indexOf("失败") < 0, saveTxt);
    }
  } catch (e) {
    ck("脚本异常", false, String((e && e.stack) || e));
  }
  document.getElementById("out").textContent = "RESULT||" + R.join("||");
})();
</script></body></html>
"""


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


def main():
    if not CHROME:
        print("找不到 Chrome/Edge")
        return 2
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print("端口 %d 被占用" % PORT)
            return 2

    import web.api as api
    real = os.path.join(api.state.game_root() or "", "d2rloader", "config")
    if not os.path.isdir(real):
        print("找不到真实配置目录：", real)
        return 2

    tmp = tempfile.mkdtemp(prefix="rules_ui_")
    game = os.path.join(tmp, "game")
    cfg = os.path.join(game, "d2rloader", "config")
    os.makedirs(cfg)
    for n in FILES:
        src = os.path.join(real, n)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(cfg, n))
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    bulk = os.path.join(cfg, "ruffneckk-bulk-currency-deposit.toml")
    auto = os.path.join(cfg, "d2rl-auto-organize.json")
    auto_md5 = md5(auto)
    before_text = io.open(bulk, encoding="utf-8").read()
    before_lines = before_text.count("\n")

    before = dict(api.state.settings)
    api.state.settings["game_dir"] = game
    api.state.settings["d2r_root"] = ""
    api.state._pm_cache.clear()
    data_before = api.DATA_DIR
    api.DATA_DIR = data

    import uvicorn
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    print("沙箱:", cfg)

    drv = os.path.join(ROOT, "web", "static", "_verify_stash_rules.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(DRIVER)
    rc = 2
    try:
        prof = tempfile.mkdtemp(prefix="rules_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disable-cache", "--disk-cache-size=0",
                            "--virtual-time-budget=60000", "--dump-dom",
                            "http://127.0.0.1:%d/_verify_stash_rules.html" % PORT],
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

        # ---- 文件层核对（沙箱） ----
        after_text = io.open(bulk, encoding="utf-8").read()
        ok_val = 'page = "505-507"' in after_text
        print("  %s ★ 目标行变成 page = \"505-507\"" % ("PASS" if ok_val else "FAIL"))
        if not ok_val:
            fails.append("值")
        ok_lines = after_text.count("\n") == before_lines
        print("  %s ★ 行数不变（没写坏结构）" % ("PASS" if ok_lines else "FAIL"))
        if not ok_lines:
            fails.append("行数")
        others = [x for x in before_text.split("\n") if x.startswith("page = ")]
        others_after = [x for x in after_text.split("\n") if x.startswith("page = ")]
        diff = [x for x in others if x not in others_after]
        ok_other = len(diff) == 1 and diff[0] == 'page = "505-506"'
        print("  %s ★ 只改了这一行（其它 page 行原样）%s"
              % ("PASS" if ok_other else "FAIL", "" if ok_other else str(diff)))
        if not ok_other:
            fails.append("其它行")
        ok_auto = md5(auto) == auto_md5
        print("  %s ★ auto 的 JSON 一个字节没动" % ("PASS" if ok_auto else "FAIL"))
        if not ok_auto:
            fails.append("auto")
        print("\n共 %d 项，失败 %d 项" % (len(lines) + 4, len(fails)))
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
