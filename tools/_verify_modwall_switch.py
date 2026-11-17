# -*- coding: utf-8 -*-
"""在真页面上验「换了主 mod 之后部署状态必须跟着变、部署必须真的写文件」（2026-11-08）。

用户原话：
  「部署从 mod 后更换新的主 mod 部署状态不会更新，依旧处于部署状态，
    导致部署失败后不会再真正的部署文件了。」

旧实现的两个根因（已在 `configview/modwall.py` 修）：
  1. 账本是**全局一份**，换主 mod 后还记着旧主 mod 的「已叠过」→ plan 0 个动作 →
     界面「已经是最新状态」，部署按钮变灰，永远不再写文件；
  2. 顶部栏「模组: X」下拉改的是 `default_mod`（D2RLoader 真正加载的 mod），
     跟模组页的叠加目标 `modwall.main` **各改各的** → 往旧 mod 里叠加，游戏里看不到。

这里在**临时沙箱**里把这两条走一遍（不碰真实游戏目录）：
  ① 沙箱里 MainA 上部署 → 界面「已经是最新状态」，文件真的在 MainA 里
  ② 用顶部栏下拉语义切到 MainB（`Launch.setMod`）→ 叠加目标跟着切、首屏已是 MainB
  ③ 界面不能再说「已经是最新状态」，而是报出「本次将：…」
  ④ 点「部署修改」→ 文件真的写进 MainB（MainA 的内容不受影响）

用法：.venv/Scripts/python.exe tools/_verify_modwall_switch.py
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

PORT = 17262
CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break

DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0}#f{width:1240px;height:820px;border:0}</style></head>
<body><div id="out">RUNNING</div>
<iframe id="f" src="/index.html"></iframe>
<script>
var R = [];
function ck(n, c, extra) { R.push((c ? "PASS " : "FAIL ") + n + ((c || !extra) ? "" : " | " + extra)); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function W() { return document.getElementById("f").contentWindow; }
function D() { return document.getElementById("f").contentDocument; }
async function waitFor(fn, ms) {
  var t0 = Date.now();
  while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch (e) {} await sleep(120); }
  return false;
}
function bar() {
  var el = D().querySelector("#page-mods .mods-actionbar .note-txt");
  return el ? (el.textContent || "").replace(/\s+/g, " ").trim() : "";
}
function mainName() {
  var t = D().querySelector("#page-mods .mod-main-card .mm-title");
  return t ? (t.textContent || "").trim() : "";
}
function hasBtn(label) {
  var bs = D().querySelectorAll("#page-mods .btn");
  for (var i = 0; i < bs.length; i++) {
    if ((bs[i].textContent || "").indexOf(label) >= 0) return true;
  }
  return false;
}
async function gotoMods() {
  var nav = D().getElementById("nav-mods");
  if (nav) nav.click();
  await waitFor(function () { return D().getElementById("page-mods") &&
    D().getElementById("page-mods").querySelector(".mod-main-card"); }, 15000);
  await sleep(900);   // 等 refreshPlan 落地
}
(async function () {
  try {
    var ok = await waitFor(function () { return W() && W().Mods && W().Launch && D(); }, 25000);
    ck("页面初始化（Mods/Launch 就位）", ok);
    if (!ok) { document.getElementById("out").textContent = "RESULT||" + R.join("||"); return; }
    var w = W();
    await gotoMods();

    ck("① 主 mod 卡显示 MainA", mainName().indexOf("MainA") >= 0, mainName());
    ck("① MainA 上已部署 → 状态是「已经是最新状态」",
       bar().indexOf("已经是最新状态") >= 0, bar());

    // ② 顶部栏换默认模组（= 用户点的那个下拉）：叠加目标必须跟着切
    var r = await w.Launch.setMod("MainB");
    await sleep(400);
    await gotoMods();
    ck("② 换默认模组后主 mod 卡变成 MainB", mainName().indexOf("MainB") >= 0, mainName());
    var d = await (await fetch("/api/modwall")).json();
    ck("② 后端叠加目标也是 MainB", d.main === "MainB", String(d.main));
    ck("② 新主 mod 的已叠加数是 0（各用各的账本）",
       (d.files_tracked || 0) === 0, String(d.files_tracked));
    ck("② 旧主 mod 的叠加被如实列出来（other_mains）",
       (d.other_mains || []).some(function (o) { return o.name === "MainA" && o.files > 0; }),
       JSON.stringify(d.other_mains));

    // ③ 界面必须报出要做的事，而不是「已经是最新状态」
    var b3 = bar();
    ck("★ ③ 换主 mod 后界面不再说「已经是最新状态」",
       b3.indexOf("已经是最新状态") < 0, b3);
    ck("★ ③ 界面报出「本次将：…个文件」", b3.indexOf("本次将") >= 0, b3);
    var dep = D().getElementById("btn-mods-deploy");
    ck("③ 部署按钮可用", dep && dep.disabled === false, dep ? String(dep.disabled) : "无按钮");

    // ④ 部署 → 真的写进 MainB
    dep.click();
    var done = await waitFor(function () {
      return bar().indexOf("已经是最新状态") >= 0;
    }, 30000);
    ck("★ ④ 点部署后状态回到「已经是最新状态」", done, bar());
    var d2 = await (await fetch("/api/modwall")).json();
    ck("★ ④ 部署后 MainB 上已有叠加文件", (d2.files_tracked || 0) > 0,
       String(d2.files_tracked));
    ck("④ MainB 上没有缺失文件", (d2.files_missing || 0) === 0,
       String(d2.files_missing));
  } catch (e) {
    ck("脚本异常", false, String((e && e.stack) || e));
  }
  document.getElementById("out").textContent = "RESULT||" + R.join("||");
})();
</script></body></html>
"""


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def build_sandbox(tmp):
    """造 MainA / MainB 两个主 mod + 一个从 mod + 全局 d2rloader.toml。"""
    game = os.path.join(tmp, "game")
    a_root = os.path.join(game, "Mods", "MainA", "MainA.mpq", "data")
    b_root = os.path.join(game, "Mods", "MainB", "data")
    _w(os.path.join(a_root, "global", "excel", "skills.txt"), "ORIG-A")
    _w(os.path.join(b_root, "global", "excel", "skills.txt"), "ORIG-B")
    _w(os.path.join(game, "Mods", "MainA", "MainA.mpq", "modinfo.json"),
       '{"name": "MainA", "version": "1.0.0"}')
    _w(os.path.join(game, "Mods", "MainB", "modinfo.json"),
       '{"name": "MainB", "version": "2.0.0"}')
    fr = os.path.join(tmp, "FromPack", "data")
    _w(os.path.join(fr, "global", "excel", "skills.txt"), "OVERLAY-SKILLS")
    _w(os.path.join(fr, "local", "lng", "strings", "item.json"), "OVERLAY-ITEM")
    _w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
       '[d2rloader]\n# 启动时自动加载的模组\ndefault_mod = "MainA"\n')
    return game, os.path.join(tmp, "FromPack"), a_root, b_root


def main():
    if not CHROME:
        raise SystemExit("找不到 Chrome/Edge")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("端口 %d 已被占用（先关掉正在跑的启动器）" % PORT)

    tmp = tempfile.mkdtemp(prefix="mw_switch_")
    game, from_dir, a_root, b_root = build_sandbox(tmp)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)

    import uvicorn
    import web.api as api
    from configview import modwall

    # 只改运行期指向（settings 是内存对象；本脚本不写用户的真实 settings.json）
    before = dict(api.state.settings)
    api.state.settings["game_dir"] = game
    api.state.settings["d2r_root"] = ""
    api.state._pm_cache.clear()
    data_before = api.DATA_DIR
    api.DATA_DIR = data

    st = modwall.load_state(data)
    modwall.set_main(st, "MainA")
    modwall.add_from(st, from_dir, "叠加包")
    for rec in st["from"]:
        rec["enabled"] = True
    modwall.save_state(data, st)

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    print("服务:", "http://127.0.0.1:%d" % PORT)
    print("沙箱游戏目录:", game)

    drv = os.path.join(ROOT, "web", "static", "_verify_modwall_switch.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(DRIVER)
    rc = 2
    try:
        # 阶段一：先在 MainA 上部署一次（模拟「部署从 mod 后」）
        import urllib.request

        def post(path):
            req = urllib.request.Request(
                "http://127.0.0.1:%d%s" % (PORT, path), data=b"{}",
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))

        rep = post("/api/modwall/deploy")
        print("预先部署到 MainA：", rep.get("counts"), rep.get("ok"))
        a_skills = os.path.join(a_root, "global", "excel", "skills.txt")
        assert os.path.isfile(a_skills) and open(a_skills, encoding="utf-8").read() \
            == "OVERLAY-SKILLS", "前置失败：MainA 没被部署"

        prof = tempfile.mkdtemp(prefix="mwswitch_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disk-cache-size=0", "--virtual-time-budget=180000",
                            "--dump-dom",
                            "http://127.0.0.1:%d/_verify_modwall_switch.html" % PORT],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=240)
        m = re.search(r"RESULT\|\|(.*?)</div>", r.stdout or "", re.S)
        if not m:
            print("没取到结果：", (r.stdout or "")[-1200:])
            return 2
        lines = [x.strip() for x in m.group(1).split("||") if x.strip()]
        for x in lines:
            print("  " + x)
        fails = [x for x in lines if x.startswith("FAIL")]

        # 落地核对：文件真的进了 MainB，MainA 的内容没被动
        b_skills = os.path.join(b_root, "global", "excel", "skills.txt")
        b_item = os.path.join(b_root, "local", "lng", "strings", "item.json")
        ok_b = (os.path.isfile(b_skills)
                and open(b_skills, encoding="utf-8").read() == "OVERLAY-SKILLS"
                and os.path.isfile(b_item))
        print("  %s 落地核对：MainB 里真的有叠加文件" % ("PASS" if ok_b else "FAIL"))
        ok_a = open(a_skills, encoding="utf-8").read() == "OVERLAY-SKILLS"
        print("  %s 落地核对：MainA 的叠加没被牵连" % ("PASS" if ok_a else "FAIL"))
        if not ok_b:
            fails.append("落地核对 B")
        if not ok_a:
            fails.append("落地核对 A")
        print("\n共 %d 项，失败 %d 项" % (len(lines) + 2, len(fails)))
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
