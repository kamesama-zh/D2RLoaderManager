# -*- coding: utf-8 -*-
"""探针：**隔离**量各端点在真实环境下的耗时（2026-10-17 切页慢的问题）。

为什么必须隔离：`tools/_probe_switch_speed.py` 里看到「越切越慢」
（versions 首访 6.4s → 再访 18.7s、snapshots 0.34s → 22.3s）——
那是**排队**造成的，量不出端点本身的基数。这里起一个干净的 server，
逐个端点单独打（连续 3 次），再打一组 8 并发看**是否串行**。

用法：`./.venv/Scripts/python.exe tools/_probe_backend_bench.py`
"""
import json
import os
import sys
import threading
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tests import e2e_ui as E            # noqa: E402

PATHS = [
    "/api/game/running",
    "/api/version",
    "/api/files",
    "/api/plugins?scope=global",
    "/api/library?scope=global",
    "/api/library/unified?page=1&page_size=60&with_hub=false",
    "/api/library/config-states",
    "/api/library/unclassified",
    "/api/snapshots",
    "/api/statepacks",
    "/api/scopes",
    "/api/meta",
    "/api/mods",
    "/api/launch",
]


def one(port, p, out, i, timeout=180):
    t0 = time.time()
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, p),
                                    timeout=timeout) as r:
            r.read()
        out[i] = ("ok", round((time.time() - t0) * 1000))
    except Exception as e:                        # noqa: BLE001
        out[i] = (type(e).__name__, round((time.time() - t0) * 1000))


def main():
    real = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    from web import api
    api.OPEN_STUB = None
    api._running_guard = lambda action="此操作": None
    port = E.free_port()
    E.start_server(port)
    api.DATA_DIR = real
    api.SETTINGS_PATH = os.path.join(real, "settings.json")
    api.state.reload()
    api.state.tabs.clear()

    print("---- 单个端点（连续 3 次）----")
    first = {}
    for p in PATHS:
        ms = []
        for _ in range(3):
            o = {}
            one(port, p, o, 0)
            ms.append(o[0][1])
        first[p] = min(ms)
        print("  %-52s %s" % (p, " / ".join("%dms" % x for x in ms)))

    print("\n---- 8 并发（看是否串行；单次基线取上面最小值）----")
    for p in PATHS:
        o = {}
        ths = [threading.Thread(target=one, args=(port, p, o, i)) for i in range(8)]
        t0 = time.time()
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        wall = round((time.time() - t0) * 1000)
        ms = [o[i][1] for i in sorted(o)]
        base = first[p]
        print("  %-52s 墙钟 %6dms  单次 %5dms  并发各 %s  %s"
              % (p, wall, base, ms, "串行" if wall > base * 3 else "并行"))
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
