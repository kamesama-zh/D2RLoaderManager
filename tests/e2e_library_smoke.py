# -*- coding: utf-8 -*-
"""插件库页的 DOM 冒烟（快速版，不进 e2e_ui.py 主回归）。

目的是**当场验证界面真的渲染出来了**：不是「接口返回对了」，
而是浏览器里真有一行行插件、三态标记、标签、维度。

跑法：.venv/Scripts/python.exe tests/e2e_library_smoke.py
"""
import atexit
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
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def build_sandbox(tmp):
    """造一个假的游戏目录：d2rloader 三件套 + plugins/ + config/ + logs/。

    日志内容照实测样本写（`plugin_observe.py` 顶部的注释里抄的）。
    """
    game = os.path.join(tmp, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for fn in ("D2RCore.dll", "D2RLoader.dll"):
        with open(os.path.join(dl, fn), "wb") as f:
            f.write(b"MZ" + b"\0" * 200)
    # 主日志：带 BOM（实测真实日志就是带 BOM 的）
    main_log = os.path.join(dl, "logs", "d2rloader.log")
    with open(main_log, "w", encoding="utf-8-sig") as f:
        f.write("[2026-10-06 08:20:01.000] [INFO] D2RLoader v1.3.1-beta (Release)\n")
        f.write("[2026-10-06 08:20:01.500] [INFO] D2R version: 3.3.93787.\n")
        f.write("[2026-10-06 08:20:02.000] [INFO] [PLUGIN]     Auto Organize 1.2.0 by someone [global]\n")
        f.write("[2026-10-06 08:20:02.100] [INFO] 69 plugins loaded\n")
    # 一个「能用」的插件日志
    with open(os.path.join(dl, "logs", "d2rl-auto-organize.log"), "w",
              encoding="utf-8-sig") as f:
        f.write("[2026-10-06 08:20:03.101] [INFO] AutoOrganize: loaded.\n")
    # 一个「不能用」的插件日志（第一行就是唯一的 ERROR —— 带 BOM 时最容易丢）
    with open(os.path.join(dl, "logs", "d2rl-item-quality-backgrounds.log"), "w",
              encoding="utf-8-sig") as f:
        f.write("[2026-10-06 08:20:04.000] [ERROR] 拒绝：central act resolver "
                "fingerprint mismatch; plugin refused.\n")
        f.write("[2026-10-06 08:20:05.000] [INFO] something else\n")
    # 一个「还不知道」的插件：完全没有日志
    return game


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_libsmoke_")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    game = build_sandbox(tmp)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"game_dir": game}, f)

    # 把待入库的插件放进沙盒
    src = os.path.join(tmp, "src")
    os.makedirs(src, exist_ok=True)
    for nm in ("d2rl-auto-organize", "d2rl-item-quality-backgrounds",
               "d2rl-mystery-one"):
        with open(os.path.join(src, nm + ".dll"), "wb") as f:
            f.write(b"MZ" + nm.encode())

    # ---- 起后端 ----
    os.environ["D2R_DATA_DIR"] = data
    os.environ["D2R_GAME_DIR"] = game
    os.environ["D2R_BROWSER"] = "1"
    from web import api
    api.DATA_DIR = data
    api.SETTINGS_PATH = os.path.join(data, "settings.json")
    api.state.translator.cache_path = os.path.join(data, "translate_cache.json")
    api.state.translator.cache.clear()
    try:
        api.state.settings["game_dir"] = game
    except Exception:
        pass
    api.state._pm_cache.clear()
    # 范围不手动设：`find_scope(None)` 会自动挑全局（实测 `get_pm(None)` 即全局）
    pm = api.state.get_pm(None)
    print("当前范围 plugins_dir：", getattr(pm, "plugins_dir", None))
    # 入库 3 个（含一个没有日志的）
    lib = api._library()
    for nm in ("d2rl-auto-organize", "d2rl-item-quality-backgrounds",
               "d2rl-mystery-one"):
        lib.import_file(os.path.join(src, nm + ".dll"),
                        tags=["界面/显示"] if nm.endswith("organize") else None)
    api.gameproc.is_game_running = lambda *a, **k: False
    # ★ 也要打桩 which_game_process —— api._running_guard 调的是它，
    #     只打 is_game_running 会漏（实测 2026-10-07：游戏在跑时一片假红）
    api.gameproc.which_game_process = lambda *a, **k: ""

    import uvicorn
    port = free_port()
    cfg = uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    base = "http://127.0.0.1:%d" % port
    for _ in range(80):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=1).read()
            break
        except Exception:
            time.sleep(0.15)
    else:
        print("后端没起来"); return 1
    print("后端已起：", base)

    # ---- 无头浏览器 ----
    chrome = next((c for c in CHROME_CANDIDATES if os.path.isfile(c)), None)
    if not chrome:
        print("找不到 Chrome/Edge"); return 1
    probe = tempfile.mkdtemp(prefix="d2rl_libprof_")
    atexit.register(shutil.rmtree, probe, ignore_errors=True)
    # **探针页必须通过 http 访问，不能用 file://**。
    # file:// 页面里嵌 http:// 的 iframe 属跨源，同源策略会把
    # contentWindow 判为不可访问 —— 实测踩过：所有断言全红且一条数据
    # 都采集不到，看起来像界面全坏，其实是探针自己的问题。
    probe_name = "_e2e_library.html"
    probe_path = os.path.join(api.STATIC_DIR, probe_name)
    with open(probe_path, "w", encoding="utf-8") as f:
        f.write(PROBE_HTML)
    url = base + "/" + probe_name
    # `--user-data-dir` 必须是**纯路径**，不能带 `file:///` 前缀 ——
    # 带了 Chrome 起不来，returncode 21、stdout/stderr 全空，
    # 看起来像「界面全坏」，实际是探针自己的参数错了（实测踩过）。
    prof = probe
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", "--user-data-dir=" + prof,
           "--incognito", "--disk-cache-size=0",
           "--disable-application-cache",
           "--virtual-time-budget=60000", "--dump-dom", url]
    try:
        # **必须显式给 encoding="utf-8"**：不指定时 subprocess 跟随
        # 控制台代码页（本机 cp936）解码，--dump-dom 吐出的中文会变成
        # 一堆替换字符，断言全红且看不出原因（实测踩过）。
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
    finally:
        # 探针页用完即删，别留在 static 里被当成正式资源
        try:
            os.remove(probe_path)
        except OSError:
            pass
    dom = p.stdout or ""
    if "RESULT||" not in dom:
        print("=== 浏览器没产出 RESULT ===")
        print("returncode:", p.returncode)
        print("stdout 长度:", len(dom or ""), repr((dom or "")[:400]))
        print("stderr:", repr((p.stderr or "")[:800]))
        print("探针页是否还在:", os.path.isfile(probe_path))
    # **必须锚在 <div id="out"> 上**，不能只找 "RESULT||"：
    # 探针页的 <script> 源码里就含 `"RESULT||"+log.join("||")` 这段**字面文本**，
    # --dump-dom 会把 script 原样吐出来，只找关键字会匹配到源码而不是执行结果，
    # 于是解析出 0 个键、所有断言无数据地全红（实测踩过，很难一眼看出）。
    m = re.search(r'<div id="out">RESULT\|\|(.*?)</div>', dom, re.S)
    line = [m.group(0)] if m else []
    got = {}
    if line:
        for kv in line[-1].split("RESULT||")[1].split("||"):
            if "=" in kv:
                k, v = kv.split("=", 1)
                got[k] = v
    else:
        print("=== 原始 DOM（含 RESULT？）===")
        print("has RESULT:", "RESULT" in dom, " 长度:", len(dom))
        i = dom.find("RESULT")
        if i >= 0:
            print("片段:", repr(dom[max(0,i-100):i+900]))
        else:
            print(repr(dom[:900]))

    print("采集到的键数:", len(got))
    if not got and line:
        print("RESULT 行原文:", repr(line[-1][:600]))
    for k, v in sorted(got.items()):
        print(f"    {k} = {v}")
    print()
    # ---- 断言 ----
    check("页面能加载（无异常）", "EXCEPTION" not in got, got.get("EXCEPTION", "")[:200])
    check("Library 对象已挂载", got.get("has_Library") == "object", got.get("has_Library"))
    check("切到插件库页不抛错", got.get("lib_switch_ok") == "1", got.get("lib_switch_err", "")[:200])
    check("★真的渲染出了插件行", got.get("rows", "0").isdigit() and int(got.get("rows", 0)) >= 3,
          "rows=" + got.get("rows", "?"))
    check("★三态徽标都出现了（能用/不能用/还不知道）",
          got.get("state_works") == "1" and got.get("state_broken") == "1"
          and got.get("state_unknown") == "1",
          "works=%s broken=%s unknown=%s" % (got.get("state_works"),
                                             got.get("state_broken"),
                                             got.get("state_unknown")))
    check("★没日志的插件显示「还不知道」而不是「不能用」",
          got.get("mystery_label") == "还不知道", got.get("mystery_label"))
    check("★带 BOM 日志第一行的拒绝被读到了", got.get("iqb_state") == "不能用",
          got.get("iqb_state"))
    check("★三个维度都渲染了", got.get("dims") == "3", "dims=" + got.get("dims", "?"))
    check("★loader 维度读到了 1.3.1-beta", "1.3.1-beta" in got.get("loader_dim", ""),
          got.get("loader_dim"))
    check("★标签贴上了并能显示", got.get("tag_shown") == "界面/显示", got.get("tag_shown"))
    check("★预置 8 个标签都在", got.get("preset_tags") == "8", got.get("preset_tags"))
    check("★按作者分组生效", got.get("groups", "0").isdigit() and int(got.get("groups", 0)) >= 1,
          "groups=" + got.get("groups", "?"))
    check("★三态筛选能真的筛掉行", got.get("filter_broken_rows") == "1",
          "筛「不能用」后 rows=" + got.get("filter_broken_rows", "?"))
    # 勾选：既要看使用目录真多了文件，也要看界面那一行的开关真的变成 on
    check("★点勾选后使用目录真的多出该文件",
          got.get("toggle_name", "") and got.get("toggle_name") in got.get("tops_after_toggle", ""),
          "勾的是 %s，顶层有：%s" % (got.get("toggle_name"), got.get("tops_after_toggle")))
    check("★勾选后界面那一行的开关真的变成 on",
          "on" in (got.get("sw_class_new_dom") or ""), got.get("sw_class_new_dom"))
    check("★全部取消勾选后使用目录顶层空掉",
          got.get("bulk_ok") == "1" and got.get("tops_after_bulk") == "0",
          "%s /顶层剩 %s 个" % (got.get("bulk_ok"), got.get("tops_after_bulk")))
    check("★库里一个都没少（第 13 条）", got.get("lib_count_after_bulk") == "3",
          got.get("lib_count_after_bulk"))
    check("★编辑弹窗能打开且回填手填原值",
          got.get("modal_open") == "1" and got.get("modal_game_build") == "手填值",
          "%s / %s" % (got.get("modal_open"), got.get("modal_game_build")))

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


PROBE_HTML = r"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div id="out">running</div>
<iframe id="f" src="/" style="width:1400px;height:900px;border:0"></iframe>
<script>
const log = []; const push = (k,v) => log.push(k+"="+v);
const sleep = ms => new Promise(r=>setTimeout(r,ms));
document.getElementById("f").onload = () => setTimeout(run, 2500);
async function run() {
 try {
  const f = document.getElementById("f");
  const w = f.contentWindow, d = f.contentDocument;
  push("has_Library", typeof w.Library);
  try { w.switchPage("library"); await sleep(1800); push("lib_switch_ok","1"); }
  catch(e){ push("lib_switch_ok","0"); push("lib_switch_err", String(e && e.message||e)); }
  const rows = d.querySelectorAll("#page-library .lib-row");
  push("rows", rows.length);
  push("state_works", d.querySelectorAll("#page-library .lib-state.works").length ? "1":"0");
  push("state_broken", d.querySelectorAll("#page-library .lib-state.broken").length ? "1":"0");
  push("state_unknown", d.querySelectorAll("#page-library .lib-state.unknown").length ? "1":"0");
  // 没日志那个插件
  const L = w.Library;
  const mys = (L.entries||[]).find(e => /mystery/.test(e.lib_name||""));
  push("mystery_label", mys ? mys.state_label : "NOT_FOUND");
  const iqb = (L.entries||[]).find(e => /item-quality/.test(e.lib_name||""));
  push("iqb_state", iqb ? iqb.state_label : "NOT_FOUND");
  // 维度
  const dimRow = d.querySelector("#page-library .lib-row .lib-dims");
  push("dims", dimRow ? dimRow.querySelectorAll(".lib-dim").length : 0);
  const loaderDim = Array.from(d.querySelectorAll("#page-library .lib-dim"))
     .map(x=>x.textContent).filter(t=>/loader/.test(t)).join("|");
  push("loader_dim", loaderDim);
  push("tag_shown", (d.querySelector("#page-library .lib-tag")||{}).textContent||"");
  push("preset_tags", d.querySelectorAll("#page-library .lib-chip.tag").length);
  push("groups", d.querySelectorAll("#page-library .lib-group").length);
  // 三态筛选：点「不能用」那个 chip
  const brokenChip = Array.from(d.querySelectorAll("#page-library .lib-chip"))
     .find(c => /不能用/.test(c.textContent));
  if (brokenChip) { brokenChip.click(); await sleep(400); }
  push("filter_broken_rows", d.querySelectorAll("#page-library .lib-row").length);
  const allChip = Array.from(d.querySelectorAll("#page-library .lib-chip"))
     .find(c => c.textContent.trim()==="全部");
  if (allChip) { allChip.click(); await sleep(400); }
  // 真点一次勾选（第 2 条教训：断言必须真点 DOM）
  const sw = d.querySelector("#page-library .lib-row .switch");
  const nm = sw ? sw.closest(".lib-row").getAttribute("data-lib") : "";
  if (sw) { sw.click(); await sleep(2500); }
  // 勾选后使用目录顶层应真的多出这个文件
  try {
    const pl = await w.API.getPlugins(w.scopeQuery());
    push("tops_after_toggle", (pl.plugins||[]).filter(p=>p.enabled).map(p=>p.name).join(","));
  } catch(e) { push("tops_after_toggle", "ERR:"+String(e&&e.message||e).slice(0,100)); }
  push("sw_class_after", sw ? sw.className : "NO_SW");
  push("toggle_name", nm);
  // 新 DOM 里的那一行，switch 有没有变成 on（这才是「界面真的更新了」）
  const row2 = d.querySelector('#page-library .lib-row[data-lib="' + nm + '"]');
  push("sw_class_new_dom", row2 ? (row2.querySelector(".switch")||{}).className : "NO_ROW");
  // 全部取消勾选
  const un = d.getElementById("lib-btn-uncheck-all");
  if (un) { un.click(); await sleep(600);
    const okb = Array.from(d.querySelectorAll(".modal-footer .btn"))
       .find(b => /确定/.test(b.textContent));
    if (okb) okb.click();
    await sleep(2000); push("bulk_ok","1");
    const tops = await w.API.getPlugins(w.scopeQuery());
    push("tops_after_bulk", (tops.plugins||[]).filter(p=>p.enabled).length);
  }
  push("lib_count_after_bulk", (w.Library.entries||[]).length);
  // 先给某条目手填一个游戏版本，再开弹窗看有没有回填成「手填原值」
  const tgt = (w.Library.entries||[])[0];
  try {
    await w.API.libMeta({lib_name: tgt.lib_name, game_build: "手填值"});
    await w.Library.reload();
  } catch(e) { push("meta_set_err", String(e && e.message||e).slice(0,120)); }
  // ⚠️ 必须**按意图**选「编辑标签与版本」按钮（`editMetaByIndex`）。
  //   原先取 `.name` 里**第一个** `.btn-icon`，隐含前提是「第一个就是 meta 按钮」。
  //   H1 在它前面插了改名按钮（`editNameByIndex`）→ 第一个 `.btn-icon` 变成改名按钮
  //   → 打开的是「重命名插件」弹窗（里面没有 `#lib-game-build`）→ `modal_open` 无端转红。
  //   按意图选才不会被按钮增删带崩（与 `_e2e.html` 里 `f4_author_input` 同一根因、同一改法）。
  const ed = d.querySelector(
    "#page-library .lib-row .name [onclick*='Library.editMetaByIndex']");
  if (ed) { ed.click(); await sleep(600); }
  const gb = d.getElementById("lib-game-build");
  push("modal_open", gb ? "1":"0");
  push("modal_game_build", gb ? gb.value : "");
  // 清空后应回落成日志观测值（不能把观测值固化成手填值）
  if (gb) {
    const loaderBefore = (d.querySelector("#page-library .lib-dim")||{}).textContent || "";
    push("dim_shows_observed", /92777|1\.3\.1-beta|—/.test(loaderBefore) ? "1":"0");
  }
  push("close_modal", (w.closeModal(), "1"));
  push("done",1);
 } catch(e) { push("EXCEPTION", e && e.stack ? String(e.stack).slice(0,300) : String(e)); }
 document.getElementById("out").textContent = "RESULT||"+log.join("||");
}
</script></body></html>"""


if __name__ == "__main__":
    sys.exit(main())
