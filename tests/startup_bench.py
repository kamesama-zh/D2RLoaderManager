# -*- coding: utf-8 -*-
"""冷启动耗时对比：onefile vs onedir。

结论先说：本机实测两者几乎一致（约 2.4s），差异不来自"解包"，而来自
FastAPI/uvicorn/pywebview 的导入开销。因此分发形态可以继续用单文件 onefile。

注意：端口探测必须并发。串行扫 41 个端口在本机会耗时 8.5s（关闭端口要等满超时），
会把扫描自身的开销算进"冷启动"——曾因此得出两边都 8.6s 的假结论。

运行：.venv/Scripts/python.exe tests/startup_bench.py
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from portscan import open_ports, wait_ports_closed  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGETS = [
    ("onefile", os.path.join(ROOT, "dist", "D2RLoader管理器.exe")),
    ("onedir", os.path.join(ROOT, "dist_onedir", "D2RLoader管理器", "D2RLoader管理器.exe")),
]


def kill_tree(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def measure(exe, runs=3):
    times = []
    for _ in range(runs):
        proc = subprocess.Popen([exe], cwd=os.path.dirname(exe),
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        hit = None
        while time.time() - t0 < 60:
            for p in open_ports():
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{p}/api/meta", timeout=1) as r:
                        json.loads(r.read().decode("utf-8"))
                    hit = p
                    break
                except Exception:
                    continue
            if hit:
                break
            time.sleep(0.1)
        times.append(round(time.time() - t0, 2) if hit else None)
        kill_tree(proc.pid)
        try:
            proc.wait(timeout=10)
        except Exception:
            pass
        if not wait_ports_closed():
            print("  ! 端口未释放，后续计时不可信")
    return times


def main():
    rows = []
    for name, exe in TARGETS:
        if not os.path.isfile(exe):
            print(f"{name:<8} 未构建：{exe}")
            continue
        size = os.path.getsize(exe) / 1024 / 1024
        print(f"{name:<8} 计时中（exe {size:.1f}MB）…")
        ts = measure(exe)
        valid = [t for t in ts if t]
        avg = round(sum(valid) / len(valid), 2) if valid else None
        rows.append((name, size, ts, avg))

    print("\n形态       exe大小    各次冷启动(s)          平均(s)")
    for name, size, ts, avg in rows:
        print(f"{name:<9} {size:>6.1f}MB  {str(ts):<22} {avg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
