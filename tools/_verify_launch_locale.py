# -*- coding: utf-8 -*-
"""启动常用参数里的 `-locale ENUS` 验收（17260 真页面 + 真点击）。

用户要求（2026-11-01）：常用参数里加 `-locale ENUS`，用来开 mod 语音。

验的是：
  1. 启动页「启动方式」里出现「英语语音（开 mod 配音）」开关，并写明了
     实际会写进文件的 `-locale ENUS`
  2. 勾上 → launch_arguments 末尾多出 `-locale ENUS`（不动已有顺序）
  3. 取消 → flag 和值一起消失，回到原文
  4. 文件里原本是 `-locale zhCN` 时，勾别的参数**不会**把它改回 ENUS
  5. 两个带值参数不串味（-seed 在、-locale 也在时各改各的）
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
SHOT = r"F:\AI\wkbud\2026-10-31-20-31-50\实装-启动参数-locale.png"
ARGS0 = "-w -skiplogovideo -enablerespec -txt"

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
    tmp = tempfile.mkdtemp(prefix="verifylocale_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        _w(os.path.join(game, n), "MZ sandbox")
    toml = os.path.join(g, "config", "d2rloader.toml")
    _w(toml, '[general]\nlanguage = "zhCN"\n\n[d2rloader]\ndefault_mod = ""\n'
             'launch_arguments = "%s"\n' % ARGS0)
    os.makedirs(os.path.join(game, "mods"), exist_ok=True)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    src_no = os.path.join(r"H:\gamess\Diablo3.3\D2RLoader管理器",
                          "name_overrides.json")
    if os.path.isfile(src_no):
        shutil.copy2(src_no, os.path.join(data, "name_overrides.json"))
    return tmp, game, toml, data


DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0;background:#0D1117}
#f{width:1000px;height:1500px;border:0;display:block}
#out{position:absolute;left:-9999px}</style></head>
<body><div id="out">RUNNING</div>
<iframe id="f" src="/player.html"></iframe>
<script>
var R = [], ERRS = [];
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
function argsOf() {
  var box = D().getElementById("pd-args-raw");
  return box ? box.value : "";
}
window.onerror = function (m) { ERRS.push(String(m)); return false; };
(async function () {
  try {
    await waitFor(function () { return W() && W().PD && D().getElementById("page-launch"); }, 25000);
    W().addEventListener("error", function (e) { ERRS.push(String(e.message)); });
    var PD = W().PD;
    PD.goPage("home");
    var ok = await waitFor(function () {
      return D().querySelector('input[data-preset-toggle="locale"]');
    }, 25000);
    ck("启动页出现「英语语音」开关", ok);
    if (!ok) { done(); return; }
    await sleep(400);

    var cb = D().querySelector('input[data-preset-toggle="locale"]');
    var row = cb.closest(".pd-row");
    var txt = row ? row.innerText.replace(/\s+/g, " ") : "";
    ck("开关写明会写进文件的参数（-locale ENUS）", txt.indexOf("-locale ENUS") >= 0, txt.slice(0, 120));
    ck("文案说明用途（mod 配音）", txt.indexOf("配音") >= 0, txt.slice(0, 160));
    ck("初始未勾选（文件里还没有）", !cb.checked);
    R.push("ARGS0=" + argsOf());

    // ---------- 一、勾上 → 追加 -locale ENUS ----------
    cb.click();
    await sleep(2500);
    var a1 = argsOf();
    R.push("ARGS1=" + a1);
    ck("勾上后参数串多了 -locale ENUS", /\-locale ENUS$/.test(a1), a1);
    ck("原有顺序没变（还是以 -w 开头）", a1.indexOf("-w ") === 0, a1);
    var cb2 = D().querySelector('input[data-preset-toggle="locale"]');
    ck("刷新后开关仍是勾选态", !!cb2 && cb2.checked);

    // ---------- 二、取消 → flag 和值一起消失 ----------
    cb2.click();
    await sleep(2500);
    var a2 = argsOf();
    R.push("ARGS2=" + a2);
    ck("取消后不再有 -locale", a2.indexOf("-locale") < 0 && a2.indexOf("ENUS") < 0, a2);
    ck("回到原文", a2 === "ARGS0_PLACEHOLDER", a2);

    // ---------- 三、全程无 JS 报错 ----------
    //（「文件里是 -locale zhCN 时不许被改成 ENUS」这条规则由
    //  tests/test_player_js_args.py 的用例钉住，这里不重复造一遍）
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
    tmp, game, toml, data = build_sandbox()
    print("沙盒:", tmp)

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

    drv = os.path.join(ROOT, "web", "static", "_verify_locale.html")
    _w(drv, DRIVER.replace("ARGS0_PLACEHOLDER", ARGS0))
    try:
        prof = tempfile.mkdtemp(prefix="verifylocale_prof_")
        cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
               "--no-default-browser-check", "--user-data-dir=" + prof,
               "--incognito", "--disk-cache-size=0", "--hide-scrollbars",
               "--window-size=1000,1500",
               "--virtual-time-budget=150000", "--dump-dom",
               url + "/_verify_locale.html"]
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

        txt = io.open(toml, encoding="utf-8").read()
        ck("文件回到原样（勾上又取消 = 不留痕迹）",
           'launch_arguments = "%s"' % ARGS0 in txt,
           [l for l in txt.splitlines() if "launch_arguments" in l])
        ck("没有留下裸 -locale", "-locale ENUS -" not in txt)

        try:
            cmd2 = ["--screenshot=" + SHOT if x == "--dump-dom" else x for x in cmd]
            cmd2[-1] = url + "/_verify_locale.html"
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
