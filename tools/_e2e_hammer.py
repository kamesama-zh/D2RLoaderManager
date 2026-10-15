# -*- coding: utf-8 -*-
"""压测 `run_e2e` 本体复现卡死，并在**服务端**记录请求流水 / WebSocket 状态。

为什么在服务端记：卡死时前端已经动不了，读不到任何进度；而前后端在
**同一个 Python 进程**里，服务端的记录卡死之后照样读得到。
关键是它**不扰动虚拟时钟**（不像 CDP 轮询会把「任务饿死」戳活）。

用法：
  ./.venv/Scripts/python.exe tools/_e2e_hammer.py
环境变量：
  D2RL_HAMMER_N=6            跑几轮（默认 6）
  D2RL_E2E_UI_TIMEOUT=120    每轮超时秒数
"""
import asyncio
import os
import re
import sys
import time
import subprocess

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import socket          # noqa: E402
import threading       # noqa: E402
from tests import e2e_ui as E          # noqa: E402
import tools._e2e_live as LIVE         # noqa: E402

EVENTS = []            # 全局事件流水（HTTP 请求 + WS 开关）
WS_OPEN = {"n": 0}     # 当前打开的 WS 连接数


class Recorder:
    """最小 ASGI 中间件：记录 HTTP 请求与 WebSocket 生命周期。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        typ = scope.get("type")
        # ★ 诊断心跳：fixture 每 8 条断言发一次 /_beat?k=<断言名>。
        #   在**内存**里收下，卡死时读最后一条 = 脚本停在哪。不落盘、不碰用户 client.log。
        if typ == "http" and scope.get("path") == "/_beat":
            import urllib.parse as _up
            qs = _up.parse_qs(scope.get("query_string", b"").decode("latin1"))
            EVENTS.append({"t": time.time(), "kind": "beat", "path": "beat",
                           "state": (qs.get("k") or [""])[0]})
            body = b"ok"
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/plain"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        if typ == "http":
            rec = {"t": time.time(), "kind": "http",
                   "path": scope.get("path", ""), "q": scope.get("query_string", b"")[:80].decode("latin1"),
                   "state": "start"}
            EVENTS.append(rec)

            async def _send(m):
                if m["type"] == "http.response.start":
                    rec["state"] = "resp:%s" % m.get("status")
                elif m["type"] == "http.response.body" and not m.get("more_body"):
                    rec["state"] = "done"
                    rec["ms"] = int((time.time() - rec["t"]) * 1000)
                await send(m)

            try:
                await self.app(scope, receive, _send)
            except Exception as e:                      # noqa: BLE001
                rec["state"] = "EXC:%s" % type(e).__name__
                raise
            return

        if typ == "websocket":
            rec = {"t": time.time(), "kind": "ws",
                   "path": scope.get("path", ""), "state": "open"}
            EVENTS.append(rec)
            WS_OPEN["n"] += 1

            async def _send(m):
                if m["type"] == "websocket.close":
                    rec["state"] = "closed"
                    WS_OPEN["n"] -= 1
                await send(m)

            try:
                await self.app(scope, receive, _send)
            finally:
                if rec["state"] == "open":
                    rec["state"] = "still-open@exit"
            return

        await self.app(scope, receive, send)


def start_recording_server(port):
    import uvicorn
    from web import api
    cfg = uvicorn.Config(Recorder(api.app), host="127.0.0.1", port=port,
                         log_level="warning")
    server = uvicorn.Server(cfg)
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return server
        time.sleep(0.25)
    raise RuntimeError("服务未就绪")


def dump_events(n=28):
    print("  --- 服务端最后 %d 条事件 ---" % n)
    for e in EVENTS[-n:]:
        age = time.time() - e["t"]
        extra = ""
        if e["kind"] == "ws":
            extra = " [WS %s]" % e["state"]
        else:
            extra = " [%s%s]" % (e["state"], (" %sms" % e["ms"]) if "ms" in e else "")
        print("    -%.1fs  %-6s %-34s%s" % (age, e["kind"], e["path"], extra))
    print("  当前打开的 WebSocket 连接数：%d" % WS_OPEN["n"])


def main():
    n_runs = int(os.environ.get("D2RL_HAMMER_N", "6"))
    port = E.free_port()
    start_recording_server(port)
    LIVE._PORT = port
    _, url = LIVE._setup_sandbox()
    if os.environ.get("D2RL_HAMMER_NOWS") == "1":
        url += "&nows=1"
        print("** 已禁用翻译 WebSocket（?nows=1）")
    url += "&beat=1"          # 每 8 条断言发一次进度心跳（卡死时定位用）
    print("沙盒段 URL:", url[:110], "...")
    print("每轮超时: %ss；共 %d 轮\n"
          % (os.environ.get("D2RL_E2E_UI_TIMEOUT", "900"), n_runs))

    hang = cut = ok = 0
    for i in range(1, n_runs + 1):
        EVENTS.clear()
        WS_OPEN["n"] = 0
        t0 = time.time()
        try:
            dom = E.run_e2e(url)
        except subprocess.TimeoutExpired:
            print("RUN %d: ✗ 卡死（跑满超时 %.0fs）" % (i, time.time() - t0))
            beats = [e for e in EVENTS if e["kind"] == "beat"]
            if beats:
                print("  ★ 最后心跳 = %s（共 %d 次心跳）"
                      % (beats[-1]["state"], len(beats)))
            else:
                print("  ★ 一次心跳都没收到（说明卡在很靠前的位置）")
            dump_events(12)
            hang += 1
            print()
            continue
        dt = time.time() - t0
        m = re.search(r"RESULT\|\|(.*?)</div>", dom, re.S)
        if not m:
            print("RUN %d: ⚠ %.1fs，dump 里没有 RESULT（被截断）" % (i, dt))
            cut += 1
            continue
        keys = [x for x in m.group(1).replace("<br>", "\n").split("||") if "=" in x]
        print("RUN %d: ✓ %.1fs，RESULT %d 项，末项=%s  [WS 连接数=%d]"
              % (i, dt, len(keys), keys[-1].split("=")[0] if keys else "?",
                 WS_OPEN["n"]))
        ok += 1

    print("\n===== 汇总：完成 %d / 截断 %d / 卡死 %d =====" % (ok, cut, hang))
    return 1 if (hang or cut) else 0


if __name__ == "__main__":
    sys.exit(main())
