# -*- coding: utf-8 -*-
"""打包态验收：缺运行时的时候，到底会不会白屏 / 有没有提示（2026-11-18）。

验两件事（都用 `D2RL_PREFLIGHT_FORCE=missing` 模拟"没装 WebView2 的机器"，
并用临时 `APPDATA` 隔离，绝不碰用户真实数据目录）：

1. **逃生口**：`--browser` → 不弹框、不阻塞，启动日志里写明问题，直接用浏览器打开；
2. **拦截**：不带参数 → 在**开窗口之前**就拦住（弹原生框），日志里没有
   「后端服务/就绪」那几行 —— 证明不会出现"空白窗口 + 一声不响"。

用法：.venv/Scripts/python.exe tools/_verify_startup_guard.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXE = os.path.join(ROOT, "dist", "D2RLoader管理器.exe")
APP = "D2RLoader管理器"

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _data_dir(appdata):
    return os.path.join(appdata, APP)


def _log(appdata):
    return os.path.join(_data_dir(appdata), "startup.log")


def _read(path, timeout=25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if os.path.isfile(path):
            try:
                return open(path, encoding="utf-8").read()
            except OSError:
                pass
        time.sleep(0.2)
    return ""


def _kill(proc):
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                   capture_output=True)


def run_case(extra_args, wait_seconds, tag):
    appdata = tempfile.mkdtemp(prefix="pf_%s_" % tag)
    env = dict(os.environ)
    env["APPDATA"] = appdata
    env["D2RL_PREFLIGHT_FORCE"] = "missing"
    proc = subprocess.Popen([EXE] + extra_args, cwd=os.path.dirname(EXE),
                            env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        body = _read(_log(appdata), timeout=30)
        if wait_seconds:
            time.sleep(wait_seconds)
            body = _read(_log(appdata), timeout=3)
    finally:
        _kill(proc)
        time.sleep(0.6)
    return appdata, body


def main():
    if not os.path.isfile(EXE):
        print("找不到 exe：%s（先打包）" % EXE)
        return 2

    # ---------- 1) 逃生口：--browser ----------
    appdata, body = run_case(["--browser"], 4, "browser")
    check("① --browser：写出了 startup.log", bool(body), _log(appdata))
    check("① 日志写明系统信息", "系统：" in body, body[:120])
    check("① 日志报出 webview2 缺失", "问题[webview2]" in body, body[-400:])
    check("① 日志报出 dotnet 也缺（强制模式）", "问题[dotnet]" in body, body[-400:])
    check("① 预计内核判为 mshtml（会白屏）", "预计内核：mshtml" in body, body[-300:])
    check("① ★ 走的是浏览器模式，不是空白窗口", "入口：浏览器模式" in body, body[-300:])
    check("① 后端服务正常起来（浏览器模式可用）", "就绪：True" in body, body[-300:])
    shutil.rmtree(appdata, ignore_errors=True)

    # ---------- 2) 拦截：不带参数 → 开窗前就停住 ----------
    appdata, body = run_case([], 8, "guard")
    check("② 不带参数也写了 startup.log", bool(body), _log(appdata))
    check("② 日志报出缺 WebView2", "问题[webview2]" in body, body[-400:])
    extra = os.path.join(_data_dir(appdata), "settings.json")
    check("② ★ 停在自检阶段（没有「后端服务」行 = 没开窗口）",
          "说明：后端服务" not in body, body[-400:])
    check("② ★ 也没有「已用浏览器模式打开」（说明在等用户选择）",
          "已用浏览器模式打开" not in body, body[-400:])
    check("② 没有生成 crash.log（不是崩了，是有意拦住）",
          not os.path.isfile(os.path.join(_data_dir(appdata), "crash.log")),
          _data_dir(appdata))
    shutil.rmtree(appdata, ignore_errors=True)

    bad = [r for r in _results if not r[1]]
    for name, ok, detail in _results:
        print(("  PASS " if ok else "  FAIL ") + name +
              (("：" + detail) if (detail and not ok) else ""))
    print("\n共 %d 项，失败 %d 项" % (len(_results), len(bad)))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
