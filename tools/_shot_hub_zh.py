# -*- coding: utf-8 -*-
"""截一张「显示中文」实景图：Hub 卡片上的英文名称/摘要/标签变成中文，作者保持原文。

⚠️ 图里的译文来自**桩翻译引擎**（真实引擎要凭据 + 联网，截图环境没有）。
   桩只翻夹具里的那几条，译文是刻意造的、只为展示**界面形态**（译文带虚线底、
   悬浮可看原文）。真实运行时译文来自设置里配的翻译引擎。

产出：tests/_ui_review_shots/hub_zh.png
"""
import asyncio
import base64
import json
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as T  # noqa: E402
from tests import _probe_ui_review as R  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

OUT = os.path.join(R.OUT_DIR, "hub_zh.png")
W, H = 1280, 720
PORT = None

#: 桩译文：只说清「这里是译文、作者不动」这件事
STUB = {
    "E2E Demo 插件": "E2E 演示插件",
    "E2E Same 插件": "E2E 同款插件",
    "E2E Extra 插件": "E2E 额外插件",
    "E2E Slow 插件": "E2E 慢速插件",
    "沙盒里的假 Hub 条目": "沙盒里的假 Hub 条目（已译为中文）",
    "E2E 标签": "E2E 标签（已译）",
}


def _stub_translate(texts, **kw):
    return {t: STUB.get(t, "") for t in (texts or [])}


async def shot():
    import websockets
    chrome = R.find_chrome()
    proc = R.subprocess.Popen(
        [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
         "--no-default-browser-check", "--remote-debugging-port=13393",
         "--window-size=%d,%d" % (W, H), "about:blank"],
        stdout=R.subprocess.DEVNULL, stderr=R.subprocess.DEVNULL)
    R.atexit.register(proc.terminate)
    page_ws = None
    for _ in range(30):
        try:
            with R.urllib.request.urlopen(
                    "http://127.0.0.1:13393/json/list", timeout=2) as r:
                targets = json.loads(r.read())
            pages = [t for t in targets if t.get("type") == "page"
                     and t.get("webSocketDebuggerUrl")]
            if pages:
                page_ws = pages[0]["webSocketDebuggerUrl"]
                break
        except Exception:
            R.time.sleep(0.5)
    if not page_ws:
        raise RuntimeError("cdp page target not ready")
    async with websockets.connect(page_ws,
                                  max_size=64 * 1024 * 1024) as ws:
        cdp = R.CDP(ws)
        await cdp.send("Page.enable")
        await cdp.send("Emulation.setDeviceMetricsOverride",
                       {"width": W, "height": H, "deviceScaleFactor": 1,
                        "mobile": False})
        await cdp.send("Page.navigate", {"url": "http://127.0.0.1:%d/" % PORT})
        await asyncio.sleep(3.5)
        await cdp.eval_js('try{switchPage("library")}catch(e){}')
        await asyncio.sleep(2.5)
        await cdp.eval_js('Library.load()')
        await asyncio.sleep(3.5)
        # 打开「显示中文」
        await cdp.eval_js('try{document.getElementById("lib-hubzh-chip").click()}'
                          'catch(e){}; "ok"')
        await asyncio.sleep(5.0)
        seen = await cdp.eval_js(
            '(() => { const a = document.querySelectorAll('
            '"#page-library .lib-row.hub-only .name .hub-zh");'
            ' const b = document.querySelector('
            '"#page-library .lib-row.hub-only .lib-meta.hub-author");'
            ' return "译名=" + (a.length ? a[0].textContent : "无")'
            ' + " | 作者行=" + (b ? b.textContent.trim() : "无"); })()')
        print("页面状态：", seen)
        s = await cdp.send("Page.captureScreenshot", {"format": "png"})
        os.makedirs(R.OUT_DIR, exist_ok=True)
        with open(OUT, "wb") as f:
            f.write(base64.b64decode(s["data"]))
        print("已保存：", OUT)


def main():
    global PORT
    from web import api
    sb = T.build_sandbox()
    api.DATA_DIR = sb["data"]
    api.SETTINGS_PATH = os.path.join(sb["data"], "settings.json")
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": sb["game"],
                          "current_scope": "global", "theme": "dark"}
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    api.HUB_CLIENT_STUB = T._FakeHubForE2E()
    api.state.translator.cache_path = os.path.join(
        sb["data"], "tr_cache.json")
    api.state.translator.cache = {}
    api.state.translator.translate_batch = _stub_translate   # 桩引擎（见文件头说明）
    c = TestClient(api.app, raise_server_exceptions=False)
    print("meta ok:", c.get("/api/hub/meta").json().get("ok"))
    PORT = R.free_port()
    R.start_server(PORT)
    asyncio.run(shot())
    return 0


if __name__ == "__main__":
    sys.exit(main())
