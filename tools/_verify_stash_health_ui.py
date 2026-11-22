# -*- coding: utf-8 -*-
"""玩家模式「仓库与存货」独立页的实机验收 + 截图（2026-11-21）。

搬页之后验四件事（**全程只读**，用真实游戏目录）：
  1. 左侧多出「仓库与存货」一页，点进去能渲染三块：体检 / 四插件坐标 / 黑名单对账；
  2. 体检里报出真实数字（区间重叠 ×10、兜底页压住分类页 ×5）；
  3. 每行都有入口（去改 / 打开配置），点了能跳到对应插件的配置页；
  4. **配置页只留一行入口**（不再摆大卡），点它能跳回这一页。

用法：.venv/Scripts/python.exe tools/_verify_stash_health_ui.py
产出：docs/shots/玩家模式-仓库与存货页-2026-11-21.png
"""
import hashlib
import io
import os
import shutil
import re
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
OUT = os.path.join(ROOT, "docs", "shots", "玩家模式-仓库与存货页-2026-11-21.png")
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

    // ⓪ 启动页「存档位置」卡（真实只读）：savepath → D2R 官方 Saved Games 目录
    var homeNav = D().querySelector('.pd-nav[data-page="home"]');
    if (homeNav) {
      homeNav.click();
      var homeGot = await waitFor(function () {
        return (D().querySelector('#pd-home-body') || {}).textContent &&
               D().querySelector('#pd-home-body .pd-card');
      }, 20000);
      var homeTxt = (D().querySelector('#pd-home-body') || {}).textContent || "";
      ck("★ 启动页有「存档位置」卡", homeGot && homeTxt.indexOf("存档位置") >= 0,
         homeTxt.slice(0, 80));
      var sfBtn = D().querySelector('#pd-home-body [onclick*="openSaveFolder"]');
      ck("★ 卡里有「打开存档位置」按钮", !!sfBtn);
      ck("★ 路径指向 Eastern_Sun_Resurrected 的存档目录",
         homeTxt.indexOf("Saved Games") >= 0 &&
         homeTxt.indexOf("Eastern_Sun_Resurrected") >= 0,
         (homeTxt.match(/C:\Users[^·]*/) || [""])[0].slice(0, 90));
    }

    // ① 导航里多了这一页
    var nav = D().querySelector('.pd-nav[data-page="stash"]');
    ck("★ 左侧多了「仓库与存货」页",
       !!nav && (nav.textContent || "").indexOf("仓库与存货") >= 0);

    // ② 点进去渲染三块
    if (nav) nav.click();
    var got = await waitFor(function () {
      var b = D().getElementById("pd-stash-body");
      return b && b.querySelector(".pd-card") && b.textContent.indexOf("黑名单") >= 0;
    }, 20000);
    ck("★ 体检页渲染出来", got);
    var body = D().getElementById("pd-stash-body");
    var txt = body ? (body.textContent || "").replace(/\s+/g, " ") : "";
    // 动态基线：与 overview 接口的重叠数对齐（用户真机规则一直在变）
    var ovN = ((((W().PD._stash || {}).counts || {}).auto_overlap)) || 0;
    ck("★ 报出区间重叠 ×N（与接口一致：×" + ovN + "）",
       ovN > 0 && txt.indexOf("×" + ovN) >= 0, txt.slice(0, 140));
    // 动态基线：与接口 counts 对齐（用户真机规则一直在变）
    var bn = ((((W().PD._stash || {}).counts || {}).bulk_span_over_rules)) || 0;
    ck("★ 报出兜底页压住分类页 ×N（与接口一致：×" + bn + "）",
       bn > 0 && txt.indexOf("×" + bn) >= 0, txt.slice(0, 140));
    ck("块一：体检（含共 1000 页）", txt.indexOf("共 1000 页") >= 0, txt.slice(0, 120));
    ck("块二：四插件坐标对照", txt.indexOf("四个插件各用哪套坐标") >= 0);
    ck("块二：金宠那行写明「原生页 / 499」",
       txt.indexOf("原生页") >= 0 && txt.indexOf("499") >= 0);
    ck("块三：黑名单对账（81 / 87）",
       txt.indexOf("81") >= 0 && txt.indexOf("87") >= 0, txt.slice(-120));
    var opens = body ? body.querySelectorAll('.pd-btn[data-p]') : [];
    ck("★ 每行都有入口（去改 / 打开配置）", opens.length >= 4, String(opens.length));
    var p0 = opens.length ? opens[0].dataset.p : "";
    ck("入口指向真实配置文件", /\.(toml|json)$/i.test(p0), p0);

    // ③ 点「打开配置」能跳到该插件的配置页
    if (opens.length) {
      opens[0].click();
      var jumped = await waitFor(function () {
        var cfg = D().getElementById("pd-config");
        return cfg && cfg.classList.contains("on") &&
               D().getElementById("pd-cfg-pick");
      }, 15000);
      ck("★ 点「打开配置」跳到配置页并选中文件", jumped);
    }

    // ⑨ 规则总表：bulk 那行的「收什么」能打开标签面板（只打开、随后取消，不写盘）
    var addBtn = null;
    for (var i = 0; i < (body ? body.querySelectorAll('table.pd-table tbody tr').length : 0); i++) {
      var row = body.querySelectorAll('table.pd-table tbody tr')[i];
      var ab = row.querySelector('.pd-chip-add');
      if (ab && !ab.disabled) { addBtn = ab; break; }
    }
    ck("规则总表里有可点的「＋」标签入口", !!addBtn);
    if (addBtn) {
      addBtn.click();
      var opened = await waitFor(function () { return D().querySelector(".pd-tagpop"); }, 8000);
      var pop = D().querySelector(".pd-tagpop");   // waitFor 只返回布尔，元素要再取一次
      ck("★ 点「＋」打开标签面板", opened && !!pop);
      ck("面板里是中文标签（珠宝/符文/宝石…）",
         !!pop && /珠宝|符文|宝石/.test(pop.textContent || ""),
         pop ? (pop.textContent || "").slice(0, 60) : "");
      var cancel = pop ? pop.querySelector(".pd-tagfoot .pd-btn.ghost") : null;
      if (cancel) cancel.click();
      await sleep(300);
      ck("取消后面板关闭（没写盘）", !D().querySelector(".pd-tagpop"));
    }

    // ⑩ 分类池（真实数据）：点自动整理列的「＋」，已分配的 33 个分类不该在池子里
    var catBtn = null;
    var mrows = D().querySelectorAll('#pd-stash-body table.pd-table tbody tr');
    for (var mi = 0; mi < mrows.length; mi++) {
      var cb = mrows[mi].querySelector('.pd-chip-add[onclick*="openCatPick"]');
      if (cb && !cb.disabled) { catBtn = cb; break; }
    }
    ck("自动整理列有「＋ 添加分类」", !!catBtn);
    if (catBtn) {
      catBtn.click();
      var poolOpen = await waitFor(function () { return D().getElementById("pd-catpop"); }, 8000);
      var cpop = D().getElementById("pd-catpop");
      // 2026-11-21（用户反馈）：已分配的**不藏掉**，置灰收在池子底部并标页段
      var nFree = cpop ? cpop.querySelectorAll(".pd-tagopt:not(.off)").length : 0;
      var nOff = cpop ? cpop.querySelectorAll(".pd-tagopt.off").length : 0;
      var pool = W().PD._catPool();
      ck("★ 分类池：可选 + 置灰 = 词典（动态）",
         poolOpen && nFree === pool.free.length && nOff === pool.takenN &&
         nFree + nOff === pool.total,
         "可选 " + nFree + " / 置灰 " + nOff + " / 共 " + pool.total);
      var popAll = cpop ? (cpop.textContent || "") : "";
      ck("★ 品级变体已移出词典（·套装/·普通/·暗金 不出现）",
         popAll.indexOf("·套装") < 0 && popAll.indexOf("·普通") < 0 &&
         popAll.indexOf("·暗金") < 0, popAll.slice(0, 70));
      var firstUsed = ((((W().PD._stash || {}).plugins || {}).auto || {}).pages || [])[0];
      var fk = (firstUsed || {}).key || "";
      var offHit = cpop && fk
        ? cpop.querySelector('.pd-tagopt.off[data-key="' + fk + '"]') : null;
      ck("★ 已分配的分类在置灰区且标注页段（" + fk + "）",
         !!offHit && /第 \d+/.test(offHit.textContent || ""),
         offHit ? (offHit.textContent || "").slice(0, 50) : "没找到");
      ck("面板标题写明池里还剩多少",
         !!cpop && /池里还有 \d+ \/ \d+/.test(cpop.textContent || ""),
         (cpop ? cpop.textContent : "").slice(0, 40));
      var cancel2 = cpop ? cpop.querySelector(".pd-tagfoot .pd-btn.ghost") : null;
      if (cancel2) cancel2.click();
      await sleep(300);
      ck("取消后分类面板关闭", !D().getElementById("pd-catpop"));
    }

    // ⑪ 存货开关与参数卡：三家主开关状态与互斥徽标（真实只读，不写盘）
    var _tsw = function (key) {
      return D().querySelector('#pd-stash-body .pd-switch input[data-opt-bool="' + key + '"]');
    };
    var ta = _tsw("enabled");
    ck("★ 自动整理主开关=开（与文件一致）", !!ta && ta.checked === true,
       ta ? String(ta.checked) : "没找到");
    var tb = _tsw("deposit.enabled");
    ck("★ 一键存入主开关=开（与文件一致）", !!tb && tb.checked === true,
       tb ? String(tb.checked) : "没找到");
    var tg2 = _tsw("deposit_to_stash");
    ck("★ 金宠开关=关（与文件一致）", !!tg2 && tg2.checked === false,
       tg2 ? String(tg2.checked) : "没找到");
    var goldNum = D().querySelector('#pd-stash-body input[data-opt-num="deposit_page"]');
    ck("金宠「存到第几页」有输入框（值 499）",
       !!goldNum && goldNum.value === "499", goldNum ? goldNum.value : "");
    var badgeTxt = "";
    D().querySelectorAll('#pd-stash-body .pd-src').forEach(function (el) {
      if ((el.textContent || "").indexOf("互斥") >= 0) badgeTxt = el.textContent || "";
    });
    var pv = ((W().PD._stash || {}).plugin_versions) || {};
    var va = (pv.auto || {}).version || "", vb = (pv.bulk || {}).version || "";
    ck("★ 互斥徽标：已由插件保护 + 两个版本号（" + va + " / " + vb + "）",
       /互斥已由插件保护/.test(badgeTxt) && !!va && badgeTxt.indexOf(va) >= 0 &&
       !!vb && badgeTxt.indexOf(vb) >= 0, badgeTxt.slice(0, 70));

    // ⑫ 仓库快捷页（S3 改版）：名字/页数/颜色 一行编辑（真实只读）
    var qfCard = null;
    D().querySelectorAll('#pd-stash-body .pd-card').forEach(function (el) {
      if ((el.querySelector('.pd-card-title') || {}).textContent === "仓库快捷页")
        qfCard = el;
    });
    ck("★ 仓库快捷页卡存在", !!qfCard);
    var qfRows = qfCard ? qfCard.querySelectorAll(".pd-quickedit").length : 0;
    // 动态基线：DOM 行数 = 数据里的按钮数（用户会自己加/删按钮）
    var qfData = (((W().PD._quickEdit || {}).rows) || []).length;
    ck("★ 编辑行数与数据一致（每行 名字/页数/颜色）",
       qfRows === qfData && qfRows > 0, qfRows + " vs " + qfData);
    var qfLabels = qfCard ? qfCard.querySelectorAll(".pd-qe-label") : [];
    ck("★ 名字输入框里有当前值（暗金装备）",
       qfLabels.length && (qfLabels[0].value || "").indexOf("暗金装备") >= 0,
       qfLabels.length ? qfLabels[0].value : "");
    ck("★ 页数输入框有当前值（第 1 个 = 50）",
       qfLabels.length && (qfCard.querySelector(".pd-qe-page-in") || {}).value === "50",
       (qfCard.querySelector(".pd-qe-page-in") || {}).value);
    ck("★ 颜色是原生色板（type=color）",
       qfCard && !!qfCard.querySelector('.pd-qe-color[type="color"]'));

    // ⑯b 存货卡里的「混页模式」开关（auto 1.93+ 才显示，2026-11-22）
    var togTxt = (D().querySelector('#pd-stash-body') || {}).textContent || "";
    ck("★ 存货卡有「混页模式」开关", togTxt.indexOf("混页模式") >= 0,
       togTxt.slice(0, 100));

    // ④ 配置页只留一行入口，且能点回这一页
    var cfgNav = D().querySelector('.pd-nav[data-page="config"]');
    if (cfgNav) cfgNav.click();
    var cfgShown = await waitFor(function () {
      var h = D().getElementById("pd-stash-health");
      return h && h.textContent.indexOf("仓库分页与存货") >= 0;
    }, 15000);
    ck("配置页留了一行入口", cfgShown);
    var hint = D().getElementById("pd-stash-health");
    ck("★ 配置页不再摆冲突明细（大卡已搬走）",
       !!hint && hint.textContent.indexOf("×10") < 0,
       hint ? hint.textContent.slice(0, 80) : "");
    var entry = hint ? hint.querySelector(".pd-btn[data-page='stash']") : null;
    ck("入口按钮存在", !!entry);
    if (entry) {
      entry.click();
      var back = await waitFor(function () {
        var pg = D().getElementById("pd-stash");
        return pg && pg.classList.contains("on");
      }, 10000);
      ck("★ 点入口能回到「仓库与存货」", back);
    }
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

    game = api.state.game_root()
    if not game:
        print("没有配置游戏目录，无法验收")
        return 2
    cfg_dir = os.path.join(game, "d2rloader", "config")
    before = md5_cfg(cfg_dir)

    # ★ 2026-11-21：启动页「存档位置」卡读 modwall 账本（当前主 mod）——
    #   真实账本在用户数据目录，测试进程的 DATA_DIR（源码态 = 项目根）里没有。
    #   复制一份（只读验收，不写回）。
    # app_paths.data_dir() 在源码态/打包态指向不同位置，按既有事实找真实账本：
    for cand in (r"H:\gamess\Diablo3.3\D2RLoader管理器\modwall.json",
                 os.path.join(api.DATA_DIR, "modwall.json")):
        if os.path.isfile(cand) and cand != os.path.join(api.DATA_DIR, "modwall.json"):
            shutil.copy2(cand, os.path.join(api.DATA_DIR, "modwall.json"))
            break

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    print("服务: http://127.0.0.1:%d" % PORT, "| 配置目录:", cfg_dir)

    drv = os.path.join(ROOT, "web", "static", "_verify_stash_page.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(DRIVER)
    rc = 2
    try:
        prof = tempfile.mkdtemp(prefix="hs_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disable-cache", "--disk-cache-size=0",
                            "--virtual-time-budget=60000", "--dump-dom",
                            "http://127.0.0.1:%d/_verify_stash_page.html" % PORT],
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

        # 截图：单独跑一次，只停在「仓库与存货」页（点导航就停）
        prof2 = tempfile.mkdtemp(prefix="hs_shot_")
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                        "--no-first-run", "--no-default-browser-check",
                        "--user-data-dir=" + prof2, "--incognito",
                        "--hide-scrollbars", "--window-size=1280,900",
                        "--virtual-time-budget=30000", "--screenshot=" + OUT,
                        "http://127.0.0.1:%d/_verify_stash_page.html?shot=1" % PORT],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=180)
        print("  截图: %s（%s 字节）" % (OUT, os.path.getsize(OUT)
                                        if os.path.isfile(OUT) else "缺失"))

        after = md5_cfg(cfg_dir)
        ok_ro = before == after
        print("  %s ★ 配置目录 md5 前后一致（体检只读）" % ("PASS" if ok_ro else "FAIL"))
        if not ok_ro:
            fails.append("只读")
        print("\n共 %d 项，失败 %d 项" % (len(lines) + 1, len(fails)))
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
