# -*- coding: utf-8 -*-
"""玩家模式「仓库分页与存货 · 体检」卡的实机验收 + 截图（2026-11-21）。

做三件事（**全程只读**，用真实游戏目录，不碰任何配置文件）：
  1. 断言体检卡真的渲染出来：3 组冲突（区间重叠 ×10 / 兜底页压住分类页 ×5 /
     2 条存货链路）、「去改」按钮指向真实配置文件路径；
  2. 断言配置页原来的内容没被挤掉（文件下拉还在、选项视图还在）；
  3. 截图存档 + 前后配置目录 md5 一致（证明只读）。

用法：.venv/Scripts/python.exe tools/_verify_stash_health_ui.py
产出：docs/shots/玩家模式-仓库体检卡-2026-11-21.png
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

PORT = 17264
OUT = os.path.join(ROOT, "docs", "shots", "玩家模式-仓库体检卡-2026-11-21.png")
CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break

DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:#12151a}#f{width:1280px;height:900px;border:0}</style>
</head><body><div id="out" style="position:fixed;left:-9999px;top:0">RUNNING</div><iframe id="f" src="/player.html"></iframe>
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
    var nav = D().querySelector('.pd-nav[data-page="config"]');
    ck("找到「配置」页按钮", !!nav);
    if (nav) nav.click();
    var got = await waitFor(function () {
      var h = D().getElementById("pd-stash-health");
      return h && h.querySelector(".pd-card");
    }, 20000);
    ck("★ 体检卡渲染出来了", got);
    var h = D().getElementById("pd-stash-health");
    var txt = h ? (h.textContent || "").replace(/\s+/g, " ") : "";
    ck("★ 报出区间重叠 ×10", txt.indexOf("×10") >= 0, txt.slice(0, 160));
    ck("★ 报出兜底页压住分类页 ×5", txt.indexOf("×5") >= 0, txt.slice(0, 160));
    ck("★ 报出存货链路同时开着", txt.indexOf("链路") >= 0, txt.slice(0, 160));
    ck("显示共享页数 1000", txt.indexOf("1000") >= 0, txt.slice(0, 120));
    ck("显示黑名单生效条数", txt.indexOf("黑名单生效条数") >= 0);
    var jumps = h ? h.querySelectorAll('.r-side .pd-btn[data-p]') : [];
    ck("★ 每组都有「去改」入口", jumps.length >= 2, String(jumps.length));
    var p0 = jumps.length ? jumps[0].dataset.p : "";
    ck("「去改」指向真实配置文件（.toml/.json 结尾）",
       /\.(toml|json)$/i.test(p0), p0);
    // 明细按钮：默认收起，点开能看到逐条
    var noClick = location.search.indexOf("noshot") >= 0;   // 截图时保留默认折叠态
    var det = noClick ? null : h.querySelector('.r-side .pd-btn[data-g]');
    ck("有「明细」按钮（同类条目被折叠）", !!det);
    if (det) {
      det.click();
      await sleep(300);
      var box = D().getElementById("pd-hs-d-" + det.dataset.g);
      ck("★ 点开「明细」能看到逐条", box && box.style.display !== "none"
         && (box.textContent || "").indexOf("共用第") >= 0);
    }
    // 配置页原有内容不能被挤掉
    ck("原来的「要配置的插件」下拉还在", !!D().getElementById("pd-cfg-pick"));
    ck("原来的选项视图还在", !!D().getElementById("pd-cfg-view"));
  } catch (e) {
    ck("脚本异常", false, String((e && e.stack) || e));
  }
  document.getElementById("out").textContent = "RESULT||" + R.join("||");
})();
</script></body></html>
"""


def md5_cfg(cfg_dir):
    h = hashlib.md5()
    for n in sorted(os.listdir(cfg_dir)):
        p = os.path.join(cfg_dir, n)
        if os.path.isfile(p) and n.endswith((".toml", ".json")):
            h.update(n.encode())
            h.update(open(p, "rb").read())
    return h.hexdigest()


def main():
    if not CHROME:
        print("找不到 Chrome/Edge")
        return 2
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print("端口 %d 被占用" % PORT)
            return 2

    import uvicorn
    import web.api as api
    from configview import stash_overview

    game = api.state.game_root()
    if not game:
        print("没有配置游戏目录，无法验收")
        return 2
    cfg_dir = os.path.join(game, "d2rloader", "config")
    before = md5_cfg(cfg_dir)

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    print("服务: http://127.0.0.1:%d" % PORT, "| 配置目录:", cfg_dir)

    drv = os.path.join(ROOT, "web", "static", "_verify_stash_health.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(DRIVER)
    rc = 2
    try:
        prof = tempfile.mkdtemp(prefix="hs_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disable-cache", "--disk-cache-size=0",
                            "--virtual-time-budget=60000", "--dump-dom",
                            "http://127.0.0.1:%d/_verify_stash_health.html" % PORT],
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

        # 截图（同一个页面，只是不再 dump）
        prof2 = tempfile.mkdtemp(prefix="hs_shot_")
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                        "--no-first-run", "--no-default-browser-check",
                        "--user-data-dir=" + prof2, "--incognito",
                        "--hide-scrollbars", "--window-size=1280,900",
                        "--virtual-time-budget=30000", "--screenshot=" + OUT,
                        "http://127.0.0.1:%d/_verify_stash_health.html?noshot=1" % PORT],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=180)
        print("  截图: %s（%s 字节）" % (OUT, os.path.getsize(OUT)
                                        if os.path.isfile(OUT) else "缺失"))

        after = md5_cfg(cfg_dir)
        ok_ro = before == after
        print("  %s ★ 配置目录 md5 前后一致（体检只读）" % ("PASS" if ok_ro else "FAIL"))
        if not ok_ro:
            fails.append("只读")
        # 再跟模块直接算的结果对一次（页面上的数字要来自真实数据）
        ov = stash_overview.overview(cfg_dir)
        same = ov["counts"].get("auto_overlap") == 10
        print("  %s 后端口径与真实配置一致（auto_overlap=10）" % ("PASS" if same else "FAIL"))
        if not same:
            fails.append("口径")
        print("\n共 %d 项，失败 %d 项" % (len(lines) + 2, len(fails)))
        rc = 0 if not fails else 1
    finally:
        try:
            os.remove(drv)
        except OSError:
            pass
        server.should_exit = True
        time.sleep(0.3)
    return rc


if __name__ == "__main__":
    sys.exit(main())
