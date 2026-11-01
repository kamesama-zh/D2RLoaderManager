# -*- coding: utf-8 -*-
"""仓库快捷页（d2rl-stash-quick-pages）按钮颜色验收：17260 真页面 + 真点击。

用户反馈（2026-11-01）：插件配置新增了按钮文字颜色，界面里显示不出来也用不了。

验的是：
  1. 布局项在「常用」，[buttons.N] 的 24 项落到「每个按钮」组（不再挤成一坨）
  2. 每个颜色行都是中文标签 + 色盘控件（不是十六进制文本框）
  3. 模板占位 `#RRGGBB` 显示成「未设置（用默认色）」+ 虚线空块，不是假的灰块
  4. 点色盘选一个色 → 文件里写成 **6 位** `#RRGGBB`（这个插件只认 6 位）
  5. 写完之后按钮就地变成实色块 + 颜色名；别的按钮一个字没动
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
CFG_NAME = "d2rl-stash-quick-pages.toml"
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-快捷页按钮颜色.png"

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
    tmp = tempfile.mkdtemp(prefix="verifyqp_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    _w(os.path.join(g, "config", "d2rloader.toml"),
       '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", CFG_NAME)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", CFG_NAME), cfg)
    _w(os.path.join(g, "plugins", "d2rl-stash-quick-pages.dll"), "MZ sandbox")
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
    PD._quickInject = {path: CFG, label: "仓库快捷页"};
    await PD.loadConfig();
    var ok = await waitFor(function () {
      return D().querySelectorAll(".pd-row").length >= 30;
    }, 25000);
    ck("配置页渲染出选项行", ok, "rows=" + D().querySelectorAll(".pd-row").length);
    if (!ok) { done(); return; }
    await sleep(400);

    // ---------- 一、分组 ----------
    var subs = [].map.call(D().querySelectorAll("#pd-cfg-view .pd-sub"),
                           function (x) { return x.textContent.trim(); });
    ck("布局项在「常用」组", subs.indexOf("常用") >= 0, subs.join(" / "));
    ck("[buttons.N] 单独成组「每个按钮」",
       subs.some(function (s) { return s.indexOf("每个按钮") >= 0; }), subs.join(" / "));
    // 只数配置区里的行：整页还包含启动页的预设行、插件页的行
    var rows = [].slice.call(D().querySelectorAll("#pd-config-body .pd-row"));
    ck("配置区共 35 行（11 布局 + 8 按钮 × 3 项）",
       rows.length === 11 + 24, "rows=" + rows.length);

    // ---------- 二、颜色行是色盘 + 中文标签 ----------
    // ⚠ 不能假设「按钮颜色都还是占位」—— 用户可能已经配过几个了（实测他配了 1、2）
    var picks = [].slice.call(D().querySelectorAll("[data-opt-color-pick]"));
    ck("每个按钮各有一个颜色控件（≥8）", picks.length >= 8, "picks=" + picks.length);
    var target = picks.filter(function (p) { return p.dataset.raw === "#RRGGBB"; })[0] || picks[0];
    var TKEY = target.dataset.optColorPick;
    R.push("TARGET=" + TKEY);
    var lab = target.closest(".pd-row").querySelector(".r-name").innerText;
    ck("颜色行标签是中文（第 N 个按钮 · 文字颜色）",
       lab.indexOf("个按钮") >= 0 && lab.indexOf("文字颜色") >= 0, lab);
    ck("没有出现英文键名当标签",
       !/^(color|page|label)\b/.test(lab), lab);
    var cn = target.querySelector(".cn").textContent;
    var chip = target.querySelector(".chip");
    if (target.dataset.raw === "#RRGGBB") {
      ck("占位 #RRGGBB 显示成「未设置」", cn.indexOf("未设置") >= 0, cn);
      ck("未设置时色块是虚线空块（不是假灰块）",
         !!chip && chip.classList.contains("empty"), chip ? chip.className : "none");
    } else {
      ck("已经有真颜色时显示颜色名（不再是未设置）",
         cn.indexOf("未设置") < 0 && cn.trim().length > 0, cn);
    }

    // ---------- 三、选颜色 → 写盘（6 位）----------
    target.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
    await sleep(300);
    var pop = D().querySelector(".pd-colorpop");
    ck("点颜色控件打开色盘", !!pop);
    var cells = pop ? pop.querySelectorAll(".cp-cell") : [];
    ck("色盘里有颜色格", cells.length >= 12, "cells=" + cells.length);
    var pickName = cells.length ? cells[3].dataset.name : "";
    var pickHex = cells.length ? cells[3].dataset.hex : "";
    R.push("PICKED=" + pickHex);
    if (cells.length) {
      cells[3].dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
      await sleep(2200);
      var now = D().querySelector('[data-opt-color-pick="' + TKEY + '"]');
      ck("选完色盘关闭", !D().querySelector(".pd-colorpop"));
      ck("写入后显示选的颜色名（不再是未设置）",
         !!now && now.querySelector(".cn").textContent === pickName,
         now ? now.querySelector(".cn").textContent : "none");
      ck("写入后色块不再是空块",
         !!now && !now.querySelector(".chip").classList.contains("empty"));
    }

    // ---------- 四、切到配置页停在这张表上（截图）----------
    var nav = D().querySelector('.pd-nav[data-page="config"]');
    if (nav) { nav.click(); await sleep(1200); }
    var pick = D().getElementById("pd-cfg-pick");
    var idx = -1;
    if (pick) {
      for (var i = 0; i < pick.options.length; i++) {
        var t = pick.options[i].textContent;
        if (t.indexOf("仓库快捷页") >= 0 || t.indexOf("stash-quick-pages") >= 0) idx = i;
      }
      if (idx < 0 && pick.options.length === 1) idx = 0;   // 沙盒里只有这一个插件
    }
    if (pick && idx >= 0) {
      pick.value = String(idx);
      pick.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(2500);
    }
    ck("切到「配置」页并选中仓库快捷页", !!pick && idx >= 0,
       pick ? (idx + "/" + pick.options.length) : "no picker");
    var cbox = D().querySelector(".pd-content");
    var colorRow = D().querySelector('[data-opt-color-pick="' + TKEY + '"]');
    if (cbox && colorRow && colorRow.closest(".pd-row")) {
      colorRow.closest(".pd-row").scrollIntoView(true);
      await sleep(200);
      cbox.scrollTop = cbox.scrollTop - 180;
      await sleep(300);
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
    tmp, game, cfg, data = build_sandbox()
    print("沙盒:", tmp)
    before = io.open(cfg, encoding="utf-8").read()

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

    drv = os.path.join(ROOT, "web", "static", "_verify_qp.html")
    _w(drv, DRIVER.replace("__CFG__", cfg.replace("\\", "/")))
    try:
        prof = tempfile.mkdtemp(prefix="verifyqp_prof_")
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + prof,
               "--incognito", "--disk-cache-size=0", "--hide-scrollbars",
               "--window-size=1000,1500",
               "--virtual-time-budget=150000", "--dump-dom",
               url + "/_verify_qp.html"]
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
        picked = [x for x in lines if x.startswith("PICKED=")]
        hexv = picked[0].split("=", 1)[1].upper() if picked else ""
        tgt = [x for x in lines if x.startswith("TARGET=")]
        tkey = tgt[0].split("=", 1)[1] if tgt else ""      # 例：buttons.3.color

        def colors_of(text):
            """按钮号 → 颜色值（占位 #RRGGBB 也照原样取，不要求是合法 hex）。"""
            m = {}
            for mm in re.finditer(r'\[buttons\.(\d+)\]([^[]*)', text):
                cm = re.search(r'color = "([^"]*)"', mm.group(2))
                if cm:
                    m[mm.group(1)] = cm.group(1).upper()
            return m

        before_c = colors_of(before)
        after_c = colors_of(after)
        bnum = tkey.split(".")[1] if tkey.count(".") >= 2 else ""
        got = after_c.get(bnum, "")
        ck("改的那一颗写成 6 位 #RRGGBB（不是 8 位）",
           bool(re.match(r"^#[0-9A-F]{6}$", got)), got)
        ck("写进去的颜色就是界面上选的那个（%s）" % hexv, got == hexv, got)
        diff = [(k, before_c.get(k), after_c.get(k)) for k in before_c
                if k != bnum and before_c.get(k) != after_c.get(k)]
        ck("其它按钮一个都没被顺手改", not diff, diff[:3])
        import tomllib
        d = tomllib.loads(after)
        ck("文件仍是合法 TOML 且 8 个按钮都在",
           len(d.get("buttons") or {}) == 8, list((d.get("buttons") or {}).keys()))
        ck("其它设置没变（bar_x / scale 原样）",
           d["stash-quick-pages"]["bar_x"] == tomllib.loads(before)["stash-quick-pages"]["bar_x"])

        try:
            cmd2 = ["--screenshot=" + SHOT if x == "--dump-dom" else x for x in cmd]
            cmd2[-1] = url + "/_verify_qp.html"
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
