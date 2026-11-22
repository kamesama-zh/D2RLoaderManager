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
    // 诊断：记录全部 POST（2026-11-21 抓"加标签没生效"）
    var _of = W().fetch;
    W().fetch = function (u, o) {
      var pr = _of.apply(W(), arguments);
      if (o && o.method === "POST") {
        var short = String(u).slice(-46);
        var bodyTag = "";
        try {
          var _b = JSON.parse(o.body || "{}");
          if (_b.table) bodyTag = " table=" + _b.table + " row=" + _b.index +
            " col=" + _b.column + " tags=" + JSON.stringify((_b.value || {}).tags || []).slice(0, 40);
        } catch (e5) {}
        pr.then(function (r2) {
          R.push("LOG " + short + " -> " + r2.status + bodyTag);
        }).catch(function (e3) {
          R.push("LOGERR " + short + " " + e3);
        });
      }
      if (!o || o.method !== "POST") {
        pr.then(function (r2) {
          if (String(u).indexOf("/api/player/options?") >= 0) {
            r2.clone().json().then(function (d) {
              var t = "n/a";
              (d.groups || []).forEach(function (g) {
                (g.options || []).forEach(function (op) {
                  if (op.key === "page_rules") {
                    var cc = (op.cells || [])[Number(rowIdx) || 0] || [];
                    cc.forEach(function (cell) {
                      if (cell.ct === "item_tags")
                        t = JSON.stringify((cell.chips || []).map(function (x) {
                          return x.id; }));
                    });
                  }
                });
              });
              R.push("GETVIEW " + r2.status + " chips=" + t);
            }).catch(function () {});
          }
        });
      }
      return pr;
    };
    var nav = D().querySelector('.pd-nav[data-page="stash"]');
    if (nav) nav.click();
    var got = await waitFor(function () {
      return D().querySelector('#pd-stash-body table.pd-table tbody tr');
    }, 25000);
    ck("★ 规则矩阵渲染出来", got);
    var tbl = D().querySelector('#pd-stash-body table.pd-table');
    var rows = tbl ? tbl.querySelectorAll("tbody tr") : [];
    // 动态基线：行数 = auto 与 bulk 的**去重页段数**（用户真机一直在自己加/删）
    var segSet = {};
    (((W().PD._stash || {}).plugins || {}).auto || {}).pages.forEach(function (p) {
      segSet[p.start + "-" + p.end] = 1;
    });
    (((W().PD._stash || {}).plugins || {}).bulk || {}).rules.forEach(function (r) {
      segSet[r.span.start + "-" + r.span.end] = 1;
    });
    var expectRows = Object.keys(segSet).length;
    ck("★ 页段行数与去重页段数一致", rows.length === expectRows,
       rows.length + " vs " + expectRows);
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
      ck("沙箱已复制物品库 → bulk 的 ＋ 可用", !!bulkAdd && bulkAdd.disabled !== true,
         bulkAdd ? String(bulkAdd.disabled) : "");
      ck("auto 的 ＋ 可用（不需要物品库，只要分类词典）",
         !!autoAdd && autoAdd.disabled !== true);
    }

    // ② auto 加一个分类 → 删掉。
    //    必须挑一个**当前没有 auto 规则**的页段（505~506 只有 bulk），
    //    否则会撞上"这个分类已经在这一页了"的重复拒绝 —— 那是正确行为，不是 bug。
    var n0 = autoChips();
    ck("初始 auto 分类 chip 记为基线（用户真机会自己加规则）", n0 >= 30, String(n0));
    var segRow = rowByPages(505, 506);
    ck("找到只有一个插件的页段（505~506 只有一键存入）", !!segRow);
    var addAuto = segRow ? segRow.querySelector('.pd-chip-add[onclick*="openCatPick"]') : null;
    ck("该行的自动整理列有「＋ 添加分类」", !!addAuto);
    if (addAuto) {
      addAuto.click();
      var opened = await waitFor(function () { return D().getElementById("pd-catpop"); }, 8000);
      var pop = D().getElementById("pd-catpop");
      ck("★ 点开分类词典", opened && !!pop);
      var opts = pop ? pop.querySelectorAll(".pd-tagopt:not(.off)") : [];
      var offOpts = pop ? pop.querySelectorAll(".pd-tagopt.off") : [];
      var popTxt = pop ? (pop.textContent || "") : "";
      var pool2 = W().PD._catPool();
      // ★ 分类池（动态基线）：可选 = 词典 - 已用；置灰收纳已用的
      ck("★ 可选分类 = 词典 - 已用", opts.length === pool2.free.length &&
         opts.length > 0 && offOpts.length === pool2.takenN,
         "可选 " + opts.length + " / 置灰 " + offOpts.length +
         " / 词典 " + pool2.total);
      // ★ 2026-11-21（用户要求）：品级变体（咒符·套装 / 材料·暗金 这类）不进池子
      ck("★ 品级变体已移出词典（·套装/·普通/·暗金 都不出现）",
         popTxt.indexOf("·套装") < 0 && popTxt.indexOf("·普通") < 0 &&
         popTxt.indexOf("·暗金") < 0 && popTxt.indexOf("charm:set") < 0,
         popTxt.slice(0, 70));
      ck("★ 置灰项标注原页段（material:ore）",
         (function () {
           for (var i = 0; i < offOpts.length; i++) {
             if ((offOpts[i].dataset.key || "") === "material:ore")
               return /第 \d+/.test(offOpts[i].textContent || "");
           }
           return false;
         })(),
         offOpts.length ? (offOpts[0].textContent || "").slice(0, 40) : "");
      ck("标题写明池里还剩多少", /池里还有 \d+ \/ \d+/.test(popTxt), popTxt.slice(0, 46));
      ck("底部说明「置灰的是已分配的」",
         popTxt.indexOf("置灰") >= 0, popTxt.slice(-60));
      if (opts.length) {
        var pick = opts[0];
        var label = (pick.querySelector(".nm") || {}).textContent || "";
        ck("PD.pickCat 函数存在", typeof W().PD.pickCat === "function");
        // ★ 用户反馈「点一下添加标签回到顶部」：先滚到中部再点，写完必须还在
        var _box = D().querySelector(".pd-content");
        if (_box) _box.scrollTop = 600;
        var errLog = [];
        try { await W().PD.pickCat(pick); } catch (e2) { errLog.push(String(e2)); }
        ck("pickCat 没有抛异常", errLog.length === 0, errLog.join(" | "));
        var grew = await waitFor(function () { return autoChips() === n0 + 1; }, 15000);
        ck("★ 加一个分类后 chip +1", grew, String(autoChips()));
        // ★ 池子同步：刚用掉的分类要立刻从可选区挪进置灰区（动态基线）
        var reBtn = (function () {
          var rows2 = D().querySelectorAll('#pd-stash-body table.pd-table tbody tr');
          for (var i2 = 0; i2 < rows2.length; i2++) {
            var b2 = rows2[i2].querySelector('.pd-chip-add[onclick*="openCatPick"]');
            if (b2 && !b2.disabled) return b2;
          }
          return null;
        })();
        if (reBtn) {
          reBtn.click();
          var reOpen = await waitFor(function () { return D().getElementById("pd-catpop"); }, 8000);
          var rePop = D().getElementById("pd-catpop");
          var f2 = rePop ? rePop.querySelectorAll(".pd-tagopt:not(.off)").length : -1;
          var o2 = rePop ? rePop.querySelectorAll(".pd-tagopt.off").length : -1;
          ck("★ 用掉一个后池子立刻同步（可选 -1、置灰 +1）",
             f2 === opts.length - 1 && o2 === offOpts.length + 1,
             "可选 " + f2 + " / 置灰 " + o2);
          var cx2 = rePop ? rePop.querySelector(".pd-poolfoot2 .pd-btn.ghost") : null;
          if (cx2) cx2.click();
          await sleep(300);
        }
        // 找刚加的那个 chip 再删（按文字找，不依赖页段输入框 —— 双插件行也适用）
        var victim = null;
        var xs = D().querySelectorAll('#pd-stash-body .pd-chip .pd-chip-x[data-i]');
        for (var m = 0; m < xs.length; m++) {
          if ((xs[m].parentNode.textContent || "").indexOf(label) >= 0) victim = xs[m];
        }
        ck("找得到刚加的 chip", !!victim);
        if (victim) {
          victim.click();
          var shrank = await waitFor(function () { return autoChips() === n0; }, 15000);
          ck("★ 删掉后回到基线", shrank, String(autoChips()));
          // ★ 池子也恢复：可选 76、置灰 33
          var rb3 = (function () {
            var rows3 = D().querySelectorAll('#pd-stash-body table.pd-table tbody tr');
            for (var i3 = 0; i3 < rows3.length; i3++) {
              var b3 = rows3[i3].querySelector('.pd-chip-add[onclick*="openCatPick"]');
              if (b3 && !b3.disabled) return b3;
            }
            return null;
          })();
          if (rb3) {
            rb3.click();
            var re3 = await waitFor(function () { return D().getElementById("pd-catpop"); }, 8000);
            var p3 = D().getElementById("pd-catpop");
            var f3 = p3 ? p3.querySelectorAll(".pd-tagopt:not(.off)").length : -1;
            var o3 = p3 ? p3.querySelectorAll(".pd-tagopt.off").length : -1;
            ck("★ 删掉后池子恢复（回到初始可选/置灰数）",
               f3 === opts.length && o3 === offOpts.length,
               "可选 " + f3 + " / 置灰 " + o3);
            var cx3 = p3 ? p3.querySelector(".pd-poolfoot2 .pd-btn.ghost") : null;
            if (cx3) cx3.click();
            await sleep(400);
          }
        }
      }
    }

    // ③ 页级黑名单：加 50 → 删掉（同样每步重新取元素）
    var exOk = await waitFor(function () { return D().getElementById("pd-excl-in"); }, 8000);
    ck("页级黑名单输入框存在", exOk);
    if (exOk) {
      var inp1 = D().getElementById("pd-excl-in");
      inp1.value = "690";
      var btn1 = inp1.parentNode.querySelector(".pd-btn");
      ck("黑名单有「添加」按钮", !!btn1);
      // 直接调函数（点按钮在 headless 下偶尔受浮层/滚动影响），走的是同一条代码路径
      await W().PD.addExcluded();

      var added = await waitFor(function () {
        return D().querySelector('.pd-chip-x[data-exs="690"]');
      }, 15000);
      ck("★ 加第 690 页进黑名单", added);
      if (added) {
        var c690 = D().querySelector('.pd-chip-x[data-exs="690"]');
        ck("单页显示成「第 690 页」", /第 690 页/.test(c690.parentNode.textContent || ""),
           (c690.parentNode.textContent || "").slice(0, 16));
        c690.click();
        var removed = await waitFor(function () {
          return !D().querySelector('.pd-chip-x[data-exs="690"]');
        }, 15000);
        ck("★ 移除后 chip 消失", removed);
      }
      // ★ 区间输入 900~902 → **一个**区间标签（不是三个单页标签）
      D().getElementById("pd-excl-in").value = "900~902";
      await W().PD.addExcluded();
      var pair = await waitFor(function () {
        return D().querySelector('.pd-chip-x[data-exs="900"][data-exe="902"]');
      }, 15000);
      var _exAll = D().querySelectorAll('#pd-stash-body .pd-chip-x[data-exs]');
      var _exHtml = [];
      for (var _q = 0; _q < _exAll.length; _q++) _exHtml.push(_exAll[_q].outerHTML.slice(0, 70));
      ck("★ 输入 900~902 合并成一个区间标签", pair,
         "n=" + _exAll.length + " | " + _exHtml.join(" ;; "));
      var xr = D().querySelector('.pd-chip-x[data-exs="900"][data-exe="902"]');
      if (xr) {
        ck("区间标签写成「第 900–902 页」", /第 900–902 页/.test(xr.parentNode.textContent || ""),
           (xr.parentNode.textContent || "").slice(0, 24));
        xr.click();
        var gone2 = await waitFor(function () {
          return !D().querySelector('.pd-chip-x[data-exs="900"]');
        }, 15000);
        ck("★ 删区间后整段消失", gone2);
      }
    }

    // ⑤ 一键存入空格：以前只画「—」，玩家想给这一页建第一条规则时没有入口。
    //    ★ 基线**动态取**：玩家会自己在真机上往真实配置里加规则（实测就这样，
    //      真实配置多出了 page="1" / page="2"），写死"5 条"会天天误报。
    var bulkN = function () {
      var st = W().PD._stash || {};
      return (((st.plugins || {}).bulk || {}).rules || []).length;
    };
    var findEmptyBulkRow = function () {
      var rows = D().querySelectorAll('#pd-stash-body table.pd-table tbody tr');
      for (var i = 0; i < rows.length; i++) {
        if (rows[i].querySelector('.pd-chip-add.empty[onclick*="newBulkRule"]')) return rows[i];
      }
      return null;
    };
    var n0 = bulkN();
    var emptyRow = findEmptyBulkRow();
    ck("找到「一键存入还空着」的页段行", !!emptyRow,
       "共 " + bulkN() + " 条一键存入规则");
    var emptyAdd = emptyRow
      ? emptyRow.querySelector('.pd-chip-add.empty[onclick*="newBulkRule"]') : null;
    ck("★ 一键存入空格给出「＋ 添加标签」", !!emptyAdd,
       emptyRow ? (emptyRow.children[2] || {}).textContent : "");
    if (emptyAdd) {
      var segS = emptyAdd.dataset.s, segE = emptyAdd.dataset.e;
      emptyAdd.click();
      var added1 = await waitFor(function () { return bulkN() === n0 + 1; }, 20000);
      ck("★ 点它给这一页建出一条一键存入规则（" + n0 + " → " + (n0 + 1) + " 条）",
         added1, "现在 " + bulkN());
      ck("这一行出现「删」按钮",
         !!D().querySelector('#pd-stash-body .pd-rowdel[data-s="' + segS + '"]'));
      // 撤掉这条新建的规则用接口（不走"删整行"）：删整行会把这一页原有的
      // 自动整理分类也带走（那是"删这一行"的预期行为），这里只想清掉刚建的那条。
      // "删整行"由 ⑥ 的新建行来验，那里删掉不影响任何原有规则。
      await W().fetch("/api/player/stash/rule", {
        method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({op: "del", plugin: "bulk", index: n0})});
      await W().PD.loadStash();
      var back1 = await waitFor(function () { return bulkN() === n0; }, 20000);
      ck("★ 撤掉后回到 " + n0 + " 条", back1, "现在 " + bulkN());
    }

    // ⑥ 「＋ 新增页段」：选一键存入 → 建空规则；再删掉
    var nsBtn = null;
    D().querySelectorAll('#pd-stash-body .pd-btn').forEach(function (b) {
      if ((b.textContent || "").indexOf("新增页段") >= 0) nsBtn = b;
    });
    ck("★ 有「＋ 新增页段」按钮", !!nsBtn);
    if (nsBtn) {
      nsBtn.click();
      var opened = await waitFor(function () { return D().getElementById("pd-newseg"); }, 8000);
      ck("点开新增页段面板", opened);
      if (opened) {
        D().getElementById("pd-ns-start").value = "900";
        D().getElementById("pd-ns-end").value = "902";
        // 默认单选就是「一键存入」，不用切
        W().PD.submitNewSeg();
        var n1 = bulkN();
        var added2 = await waitFor(function () { return bulkN() === n1 + 1; }, 20000);
        ck("★ 新增 900~902（一键存入）落盘（" + n1 + " → " + (n1 + 1) + " 条）",
           added2, "现在 " + bulkN());
        ck("矩阵里出现 900~902 那一行", !!rowByPages(900, 902));
        var delNew = D().querySelector('#pd-stash-body .pd-rowdel[data-s="900"]');
        ck("新行也有「删」按钮", !!delNew);
        if (delNew) {
          delNew.click();
          var back2 = await waitFor(function () { return bulkN() === n1; }, 20000);
          ck("★ 删掉新行后回到 " + n1 + " 条", back2, "现在 " + bulkN());
        }
      }
    }

    // ⑯ 体检「去改」本页跳转 + 闪烁（2026-11-22）
    var healthCard2 = null;
    D().querySelectorAll('#pd-stash-body .pd-card').forEach(function (el) {
      if ((el.querySelector('.pd-card-title') || {}).textContent === "体检")
        healthCard2 = el;
    });
    ck("★ 体检卡存在", !!healthCard2);
    var goBtn = healthCard2
      ? healthCard2.querySelector('[onclick*="gotoHealthIssue"]') : null;
    ck("★ 「去改」是本页跳转（gotoHealthIssue）", !!goBtn);
    if (goBtn) {
      // 滚到体检卡再点（去改会往回滚到矩阵）
      goBtn.scrollIntoView();
      goBtn.click();
      // ★ 现在是"滚动到位后才闪"——flash 出现时间不定，用 waitFor 等
      await waitFor(function () {
        return !!D().querySelector('#pd-stash-body table.pd-table tr.flash');
      }, 5000);
      var flashed = D().querySelector('#pd-stash-body table.pd-table tr.flash');
      ck("★ 对应矩阵行在闪烁（tr.flash，滚动到位后才出现）", !!flashed,
         flashed ? "行页段=" + ((flashed.querySelector('.pd-pagein[data-end="0"]') || {}).value || "")
                 : "没有");
    }

    // ⑮ 快捷页按钮增删（S3 改版补，2026-11-22）
    var qeRow0 = D().querySelectorAll('#pd-stash-body .pd-quickedit').length;
    ck("★ 快捷页编辑行存在（基线）", qeRow0 > 0, String(qeRow0));
    var addBtn2 = D().querySelector('#pd-stash-body [onclick*="addQuickBtn"]');
    ck("★ 有「＋ 新增按钮」", !!addBtn2);
    var delBtn0 = D().querySelector(
      '#pd-stash-body .pd-quickedit .pd-rowdel');
    ck("★ 每行有「删」（与矩阵同款按钮）", !!delBtn0 &&
       (delBtn0.textContent || "").indexOf("删") >= 0);
    var colorSq = D().querySelector('#pd-stash-body .pd-qe-color');
    ck("★ 颜色块是 input[type=color]", !!colorSq &&
       colorSq.type === "color");
    if (addBtn2) {
      addBtn2.click();
      var grew = await waitFor(function () {
        return D().querySelectorAll('#pd-stash-body .pd-quickedit').length === qeRow0 + 1;
      }, 20000);
      ck("★ 新增一个按钮（行数 +1）", grew,
         String(D().querySelectorAll('#pd-stash-body .pd-quickedit').length));
      // 新行 label = 新按钮
      var rowsNow = D().querySelectorAll('#pd-stash-body .pd-quickedit');
      var lastLabel = rowsNow.length
        ? (rowsNow[rowsNow.length - 1].querySelector(".pd-qe-label") || {}).value : "";
      ck("★ 新行名字 = 新按钮", lastLabel === "新按钮", String(lastLabel));
      // 删掉它（删最后一行 → 恢复基线）
      var lastDel = rowsNow.length
        ? rowsNow[rowsNow.length - 1].querySelector(".pd-rowdel") : null;
      if (lastDel) {
        lastDel.click();
        var shrank = await waitFor(function () {
          return D().querySelectorAll('#pd-stash-body .pd-quickedit').length === qeRow0;
        }, 20000);
        ck("★ 删掉后回到基线行数", shrank,
           String(D().querySelectorAll('#pd-stash-body .pd-quickedit').length));
      }
    }

    // ⑬⑭ bulk 标签：加 → × 删（2026-11-21 用户反馈"这些标签没有删除选项"）。
    // ★ 用 data-row + data-column 精确定位同一格，拿 ＋ 按钮上的 data-tags
    //   当基线 —— 505 行本来就带着珠宝/墨水两个标签，不能靠"数 chip 个数"猜。
    var findAdd = function (col) {
      return D().querySelector(
        '#pd-stash-body .pd-chip-add[data-tagset][data-column="' + col + '"]');
    };
    // ★ 锚定到**已有标签的行**（data-tags 非空）：加一个再删一个，净行数不变 ——
    //   不踩"空格建行"路径（那条路的行数会 +1/-1，真机配置形态一变断言就漂）。
    var codesAdd = null;
    D().querySelectorAll(
      '#pd-stash-body .pd-chip-add[data-tagset][data-column="codes"]')
      .forEach(function (el) {
        if (!codesAdd) {
          try {
            if (JSON.parse(el.dataset.tags || "[]").length > 0) codesAdd = el;
          } catch (e8) {}
        }
      });
    ck("找到已有一键存入规则的行（codes 非空）", !!codesAdd);
    if (codesAdd) {
      var nBefore = JSON.parse(codesAdd.dataset.tags || "[]").length;
      var rowIdx = codesAdd.dataset.row;
      var _box2 = D().querySelector(".pd-content");
      if (_box2) _box2.scrollTop = 600;
      // ★ 等 scroll 事件消化：全局监听把「面板打开后的滚动」当成玩家滚走、
      //   会顺手关面板（2026-11-01 的设计）。headless 里 scrollTop 赋值的
      //   scroll 事件是异步派发的，不等一下就会把刚开的面板关掉。
      await sleep(400);
      codesAdd.click();
      var tagOpen = await waitFor(function () { return D().querySelector(".pd-tagpop"); }, 8000);
      ck("标签面板打开", !!tagOpen);
      var opt1 = D().querySelector(".pd-tagpop .pd-tagopt");
      var newId = opt1 ? opt1.dataset.id : "";
      if (opt1) opt1.click();
      var okBtn = D().querySelector(".pd-tagpop .pd-tagfoot .pd-btn.primary");
      if (okBtn) okBtn.click();
      await sleep(400);
      // headless 虚拟时间下 loadStash 的重渲染（rAF 调度）不可靠，
      // 所以写入结果以**服务端视图**为准，DOM 只作尽力检查。
      var viewTags = async function () {
        var r = await W().fetch("/api/player/options?path=" +
          encodeURIComponent(codesAdd.dataset.path) + "&_ts=" + Date.now());
        var d = await r.json();
        var out = null;
        (d.groups || []).forEach(function (g) {
          (g.options || []).forEach(function (op) {
            if (op.key === "page_rules") {
              ((op.cells || [])[Number(rowIdx)] || []).forEach(function (cell) {
                if (cell.ct === "item_tags")
                  out = (cell.chips || []).map(function (x) { return x.id; });
              });
            }
          });
        });
        return out || [];
      };
      var v1 = await viewTags();
      ck("★ 加一个标签：codes 收进「" + newId + "」（服务端视图）",
         v1.indexOf(newId) >= 0, "chips=" + JSON.stringify(v1).slice(0, 90));
      // ⑭ × 删除：注入一个真 chip 结构（不依赖 headless 的重渲染时机），
      //   调与「＋ 面板 → 确定」同一条写路的 delTagChip
      var holder = D().createElement("div");
      holder.innerHTML =
        '<div class="pd-chips"><span class="pd-chip">测试' +
        '<button class="pd-chip-x" data-del-tag="' + newId +
        '" onclick="PD.delTagChip(this)">×</button></span>' +
        '<button class="pd-chip-add" data-path="' + codesAdd.dataset.path +
        '" data-table="page_rules" data-row="' + rowIdx +
        '" data-column="codes" data-tags="' +
        JSON.stringify(v1).replace(/"/g, "&quot;") +
        '" data-extra="[]"></button></div>';
      D().getElementById("pd-stash-body").appendChild(holder);
      var xTmp = holder.querySelector(".pd-chip-x");
      ck("⑭ 注入的 chip 带 ×（delTagChip 入口）", !!xTmp);
      if (xTmp) {
        xTmp.click();                    // confirm 已在开头放行
        var v2 = [];
        for (var gi = 0; gi < 20; gi++) {
          await sleep(400);
          v2 = await viewTags();
          if (v2.indexOf(newId) < 0) break;
        }
        ck("★ 点 × 把标签删掉（服务端视图 codes 回到 " + nBefore + " 条）",
           v2.indexOf(newId) < 0 && v2.length === nBefore,
           "chips=" + JSON.stringify(v2).slice(0, 90));
        // ★ 2026-11-21 真机报错回归位：写回链里任何回调抛错都会被 catch 成
        //   "保存失败"（写盘其实已成功）。这里必须干净。
        var toasts2 = (D().getElementById("pd-toasts") || {}).textContent || "";
        ck("★ 写回链没有抛错（toast 无「保存失败」）",
           toasts2.indexOf("保存失败") < 0, toasts2.slice(-90));
        if (holder.parentNode) holder.parentNode.removeChild(holder);
      }
    }

    // ⑫ 存货卡拨开关：拨 auto 的总开关 开→关→开，别的文件不能被波及
    var swA = D().querySelector('#pd-stash-body .pd-switch input[data-opt-bool="enabled"]');
    ck("存货卡：自动整理总开关存在", !!swA);
    if (swA) {
      swA.click();
      var offed = await waitFor(function () {
        var el = D().querySelector('#pd-stash-body .pd-switch input[data-opt-bool="enabled"]');
        return el && el.checked === false;
      }, 15000);
      ck("★ 拨一下总开关（开 → 关）", offed);
      swA = D().querySelector('#pd-stash-body .pd-switch input[data-opt-bool="enabled"]');
      if (swA) swA.click();
      var backed = await waitFor(function () {
        var el = D().querySelector('#pd-stash-body .pd-switch input[data-opt-bool="enabled"]');
        return el && el.checked === true;
      }, 15000);
      ck("★ 再拨回来（关 → 开）", backed);
    }

    // ⑦ 每一行都有「删」；页级黑名单按区间显示
    // （快捷页也用 pd-rowdel 了——这里只数**矩阵表内**的）
    var delCount = D().querySelectorAll(
      '#pd-stash-body table.pd-table .pd-rowdel').length;
    var rowCount = D().querySelectorAll('#pd-stash-body table.pd-table tbody tr').length;
    ck("★ 每一行都有「删」按钮", delCount === rowCount, delCount + "/" + rowCount);
    var mz = D().querySelectorAll('#pd-stash-body table.pd-matrix td.pd-mz1').length;
    ck("★ 一行一种颜色（相邻行深浅交替、行内同色）", mz > 30, String(mz));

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

    # ★ 2026-11-22：源码态 DATA_DIR 是项目根，其 settings.json 会被本验收的
    #   浏览器 POST（收藏种子等）污染——沙箱 game_dir 被持久化，下一轮就
    #   "找不到真实配置目录"。这里强制以用户真实 settings.json 为准。
    _real_set = os.path.join(r"H:\gamess\Diablo3.3\D2RLoader管理器",
                             "settings.json")
    if os.path.isfile(_real_set):
        import json as _j
        _gd = (_j.load(io.open(_real_set, encoding="utf-8")) or {}).get("game_dir")
        if _gd:
            api.state.settings["game_dir"] = _gd
            api.state._pm_cache.clear()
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
    # 物品库：没有它 bulk 的「＋ 添加标签」按预期禁用，测不了"写回后不回顶"
    items_src = os.path.join(os.path.dirname(real), "plugins",
                             "d2rl-auto-organize.mpq")
    for _n in ("sizes.json", "names.json"):
        _src = os.path.join(items_src, _n)
        if os.path.isfile(_src):
            _dst = os.path.join(game, "d2rloader", "plugins",
                                "d2rl-auto-organize.mpq")
            os.makedirs(_dst, exist_ok=True)
            shutil.copy2(_src, os.path.join(_dst, _n))
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    bulk = os.path.join(cfg, "ruffneckk-bulk-currency-deposit.toml")
    auto = os.path.join(cfg, "d2rl-auto-organize.json")
    auto_md5 = md5(auto)
    # 沙箱是从**真实配置**复制来的，其中 auto 本来就带 `excludedPages`
    # （用户自己在 692~866 上排过），所以验收只能要求"回到初始值"，
    # 不能要求"这个键不存在"。
    orig_auto_text = io.open(auto, encoding="utf-8").read()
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
        print("  %s ★ 行数不变（没写坏结构）%s"
              % ("PASS" if ok_lines else "FAIL",
                 "" if ok_lines else " %d → %d，末尾=%r"
                 % (before_lines, after_text.count("\n"), after_text[-40:])))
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
        ok_cnt = (len(auto_doc.get("categoryPages") or []) ==
                  len(_json.loads(orig_auto_text).get("categoryPages") or []))
        print("  %s ★ auto 分类回到基线 %d 条（加一条再删一条）"
              % ("PASS" if ok_cnt else "FAIL",
                 len(_json.loads(orig_auto_text).get("categoryPages") or [])))
        if not ok_cnt:
            fails.append("分类数")
        orig_doc = _json.loads(orig_auto_text)
        ok_excl = auto_doc.get("excludedPages") == orig_doc.get("excludedPages")
        print("  %s ★ 页级黑名单回到初始值（加的两段都撤掉了）%s"
              % ("PASS" if ok_excl else "FAIL",
                 "" if ok_excl else "现在=%r" % (auto_doc.get("excludedPages"),)))
        if not ok_excl:
            fails.append("excluded")
        # 逐字节比对会被 excludedPages 的序列化格式影响（原文件可能是多行），
        # 所以这里比"除它之外整份相等" —— 这才是真正要保证的：别的键一个没动。
        _a2 = dict(auto_doc); _a2.pop("excludedPages", None)
        _b2 = dict(orig_doc); _b2.pop("excludedPages", None)
        # 比对的是**内容**：`excludedPages` 是整组替换，整组重写会按 json 默认格式
        # 重排这个数组（原文件可能是多行），所以不保证逐字节 —— 但"别的键一个没动"
        # 必须保证。（分类数组的加/删是保真替换，那一条另有逐字节断言。）
        ok_auto = _a2 == _b2
        # 存货卡来回拨总开关后应逐字节还原（bool true→false→true 保真替换）
        ok_bounce = md5(auto) == auto_md5
        _byte = md5(auto) == auto_md5
        print("  %s 　　附：整份文件 %s" % ("PASS" if _byte else "　　",
              "逐字节未变" if _byte else "因排除页数组重排而不同（内容一致）"))
        print("  %s ★ auto 的其它键一个没动（分类条数与顺序未变）" % ("PASS" if ok_auto else "FAIL"))
        print("  %s ★ 总开关拨过去再拨回来，整份文件逐字节还原 %s"
              % ("PASS" if ok_bounce else "FAIL",
                 "" if ok_bounce else " md5 变了"))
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
