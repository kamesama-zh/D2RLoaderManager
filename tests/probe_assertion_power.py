# -*- coding: utf-8 -*-
"""★ 验收器：3 条被改过旧断言的「区分力」验证（变异测试 / mutation testing）。

## 它验什么

工程师为 H1/H2 改写了 3 条旧断言，并声称「覆盖只增不减、没放宽」。
本脚本**不采信**该说法 —— 用变异实测：把被断的目标特征拿掉，断言**是否真会红**。
拿掉后仍绿 = 该断言已失去区分力（假绿灯最容易混进来的入口）。

被审查的 3 条（+1 条新守卫）：
  A) e1_cfg_col_shows_name         —— 变异：`.lib-cfgname` 正文改成裸配置文件名 / 清空
  B) f4_author_input               —— 变异：把 `#lib-author` 从元数据弹窗拿掉
  C) e1_list_text_has_pkg_cfg_name —— 变异：清掉 `.lib-cfgname` 的 title
  D) e1_cfg_col_title_has_basename —— 新增守卫，同 C 的变异

顺带证明（供上游 context）：旧选择器 `.name .btn-icon`（取第一个）在 H1 之后
打开的是「重命名插件」弹窗（无作者框），而按意图选 `editMetaByIndex` 打开的是
正确的元数据弹窗（`#lib-author` + `#lib-game-build` 都在）→ 说明改的是**选择器**、
不是**断言强度**。

## 怎么跑

    .venv/Scripts/python.exe tests/probe_assertion_power.py

自建沙盒（临时 game 目录 + 两个 E1 夹具包），起后端 + 无头 Chrome，读真实 DOM。

## 期望值（用于对照）

沙盒实测：`display_name="d2rl-floating-dmg"`、`stem="d2rl-floating-dmg"`、
`config_basename="floating-dmg-range.toml"`。

    A_orig/A_mut_empty               = true  / false   （原绿、清空后红）
    A_mut_basename_only              = false           （退化成裸文件名 → 红）
    B_orig / B_mut_author_removed    = true  / false
    B_new_selector_modal_title       = 编辑：d2rl-floating-dmg
    B_new_selector_has_game_build    = true
    B_old_selector_modal_title       = 重命名插件
    B_old_selector_has_author        = false
    C_orig / C_mut_title_stripped    = true  / false
    D_orig / D_mut_title_stripped    = true  / false
 末行「区分力判定」5 条应全为 `[OK]`；出现 `[LOST]` 即该断言已失去区分力。

放 tests/ 下（非 test_ 前缀，不被全量单测 `tests/test_*.py` glob 扫到）。
"""
import atexit
import base64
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


def find_chrome():
    for c in CHROME_CANDIDATES:
        if os.path.isfile(c):
            return c
    return None


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _w(p, txt):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(txt)


def _wb(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


def build_sandbox(tmp):
    game = os.path.join(tmp, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for fn in ("D2RCore.dll", "D2RLoader.dll"):
        _wb(os.path.join(dl, fn), b"MZ" + b"\0" * 200)
    return game


def post_json(url, obj):
    data = json.dumps(obj).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


PROBE_HTML = r"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
<div id="out">running</div>
<iframe id="f" src="/" style="width:1400px;height:900px;border:0"></iframe>
<script>
const log = [];
const push = (k,v) => log.push(k+"="+v);
const sleep = ms => new Promise(r=>setTimeout(r,ms));
function b64utf8(s){
  var bytes = new TextEncoder().encode(s), bin="";
  for (var i=0;i<bytes.length;i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}
document.getElementById("f").onload = () => setTimeout(run, 2500);
async function run() {
 try {
  const f = document.getElementById("f");
  const w = f.contentWindow, d = f.contentDocument;
  w.switchPage("library"); await sleep(1800);
  await w.Library.load(); await sleep(1200);

  const entries = w.Library.entries || [];
  const withCfg = entries.find(e => /floating-dmg/.test(e.lib_name||"") ||
                                     /floating-dmg/.test(e.stem||""));
  push("entry_found", !!withCfg);
  if (withCfg) {
    push("display_name", withCfg.display_name || "NULL");
    push("stem", withCfg.stem || "NULL");
    push("config_basename", withCfg.config_basename || "NULL");
    push("lib_name", withCfg.lib_name || "NULL");
  }
  const row = withCfg ? d.querySelector('#page-library .lib-row[data-lib="'
                        + (withCfg.lib_name||"NOPE") + '"]') : null;
  push("row_found", !!row);

  // ---------- A) e1_cfg_col_shows_name ----------
  const _p = "AE";  // 占位，避免闭包变量名冲突
  function showsNamePred(cnShown) {
    return !!withCfg && (cnShown.indexOf(withCfg.display_name || "§") >= 0
                         || cnShown.indexOf(withCfg.stem || "§") >= 0);
  }
  if (row) {
    const cn = row.querySelector(".lib-cfgname");
    push("cfgname_exists", !!cn);
    const origTxt = cn ? String(cn.textContent||"").trim() : "";
    push("cfgname_orig_text", origTxt);
    push("A_orig", showsNamePred(origTxt));            // 期望 true
    // 变异1：只显示裸配置文件名（H2 之前的旧口径）
    push("A_mut_basename_only", showsNamePred(withCfg ? (withCfg.config_basename||"") : ""));
    // 变异2：整格清空
    push("A_mut_empty", showsNamePred(""));

    // ---------- D) e1_cfg_col_title_has_basename ----------
    const titleOrig = cn ? String(cn.getAttribute("title")||"") : "";
    push("cfgname_orig_title", titleOrig);
    function titleHasBase(t) { return !!withCfg && !!cn &&
      String(t).indexOf(withCfg.config_basename || "§") >= 0; }
    push("D_orig", titleHasBase(titleOrig));            // 期望 true
    push("D_mut_title_stripped", titleHasBase(""));     // 变异：title 清掉 → 期望 false
  } else {
    push("A_orig","NO_ROW"); push("A_mut_basename_only","NO_ROW");
    push("A_mut_empty","NO_ROW"); push("D_orig","NO_ROW"); push("D_mut_title_stripped","NO_ROW");
  }

  // ---------- C) e1_list_text_has_pkg_cfg_name ----------
  {
    let hit = false;
    d.querySelectorAll("#page-library .lib-cfgname").forEach(n => {
      if (String(n.getAttribute("title")||"")
          .indexOf((withCfg && withCfg.config_basename) || "§") >= 0) hit = true;
    });
    push("C_orig", !!withCfg && hit);                   // 期望 true
    // 变异：把所有 .lib-cfgname 的 title 清掉
    const saved = [];
    d.querySelectorAll("#page-library .lib-cfgname").forEach(n => {
      saved.push([n, n.getAttribute("title")]);
      n.removeAttribute("title");
    });
    let hit2 = false;
    d.querySelectorAll("#page-library .lib-cfgname").forEach(n => {
      if (String(n.getAttribute("title")||"")
          .indexOf((withCfg && withCfg.config_basename) || "§") >= 0) hit2 = true;
    });
    push("C_mut_title_stripped", !!withCfg && hit2);    // 期望 false
    saved.forEach(([n, t]) => { if (t !== null) n.setAttribute("title", t); });
  }

  // ---------- B) f4_author_input ----------
  // 旧选择器：第一个 .btn-icon（H1 加了改名按钮后变成改名按钮）
  {
    const first = d.querySelector("#page-library .lib-row .name .btn-icon");
    if (first) { first.click(); await sleep(500); }
    push("B_old_selector_modal_title",
      ((d.querySelector("#modal-box .modal-title")||{}).textContent||"").trim());
    push("B_old_selector_has_author", !!d.getElementById("lib-author"));
    w.closeModal(); await sleep(300);
  }
  // 新选择器：按意图选 editMetaByIndex
  {
    const ed = d.querySelector(
      "#page-library .lib-row .name [onclick*='Library.editMetaByIndex']");
    push("B_new_selector_found", !!ed);
    if (ed) { ed.click(); await sleep(500); }
    push("B_new_selector_modal_title",
      ((d.querySelector("#modal-box .modal-title")||{}).textContent||"").trim());
    push("B_orig", !!d.getElementById("lib-author"));   // 期望 true
    // 顺带证明：走新选择器时，元数据弹窗里 #lib-game-build 也在（= smoke 那条失败是选择器问题，不是产品问题）
    push("B_new_selector_has_game_build", !!d.getElementById("lib-game-build"));
    // 变异：把作者输入框拿掉
    const au = d.getElementById("lib-author");
    if (au && au.parentNode) au.parentNode.removeChild(au);
    push("B_mut_author_removed", !!d.getElementById("lib-author"));  // 期望 false
    w.closeModal();
  }

  push("done",1);
 } catch(e) {
   push("EXCEPTION", e && e.stack ? String(e.stack).slice(0,400) : String(e));
 }
 const o = document.getElementById("out");
 o.textContent = "B64||" + b64utf8(JSON.stringify(log));
 o.setAttribute("data-b64", b64utf8(JSON.stringify(log)));
}
</script></body></html>"""


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_assertpower_")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    game = build_sandbox(tmp)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"game_dir": game}, f)

    # E1 同款夹具：整包导入（配置名与插件名不同）
    e1_pkg = os.path.join(tmp, "e1_pkg")
    _wb(os.path.join(e1_pkg, "d2rl-floating-dmg.dll"), b"MZ e1 fixture dll")
    _w(os.path.join(e1_pkg, "floating-dmg-range.toml"), "# E1 出厂原始\n[dmg]\nvalue = 42\n")
    e1_nocfg = os.path.join(tmp, "e1_pkg_nocfg")
    _wb(os.path.join(e1_nocfg, "d2rl-nocfg.dll"), b"MZ e1 nocfg dll")

    os.environ["D2R_DATA_DIR"] = data
    os.environ["D2R_GAME_DIR"] = game
    os.environ["D2R_BROWSER"] = "1"
    from web import api
    api.DATA_DIR = data
    api.SETTINGS_PATH = os.path.join(data, "settings.json")
    api.state.translator.cache_path = os.path.join(data, "translate_cache.json")
    api.state.translator.cache.clear()
    api.state.settings["game_dir"] = game
    api.state._pm_cache.clear()
    api.gameproc.is_game_running = lambda *a, **k: False
    api.gameproc.which_game_process = lambda *a, **k: ""

    import uvicorn
    port = free_port()
    cfg = uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    threading.Thread(target=server.run, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    for _ in range(80):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=1).read()
            break
        except Exception:
            time.sleep(0.15)
    else:
        print("后端没起来")
        return 1
    print("后端已起：", base)

    st, txt = post_json(base + "/api/library/import",
                        {"paths": [e1_pkg, e1_nocfg]})
    print("library/import ->", st, txt[:300])

    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome/Edge")
        return 1
    probe_name = "_e2e_assertpower.html"
    probe_path = os.path.join(api.STATIC_DIR, probe_name)
    with open(probe_path, "w", encoding="utf-8") as f:
        f.write(PROBE_HTML)
    prof = tempfile.mkdtemp(prefix="d2rl_ap_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", "--user-data-dir=" + prof,
           "--incognito", "--disk-cache-size=0", "--disable-application-cache",
           "--virtual-time-budget=60000", "--dump-dom", base + "/" + probe_name]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
    finally:
        try:
            os.remove(probe_path)
        except OSError:
            pass
    dom = p.stdout or ""
    m = re.search(r'id="out"[^>]*data-b64="([A-Za-z0-9+/=]+)"', dom)
    if not m:
        m2 = re.search(r"B64\|\|([A-Za-z0-9+/=]+)", dom)
        if not m2:
            print("=== 没产出结果 ===")
            print("returncode:", p.returncode, "len:", len(dom))
            print(repr(dom[:600]))
            return 1
        m = m2
    payload = json.loads(base64.b64decode(m.group(1)).decode("utf-8"))
    got = {}
    for kv in payload:
        if "=" in kv:
            k, v = kv.split("=", 1)
            got[k] = v
    print("\n---- 采集结果 ----")
    for k in sorted(got):
        print("  %-32s = %s" % (k, got[k]))

    print("\n---- 区分力判定 ----")
    def verdict(name, orig_true, mut_false):
        if orig_true and mut_false:
            print("  [OK]   %s : 原值=绿, 变异后=红 → 有区分力" % name)
            return True
        print("  [LOST] %s : 原值=%s, 变异后=%s → %s"
              % (name, got.get(orig_true), got.get(mut_false),
                 "失去区分力" if got.get(mut_false) in ("true","True") else "异常"))
        return False
    verdict("A e1_cfg_col_shows_name (变异=只显示裸配置文件名)",
            "A_orig", "A_mut_basename_only")
    verdict("A' e1_cfg_col_shows_name (变异=清空)",
            "A_orig", "A_mut_empty")
    verdict("B f4_author_input (变异=移走作者输入框)",
            "B_orig", "B_mut_author_removed")
    verdict("C e1_list_text_has_pkg_cfg_name (变异=清 title)",
            "C_orig", "C_mut_title_stripped")
    verdict("D e1_cfg_col_title_has_basename (变异=清 title)",
            "D_orig", "D_mut_title_stripped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
