# -*- coding: utf-8 -*-
"""启动 D2RLoader 并等它跑完插件加载，然后自动退出游戏（若支持）。

用途：前置实测 disabled 目录。只负责「启动 -> 等 -> 退出」，
读日志交给 probe_disabled_dir.py judge。

安全约束：
  - 不碰任何配置文件，不写游戏目录（探针已在prepare 阶段放好）
  - 退出优先用 D2RLoader 的控制台命令；不行才不强杀，交还给用户
  - --no-exit 参数用于只启动不退出（用户想自己手动玩一会儿）
"""
import os
import subprocess
import sys
import time

GAME_DIR = r"H:\gamess\Diablo3.3"
EXE = os.path.join(GAME_DIR, "D2RLoader.exe")
LOG = os.path.join(GAME_DIR, "d2rloader", "logs", "d2rloader.log")
MAX_WAIT = 300# 最多等 5 分钟


def proc_running(name):
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq %s" % name, "/NH"],
        capture_output=True, text=True, errors="replace").stdout
    return name.lower() in out.lower()


def log_size():
    try:
        return os.path.getsize(LOG)
    except OSError:
        return -1


def main():
    no_exit = "--no-exit" in sys.argv
    if not os.path.isfile(EXE):
        sys.exit("找不到游戏启动器：%s" % EXE)

    if proc_running("D2RLoader.exe") or proc_running("D2R.exe"):
        sys.exit("游戏已在运行，请先退出再跑本脚本")

    print("日志当前大小：", log_size())
    print("启动：", EXE)
    subprocess.Popen([EXE], cwd=GAME_DIR)

    # 等插件加载完成（日志里出现 plugins loaded 或 Plugin and memory-patch loading finished）
    marks = ["plugins loaded", "Plugin and memory-patch loading finished",
             "Disabled plugins:", "Could not check disabled plugins",
             "could not check the disabled plugin folder"]
    t0 = time.time()
    hit = None
    last = -1
    stable = 0
    while time.time() - t0 < MAX_WAIT:
        time.sleep(3)
        if not (proc_running("D2RLoader.exe") or proc_running("D2R.exe")):
            print("\n游戏已自行退出（可能加载失败或被活动结束）")
            return
        sz = log_size()
        if sz != last:
            stable = 0
            last = sz
        else:
            stable += 1
        if sz > 0:
            try:
                with open(LOG, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except OSError:
                continue
            for m in marks:
                if m in txt:
                    hit = m
                    break
            if hit:
                # 再等一会让后续日志写完
                print("\n命中关键标记：%r，再等 15 秒让日志写完..." % hit)
                time.sleep(15)
                break
        if stable > 20:
            print("\n日志 60 秒无变化，停止等待")
            break
    else:
        print("\n超时 %d 秒，未等到插件加载完成" % MAX_WAIT)

    print("日志现在 %d 字节" % log_size())
    if no_exit:
        print("--no-exit：不动游戏，你自己玩完手动退出")
        return
    # 本脚本不主动杀进程，避免丢存档；由用户自己退
    print("请在游戏里退出，然后跑 judge 命令读日志。")


if __name__ == "__main__":
    main()
