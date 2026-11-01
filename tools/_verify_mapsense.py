# -*- coding: utf-8 -*-
"""地图标记（MapSense）配置页验收：在 17260 上跑真页面 + 真事件。

用户要求：改完先在 http://127.0.0.1:17260/player.html 上完整验证再交付。

验的是什么（都是这次改的东西）：
  1. 汉化完整性：页面上不许出现「shape（monsters.minion）」这类英文键名，
     也不许出现多行数组漏出来的「{ level id」假选项
  2. 分组与高级项：常用里只有常用，高级项在「更多选项」里
  3. 下拉必须显示中文（十字 / 分段光环 / 高对比）
  4. 布局：没有横向溢出、右控件右边缘对齐、标签不压控件
  5. 写盘：改小数写回还是小数（2.00 → 3.00，不是 3）；
     改颜色保留原来的透明度（不把 7F 的半透明改成 FF）
  6. 全程无 JS 报错

沙盒是真实配置的副本，动不到 H 盘那份。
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
CFG_NAME = "ruffneckk-mapsense.toml"
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-地图标记-真页面.png"
SHOT_ADV = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-地图标记-真页面-高级.png"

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
    tmp = tempfile.mkdtemp(prefix="verifymaps_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    _w(os.path.join(g, "config", "d2rloader.toml"),
       '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", CFG_NAME)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", CFG_NAME), cfg)
    _w(os.path.join(g, "plugins", "d2rl-ruffneckk-mapsense.dll"), "MZ sandbox")
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    # 数据目录也隔离一份，并把真实的中文名覆盖表拷进去 ——
    # 生产环境下拉里显示的是「地图标记」，不拷这份就验不到那条路径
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
// iframe 的 contentDocument 每次都要重新取（导航后旧引用会指向 about:blank）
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
    ck("玩家页就绪", !!(W() && W().PD && D().getElementById("pd-config-body")));
    W().addEventListener("error", function (e) { ERRS.push(String(e.message)); });
    var PD = W().PD;

    PD._quickInject = {path: CFG, label: "地图标记"};
    await PD.loadConfig();
    var ok = await waitFor(function () {
      var rows = D().querySelectorAll(".pd-row");
      return rows.length > 40;
    }, 25000);
    ck("配置页渲染出选项行", ok,
       "rows=" + D().querySelectorAll(".pd-row").length);
    if (!ok) { done(); return; }
    await sleep(400);

    var body = D().getElementById("pd-cfg-view");
    var txt = body.innerText.replace(/\s+/g, " ");

    // ---------- 一、汉化完整性 ----------
    var rows = [].slice.call(D().querySelectorAll(".pd-row"));
    var names = rows.map(function (r) {
      var n = r.querySelector(".r-name");
      return n ? n.textContent.trim() : "";
    }).filter(function (x) { return x; });
    var rawKey = names.filter(function (n) {
      // 英文键名 / 「xxx（section.key）」/ 花括号假键
      return /^\s*[a-z_]+(\s*（|\s*$)/.test(n) || n.indexOf("{") >= 0 ||
             /^[a-z_]+\s+[a-z_]+$/i.test(n) && !/^[A-Z]/.test(n);
    });
    ck("没有英文键名当标签", rawKey.length === 0, rawKey.slice(0, 6).join(" / "));
    ck("没有多行数组漏出的假选项（{ level id）",
       txt.indexOf("{ level") < 0 && txt.indexOf("level_id") < 0,
       txt.slice(0, 120));
    ck("没有「shape（monsters.xxx）」这种键名括号",
       !/[a-z_]+\s*（[a-z_]+\.[a-z_.]+）/.test(names.join(" ")),
       names.filter(function (n) { return n.indexOf("（") >= 0 &&
                                       n.indexOf(".") >= 0; }).slice(0, 5).join(" / "));
    ck("所有行标签都含中文", names.every(function (n) { return /[\u4e00-\u9fa5]/.test(n); }),
       names.filter(function (n) { return !/[\u4e00-\u9fa5]/.test(n); }).slice(0, 6).join(" / "));

    // ---------- 二、分组 / 高级项 ----------
    var subs = [].map.call(D().querySelectorAll(".pd-card-body .pd-sub"),
                           function (x) { return x.textContent.trim(); });
    var want = ["基础与地图层", "怪物标记", "元素免疫", "投射物", "场景物体", "导航路线"];
    ck("常用区分了 6 个组", want.every(function (w) { return subs.indexOf(w) >= 0; }),
       subs.join(" / "));
    var advGrp = [].map.call(D().querySelectorAll("#pd-cfg-more .pd-grp b"),
                             function (x) { return x.textContent.trim(); });
    ck("高级区有「游戏内面板」「自定义路线」等分组",
       advGrp.length >= 3 && advGrp.join(" ").indexOf("游戏内面板") >= 0, advGrp.join(" / "));
    var mainTxt = D().querySelector(".pd-card-body").innerText;
    ck("高级项没有混进常用（常用里看不到「诊断」）",
       mainTxt.indexOf("诊断") < 0 && mainTxt.indexOf("面板配色") < 0,
       mainTxt.slice(-120));

    // ---------- 三、下拉显示中文 ----------
    var sels = [].slice.call(D().querySelectorAll("select.pd-select"));
    var shown = sels.map(function (s) {
      return s.options[s.selectedIndex] ? s.options[s.selectedIndex].textContent.trim() : "";
    });
    ck("下拉里有中文选项文本", shown.filter(function (t) { return /[\u4e00-\u9fa5]/.test(t); }).length >= 8,
       shown.join(" / "));
    var theme = sels.filter(function (s) { return s.dataset.opt === "menu.theme"; })[0];
    ck("主题下拉是 10 个真主题且当前值中文",
       !!theme && theme.options.length === 10 &&
       theme.options[theme.selectedIndex].textContent.trim() === "高对比",
       theme ? theme.options.length + ":" + theme.options[theme.selectedIndex].textContent : "none");
    var shape = sels.filter(function (s) { return s.dataset.opt === "monsters.minion.shape"; })[0];
    ck("形状下拉开在中文（十字）",
       !!shape && shape.options[shape.selectedIndex].textContent.trim() === "十字",
       shape ? shape.options[shape.selectedIndex].textContent : "none");

    // ---------- 四、布局 ----------
    var scroller = D().querySelector(".pd-content") || D().scrollingElement;
    ck("没有横向溢出（内容区）",
       scroller.scrollWidth <= scroller.clientWidth + 1,
       scroller.scrollWidth + " > " + scroller.clientWidth);
    var sides = [].slice.call(D().querySelectorAll(".pd-card-body .r-side"));
    var rights = sides.map(function (s) { return Math.round(s.getBoundingClientRect().right); });
    var uniq = rights.filter(function (v, i) { return rights.indexOf(v) === i; });
    ck("右控件右边缘对齐（最多 2 种）", uniq.length <= 2, uniq.join(","));
    var overlap = 0;
    rows.forEach(function (r) {
      var nm = r.querySelector(".r-name"), sd = r.querySelector(".r-side");
      if (!nm || !sd) return;
      var a = nm.getBoundingClientRect(), b = sd.getBoundingClientRect();
      if (a.right > b.left + 1 && b.width > 0) overlap++;
    });
    ck("标签不压到右侧控件", overlap === 0, "overlap=" + overlap);
    var clipped = [].slice.call(D().querySelectorAll("select.pd-select")).filter(function (s) {
      return s.scrollWidth > s.clientWidth + 1;
    });
    ck("下拉文字没被截断", clipped.length === 0, clipped.length + " 个被截");

    // ---------- 五、改小数 / 改颜色（写盘由 Python 端复核）----------
    var thick = D().querySelector('input[data-opt-num="monsters.minion.thickness"]');
    ck("找到小数输入框（喽啰粗细）", !!thick, thick ? thick.value : "none");
    if (thick) {
      thick.value = "3";
      thick.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(1500);
      var again = D().querySelector('input[data-opt-num="monsters.minion.thickness"]');
      ck("界面回显示 3.00（按原小数位补零）", !!again && again.value === "3.00",
         again ? again.value : "none");
    }
    // 颜色：点开色盘选第一个格子 —— 投射物是 7F 半透明，写回必须还是 7F
    var pickBtn = D().querySelector('[data-opt-color-pick="missiles.fire.color"]');
    ck("找到投射物颜色按钮", !!pickBtn, pickBtn ? pickBtn.dataset.raw : "none");
    var rawBefore = pickBtn ? pickBtn.dataset.raw : "";
    if (pickBtn) {
      pickBtn.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
      await sleep(300);
      var cell = D().querySelector(".pd-colorpop .cp-cell");
      ck("色盘打开且有颜色格", !!cell);
      if (cell) {
        cell.dispatchEvent(new (W().MouseEvent)("click", {bubbles: true, cancelable: true}));
        await sleep(1500);
        var now = D().querySelector('[data-opt-color-pick="missiles.fire.color"]');
        ck("换色后按钮值仍是 8 位（保留了透明度）",
           !!now && /^#[0-9A-Fa-f]{8}$/.test(now.dataset.raw),
           now ? now.dataset.raw : "none");
      }
    }
    R.push("RAW_BEFORE=" + rawBefore);

    ck("全程没有 JS 报错", ERRS.length === 0, ERRS.join(" ; "));

    // ---------- 六、切到配置页并停在它上面（截图用）----------
    var nav = D().querySelector('.pd-nav[data-page="config"]');
    if (nav) { nav.click(); await sleep(1200); }
    var pick = D().getElementById("pd-cfg-pick");
    var idx = -1;
    if (pick) {
      for (var i = 0; i < pick.options.length; i++) {
        var t = pick.options[i].textContent;
        if (t.indexOf("地图标记") >= 0 || t.indexOf("map")) idx = i;
      }
    }
    if (pick && idx >= 0) {
      pick.value = String(idx);
      pick.dispatchEvent(new (W().Event)("change", {bubbles: true}));
      await sleep(2500);
    }
    ck("切到「配置」页并选中地图标记", !!pick && idx >= 0,
       pick ? (idx + "/" + pick.options.length) : "no picker");
    ck("下拉里插件显示中文名（不是 ruffneckk mapsense）",
       !!pick && idx >= 0 && pick.options[idx].textContent.indexOf("地图标记") >= 0,
       pick && idx >= 0 ? pick.options[idx].textContent : "none");
    var cb = D().querySelector(".pd-content");
    if (cb) cb.scrollTop = 0;
    await sleep(300);
    // 第二张截图用：?_adv=1 时把「更多选项（高级）」撑开并滚到那一块。
    // 用注入样式强制展开（而不是点按钮）：截图那一瞬时页面可能正在重渲染，
    // class 会被覆盖回去；这条路只影响截图，不碰产品代码。
    if (location.search.indexOf("adv=1") >= 0) {
      var st = D().createElement("style");
      st.textContent = ".pd-collapse-body{display:block !important}" +
                       ".pd-grp-inner{display:block !important}" +
                       ".pd-collapse-btn .chev{transform:rotate(90deg) !important}";
      D().head.appendChild(st);
      try { W().PD._cfgMoreOpen = true; } catch (e) {}
      await sleep(400);
      var advBox = D().getElementById("pd-cfg-more");
      ck("高级区已展开（截图态）", !!advBox &&
         getComputedStyle(D().querySelector(".pd-collapse-body")).display !== "none",
         advBox ? advBox.className : "none");
      if (advBox && cb) cb.scrollTop = advBox.offsetTop - 30;
      await sleep(600);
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
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("端口 %d 已被占用（先关掉正在跑的启动器）" % PORT)

    import uvicorn
    import web.api as api
    # 数据目录指向沙盒（中文名覆盖表在里面）；收尾要还原，别把真机目录改了
    _real_data_dir = api.DATA_DIR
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

    drv_path = os.path.join(ROOT, "web", "static", "_verify_mapsense.html")
    _w(drv_path, DRIVER.replace("__CFG__", cfg.replace("\\", "/")))
    try:
        prof = tempfile.mkdtemp(prefix="verifymaps_prof_")
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + prof,
               "--incognito", "--disk-cache-size=0", "--hide-scrollbars",
               "--virtual-time-budget=180000", "--dump-dom",
               url + "/_verify_mapsense.html"]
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
                  ("" if cond else "  | " + str(extra)[:200]))

        import tomllib
        txt = io.open(cfg, encoding="utf-8").read()
        d = tomllib.loads(txt)
        ck("小数仍是小数（thickness = 3.00，不是整数 3）",
           "thickness = 3.00" in txt, [l for l in txt.splitlines() if "thickness" in l][:3])
        ck("文件仍是合法 TOML", isinstance(d.get("monsters"), dict))
        alpha_ok = re.search(r'\[missiles\.fire\]\s*\ncolor = "#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})"',
                             txt)
        ck("投射物颜色仍是 #RRGGBBAA（透明度没被改成 FF）",
           bool(alpha_ok), [l for l in txt.splitlines() if "color" in l][:3])
        ck("注释与缩进没被重排", txt.startswith("# RuffnecKk MapSense configuration."))
        ck("多行数组 targets 原样保留",
           "  { level_id = 12 }," in txt and "  { level_name = \"Mausoleum\" }," in txt,
           [l for l in txt.splitlines() if "level_id" in l][:2])
        ck("其它分类的页号/数值没被牵连", d["monsters"]["minion"]["size"] == 11.0,
           d["monsters"]["minion"])

        # 截图（同一份驱动页，去掉 dump 让浏览器留着画面）
        try:
            cmd2 = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
                    "--hide-scrollbars", "--user-data-dir=" + prof,
                    "--window-size=1000,1500",
                    "--virtual-time-budget=60000", "--screenshot=" + SHOT,
                    url + "/_verify_mapsense.html"]
            subprocess.run(cmd2, capture_output=True, timeout=180)
            print("\n截图:", SHOT, os.path.getsize(SHOT) if os.path.isfile(SHOT) else "失败")
            # 再截一张「更多选项（高级）」展开的样子
            cmd3 = ["--screenshot=" + SHOT_ADV if x == "--screenshot=" + SHOT else x
                    for x in cmd2]
            cmd3[-1] = url + "/_verify_mapsense.html?adv=1"
            subprocess.run(cmd3, capture_output=True, timeout=180)
            print("截图:", SHOT_ADV,
                  os.path.getsize(SHOT_ADV) if os.path.isfile(SHOT_ADV) else "失败")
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
            os.remove(drv_path)
        except OSError:
            pass
        time.sleep(0.5)
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            api.DATA_DIR = _real_data_dir
        except Exception:                              # noqa: BLE001
            pass
        try:
            api.state.reload()
        except Exception:                              # noqa: BLE001
            pass


if __name__ == "__main__":
    sys.exit(main())
