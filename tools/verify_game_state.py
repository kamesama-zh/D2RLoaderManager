# -*- coding: utf-8 -*-
"""「游戏状态识别」验收：幽灵进程不算运行中 + 启动即崩溃要如实报。

背景（2026-11-02 用户反馈）：任务管理器里没有 D2RLoader.exe，启动器却一直显示
「已在运行（D2RLoader.exe · PID 21452）」。

定位结果：
  1. 00:39:40 D2RLoader.exe 启动即崩溃（事件查看器 Application Error，
     0xc0000409 / ucrtbase.dll）；
  2. 崩掉的那条进程记录**一直留在 toolhelp32 快照里**（线程 0、句柄 0），
     任务管理器不显示这类「幽灵」；
  3. 我们的检测只按名字撞，撞上就判「在跑」—— 于是永远认为游戏还没退。

本脚本验三件事：
  一、真机上那条幽灵**不再**被算成「在运行」，但仍在 ghosts 里被如实报出来
  二、伪造一个「启动即退出」的 D2RLoader.exe → 接口要回 ok:false 并说明原因
  三、跑完之后不留新的幽灵（子进程句柄有回收）
"""
import io
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:220]) if extra else ""))


def main():
    import web.api as api
    from fastapi.testclient import TestClient
    from configview import gameproc

    c = TestClient(api.app)

    print("\n=== 一、真机现况（这个接口以前会一直说 running=true）===")
    r = c.get("/api/game/running").json()
    print("  ", r)
    kinds = {p["name"].lower() for p in r["processes"]}
    check("running 只反映**活着的**进程", r["running"] == bool(r["processes"]),
          r)
    check("幽灵（线程 0）不在 processes 里",
          all(g["threads"] == 0 for g in r.get("ghosts") or []) and
          not (kinds & {g["name"].lower() for g in r.get("ghosts") or []}),
          r.get("ghosts"))
    check("幽灵被如实报在 ghosts 里（不再是无头案）",
          isinstance(r.get("ghosts"), list), r)
    live = gameproc.which_game_process()
    check("which_game_process 与 running 同源", bool(live) == r["running"],
          "which=%r running=%r" % (live, r["running"]))

    print("\n=== 二、伪造「启动后立刻退出」的 D2RLoader.exe ===")
    # where.exe 不带参数 → 打印用法后立刻退出（退出码 1）。复制成 D2RLoader.exe，
    # 用一个假的游戏目录，绝不碰真实游戏目录。
    tmp = tempfile.mkdtemp(prefix="verifystate_")
    try:
        src = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                           "System32", "where.exe")
        check("找到 where.exe 用来当假 loader", os.path.isfile(src), src)
        dst = os.path.join(tmp, "D2RLoader.exe")
        shutil.copy2(src, dst)
        old_game = api.state.settings.get("game_dir")
        api.state.settings["game_dir"] = tmp
        try:
            t0 = time.time()
            r = c.post("/api/launch", json={}).json()
            cost = time.time() - t0
            print("  ", r, "（%.1fs）" % cost)
            check("启动失败要如实回 ok:false（不再假报已启动）",
                  r.get("ok") is False, r)
            check("说明里指出「启动后立刻退出」",
                  "立刻退出" in (r.get("reason") or ""), r.get("reason"))
            check("带上退出码，便于对着事件查看器排查",
                  isinstance(r.get("exit_code"), int), r.get("exit_code"))
            print("\n=== 三、跑完之后不留新幽灵 ===")
            time.sleep(0.4)
            r2 = c.get("/api/game/running").json()
            mine = [g for g in (r2.get("ghosts") or [])
                    if g["pid"] == r.get("pid")]
            check("刚启动就退出的进程没有留下幽灵记录", mine == [], mine)
            check("接口仍报「没在运行」", r2["running"] is False, r2)
        finally:
            api.state.settings["game_dir"] = old_game
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n结果：%d 项通过，%d 项失败" % (_ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
