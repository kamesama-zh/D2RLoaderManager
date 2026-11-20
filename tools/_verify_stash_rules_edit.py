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
function autoChips() { return D().querySelectorAll('#pd-stash-body .pd-chip .pd-chip-x[data-i]').length; }
function rowByPages(a, b) {
  var rows = D().querySelectorAll('#pd-stash-body table.pd-table tbody tr');
  for (var i = 0; i < rows.length; i++) {
    var ins = rows[i].querySelectorAll(".pd-pagein");
    if (ins.length === 2 && ins[0].value === String(a) && ins[1].value === String(b)) return rows[i];
  }
  return null;
}
(async function () {
  try {
    var ok = await waitFor(function () { return W() && W().PD && D(); }, 25000);
    ck("玩家页初始化", ok);
    if (!ok) { document.getElementById("out").textContent = "RESULT||" + R.join("||"); return; }
    W().confirm = function () { return true; };     // 删除要确认，headless 下直接放行
    // 沙箱里游戏可能真在跑（用户在玩），前端 guardWrite() 会拦住所有写入 ——
    // 那是**正确行为**；验收写盘时把忙碌状态放行，只影响这一个验收进程。
    W().PD.busy = function () { return false; };
    W().PD.env = {game_running: false, loader_running: false};
    var nav = D().querySelector('.pd-nav[data-page="stash"]');
    if (nav) nav.click();
    var got = await waitFor(function () {
      return D().querySelector('#pd-stash-body table.pd-table tbody tr');
    }, 25000);
    ck("★ 规则矩阵渲染出来", got);
    var tbl = D().querySelector('#pd-stash-body table.pd-table');
    var rows = tbl ? tbl.querySelectorAll("tbody tr") : [];
    ck("★ 页段行数（auto 33 + bulk 5 去重后 38）", rows.length === 38, String(rows.length));
    ck("表头是三列（页段 / 自动整理 / 一键存入）",
       !!tbl && /自动整理/.test(tbl.querySelector("thead").textContent) &&
       /一键存入/.test(tbl.querySelector("thead").textContent));
    ck("表格容器带 data-tagsets（bulk 标签面板要用）",
       !!tbl && (tbl.dataset.tagsets || "").length > 10);

    // ① bulk 那行的 ＋ ：沙箱没有物品库 → 按预期禁用；auto 的 ＋ 是可用的
    var r505 = rowByPages(505, 506);
    ck("找到 bulk 的 505~506 那一行", !!r505);
    if (r505) {
      var bulkAdd = r505.querySelector('.pd-chip-add[data-tagset]');
      var autoAdd = r505.querySelector('.pd-chip-add[onclick*="openCatPick"]');
      ck("★ 同一行里两列各有自己的 ＋", !!bulkAdd && !!autoAdd);
      ck("沙箱无物品库 → bulk 的 ＋ 按预期禁用", !!bulkAdd && bulkAdd.disabled === true,
         bulkAdd ? String(bulkAdd.disabled) : "");
      ck("auto 的 ＋ 可用（不需要物品库，只要分类词典）",
         !!autoAdd && autoAdd.disabled !== true);
    }

    // ② auto 加一个分类 → 删掉。
    //    必须挑一个**当前没有 auto 规则**的页段（505~506 只有 bulk），
    //    否则会撞上"这个分类已经在这一页了"的重复拒绝 —— 那是正确行为，不是 bug。
    var n0 = autoChips();
    ck("初始 auto 分类 chip = 33", n0 === 33, String(n0));
    var segRow = rowByPages(505, 506);
    ck("找到只有一个插件的页段（505~506 只有一键存入）", !!segRow);
    var addAuto = segRow ? segRow.querySelector('.pd-chip-add[onclick*="openCatPick"]') : null;
    ck("该行的自动整理列有「＋ 添加分类」", !!addAuto);
    if (addAuto) {
      addAuto.click();
      var opened = await waitFor(function () { return D().getElementById("pd-catpop"); }, 8000);
      var pop = D().getElementById("pd-catpop");
      ck("★ 点开分类词典", opened && !!pop);
      var opts = pop ? pop.querySelectorAll(".pd-tagopt") : [];
      ck("词典是全量分类（>50 条）", opts.length > 50, String(opts.length));
      if (opts.length) {
        var pick = opts[0];
        var label = (pick.querySelector(".nm") || {}).textContent || "";
        ck("PD.pickCat 函数存在", typeof W().PD.pickCat === "function");
        var errLog = [];
        try { await W().PD.pickCat(pick); } catch (e2) { errLog.push(String(e2)); }
        ck("pickCat 没有抛异常", errLog.length === 0, errLog.join(" | "));
        var grew = await waitFor(function () { return autoChips() === n0 + 1; }, 15000);
        ck("★ 加一个分类后 chip 33 → 34", grew, String(autoChips()));
        // 在**同一个页段**里找到刚加的那个 chip 再删
        var row2 = rowByPages(505, 506);
        var victim = null;
        if (row2) {
          var xs = row2.querySelectorAll('.pd-chip-x[data-i]');
          for (var m = 0; m < xs.length; m++) {
            if ((xs[m].parentNode.textContent || "").indexOf(label) >= 0) victim = xs[m];
          }
        }
        ck("在 505~506 行里找到刚加的 chip", !!victim);
        if (victim) {
          victim.click();
          var shrank = await waitFor(function () { return autoChips() === n0; }, 15000);
          ck("★ 删掉后回到 33", shrank, String(autoChips()));
        }
      }
    }

    // ③ 页级黑名单：加 50 → 删掉（同样每步重新取元素）
    var exOk = await waitFor(function () { return D().getElementById("pd-excl-in"); }, 8000);
    ck("页级黑名单输入框存在", exOk);
    if (exOk) {
      var inp1 = D().getElementById("pd-excl-in");
      inp1.value = "50";
      var btn1 = inp1.parentNode.querySelector(".pd-btn");
      ck("黑名单有「添加」按钮", !!btn1);
      // 直接调函数（点按钮在 headless 下偶尔受浮层/滚动影响），走的是同一条代码路径
      await W().PD.addExcluded();

      var added = await waitFor(function () {
        return D().querySelector('.pd-chip-x[data-p="50"]');
      }, 15000);
      ck("★ 加第 50 页进黑名单", added);
      if (added) {
        D().querySelector('.pd-chip-x[data-p="50"]').click();
        var removed = await waitFor(function () {
          return !D().querySelector('.pd-chip-x[data-p="50"]');
        }, 15000);
        ck("★ 移除后 chip 消失", removed);
      }
    }

    // ④ 改页段：505~506 → 505~507（仍是区间，保持字符串形态）
    var okRow = await waitFor(function () { return rowByPages(505, 506); }, 8000);
    ck("改页段前那一行还在", okRow);
    if (okRow) {
      var rr = rowByPages(505, 506);
      var ins = rr.querySelectorAll(".pd-pagein");
      ins[1].value = "507";
      ins[1].dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(1500);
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
    # 验收要验"写盘"，而真实游戏可能正开着（守卫会 409，这是正确行为）。
    # 这里只对本次验收进程放行守卫 —— 不改变产品行为，也不碰用户正在跑的那份配置。
    api._game_on = lambda: False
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
        import json as _json
        auto_doc = _json.loads(io.open(auto, encoding="utf-8").read())
        ok_cnt = len(auto_doc.get("categoryPages") or []) == 33
        print("  %s ★ auto 分类回到 33 条（加一条再删一条）" % ("PASS" if ok_cnt else "FAIL"))
        if not ok_cnt:
            fails.append("分类数")
        ok_excl = "excludedPages" not in auto_doc
        print("  %s ★ 页级黑名单删干净（键不残留）" % ("PASS" if ok_excl else "FAIL"))
        if not ok_excl:
            fails.append("excluded")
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
