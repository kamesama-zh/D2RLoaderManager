# -*- coding: utf-8 -*-
"""守卫：进程没了，启动条却一直显示「已运行」（2026-11-01 用户报）。

## 用户看到的现象

任务管理器里只剩下 `D2RLoader管理器.exe`，没有 `D2RLoader.exe`，
可顶部启动条还挂着「已运行（D2RLoader.exe）」。

## 定位（这条链路只有两段，逐段排除）

1. **后端**：`/api/game/running` → `gameproc.list_game_processes()`
   → 每次调用**现开一次 toolhelp32 快照**，没有任何缓存 → 进程真没了就返回 false。
   所以「一直说在跑」不是后端的缓存问题（除非进程真的还在，见芯片里的 PID）。
2. **前端**：`pollGameRunning`（8s）→ `Launch.syncGlobalRunning(running)`。
   老实现：

   ```js
   syncGlobalRunning(running) {
     if (running === this._lastRunning) return;   // 去重键
     this._lastRunning = running;                 // ← 先写键
     this.syncGlobalBar();                        // ← 再发 2 个请求重画
   }
   ```

   键在**动作开始时**就变了，而界面要等 `/api/launch` + `/api/mods` 回来才变。
   只要有一次没成功（后端正忙 / 请求超时 / 标签页切后台被节流），
   就出现「`_lastRunning` 已是 false、芯片还停在『已运行』」；此后每一跳都判定
   「没变化」直接 return —— **永久补不回来**，只能点「刷新」或切页面。

## 现在的做法（本守卫盯的就是这些不变量）

- 芯片/按钮由**当次轮询结果**直接驱动（单请求），渲染完才更新去重键
- 去重键与显示永远同源（`applyRunning` 是唯一渲染入口）
- 检测连续失败 → 芯片标「状态未知」，不再拿旧状态冒充事实
- 芯片带 PID，点一下立刻重测；切回前台立刻补一跳
"""
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

JS_LAUNCH = os.path.join(ROOT, "web", "static", "js", "launch.js")
JS_APP = os.path.join(ROOT, "web", "static", "js", "app.js")
API = os.path.join(ROOT, "web", "api.py")
GP = os.path.join(ROOT, "configview", "gameproc.py")

launch_src = io.open(JS_LAUNCH, encoding="utf-8").read()
app_src = io.open(JS_APP, encoding="utf-8").read()
api_src = io.open(API, encoding="utf-8").read()
gp_src = io.open(GP, encoding="utf-8").read()

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


try:
    print("\n=== 1. 后端：进程检测没有任何缓存 ===")
    _lgp = gp_src.split("def list_game_processes", 1)[1] if "def list_game_processes" in gp_src else ""
    check("list_game_processes 每次现开快照（无缓存）",
          "_snapshot_processes()" in _lgp, _lgp[:120])
    check("64 位句柄设了 restype（不设会被截成 c_int）",
          "CreateToolhelp32Snapshot.restype = wintypes.HANDLE" in gp_src)
    check("快照失败会记 last_error（不是静默 False）",
          "CreateToolhelp32Snapshot 返回无效句柄" in gp_src)

    import web.api as api
    from fastapi.testclient import TestClient
    client = TestClient(api.app)
    r = client.get("/api/game/running")
    d = r.json() if r.status_code == 200 else {}
    check("/api/game/running 200", r.status_code == 200, r.text[:120])
    check("响应带 processes 明细（能显示 PID）", "processes" in d, list(d.keys()))
    check("响应带 error（快照失败时能看出来）", "error" in d, list(d.keys()))
    check("running 与 processes 一致",
          bool(d.get("running")) == bool(d.get("processes")), d)

    r = client.get("/api/launch")
    e = r.json() if r.status_code == 200 else {}
    check("/api/launch 带 processes", "processes" in e, list(e.keys()))
    check("loader/game 两个布尔由同一份快照推出来",
          "for p in procs" in api_src or "for p in procs" in
          io.open(API, encoding="utf-8").read())

    print("\n=== 2. 打桩快照：有 D2RLoader.exe 时必须报 running + PID ===")
    import ctypes

    class _Fake:
        def __init__(self, names):
            self.names = list(names)
            self.i = 0

        def CreateToolhelp32Snapshot(self, f, p):
            return 4321

        def Process32First(self, snap, ref):
            self.i = 0
            return self._fill(ref)

        def Process32Next(self, snap, ref):
            self.i += 1
            return self._fill(ref)

        def _fill(self, ref):
            if self.i >= len(self.names):
                return 0
            entry = ctypes.cast(ref, ctypes.POINTER(_ENTRY)).contents
            entry.szExeFile = self.names[self.i].encode("mbcs")
            entry.th32ProcessID = 1000 + self.i
            # 活进程至少有主线程（2026-11-02 起按线程数剔掉「已退出的幽灵」）
            entry.cntThreads = 1
            return 1

        def CloseHandle(self, h):
            return 1

    from configview import gameproc as gproc

    class E(ctypes.Structure):
        _fields_ = [("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong),
                    ("th32ProcessID", ctypes.c_ulong),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", ctypes.c_ulong),
                    ("cntThreads", ctypes.c_ulong),
                    ("th32ParentProcessID", ctypes.c_ulong),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", ctypes.c_ulong),
                    ("szExeFile", ctypes.c_char * 260)]
    _ENTRY = E

    real_k32 = ctypes.windll.kernel32
    try:
        ctypes.windll.kernel32 = _Fake(["explorer.exe", "D2RLoader.exe", "chrome.exe"])
        procs = gproc.list_game_processes()
        check("打桩快照识别出 D2RLoader.exe",
              [x["name"] for x in procs] == ["D2RLoader.exe"], procs)
        check("带 pid", procs and procs[0]["pid"] == 1001, procs)
        check("is_game_running 为真", gproc.is_game_running() is True)

        ctypes.windll.kernel32 = _Fake(["explorer.exe", "D2RLoader管理器.exe"])
        check("只剩管理器时算「没在跑」（名字不能混淆）",
              gproc.list_game_processes() == [], "仍报了在跑")
        check("is_game_running 为假", gproc.is_game_running() is False)
    finally:
        ctypes.windll.kernel32 = real_k32

    print("\n=== 3. 前端：状态由当次结果驱动，不再被去重锁死 ===")
    # ⚠ 只在**函数体**里找。注释里引用老写法是做说明，不算违规 ——
    #   上一轮就吃过「注释里的同形字样被静态守卫当成真调用点」的亏。
    # 2026-11-02：多了第三个参数 ghosts（已退出的残留进程），这里只认前缀
    _i = launch_src.index("  syncGlobalRunning(running, procs")
    _j = launch_src.index("  /**\n   * 用**一次检测结果**刷新状态芯片")
    _sync_body = launch_src[_i:_j]
    check("老写法（先写键、按布尔去重）已废",
          "if (running === this._lastRunning) return" not in _sync_body,
          _sync_body[:150])
    check("有唯一渲染入口 applyRunning",
          "applyRunning(running, procs" in launch_src)
    check("syncGlobalRunning 只转交给 applyRunning",
          "this.applyRunning(" in _sync_body, _sync_body[:150])
    _a = launch_src.index("  applyRunning(running, procs")
    _b = launch_src.index("  /** 检测连续失败时把芯片标成「状态未知」")
    _apply_body = launch_src[_a:_b]
    check("applyRunning 里先渲染、后写去重键（顺序不能反）",
          _apply_body.index("innerHTML") < _apply_body.index("this._lastRunning ="))
    check("芯片文案带 PID", "· PID " in launch_src)
    check("芯片可点（data-role=recheck）", 'data-role="recheck"' in launch_src)
    check("检测失败会标「状态未知」", "markUnknown" in launch_src and
          "状态未知" in launch_src)
    check("轮询把 processes 传给界面",
          "Launch.syncGlobalRunning(r.running, r.processes" in app_src)
    check("轮询失败不再纯静默（连续 2 次标记未知）",
          "_pollFails" in app_src and "Launch.markUnknown" in app_src)
    check("切回前台立刻补一跳", "visibilitychange" in app_src)

    print("\n=== 4. 真 JS 跑一遍（node）===")
    i = launch_src.index("  applyRunning(running, procs")
    j = launch_src.index("  /** 检测连续失败时把芯片标成「状态未知」")
    body = launch_src[i:j].rstrip().rstrip(",")
    k = launch_src.index("  _statusHtml(env) {")
    l = launch_src.index("  // ---------- I5：默认模组")
    body2 = launch_src[k:l].rstrip().rstrip(",")
    i2 = launch_src.index("  syncGlobalRunning(running, procs")
    j2 = launch_src.index("  /**\n   * 用**一次检测结果**刷新状态芯片")
    body3 = launch_src[i2:j2].rstrip().rstrip(",")
    # markUnknown 也要一起抠出来（失败态是本次修复的重点之一）
    i3 = launch_src.index("  markUnknown(reason) {")
    j3 = launch_src.index("  /** 芯片点一下：立刻重新检测一次")
    body4 = launch_src[i3:j3].rstrip().rstrip(",")

    harness = """
function esc2(s) { return String(s == null ? "" : s); }
var els = {};
function el(id) {
  if (!els[id]) els[id] = { id: id, innerHTML: "", disabled: false, title: "",
                            dataset: {}, style: {}, addEventListener: function () {} };
  return els[id];
}
var document = { getElementById: function (id) { return el(id); } };
var Launch = {
  _env: { exe_exists: true, configured: true },
  _mods: {},
""" + body + """,
""" + body2 + """,
""" + body3 + """,
""" + body4 + """
};
function chip() { return els["launch-status"] ? els["launch-status"].innerHTML : ""; }
var out = {};

// ① 一开始在跑（带 PID）
Launch.applyRunning(true, [{pid: 35336, name: "D2RLoader.exe"}]);
out.running_chip = chip();
out.running_flag = Launch._lastRunning;

// ② 进程没了 → 必须当场变「就绪」（老实现在这里会因去重卡住）
Launch.syncGlobalRunning(false, []);
out.after_exit_chip = chip();
out.after_exit_flag = Launch._lastRunning;

// ③ 再来一次「没变化」的轮询，芯片不能被翻回去
Launch.syncGlobalRunning(false, []);
out.idempotent_chip = chip();

// ④ 重新跑起来 → 再退出（来回切都得跟得上）
Launch.syncGlobalRunning(true, [{pid: 777, name: "D2R.exe"}]);
out.again_chip = chip();
Launch.syncGlobalRunning(false, []);
out.final_chip = chip();

// ⑤ 检测失败 → 状态未知；下一跳成功必须能恢复
Launch.markUnknown("boom");
out.unknown_chip = chip();
out.unknown_flag = Launch._lastRunning;
Launch.syncGlobalRunning(false, []);
out.recovered_chip = chip();

// ⑥ 按钮可用性跟着状态走
out.close_disabled_when_idle = els["btn-close-game"].disabled;
console.log(JSON.stringify(out));
"""
    tmp = tempfile.mkdtemp(prefix="runstate_")
    hp = os.path.join(tmp, "t.js")
    io.open(hp, "w", encoding="utf-8", newline="\n").write(harness)
    try:
        pr = subprocess.run(["node", hp], capture_output=True, text=True, timeout=30)
        o = json.loads(pr.stdout.strip() or "{}")
        if not o:
            print("  （node 没有输出；stderr 前 400 字：%s）" % (pr.stderr or "")[:400])
    except Exception as exc:                            # noqa: BLE001
        o = {}
        print("  （node 跑不起来：%s）" % exc)

    check("在跑时芯片显示进程名", "D2RLoader.exe" in o.get("running_chip", ""),
          o.get("running_chip"))
    check("在跑时芯片显示 PID", "35336" in o.get("running_chip", ""), o.get("running_chip"))
    check("★ 进程退出后芯片立刻变「就绪」",
          "就绪" in o.get("after_exit_chip", ""), o.get("after_exit_chip"))
    check("★ 去重键同步变成 false", o.get("after_exit_flag") is False, o.get("after_exit_flag"))
    check("重复轮询不会把芯片翻回「已运行」",
          "就绪" in o.get("idempotent_chip", ""), o.get("idempotent_chip"))
    check("换成 D2R.exe 也能显示", "D2R.exe" in o.get("again_chip", ""), o.get("again_chip"))
    check("再次退出仍然立刻更新", "就绪" in o.get("final_chip", ""), o.get("final_chip"))
    check("检测失败 → 状态未知", "状态未知" in o.get("unknown_chip", ""), o.get("unknown_chip"))
    check("状态未知时去重键为 null（下一跳必定重渲染）",
          o.get("unknown_flag") is None, o.get("unknown_flag"))
    check("下一跳成功即恢复「就绪」",
          "就绪" in o.get("recovered_chip", ""), o.get("recovered_chip"))
    check("空闲时「关闭游戏」按钮禁用", o.get("close_disabled_when_idle") is True)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    try:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)         # noqa: F821
    except Exception:                                  # noqa: BLE001
        pass

sys.exit(0 if _fail == 0 else 1)
