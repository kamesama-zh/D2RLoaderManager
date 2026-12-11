# -*- coding: utf-8 -*-
"""探针：整合包页（对齐）四套皮肤 + 两种宽度下的实际渲染。

## 为什么单独做一个探针

这一页是**唯一会写游戏目录**的地方，界面出错比别处更贵：
按钮点不到、结论说反了、勾选状态与实际不符，都会让玩家在没看清的情况下动手。
所以不靠「看一眼大概对」，而是量：

1. 结论条的文字（是否与后端 `clean` 一致）；
2. 每个段的标题与项数（是否与 `plan.counts` 对得上）；
3. 横向溢出（`scrollWidth > clientWidth` 即溢出，本项目历史上出过一次）；
4. 四套皮肤下关键元素的计算色（防止硬编码颜色在浅色皮肤上不可读）；
5. 截图留档（四张，人工复核用）。

## 用法

    .venv/Scripts/python.exe tools/_probe_align_page.py

游戏目录与清单用真实的那一份（`H:\\gamess\\Diablo3.3` + `release/manifest.json`），
所以出的是「玩家真的会看到的样子」。**只读，不执行对齐。**
"""
import asyncio
import atexit
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CHROME = next(p for p in [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
] if os.path.isfile(p))

PORT = 17731
DEBUG_PORT = 13413
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "docs", "_probe_align")


def _start_server():
    import uvicorn
    from web import api
    cfg = uvicorn.Config(api.app, host="127.0.0.1", port=PORT, log_level="warning")
    srv = uvicorn.Server(cfg)
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                return
        time.sleep(0.25)
    raise SystemExit("服务没起来")


JS_MEASURE = r"""JSON.stringify((() => {
  const out = {skin: document.documentElement.getAttribute('data-skin')};
  const body = document.getElementById('pd-align-body');
  out.hasBody = !!body;
  if (!body) return JSON.stringify(out);
  // 状态：还在骨架屏 / 已经出内容 / 出错了
  out.state = body.querySelector('.pd-skel') ? 'loading'
            : (body.querySelector('.pd-al-sum') ? 'ready' : 'other');
  const sum = body.querySelector('.pd-al-sum');
  out.summary = sum ? {
    cls: sum.className,
    t1: (sum.querySelector('.t1')||{}).textContent || '',
    t2: ((sum.querySelector('.t2')||{}).textContent || '').slice(0, 220),
    btn: [...sum.querySelectorAll('.pd-btn')].map(b => ({
      id: b.id, text: b.textContent.trim(), disabled: !!b.disabled,
      w: Math.round(b.getBoundingClientRect().width),
      h: Math.round(b.getBoundingClientRect().height)}))
  } : null;
  out.segs = [...body.querySelectorAll('.pd-al-seg')].map(s => ({
    key: s.dataset.seg,
    nm: (s.querySelector('.nm')||{}).textContent || '',
    num: (s.querySelector('.num')||{}).textContent || '',
    rows: s.querySelectorAll('.pd-al-row').length,
    open: s.classList.contains('open')
  }));
  // 勾选行的实际状态
  out.sel = {
    rows: body.querySelectorAll('.pd-al-row.sel').length,
    on: body.querySelectorAll('.pd-al-row.sel.on').length,
    numText: (document.getElementById('pd-al-selnum')||{}).textContent || ''
  };
  // ★ 候选行的三列文本：路径 / 说明 / 大小。
  //   这里是抓「说明列被文件数占掉」「分组名在每行重复」两类问题的地方 ——
  //   两者都只能靠量文本发现，靠肉眼很容易漏。
  out.candRows = [...body.querySelectorAll('.pd-al-row.sel')].slice(0, 4).map(r => ({
    p: (r.querySelector('.p')||{}).textContent || '',
    why: (r.querySelector('.why')||{}).textContent || '',
    sz: (r.querySelector('.sz')||{}).textContent || '',
    grp: (r.querySelector('.grp')||{}).textContent || '',
    h: Math.round(r.getBoundingClientRect().height)
  }));
  // ★ 结论条 t1/t2 是否各占一行：比 y 坐标，不看换行符（换行符不代表渲染换行）
  const t1 = sum && sum.querySelector('.t1'), t2 = sum && sum.querySelector('.t2');
  out.sumLines = (t1 && t2)
    ? {t1Bottom: Math.round(t1.getBoundingClientRect().bottom),
       t2Top: Math.round(t2.getBoundingClientRect().top),
       stacked: t2.getBoundingClientRect().top >= t1.getBoundingClientRect().bottom - 2}
    : null;
  // 溢出检查：内容区与本页所有段
  const bx = document.querySelector('.pd-content');
  out.overflow = {content: bx ? {c: bx.clientWidth, s: bx.scrollWidth} : null,
                  body: {c: body.clientWidth, s: body.scrollWidth}};
  out.overflowSegs = [...body.querySelectorAll('.pd-al-seg, .pd-al-sum')]
    .filter(e => e.scrollWidth > e.clientWidth + 1)
    .map(e => ({cls: e.className, c: e.clientWidth, s: e.scrollWidth}));
  // 关键颜色的实际计算值（防止硬编码颜色在浅色皮肤下不可读）
  const pick = e => e ? getComputedStyle(e) : null;
  const g = (sel, prop) => { const e = body.querySelector(sel); const s = pick(e);
                             return s ? s[prop] : null; };
  out.colors = {
    t1: g('.pd-al-sum .t1', 'color'),
    t2: g('.pd-al-sum .t2', 'color'),
    segNm: g('.pd-al-seg .nm', 'color'),
    rowPath: g('.pd-al-row .p', 'color'),
    rowSz: g('.pd-al-row .sz', 'color'),
    cardBg: g('.pd-al-seg', 'backgroundColor'),
    barFill: g('.pd-al-bar', 'backgroundColor')
  };
  // 可读性：路径文字与卡片背景的对比（白底白字会被抓出来）
  return out;
})())"""


def _value_of(res):
    """从 CDP `Runtime.evaluate` 的返回里取出真正的值。

    ★ 这里踩过一次：普通对象带 `returnByValue` 时 `result.value` 已经是 dict，
    **只有**表达式返回字符串（历史版本用 `JSON.stringify` 包了一层）时才是 str。
    统一处理两种情况，否则 dict 会被当 str 再 `json.loads` 一次 → 全部报错。
    """
    val = (res.get("result") or {}).get("value")
    if isinstance(val, str):
        try:
            return json.loads(val)
        except ValueError:
            return {"raw": val}
    return val


async def _run():
    import websockets
    proc = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                             "--remote-debugging-port=%d" % DEBUG_PORT, "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(proc.terminate)
    ws = None
    for _ in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % DEBUG_PORT,
                                        timeout=2) as r:
                pages = [t for t in json.loads(r.read()) if t.get("type") == "page"]
            if pages:
                ws = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:              # noqa: BLE001
            time.sleep(0.5)
    if not ws:
        raise SystemExit("连不上无头浏览器")
    os.makedirs(OUT, exist_ok=True)
    async with websockets.connect(ws, max_size=64 * 1024 * 1024) as c:
        n = 0

        async def cmd(m, p=None):
            nonlocal n
            n += 1
            await c.send(json.dumps({"id": n, "method": m, "params": p or {}}))
            while True:
                msg = json.loads(await c.recv())
                if msg.get("id") == n:
                    return msg.get("result", {})

        await cmd("Page.enable")
        await cmd("Runtime.enable")
        results = {}

        async def _wait_ready(timeout=25.0):
            """等这一页真的渲染出结论条（而不是停在骨架屏）。

            计划要先扫 8,000 个文件的 sha256（本机 8-12 秒），加上首屏资源，
            固定 sleep 很容易量到骨架屏 —— 第一次就是这么假绿的。
            """
            t0 = time.time()
            while time.time() - t0 < timeout:
                r = await cmd("Runtime.evaluate", {
                    "expression": "(()=>{const b=document.getElementById('pd-align-body');"
                                  "return b? (b.querySelector('.pd-al-sum')?'ready':"
                                  "(b.querySelector('.pd-skel')?'loading':'other')):'none';})()",
                    "returnByValue": True})
                st = (r.get("result") or {}).get("value")
                if st == "ready":
                    return True
                await asyncio.sleep(0.4)
            return False

        for skin in ("focus", "minimal", "warm", "glass"):
            await cmd("Emulation.setDeviceMetricsOverride",
                      {"width": 1280, "height": 860, "deviceScaleFactor": 1,
                       "mobile": False})
            await cmd("Page.navigate",
                      {"url": "http://127.0.0.1:%d/player.html#align" % PORT})
            ready = await _wait_ready()
            # 切皮肤：走 PD.applySkin 的真实路径（不是直接改属性）
            await cmd("Runtime.evaluate",
                      {"expression": "try{PD.applySkin('%s', true)}catch(e){}" % skin})
            # 确保停在整合包页（hash 直达可能还没跑完 init）
            await cmd("Runtime.evaluate",
                      {"expression": "try{PD.goPage('align')}catch(e){}"})
            if not ready:
                ready = await _wait_ready()
            await asyncio.sleep(0.6)
            r = await cmd("Runtime.evaluate",
                          {"expression": JS_MEASURE, "returnByValue": True})
            val = _value_of(r)
            results[skin] = val if isinstance(val, dict) else {"error": r}
            results[skin]["ready"] = ready
            shot = await cmd("Page.captureScreenshot", {"format": "png"})
            import base64
            p = os.path.join(OUT, "align-%s.png" % skin)
            with open(p, "wb") as f:
                f.write(base64.b64decode(shot.get("data") or ""))
            results[skin]["screenshot"] = p

        # 窄窗口（玩家把窗口缩到 1024 宽）单独量一次溢出
        await cmd("Emulation.setDeviceMetricsOverride",
                  {"width": 1024, "height": 720, "deviceScaleFactor": 1, "mobile": False})
        await cmd("Page.navigate",
                  {"url": "http://127.0.0.1:%d/player.html#align" % PORT})
        await _wait_ready()
        await asyncio.sleep(0.6)
        r = await cmd("Runtime.evaluate",
                      {"expression": JS_MEASURE, "returnByValue": True})
        val = _value_of(r)
        results["narrow-1024"] = val if isinstance(val, dict) else {"error": r}
        shot = await cmd("Page.captureScreenshot", {"format": "png"})
        import base64
        p = os.path.join(OUT, "align-narrow-1024.png")
        with open(p, "wb") as f:
            f.write(base64.b64decode(shot.get("data") or ""))
        results["narrow-1024"]["screenshot"] = p

        print(json.dumps(results, ensure_ascii=False, indent=1))
        with open(os.path.join(OUT, "measure.json"), "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)


def main():
    _start_server()
    asyncio.run(_run())


if __name__ == "__main__":
    main()
