# -*- coding: utf-8 -*-
"""空标签格验收：在 17260 上跑真页面 + 真事件。

用户要求（2026-11-01）：自动存货插件的「这一页收什么 / 按名称规则」两列，
**初始空状态**也要显示「添加标签」按钮，并且和已有标签时行为一致。

验的是：
  1. 空格子里有「＋ 添加标签」按钮（不是只有一个「—」）
  2. 已有标签的格子里是紧凑的「＋」（两种状态都在，不是二选一）
  3. 点空格子的按钮 → 面板照常打开 → 勾一个 → 确定 → 真写进文件
     （文件里补出 codes / patterns 这一行，条数不变，别处一字不动）
  4. 写完之后这一格变成 chips，按钮回到紧凑形态
  5. 空格子 + 一个都没勾 → 不写盘（别塞一行 codes = []）
  6. 全程无 JS 报错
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

PORT = 17260
REAL_GAME = r"H:\gamess\Diablo3.3"
CFG_NAME = "ruffneckk-bulk-currency-deposit.toml"
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-空标签格.png"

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
    tmp = tempfile.mkdtemp(prefix="verifytags_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    _w(os.path.join(g, "config", "d2rloader.toml"),
       '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", CFG_NAME)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", CFG_NAME), cfg)
    # 标签库来自「自动整理背包」插件自带的物品数据
    lib = os.path.join(g, "plugins", "d2rl-auto-organize.mpq")
    os.makedirs(lib, exist_ok=True)
    for n in ("sizes.json", "names.json"):
        shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "plugins",
                                  "d2rl-auto-organize.mpq", n),
                     os.path.join(lib, n))
    _w(os.path.join(g, "plugins", "d2rl-auto-organize.dll"), "MZ sandbox")
    _w(os.path.join(g, "plugins", "d2rl-ruffneckk-bulk-currency-deposit.dll"),
       "MZ sandbox")
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    src_no = os.path.join(r"H:\gamess\Diablo3.3\D2RLoader管理器",
                          "name_overrides.json")
    if os.path.isfile(src_no):
        shutil.copy2(src_no, os.path.join(data, "name_overrides.json"))
    return tmp, game, cfg, data


DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:#0D1117}
#f{width:1000px;height:1500px;border:0;display:block}
#out{position:absolute;left:-9999px}</style></head>
<body><div id="out">RUNNING</div>
<iframe id="f" src="/player.html"></iframe>
<script>
var R = [], ERRS = [];
var CFG = "__CFG__";
function ck(n, c, extra) { R.push((c ? "PASS " : "FAIL ") + n + ((c || !extra) ? "" : " | " + extra)); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function done() { document.getElementById("out").textContent = "RESULT||" + R.join("||"); }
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
    }, 25000);
    W().addEventListener("error", function (e) { ERRS.push(String(e.message)); });
    var PD = W().PD;

    PD._quickInject = {path: CFG, label: "一键存入材料"};
    await PD.loadConfig();
    var ok = await waitFor(function () { return D().querySelector(".pd-table"); }, 25000);
    ck("配置页渲染出规则表", ok);
    if (!ok) { done(); return; }
    await sleep(300);
    var tbl = D().querySelector(".pd-table");

    // ---------- 一、空列也有「添加标签」按钮 ----------
    var emptyBtns = [].slice.call(tbl.querySelectorAll(".pd-chip-add.empty"));
    ck("空标签格里出现了「添加标签」按钮", emptyBtns.length >= 4,
       "empty=" + emptyBtns.length);
    ck("空态按钮文案是「＋ 添加标签」",
       emptyBtns.length > 0 && emptyBtns[0].textContent.trim() === "＋ 添加标签",
       emptyBtns.length ? emptyBtns[0].textContent : "none");
    ck("空态按钮带说明（不是光秃秃一个加号）",
       emptyBtns.length > 0 && (emptyBtns[0].title || "").length > 4,
       emptyBtns.length ? emptyBtns[0].title : "none");
    var fullBtns = [].slice.call(tbl.querySelectorAll(".pd-chip-add"))
      .filter(function (b) { return !b.classList.contains("empty"); });
    ck("已有标签的格子仍是紧凑「＋」", fullBtns.length >= 4 &&
       fullBtns.every(function (b) { return b.textContent.trim() === "＋"; }),
       "full=" + fullBtns.length + " first=" +
       (fullBtns.length ? fullBtns[0].textContent : "none"));
    // 每一行、两个标签列都该有按钮：5 行 × 2 列 = 10
    ck("每一行的两列都有按钮（空的和不空的加起来 10 个）",
       tbl.querySelectorAll(".pd-chip-add").length === 10,
       "total=" + tbl.querySelectorAll(".pd-chip-add").length);
    ck("空列不再只剩一个「—」",
       tbl.querySelectorAll(".pd-cell-na").length === 0,
       "na=" + tbl.querySelectorAll(".pd-cell-na").length);

    // ---------- 二、给空格子加标签（真点击）----------
    // 挑「按名称规则」列的空格子：pattern kind 的按钮
    var target = null;
    for (var i = 0; i < emptyBtns.length; i++) {
      if (emptyBtns[i].dataset.kind === "pattern") { target = emptyBtns[i]; break; }
    }
    ck("找到「按名称规则」列的空格子", !!target,
       target ? (target.dataset.row + "/" + target.dataset.column) : "none");
    var rowIdx = target ? target.dataset.row : "";
    if (target) {
      target.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
      await sleep(300);
      var pop = D().querySelector(".pd-tagpop");
      ck("点空态按钮 → 面板照常打开", !!pop);
      var opts = pop ? pop.querySelectorAll(".pd-tagopt") : [];
      ck("面板里列出规则可选", opts.length >= 1, "opts=" + opts.length);
      if (opts.length) {
        opts[0].dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
        await sleep(150);
        ck("点选项后面板不关闭", !!D().querySelector(".pd-tagpop"));
        var pickLabel = opts[0].querySelector(".nm").textContent.trim();
        R.push("PICKED=" + pickLabel);
        var okBtn = null;
        D().querySelectorAll(".pd-tagpop .pd-btn").forEach(function (b) {
          if (b.textContent.trim() === "确定") okBtn = b;
        });
        if (okBtn) okBtn.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
        await sleep(2200);
        var tbl2 = D().querySelector(".pd-table");
        var rowCells = tbl2 ? tbl2.querySelectorAll("tbody tr")[Number(rowIdx)] : null;
        var chips = rowCells ? rowCells.querySelectorAll(".pd-chip") : [];
        ck("写完之后这一格出现中文标签", chips.length >= 1, "chips=" + chips.length);
        var stillEmpty = rowCells ?
          rowCells.querySelectorAll(".pd-chip-add.empty").length : 9;
        ck("写完之后按钮回到紧凑形态（不再是空态）", stillEmpty === 0,
           "empty=" + stillEmpty);
      }
    }

    // ---------- 三、空格子 + 一个都不勾 → 不写盘 ----------
    var tbl3 = D().querySelector(".pd-table");
    var empty2 = tbl3 ? tbl3.querySelector(".pd-chip-add.empty") : null;
    ck("还有空标签格可用于「空选」验证", !!empty2,
       empty2 ? (empty2.dataset.row + "/" + empty2.dataset.column) : "none");
    if (empty2) {
      empty2.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
      await sleep(250);
      var okBtn2 = null;
      D().querySelectorAll(".pd-tagpop .pd-btn").forEach(function (b) {
        if (b.textContent.trim() === "确定") okBtn2 = b;
      });
      if (okBtn2) okBtn2.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
      await sleep(1200);
      ck("空选「确定」后面板关闭", !D().querySelector(".pd-tagpop"));
    }

    ck("全程没有 JS 报错", ERRS.length === 0, ERRS.join(" ; "));

    // ---------- 四、切到「配置」页并停在表格上（截图用）----------
    var nav = D().querySelector('.pd-nav[data-page="config"]');
    if (nav) { nav.click(); await sleep(1200); }
    var pick = D().getElementById("pd-cfg-pick");
    var idx = -1;
    if (pick) {
      for (var i2 = 0; i2 < pick.options.length; i2++) {
        var tx = pick.options[i2].textContent;
        if (tx.indexOf("一键存入") >= 0 || tx.indexOf("bulk-currency") >= 0) idx = i2;
      }
    }
    if (pick && idx >= 0) {
      pick.value = String(idx);
      pick.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(2500);
    }
    ck("切到「配置」页并选中一键存入材料", !!pick && idx >= 0,
       pick ? (idx + "/" + pick.options.length) : "no picker");
    // 滚到规则表（截图要看的就是那两列）
    var cbox = D().querySelector(".pd-content");
    var tb2 = D().querySelector(".pd-table");
    if (cbox && tb2) {
      // 用 scrollIntoView 让浏览器自己算嵌套滚动，再往上让 150px 露出表头
      tb2.scrollIntoView(true);
      await sleep(200);
      cbox.scrollTop = cbox.scrollTop - 150;
      await sleep(400);
    }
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
    tmp, game, cfg, data = build_sandbox()
    print("沙盒:", tmp)
    before = io.open(cfg, encoding="utf-8").read()
    import tomllib
    n0 = len(tomllib.loads(before).get("page_rules") or [])

    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("端口 %d 已被占用（先关掉正在跑的启动器）" % PORT)

    import uvicorn
    import web.api as api
    _real_data = api.DATA_DIR
    api.DATA_DIR = data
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

    drv = os.path.join(ROOT, "web", "static", "_verify_tags.html")
    _w(drv, DRIVER.replace("__CFG__", cfg.replace("\\", "/")))
    try:
        prof = tempfile.mkdtemp(prefix="verifytags_prof_")
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + prof,
               "--incognito", "--disk-cache-size=0", "--hide-scrollbars",
               # 截图必须给窗口尺寸：不给的话无头浏览器默认 800x600，
               # 1000px 宽的 iframe 会被横向裁掉（第一版截出来就是这样）
               "--window-size=1000,1500",
               "--virtual-time-budget=150000", "--dump-dom",
               url + "/_verify_tags.html"]
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=240)
        m = re.search(r"RESULT\|\|(.*?)</div>", r.stdout or "", re.S)
        if not m:
            print("没取到结果 —— DOM 片段：")
            print((r.stdout or "")[-1500:])
            return 2
        lines = [x.strip() for x in m.group(1).replace("<br>", "\n").split("||") if x.strip()]
        fails = [x for x in lines if x.startswith("FAIL")]
        for x in lines:
            print("  " + x)
        n_ck = len([x for x in lines if x.startswith(("PASS", "FAIL"))])
        print("\n浏览器断言 %d 项，失败 %d 项" % (n_ck, len(fails)))

        print("\n=== 文件复核 ===")
        ok_all = True

        def ck(name, cond, extra=""):
            nonlocal ok_all
            ok_all = ok_all and bool(cond)
            print(("  PASS " if cond else "  FAIL ") + name +
                  ("" if cond else "  | " + str(extra)[:200]))

        after = io.open(cfg, encoding="utf-8").read()
        d = tomllib.loads(after)
        picked = [x for x in lines if x.startswith("PICKED=")]
        ck("补出了 patterns 这一行（写进文件了）",
           any("patterns = [" in l for l in after.splitlines()) and
           any(r.get("patterns") for r in d["page_rules"]),
           [r for r in d["page_rules"] if r.get("patterns")])
        ck("规则条数没变（%d）" % n0, len(d["page_rules"]) == n0, len(d["page_rules"]))
        ck("只多了一行（没重排、没丢注释）",
           len(after.splitlines()) == len(before.splitlines()) + 1,
           "%d -> %d" % (len(before.splitlines()), len(after.splitlines())))
        ck("文件开头的注释还在", after.startswith("#"), after[:40])
        ck("没有为了「补一行」写出空的 codes = []",
           all(l.strip() not in ("codes = []", "patterns = []")
               for l in after.splitlines()),
           [l for l in after.splitlines()
            if l.strip() in ("codes = []", "patterns = []")])

        try:
            cmd2 = ["--screenshot=" + SHOT if x == "--dump-dom" else x for x in cmd]
            cmd2[-1] = url + "/_verify_tags.html"
            subprocess.run(cmd2, capture_output=True, timeout=180)
            print("\n截图:", SHOT, os.path.getsize(SHOT) if os.path.isfile(SHOT) else "失败")
        except Exception as e:                         # noqa: BLE001
            print("截图失败:", e)

        print("\n结论：浏览器断言失败 %d 项，文件复核%s"
              % (len(fails), "全部通过" if ok_all else "有失败"))
        return 0 if (not fails and ok_all) else 1
    finally:
        try:
            server.should_exit = True
        except Exception:                              # noqa: BLE001
            pass
        try:
            os.remove(drv)
        except OSError:
            pass
        try:
            api.DATA_DIR = _real_data
        except Exception:                              # noqa: BLE001
            pass
        time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            api.state.reload()
        except Exception:                              # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
