# -*- coding: utf-8 -*-
"""滚动位置验收：改一格页号 / 拨开关，列表不许跳回顶部（17260 真页面）。

用户反馈（2026-11-01）：「分类对应的页」的箱子页改一次，页面就跳回最顶部。

根因：长表格是**卡片里的独立滚动区**（`.pd-tablescroll.tall`），改完页号整块
重渲染，新节点的 scrollTop 天然是 0 —— `.pd-content` 的位置保住了，表自己的
滚动位置没保住，所以玩家看到的是「跳回第一条」。

验的是：
  1. 长表格确实是内部滚动（否则这条测试没意义）
  2. 改一格页号后：表格内部滚动位置不变、内容区位置不变、值真的改了
  3. 切页（goPage）要回到顶部 —— 反向的规则，别把上一页的偏移带过去
  4. 每次改完都不能有 JS 报错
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
CFG_NAME = "d2rl-auto-organize.json"
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-改页号后保持滚动.png"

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
    tmp = tempfile.mkdtemp(prefix="verifyscroll_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    _w(os.path.join(g, "config", "d2rloader.toml"),
       '[general]\nlanguage = "zhCN"\n[d2rloader]\ndefault_mod = ""\n')
    cfg = os.path.join(g, "config", CFG_NAME)
    shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "config", CFG_NAME), cfg)
    lib = os.path.join(g, "plugins", "d2rl-auto-organize.mpq")
    os.makedirs(lib, exist_ok=True)
    for n in ("sizes.json", "names.json"):
        shutil.copy2(os.path.join(REAL_GAME, "d2rloader", "plugins",
                                  "d2rl-auto-organize.mpq", n),
                     os.path.join(lib, n))
    _w(os.path.join(g, "plugins", "d2rl-auto-organize.dll"), "MZ sandbox")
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

    // 必须**先切到配置页**：页面没显示时元素尺寸是 0，滚动断言会全部空过
    PD._quickInject = {path: CFG, label: "自动整理背包"};
    PD.goPage("config");
    var ok = await waitFor(function () {
      var t = D().querySelector(".pd-tablescroll");
      return t && t.clientHeight > 100;
    }, 25000);
    ck("配置页渲染出长表格（且可见）", ok,
       (function () {
         var t = D().querySelector(".pd-tablescroll");
         return t ? (t.clientHeight + "/" + t.scrollHeight) : "no el";
       })());
    if (!ok) { done(); return; }
    await sleep(400);

    var box = D().querySelector(".pd-content");
    var tbl = D().querySelector(".pd-tablescroll");
    ck("长表格是内部滚动区（scrollHeight > clientHeight）",
       tbl.scrollHeight > tbl.clientHeight + 20,
       tbl.scrollHeight + " vs " + tbl.clientHeight);

    // ---------- 一、滚到中间，改一格页号 ----------
    tbl.scrollTop = 260;
    box.scrollTop = 120;
    await sleep(200);
    var tblTop0 = tbl.scrollTop, boxTop0 = box.scrollTop;
    tbl.__probe = "kept";           // 记住这个节点，用来判断有没有被重建

    var a = D().querySelectorAll('input.pd-pagein[data-end="0"]')[8];
    var b = D().querySelectorAll('input.pd-pagein[data-end="1"]')[8];
    ck("找到第 9 行的两个页号框", !!a && !!b);
    a.value = "200"; b.value = "210";
    a.dispatchEvent(new (W().Event)("change", {bubbles: true}));
    await sleep(1500);
    // 无头 + 虚拟时间下，滚动恢复与布局会抢跑；等它稳定再判，别抓中间态
    for (var w = 0; w < 12; w++) {
      var tt = D().querySelector(".pd-tablescroll"), bb = D().querySelector(".pd-content");
      if (tt && bb && Math.abs(tt.scrollTop - tblTop0) <= 2 &&
          Math.abs(bb.scrollTop - boxTop0) <= 2) break;
      await sleep(200);
    }

    var tbl2 = D().querySelector(".pd-tablescroll");
    var box2 = D().querySelector(".pd-content");
    var a2 = D().querySelectorAll('input.pd-pagein[data-end="0"]')[8];
    ck("页号改成 200–210 并回显", !!a2 && a2.value === "200",
       a2 ? a2.value : "none");
    ck("改完没有重建表格（页号格就地回写）", !!tbl2 && tbl2.__probe === "kept",
       tbl2 ? String(tbl2.__probe) : "none");
    ck("表格内部滚动位置保住了（不再跳回第一条）",
       Math.abs(tbl2.scrollTop - tblTop0) <= 2,
       tblTop0 + " -> " + tbl2.scrollTop);
    ck("内容区滚动位置也保住了",
       Math.abs(box2.scrollTop - boxTop0) <= 2,
       boxTop0 + " -> " + box2.scrollTop);

    // ---------- 二、再改一次（连着改不该累积漂移）----------
    var a3 = D().querySelectorAll('input.pd-pagein[data-end="0"]')[8];
    a3.value = "205";
    a3.dispatchEvent(new (W().Event)("change", {bubbles: true}));
    await sleep(2000);
    var tbl3 = D().querySelector(".pd-tablescroll");
    ck("连改第二次，位置仍然没动", Math.abs(tbl3.scrollTop - tblTop0) <= 2,
       tblTop0 + " -> " + tbl3.scrollTop);

    // ---------- 三、切页要回顶（反向规则）----------
    box2.scrollTop = 200;
    await sleep(150);
    PD.goPage("plugins");
    await sleep(1500);
    var box3 = D().querySelector(".pd-content");
    ck("切到插件页后内容区回到顶部", !box3 || box3.scrollTop === 0,
       box3 ? box3.scrollTop : "none");

    // ---------- 四、切回配置页，长表格从第一条开始 ----------
    PD.goPage("config");
    await sleep(2500);
    var tbl4 = D().querySelector(".pd-tablescroll");
    ck("切回配置页后表格从第一条开始", !!tbl4 && tbl4.scrollTop === 0,
       tbl4 ? tbl4.scrollTop : "none");

    ck("全程没有 JS 报错", ERRS.length === 0, ERRS.join(" ; "));

    // 截图：把内容区滚到这张表，再让表格内部停在中间（改过页号的那一行附近）
    if (tbl4) {
      tbl4.scrollIntoView(true);
      await sleep(300);
      tbl4.scrollTop = 260;
      await sleep(200);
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
    before = json.loads(io.open(cfg, encoding="utf-8").read())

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

    drv = os.path.join(ROOT, "web", "static", "_verify_scroll.html")
    _w(drv, DRIVER.replace("__CFG__", cfg.replace("\\", "/")))
    try:
        prof = tempfile.mkdtemp(prefix="verifyscroll_prof_")
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + prof,
               "--incognito", "--disk-cache-size=0", "--hide-scrollbars",
               "--window-size=1000,1500",
               "--virtual-time-budget=150000", "--dump-dom",
               url + "/_verify_scroll.html"]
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

        after = json.loads(io.open(cfg, encoding="utf-8").read())
        cp0 = before["categoryPages"]
        cp1 = after["categoryPages"]
        ck("第 9 个分类的页号真写进文件了（205–210）",
           cp1[8].get("first") == 205 and cp1[8].get("last") == 210, cp1[8])
        ck("分类条数没变（%d）" % len(cp0), len(cp1) == len(cp0), len(cp1))
        ck("别的分类没被牵连",
           all(cp0[i] == cp1[i] for i in range(len(cp0)) if i != 8),
           [(i, cp0[i], cp1[i]) for i in range(len(cp0)) if i != 8 and cp0[i] != cp1[i]][:2])

        try:
            cmd2 = ["--screenshot=" + SHOT if x == "--dump-dom" else x for x in cmd]
            cmd2[-1] = url + "/_verify_scroll.html"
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
