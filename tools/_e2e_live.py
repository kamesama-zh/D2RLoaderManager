# -*- coding: utf-8 -*-
"""E2E「卡顿定位」活体探针（2026-10-14）。

背景：`tests/e2e_ui.py` 的沙盒段**间歇性**卡死（同一份代码，有时 11.7s 跑完，
有时 >900s 顶爆超时）。`--dump-dom` 只在最后吐一次结果，卡住时什么都看不到。

本探针换一套机制做诊断：
  - 用 CDP 连真实 headless Chrome（**不用 --virtual-time-budget**，走真实时钟），
  - 注入一个 fetch 追踪器到**所有 frame**（应用在 iframe 里），
  - 每秒轮询「最后完成的断言键 + 在途 fetch 列表」，
  - 卡住时立刻能看出**卡在哪一步、有没有未返回的请求**。

用法：`./.venv/Scripts/python.exe tools/_e2e_live.py`
可选环境变量：
  D2RL_LIVE_TIMEOUT=180   卡多久算卡死（秒）
  D2RL_LIVE_VTIME=1       改用 CDP 虚拟时间（复现 --virtual-time-budget 行为）
"""
import asyncio
import json
import os
import re
import subprocess
import sys
import threading
import socket
import time
import urllib.request
import atexit
import tempfile
import shutil

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as E          # noqa: E402  复用沙盒构造与起服务的逻辑

CHROME = E.find_chrome()
DEBUG_PORT = 13399


# 注入到每个新 frame 的 fetch 追踪器（应用在 iframe 里，也要覆盖到）。
INJECT = r"""
(function () {
  if (window.__ft) return;
  window.__ft = 1;
  window.__inflight = [];
  window.__fetchLog = [];
  var orig = window.fetch ? window.fetch.bind(window) : null;
  if (!orig) return;
  window.fetch = function () {
    var a = arguments;
    var url = String(a[0] && a[0].url ? a[0].url : a[0]);
    var rec = { url: url, t: Date.now(), done: false };
    window.__inflight.push(rec);
    window.__fetchLog.push(rec);
    if (window.__fetchLog.length > 80) window.__fetchLog.shift();
    var fin = function () {
      rec.done = true; rec.ms = Date.now() - rec.t;
      var i = window.__inflight.indexOf(rec);
      if (i >= 0) window.__inflight.splice(i, 1);
    };
    return orig.apply(this, a).then(function (r) { fin(); return r; },
                                    function (e) { fin(); rec.err = String(e && e.message || e); throw e; });
  };
})();
"""


def _setup_sandbox():
    """完全照 tests/e2e_ui.py:main() 的沙盒段配置（只保留必要的部分）。"""
    from web import api

    api.state.translator.cache_path = os.path.join(
        tempfile.gettempdir(), "d2rl_e2e_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None

    sb = E.build_sandbox()
    h6bool = E._read_bool(sb["h6copy"])
    api.DATA_DIR = sb["data"]
    api.SETTINGS_PATH = os.path.join(sb["data"], "settings.json")
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": sb["game"],
                          "current_scope": "global", "theme": "dark"}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()
    api.state.tabs.clear()

    _ALLOW = {"d2rloader", "d2rl-tester-p00", "d2rl-onceonly-ccc",
              "d2rl-quote-test"}
    _ALLOW.update("d2rl-tester-p%02d" % i for i in range(32))

    def _stub(texts, **kw):
        return {t: ("中:" + t if t in _ALLOW else "") for t in (texts or [])}

    api.state.translator.translate_batch = _stub
    api.state.translator.cache = {}
    eng = api.state.settings.get("engine", "baidu")
    tgt = api.state.settings.get("target_lang", "zh")
    api.state.translator.cache[api.state.translator.cache_key(eng, tgt, "d2rl-tester-p00")] = "测试零号"
    api.state.translator.cache[api.state.translator.cache_key(eng, tgt, "general")] = "通用"
    # 游戏可能在跑：闸门只短路沙盒段，真实数据不碰
    api._running_guard = lambda action="此操作": None

    url = ("http://127.0.0.1:%d/_e2e.html?mode=sandbox"
           "&h6toml=%s&h6bool=%s&relzip=%s&emptypack=%s&e1pkg=%s"
           "&e1pkgnocfg=%s&uncpkg=%s&i5base=%s") % (
        _PORT, urllib.parse.quote(sb["h6copy"]), h6bool,
        urllib.parse.quote(sb["zip_path"]), urllib.parse.quote(sb["epack"]),
        urllib.parse.quote(sb["e1_pkg"]), urllib.parse.quote(sb["e1_pkg_nocfg"]),
        urllib.parse.quote(sb["unc_pkg"]), urllib.parse.quote(sb["i5base"]))
    return sb, url


import urllib.parse  # noqa: E402  (放在 _setup_sandbox 之后也行)

_PORT = None


async def main():
    global _PORT
    import websockets

    _PORT = E.free_port()
    E.start_server(_PORT)
    sb, url = _setup_sandbox()

    timeout = float(os.environ.get("D2RL_LIVE_TIMEOUT", "180"))
    use_vtime = os.environ.get("D2RL_LIVE_VTIME") == "1"
    # ★ 最关键的一档：完全照 run_e2e 的命令行（含 --virtual-time-budget --dump-dom），
    #   只额外挂一个调试端口，好边跑边看。这才是**忠实复现**卡死的那条路径。
    cmdflags = os.environ.get("D2RL_LIVE_CMDFLAGS") == "1"
    # ★ 「事后验尸」：跑之前**完全不打扰**，等它卡住了再连进去读一眼。
    #   为什么必须等卡住才读：CDP 轮询会给虚拟时钟「递活」，把卡死戳活
    #   （实测：一边轮询一边跑，4/4 全过；不轮询，2/6 卡死）。
    postmortem = os.environ.get("D2RL_LIVE_POSTMORTEM") == "1"

    common = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
              "--no-default-browser-check", "--incognito",
              "--disable-application-cache"]
    prof = None
    dump_path = None
    _budget = os.environ.get("D2RL_E2E_VTIME_BUDGET") or "120000"
    if cmdflags:
        prof = tempfile.mkdtemp(prefix="cv_e2e_live_prof_")
        atexit.register(shutil.rmtree, prof, ignore_errors=True)
        # 抓 stdout（= --dump-dom 吐出来的 DOM），跑完直接判「有没有 RESULT、多少项」
        _fd, dump_path = tempfile.mkstemp(prefix="cv_e2e_live_dump_", suffix=".html")
        atexit.register(os.unlink, dump_path)
        common += ["--user-data-dir=" + prof, "--disk-cache-size=0",
                   "--virtual-time-budget=%s" % _budget, "--dump-dom",
                   "--remote-debugging-port=%d" % DEBUG_PORT, url]
    else:
        common += ["--remote-debugging-port=%d" % DEBUG_PORT, "about:blank"]
    _out = open(dump_path, "wb") if dump_path else subprocess.DEVNULL
    proc = subprocess.Popen(common, stdout=_out, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)

    ws_url = None
    for _ in range(40):
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % DEBUG_PORT, timeout=2) as r:
                pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
            if pages:
                ws_url = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            time.sleep(0.4)
    if not ws_url:
        print("✗ 连不上 Chrome 调试端口")
        return 1

    async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as c:
        n = 0

        async def cmd(m, p=None, timeout_s=20):
            nonlocal n
            n += 1
            mid = n
            await c.send(json.dumps({"id": mid, "method": m, "params": p or {}}))
            t0 = time.time()
            while True:
                msg = json.loads(await c.recv())
                if msg.get("id") == mid:
                    return msg.get("result", {})
                if time.time() - t0 > timeout_s:
                    return {"__timeout__": True}

        await cmd("Page.enable")
        await cmd("Runtime.enable")
        if not postmortem:
            await cmd("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})

        if use_vtime:
            await cmd("Emulation.setVirtualTimePolicy",
                      {"policy": "pauseIfNetworkFetchesPending",
                       "budget": 120000, "maxVirtualTimeTaskStarvationCount": 10000})

        if not cmdflags:
            await cmd("Page.navigate", {"url": url})

        # ---- 事后验尸：先完全不打扰，等到确认卡住了再读一眼 ----
        if postmortem:
            wait_s = float(os.environ.get("D2RL_LIVE_WAIT", "30"))
            print("等待 %ss（其间不打扰）…" % wait_s)
            await asyncio.sleep(wait_s)
            if proc.poll() is not None:
                print("✓ Chrome 在 %ss 内已退出 —— 未卡死" % wait_s)
                shutil.rmtree(sb["tmp"], ignore_errors=True)
                return 0
            pm = (r"JSON.stringify((function(){"
                  r"var f=document.getElementById('f');var w=f&&f.contentWindow;"
                  r"var d=null;try{d=w&&w.document;}catch(e){d=null;}"
                  r"var ed=w&&w.Editor;var out={};"
                  r"out.last=window.__e2eLast||'(none)';"
                  r"out.n=(window.__e2eLog||[]).length;"
                  r"out.outTxt=((document.getElementById('out')||{}).textContent||'').slice(0,30);"
                  r"out.wsReady=ed&&ed.ws?ed.ws.readyState:-1;"
                  r"out.scanning=ed?!!ed._scanning:null;"
                  r"out.page=w&&w.App?w.App.currentPage:'?';"
                  r"out.iframeState=d?d.readyState:'(null)';"
                  r"return out;})())")
            r = await cmd("Runtime.evaluate",
                          {"expression": pm, "returnByValue": True}, timeout_s=15)
            v = r.get("result", {}).get("value")
            print("\n===== 验尸结果（卡死 %.0fs 后读取）=====" % wait_s)
            if v:
                info = json.loads(v)
                print("  最后完成的断言 : %s （共 %d 项）" % (info["last"], info["n"]))
                print("  #out 内容      : %r" % info["outTxt"])
                print("  Editor.ws 状态 : %s  (0=CONNECTING 1=OPEN 2=CLOSING 3=CLOSED -1=无)"
                      % info["wsReady"])
                print("  Editor._scanning: %s | 当前页: %s | iframe: %s"
                      % (info["scanning"], info["page"], info["iframeState"]))
            else:
                print("  读不到（页面无响应）")
            print("=" * 40)
            try:
                await cmd("Browser.close", timeout_s=3)
            except Exception:
                pass
            shutil.rmtree(sb["tmp"], ignore_errors=True)
            return 0

        # 轮询进度
        expr = (r"JSON.stringify((function(){"
                r"var f=document.getElementById('f');var w=f&&f.contentWindow;"
                r"var d=null;try{d=w&&w.document;}catch(e){d=null;}"
                r"return {"
                r" last: window.__e2eLast||'(none)',"
                r" n: (window.__e2eLog||[]).length,"
                r" outerInit: !!window.__e2eLog,"
                r" ftOuter: !!window.__ft,"
                r" ftFrame: !!(w&&w.__ft),"
                r" iframeReady: !!d,"
                r" iframeState: d?d.readyState:'(null)',"
                r" iframeUrl: d?String(d.location.href).slice(0,50):'(null)',"
                r" done: !!(document.getElementById('out')||{}).textContent &&"
                r"       document.getElementById('out').textContent.indexOf('RESULT||')===0,"
                r" inflight: (w&&w.__inflight)?w.__inflight.map(function(r){return r.url;}):null,"
                r" recent: (w&&w.__fetchLog)?w.__fetchLog.slice(-8).map(function(r){"
                r"   return {u:r.url, ms:r.ms, err:r.err};}):null"
                r"};})())")

        t_start = time.time()
        last_n = -1
        stall_start = None
        while True:
            await asyncio.sleep(1.5)
            el = time.time() - t_start
            if cmdflags and proc.poll() is not None:
                print("\n✓ Chrome 已正常退出（t=%.1fs，dump 完成）—— 未卡死" % el)
                break
            try:
                r = await cmd("Runtime.evaluate",
                              {"expression": expr, "returnByValue": True}, timeout_s=10)
            except Exception as ex:
                print("[t=%5.1fs] ⚠ 连接断开：%s（Chrome 多半已退出）" % (el, ex))
                break
            if "__timeout__" in r:
                print("[t=%5.1fs] ⚠ evaluate 超时（主线程被占住？）" % el)
                continue
            val = r.get("result", {}).get("value")
            if not val:
                print("[t=%5.1fs] 无进度（页面可能还没起来）" % el)
                continue
            info = json.loads(val)
            changed = info["n"] != last_n
            last_n = info["n"]
            infl = info.get("inflight")
            infl_s = "" if not infl else ("  在途=" + ",".join(infl))
            mark = "" if changed else "  ← 无进展"
            print("[t=%5.1fs] n=%-4d last=%-34s ft(O/F)=%d/%d iframe=%s%s%s"
                  % (el, info["n"], info["last"],
                     1 if info.get("ftOuter") else 0,
                     1 if info.get("ftFrame") else 0,
                     info.get("iframeUrl"), infl_s, mark))
            if info.get("done"):
                print("\n✓ 沙盒段正常跑完（t=%.1fs，%d 项）" % (el, info["n"]))
                break
            if changed:
                stall_start = None
            elif stall_start is None:
                stall_start = el
            if stall_start is not None and el - stall_start > timeout:
                print("\n" + "=" * 66)
                print("✗ 卡死：最后完成的断言 = %s，停在该组之后 %.0fs 无进展"
                      % (info["last"], el - stall_start))
                print("  ft 注入情况：外层=%s 内框=%s（False 表示注入没进那一层）"
                      % (info.get("ftOuter"), info.get("ftFrame")))
                print("  iframe 状态：ready=%s url=%s"
                      % (info.get("iframeReady"), info.get("iframeUrl")))
                print("  在途请求：", infl)
                print("  最近请求：")
                for rr in (info.get("recent") or []):
                    print("    %-46s %s" % (rr.get("u"), rr.get("ms") if rr.get("ms") is not None else "未返回"))
                print("=" * 66)
                break
            if el > 1200:
                print("✗ 超过 20 分钟仍未结束，放弃")
                break

        try:
            await cmd("Browser.close", timeout_s=3)
        except Exception:
            pass

    # ---- 跑完判一下 dump 里到底有没有 RESULT（硬证据：完成 vs 被截断）----
    if dump_path:
        try:
            proc.wait(timeout=15)
        except Exception:
            proc.kill()
        try:
            _out.close()
        except Exception:
            pass
        dom = ""
        try:
            with open(dump_path, "r", encoding="utf-8", errors="replace") as fh:
                dom = fh.read()
        except Exception:
            pass
        m = re.search(r"RESULT\|\|(.*?)</div>", dom, re.S)
        if not m:
            print("\n✗ dump 里没有 RESULT —— 脚本被截断（预算 %s 不够用）" % _budget)
        else:
            keys = [x for x in m.group(1).replace("<br>", "\n").split("||") if "=" in x]
            print("\n✓ dump 里有 RESULT：%d 项，最后一项 = %s"
                  % (len(keys), keys[-1].split("=")[0] if keys else "?"))

    shutil.rmtree(sb["tmp"], ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
