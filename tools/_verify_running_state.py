# -*- coding: utf-8 -*-
"""在 17260 的真页面上验「运行状态能不能正确切换」（2026-11-01 用户报）。

只读：不解锁任何写操作，只调 `/api/game/running`、`/api/launch` 与前端状态函数。

验的场景（正是用户报的那条）：
  1. 现在的真状态是「没在跑」→ 芯片必须是「就绪」
  2. 假装在跑（applyRunning(true, [{pid,name}])）→ 芯片显示进程名 + PID、
     「关闭游戏」按钮变可用
  3. 进程退出（syncGlobalRunning(false, [])）→ **芯片必须当场变「就绪」**
     （老代码在这里会因为去重锁死，一直是「已运行」）
  4. 连续两次「没变化」的轮询 → 芯片不能被翻回去
  5. 检测失败（markUnknown）→ 显示「状态未知」；下一次轮询成功 → 恢复「就绪」
  6. 真实轮询函数 pollGameRunning() 跑得通、不抛异常
"""
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

PORT = 17260
CHROME = None
for _c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(_c):
        CHROME = _c
        break

DRIVER = r"""<!doctype html><html><head><meta charset="utf-8">
<style>html,body{margin:0}#f{width:1240px;height:820px;border:0}</style></head>
<body><div id="out">RUNNING</div>
<iframe id="f" src="/index.html"></iframe>
<script>
var R = [];
function ck(n, c, extra) { R.push((c ? "PASS " : "FAIL ") + n + ((c || !extra) ? "" : " | " + extra)); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function W() { return document.getElementById("f").contentWindow; }
function D() { return document.getElementById("f").contentDocument; }
async function waitFor(fn, ms) {
  var t0 = Date.now();
  while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch (e) {} await sleep(120); }
  return false;
}
(async function () {
  try {
    var ok = await waitFor(function () {
      return W() && W().Launch && D() && D().getElementById("launch-status");
    }, 25000);
    ck("开发者页初始化（Launch + 顶部状态芯片就位）", ok);
    if (!ok) { document.getElementById("out").textContent = "RESULT||" + R.join("||"); return; }
    var w = W(), d = D(), L = w.Launch;
    function chip() { return (d.getElementById("launch-status").textContent || "").trim(); }
    function closeBtn() { return d.getElementById("btn-close-game"); }

    // ① 真状态
    // 先等一次真实轮询落地（首屏那一瞬间界面还不知道状不状态，属正常）
    await w.pollGameRunning();
    await sleep(400);
    var api = await (await fetch("/api/game/running")).json();
    ck("/api/game/running 返回 processes 明细", "processes" in api, JSON.stringify(api));
    ck("/api/game/running 返回 error 字段", "error" in api, JSON.stringify(api));
    var isRunning = !!api.running;
    ck("当前真状态与芯片一致（" + (isRunning ? "在跑" : "没在跑") + "）",
       (isRunning ? chip().indexOf("已在运行") === 0 : chip() === "就绪"), chip());

    // ② 假装在跑
    L.applyRunning(true, [{pid: 35336, name: "D2RLoader.exe"}]);
    ck("在跑时芯片显示进程名", chip().indexOf("D2RLoader.exe") >= 0, chip());
    ck("在跑时芯片显示 PID", chip().indexOf("35336") >= 0, chip());
    ck("在跑时「关闭游戏」可用", closeBtn().disabled === false, String(closeBtn().disabled));

    // ③ 退出 → 必须当场变就绪（老代码在这里会卡住）
    L.syncGlobalRunning(false, []);
    ck("★ 进程退出后芯片当场变「就绪」", chip() === "就绪", chip());
    ck("★ 「关闭游戏」随之禁用", closeBtn().disabled === true, String(closeBtn().disabled));

    // ④ 再来两次「没变化」的轮询，芯片不能翻回去
    L.syncGlobalRunning(false, []);
    L.syncGlobalRunning(false, []);
    ck("重复轮询不会把芯片翻回「已运行」", chip() === "就绪", chip());

    // ⑤ 失败态
    L.markUnknown("模拟：后端一时连不上");
    ck("检测失败显示「状态未知」", chip().indexOf("状态未知") >= 0, chip());
    L.syncGlobalRunning(false, []);
    ck("下一跳成功即恢复「就绪」", chip() === "就绪", chip());

    // ⑥ 真轮询函数
    try { await w.pollGameRunning(); ck("真实轮询 pollGameRunning() 不抛异常", true); }
    catch (e) { ck("真实轮询 pollGameRunning() 不抛异常", false, String(e)); }
    await sleep(600);
    ck("跑完真实轮询后芯片仍与真状态一致",
       (isRunning ? chip().indexOf("已在运行") === 0 : chip() === "就绪"), chip());

    // ⑦ 点芯片 = 立刻重测（不报错即可）
    try {
      d.getElementById("launch-status").dispatchEvent(
        new (w.MouseEvent)("click", {bubbles: true}));
      await sleep(800);
      ck("点芯片触发重新检测（无异常）", true);
    } catch (e) { ck("点芯片触发重新检测（无异常）", false, String(e)); }
  } catch (e) {
    ck("脚本异常", false, String((e && e.stack) || e));
  }
  document.getElementById("out").textContent = "RESULT||" + R.join("||");
})();
</script></body></html>
"""


def main():
    if not CHROME:
        raise SystemExit("找不到 Chrome/Edge")
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            raise SystemExit("端口 %d 已被占用（先关掉正在跑的启动器）" % PORT)

    import uvicorn
    import web.api as api
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=PORT,
                                          log_level="warning", access_log=False))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", PORT)) == 0:
                break
        time.sleep(0.2)
    print("服务:", "http://127.0.0.1:%d" % PORT)
    print("游戏目录:", api.state.game_root())

    drv = os.path.join(ROOT, "web", "static", "_verify_running.html")
    io.open(drv, "w", encoding="utf-8", newline="\n").write(DRIVER)
    try:
        prof = tempfile.mkdtemp(prefix="runstate_prof_")
        r = subprocess.run([CHROME, "--headless=new", "--disable-gpu",
                            "--no-first-run", "--no-default-browser-check",
                            "--user-data-dir=" + prof, "--incognito",
                            "--disk-cache-size=0", "--virtual-time-budget=120000",
                            "--dump-dom",
                            "http://127.0.0.1:%d/_verify_running.html" % PORT],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=180)
        m = re.search(r"RESULT\|\|(.*?)</div>", r.stdout or "", re.S)
        if not m:
            print("没取到结果：", (r.stdout or "")[-800:])
            return 2
        lines = [x.strip() for x in m.group(1).split("||") if x.strip()]
        fails = [x for x in lines if x.startswith("FAIL")]
        for x in lines:
            print("  " + x)
        print("\n共 %d 项，失败 %d 项" % (len(lines), len(fails)))
        return 0 if not fails else 1
    finally:
        try:
            os.remove(drv)
        except OSError:
            pass
        server.should_exit = True
        time.sleep(0.3)


if __name__ == "__main__":
    sys.exit(main())
