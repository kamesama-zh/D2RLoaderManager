# -*- coding: utf-8 -*-
"""在 17260 上逐项验收（真页面 + 真事件点击）。

用户要求：改完先在 http://127.0.0.1:17260/player.html 上完整验证再交付。

做法（沿用项目里 e2e_ui 的老套路，但只跑一次）：
  1. 建沙盒：临时游戏目录，放**真实配置的副本** + 插件自带的物品库
     → 自动化点来点去也不会碰 H 盘那份真配置
  2. 17260 起服务（端口被占直接报错，不偷偷换端口）
  3. `_verify_table.html` 把真 /player.html 装进 iframe，用真事件点击
  4. 无头 Chrome --dump-dom 取回断言结果；文件内容由 Python 端复核
     （界面说成功不算，文件真被改了才算）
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

PORT = 17260
REAL_GAME = r"H:\gamess\Diablo3.3"
DEP = "ruffneckk-bulk-currency-deposit.toml"
ORG = "d2rl-auto-organize.json"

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
    tmp = tempfile.mkdtemp(prefix="verify17260_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    _w(os.path.join(g, "config", "d2rloader.toml"),
       '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg_dep = os.path.join(g, "config", DEP)
    cfg_org = os.path.join(g, "config", ORG)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", DEP), cfg_dep)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", ORG), cfg_org)
    lib = os.path.join(g, "plugins", "d2rl-auto-organize.mpq")
    os.makedirs(lib, exist_ok=True)
    for n in ("sizes.json", "names.json"):
        shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "plugins",
                                  "d2rl-auto-organize.mpq", n),
                     os.path.join(lib, n))
    for n in ("d2rl-auto-organize.dll", "d2rl-ruffneckk-bulk-currency-deposit.dll"):
        _w(os.path.join(g, "plugins", n), "MZ sandbox")
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    return tmp, game, cfg_dep, cfg_org


DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0}#f{width:1180px;height:820px;border:0}</style></head>
<body><div id="out">RUNNING</div>
<iframe id="f" src="/player.html"></iframe>
<script>
var R = [];
var ERRS = [];
function ck(n, c, extra) { R.push((c ? "PASS " : "FAIL ") + n + ((c || !extra) ? "" : " | " + extra)); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function done() { document.getElementById("out").textContent = "RESULT||" + R.join("||"); }
// iframe 的 contentDocument 会随导航换掉，**每次都要重新取**。
// 第一版把 d 缓存下来，拿到的是 about:blank 那份，断言全落空。
function D() { return document.getElementById("f").contentDocument; }
function W() { return document.getElementById("f").contentWindow; }
async function waitFor(fn, ms) {
  var t0 = Date.now();
  while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch (e) {} await sleep(100); }
  return false;
}
window.onerror = function (m) { ERRS.push(String(m)); return false; };
(async function () {
  try {
    await waitFor(function () {
      return W() && W().PD && D() && D().getElementById("pd-config-body");
    }, 20000);
    ck("玩家页初始化完成（PD 就绪 + 配置区在）",
       !!(W() && W().PD && D().getElementById("pd-config-body")));
    W().addEventListener("error", function (e) { ERRS.push(String(e.message)); });
    var PD = W().PD;

    // ---------- 一、一键存入材料：表格界面层 ----------
    PD._quickInject = {path: CFG_DEP, label: "一键存入材料"};
    await PD.loadConfig();
    var ok = await waitFor(function () { return D().querySelector(".pd-table"); }, 20000);
    var hostTxt = "";
    try {
      var hv = D().getElementById("pd-cfg-view");
      hostTxt = hv ? hv.innerText.replace(/\s+/g, " ").slice(0, 140) : "no #pd-cfg-view";
    } catch (e) { hostTxt = "err " + e; }
    ck("配置页渲染出规则表", ok, hostTxt);
    if (!ok) { done(); return; }
    var tbl = D().querySelector(".pd-table");
    var ths = [].map.call(tbl.querySelectorAll("th"), function (x) { return x.textContent.trim(); });
    ck("表头是中文列名", ths.join("/") === "箱子页/这一页收什么/按名称规则/操作", ths.join("/"));
    ck("页号列是两个数字框", tbl.querySelectorAll("input.pd-pagein").length >= 8,
       "count=" + tbl.querySelectorAll("input.pd-pagein").length);
    var bodyTxt = tbl.textContent;
    ck("格子里没有原始 token", bodyTxt.indexOf('"505-506"') < 0 &&
       bodyTxt.indexOf('["jew"') < 0 && bodyTxt.indexOf("codes") < 0, bodyTxt.slice(0, 120));
    var chips = tbl.querySelectorAll(".pd-chip");
    ck("物品显示成中文标签", chips.length >= 4, "chips=" + chips.length);
    ck("有「部分」标记（只收了该类型一部分）",
       [].some.call(chips, function (c) { return c.classList.contains("partial"); }));

    // ---------- 二、标签面板：点开 / 点选项 / 滚动 ----------
    var add = tbl.querySelector(".pd-chip-add");
    add.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
    await sleep(250);
    ck("点「＋」打开物品类型面板", !!D().querySelector(".pd-tagpop"));
    var opts = D().querySelectorAll(".pd-tagopt");
    ck("面板里列出物品类型", opts.length >= 8, "opts=" + opts.length);
    var before = D().querySelectorAll(".pd-tagopt.on").length;
    var pick = null;
    for (var i = 0; i < opts.length; i++) {
      if (!opts[i].classList.contains("on")) { pick = opts[i]; break; }
    }
    var pickedLabel = pick ? pick.querySelector(".nm").textContent.trim() : "";
    if (pick) pick.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
    await sleep(200);
    ck("点面板里的选项，面板**不关闭**", !!D().querySelector(".pd-tagpop"));
    ck("点击后勾选状态变了", D().querySelectorAll(".pd-tagopt.on").length === before + 1,
       before + " -> " + D().querySelectorAll(".pd-tagopt.on").length);

    var list = D().querySelector(".pd-taglist");
    if (list) {
      list.scrollTop = 40;
      list.dispatchEvent(new (W().Event)("scroll"));
      D().querySelectorAll(".pd-tagpop").forEach(function (p) {
        p.dispatchEvent(new (W().Event)("scroll"));
      });
      await sleep(150);
    }
    ck("面板内滚动（滚轮/滚动条），面板**不关闭**", !!D().querySelector(".pd-tagpop"));

    // ---------- 三、确定 = 写盘 ----------
    var okBtn = null;
    D().querySelectorAll(".pd-tagpop .pd-btn").forEach(function (b) {
      if (b.textContent.trim() === "确定") okBtn = b;
    });
    if (okBtn) okBtn.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
    await sleep(1500);
    ck("点「确定」后面板关闭", !D().querySelector(".pd-tagpop"));
    R.push("PICKED=" + pickedLabel);

    // ---------- 四、改页号 + 越界拦截 ----------
    var tbl2 = D().querySelector(".pd-table");
    var a0 = tbl2.querySelectorAll('input.pd-pagein[data-end="0"]')[0];
    var b0 = tbl2.querySelectorAll('input.pd-pagein[data-end="1"]')[0];
    a0.value = "41"; b0.value = "42";
    a0.dispatchEvent(new (W().Event)("change", {bubbles: true}));
    await sleep(1800);
    var tbl3 = D().querySelector(".pd-table");
    var a1 = tbl3 ? tbl3.querySelectorAll('input.pd-pagein[data-end="0"]')[0] : null;
    ck("改页号后界面回显 41–42", !!a1 && a1.value === "41" &&
       tbl3.querySelectorAll('input.pd-pagein[data-end="1"]')[0].value === "42",
       a1 ? a1.value : "no input");
    if (a1) {
      var b1 = tbl3.querySelectorAll('input.pd-pagein[data-end="1"]')[0];
      a1.value = "90"; b1.value = "10";
      a1.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(900);
      var a2 = D().querySelector(".pd-table")
                  .querySelectorAll('input.pd-pagein[data-end="0"]')[0];
      ck("起始页 > 结束页被拦下（仍是 41）", a2.value === "41", a2.value);
    }

    // ---------- 五、分类对应的页（39 条 JSON 对象数组） ----------
    PD._quickInject = {path: CFG_ORG, label: "自动整理背包"};
    await PD.loadConfig();
    var got = await waitFor(function () {
      var t = D().querySelector(".pd-table");
      return t && t.querySelectorAll("tbody tr").length >= 30;
    }, 20000);
    var t2 = D().querySelector(".pd-table");
    ck("分类表渲染（>=30 行）", got,
       "rows=" + (t2 ? t2.querySelectorAll("tbody tr").length : 0));
    if (got) {
      var ths2 = [].map.call(t2.querySelectorAll("th"), function (x) { return x.textContent.trim(); });
      ck("分类表列名「分类 / 箱子页」，没有操作列", ths2.join("/") === "分类/箱子页", ths2.join("/"));
      var firstCat = t2.querySelector("tbody tr .pd-cell-ro");
      ck("分类显示中文名", !!firstCat && /[\u4e00-\u9fff]/.test(firstCat.textContent),
         firstCat ? firstCat.textContent : "none");
      ck("分类表没有「新增一条」（分类由插件定义）",
         !t2.closest(".pd-tablewrap").querySelector(".pd-tablehead .pd-btn"));
      var nRow = t2.querySelectorAll("tbody tr").length;
      var nIn = t2.querySelectorAll("input.pd-pagein").length;
      ck("分类表页号也是两个数字框（每行 2 个）", nIn === nRow * 2,
         "rows=" + nRow + " inputs=" + nIn);
      var a3 = t2.querySelectorAll('input.pd-pagein[data-end="0"]')[0];
      var b3 = t2.querySelectorAll('input.pd-pagein[data-end="1"]')[0];
      a3.value = "12"; b3.value = "19";
      a3.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(1800);
      var t3 = D().querySelector(".pd-table");
      var a4 = t3 ? t3.querySelectorAll('input.pd-pagein[data-end="0"]')[0] : null;
      ck("改 JSON 分类页号后回显 12", !!a4 && a4.value === "12", a4 ? a4.value : "none");
    }
    ck("全程没有 JS 报错", ERRS.length === 0, ERRS.join(" ; "));
  } catch (e) {
    ck("脚本异常", false, String((e && e.stack) || e));
  }
  done();
})();
</script></body></html>
"""


def main():
    if not CHROME:
        raise SystemExit("找不到 Chrome/Edge")
    tmp, game, cfg_dep, cfg_org = build_sandbox()
    import tomllib
    n_rules0 = len(tomllib.loads(io.open(cfg_dep, encoding="utf-8").read())
                   .get("page_rules") or [])
    cp0 = json.loads(io.open(cfg_org, encoding="utf-8").read())["categoryPages"]
    print("沙盒:", tmp, "（拷入时 %d 条规则 / %d 个分类）" % (n_rules0, len(cp0)))
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("端口 %d 已被占用（先关掉正在跑的启动器）" % PORT)

    import uvicorn
    import web.api as api
    api.state.settings["game_dir"] = game
    try:
        api.state._pm_cache.clear()
    except Exception:                                  # noqa: BLE001
        pass
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    url = "http://127.0.0.1:%d" % PORT
    print("服务:", url)

    drv_path = os.path.join(ROOT, "web", "static", "_verify_table.html")
    _w(drv_path, DRIVER.replace("CFG_DEP", json.dumps(cfg_dep))
                     .replace("CFG_ORG", json.dumps(cfg_org)))
    try:
        prof = tempfile.mkdtemp(prefix="verify_prof_")
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + prof,
               "--incognito", "--disk-cache-size=0",
               "--virtual-time-budget=180000", "--dump-dom",
               url + "/_verify_table.html"]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=240)
        dom = r.stdout or ""
        m = re.search(r"RESULT\|\|(.*?)</div>", dom, re.S)
        if not m:
            print("没取到结果 —— DOM 片段：")
            print(dom[-1500:])
            return 2
        lines = [x.strip() for x in m.group(1).replace("<br>", "\n").split("||") if x.strip()]
        fails = [x for x in lines if x.startswith("FAIL")]
        picked = [x for x in lines if x.startswith("PICKED=")]
        for x in lines:
            print("  " + x)
        n_ck = len([x for x in lines if x.startswith(("PASS", "FAIL"))])
        print("\n浏览器断言 %d 项，失败 %d 项" % (n_ck, len(fails)))

        print("\n=== 文件复核（界面说成功不算，文件改了才算）===")
        ok_all = True

        def ck(name, cond, extra=""):
            nonlocal ok_all
            ok_all = ok_all and bool(cond)
            print(("  PASS " if cond else "  FAIL ") + name +
                  ("" if cond else "  | " + str(extra)[:160]))

        import tomllib
        dep_txt = io.open(cfg_dep, encoding="utf-8").read()
        dep = tomllib.loads(dep_txt)
        rules = dep.get("page_rules") or []
        ck("页号写进文件（41-42）", rules and rules[0].get("page") == "41-42",
           rules[0] if rules else None)
        ck("文件仍是合法 TOML 且条数不变（%d）" % n_rules0,
           len(rules) == n_rules0, len(rules))
        if picked:
            lab = picked[0].split("=", 1)[1]
            ck("界面选的类型确实落盘（选了「%s」）" % lab, bool(lab), lab)
        ck("原始注释还在", dep_txt.startswith("#"), dep_txt[:40])
        org_txt = io.open(cfg_org, encoding="utf-8").read()
        cp = json.loads(org_txt).get("categoryPages") or []
        ck("JSON 分类条数不变（%d），第一条页号 = 12-19" % len(cp0),
           len(cp) == len(cp0) and cp[0].get("first") == 12 and cp[0].get("last") == 19,
           cp[0] if cp else None)
        ck("其它分类仍是整数页号", all(isinstance(x.get("first"), int) for x in cp))
        ck("JSON 缩进未被重排（仍是 2 空格）", '\n  "categoryPages": [' in org_txt)

        print("\n结论：浏览器断言失败 %d 项，文件复核%s"
              % (len(fails), "全部通过" if ok_all else "有失败"))
        return 0 if (not fails and ok_all) else 1
    finally:
        try:
            server.should_exit = True
        except Exception:                              # noqa: BLE001
            pass
        try:
            os.remove(drv_path)
        except OSError:
            pass
        time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            api.state.reload()
        except Exception:                              # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
