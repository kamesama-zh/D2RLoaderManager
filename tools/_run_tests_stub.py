# -*- coding: utf-8 -*-
"""在**游戏正开着**的时候跑全量单测（把「运行中禁止写」这道闸门临时旁路）。

为什么需要它：一批守卫用例要真的写配置文件（`/api/player/options/table-cell` 等），
而写操作会被 `_game_on()` 拦成 409。平时开发机上游戏没开，没人注意到这个前提；
一旦游戏开着，这些用例会**集体假红**（看起来像代码坏了，其实是被闸门拦住）。

旁路方式：在子进程里先把 `configview.gameproc` 的三个查询函数换成「没在跑」，
再 `runpy` 跑目标用例 —— 与 e2e_ui 里 `D2RL_E2E_STUB_RUNNING_GUARD=1` 的做法同源。

⚠ 只影响这个子进程，不改仓库、不影响正在运行的游戏。
⚠ 结论要看两类：
   - 不旁路跑：允许「运行中」相关用例变红（那是闸门在正常工作）
   - 旁路跑：必须零失败

用法：
    .venv\\Scripts\\python.exe tools\\_run_tests_stub.py            # 跑全部
    .venv\\Scripts\\python.exe tools\\_run_tests_stub.py tests\\test_x.py
"""
import glob
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WRAP = r"""
import runpy, sys
sys.path.insert(0, ROOT)
import configview.gameproc as g
g.is_game_running = lambda *a, **k: False
g.list_game_processes = lambda *a, **k: []
g._find_game_process = lambda *a, **k: ""
sys.argv = [TARGET]
try:
    runpy.run_path(TARGET, run_name="__main__")
except SystemExit as e:
    raise SystemExit(e.code or 0)
"""


def run(target):
    code = WRAP.replace("ROOT", repr(ROOT)).replace("TARGET", repr(target))
    return subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True)


def main():
    targets = sys.argv[1:] or sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py")))
    fails = []
    for t in targets:
        r = run(t)
        tail = (r.stdout or "").strip().splitlines()[-1:] or [""]
        ok = r.returncode == 0
        print(("OK  " if ok else "FAIL"), os.path.basename(t), "|", tail[0][:70])
        if not ok:
            fails.append((t, tail[0], (r.stdout or "")[-600:]))
    print("\n共 %d 个文件，失败 %d" % (len(targets), len(fails)))
    for t, tail, out in fails:
        print("----", os.path.basename(t), tail)
        print(out)
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
