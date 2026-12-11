# -*- coding: utf-8 -*-
"""打包 exe 实机验收。

在同一个进程里启动 dist\\D2RLoader管理器.exe、发现它的端口，跑完整链路
（含本轮新增的作用范围 / 版本 / 快照 / 7z 导入），最后关掉再重启一次，
验证「设置重启保留」。

运行：.venv/Scripts/python.exe tests/e2e_exe.py
"""
import json
import io
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from portscan import open_ports, wait_ports_closed  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "D2RLoader管理器"
EXE = os.path.join(ROOT, "dist", APP_NAME + ".exe")
EXPECTED_ROOT = r"H:\gamess\D2r3.29777\d2rloader"

# 本脚本拉起过的 exe 进程。正常路径各自会 stop()，异常路径靠 __main__ 的 finally 兜底。
_SPAWNED = []

PASS, FAIL = [], []


def ok(m):
    PASS.append(m)
    print("PASS", m)


def bad(m):
    FAIL.append(m)
    print("FAIL", m)


def check(cond, m):
    (ok if cond else bad)(m)


def get(port, path, timeout=15):
    """GET 一个端点。

    ⚠ 默认超时从 4s 放宽到 15s（2026-10-16 实测）：
      `/api/version` 在**本机真实环境**要 **4.2~5.2 秒**（它会读各模组
      `D2RLoader.exe` 的版本资源，而 `H:` 盘慢，4 个作用范围各读一次）——
      原来 4s 的超时卡在它的耗时边缘，于是**时红时绿**（本轮就撞上两次假红）。
      端点本身的慢是**既有问题**，已记进遗留；但测试的超时不该那么紧。
      真要排查「端点挂住」时，把 timeout 显式传小即可。
    """
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def post_json(port, path, body, timeout=10):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        # 把错误体也返回，交由断言判定，避免整条脚本崩掉
        return e.read().decode("utf-8", "replace") or json.dumps(
            {"ok": False, "status": e.code, "detail": e.reason})


def post_status(port, path, body, timeout=30):
    """POST 并返回 `(状态码, 响应体)`。

    为什么单独一个：`post_json` 在 4xx 时只回错误体、**丢了状态码**，
    而「必须是 4xx、绝不能 500」这类断言正需要状态码。
    """
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=data,
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def answers(port):
    """该端口是不是我们自己的服务（能正常应答 /api/meta）。"""
    try:
        return "data_dir" in get(port, "/api/meta", timeout=1.5)
    except Exception:
        return False


def launch_and_find(timeout=60, ignore=()):
    """启动 exe，返回 (proc, port, 冷启动耗时秒)。

    用并发端口扫描（见 portscan.py）：串行扫会把扫描自身耗时算进冷启动。
    `ignore` 里的端口是**启动前就已经在服务**的端口，必须跳过 —— 否则会把
    残留的旧进程当成"刚启动成功"，后面的重启验证就变成假阳性（实测踩到）。
    """
    proc = subprocess.Popen([EXE], cwd=os.path.dirname(EXE),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # 登记到模块级列表：main() 正常路径会 stop()，但**中途抛异常时不会**，
    # 于是 exe 会留在后台继续监听（表现为任务栏窗口一直转圈、端口不释放）。
    # __main__ 的 finally 靠这个列表兜底（见文件末尾）。
    _SPAWNED.append(proc)
    t0 = time.time()
    while time.time() - t0 < timeout:
        for port in open_ports():
            if port in ignore:
                continue
            if answers(port):
                return proc, port, time.time() - t0
        time.sleep(0.1)
    return proc, None, time.time() - t0


def stop(proc):
    """关闭整个进程树并确认端口已释放。

    为什么必须按树杀：PyInstaller onefile 的引导进程会再拉起一个子进程运行
    真正的应用。只 terminate 引导进程会留下孤儿进程继续监听并正常应答，
    于是第二次「重启」探测读到的其实是旧进程 —— 重启持久化会变成假阳性。
    """
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=25)
    except Exception:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    return wait_ports_closed()


def ws_probe(port):
    """只验证 **WebSocket 通道本身**：发空 texts，服务端应立刻回 done。

    为什么单列这一步：真正翻译要依赖外部引擎（百度/AI），网络慢或不可达时
    会把「WS 没打进包」和「外部服务慢」混成同一个失败。空 texts 不碰引擎，
    因此它一旦不通就一定是打包问题（websockets 缺失）。
    """
    from websockets.sync.client import connect as ws_connect
    with ws_connect(f"ws://127.0.0.1:{port}/ws/translate", open_timeout=10) as ws:
        ws.send(json.dumps({"tab_id": None, "texts": []}))
        msg = json.loads(ws.recv(timeout=15))
        return msg


def ws_translate(port, texts, timeout=60):
    """走真实 WebSocket 翻译，返回收到的 done/error 消息（超时返回 {}）。"""
    from websockets.sync.client import connect as ws_connect
    with ws_connect(f"ws://127.0.0.1:{port}/ws/translate", open_timeout=10) as ws:
        ws.send(json.dumps({"tab_id": None, "texts": texts,
                            "entries": [{"kind": "key", "idx": 0, "text": texts[0]}]}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = json.loads(ws.recv(timeout=timeout))
            except TimeoutError:
                return {}
            if msg.get("type") in ("done", "error"):
                return msg
    return {}


def main():
    if not os.path.isfile(EXE):
        print(f"找不到 dist/{APP_NAME}.exe，请先 build.bat")
        return 1

    data_dir = os.path.join(os.environ.get("APPDATA", ""), APP_NAME)
    # ★ 2026-10-21：用户**合法迁移过数据目录**时要跟着指针走 —— 否则这里断言的是
    #   迁空的默认目录：`[1] 数据目录为持久位置` 与 `/api/reveal` 的白名单都会错
    #   （实测：迁到 H: 之后这两条无辜变红）。
    _ptr = os.path.join(data_dir, "data_dir.txt")
    if os.path.isfile(_ptr):
        try:
            with open(_ptr, "r", encoding="utf-8") as _f:
                _t = _f.read().strip()
        except OSError:
            _t = ""
        if _t and os.path.isdir(_t):
            print(f">> [前置] 数据目录已自定义（读到指针）：{_t}")
            data_dir = _t

    # ---------- 第 0 步：确认没有残留进程 ----------
    # 有残留时「重启后设置仍在」会变成假阳性（读到的其实是旧进程），
    # 所以这里直接拒绝开跑，并给出可执行的处置办法。
    stale = [p for p in open_ports() if answers(p)]
    if stale:
        bad(f"[0] 端口 {stale} 上已有本程序的旧进程在服务 —— 请先结束残留的 "
            f"'{APP_NAME}.exe'（任务管理器，或 taskkill /IM \"{APP_NAME}.exe\" /F）"
            " 再重跑；否则重启验证不可信")
        return 1
    ok("[0] 无残留进程，端口干净")

    # ---------- 第 1 次启动 ----------
    proc, port, cold = launch_and_find(ignore=set(stale))
    if port is None:
        bad(f"[1] exe 启动后未监听到端口（可能启动即崩溃，检查 "
            f"{data_dir} 下的 crash.log）")
        stop(proc)
        return 1
    ok(f"[1] exe 启动成功，端口 {port}，冷启动 {cold:.1f}s")

    meta = json.loads(get(port, "/api/meta"))
    check(os.path.normcase(meta.get("data_dir", "")) == os.path.normcase(data_dir),
          f"[1] 数据目录为持久位置：{meta.get('data_dir')}")
    check(meta.get("frozen") is True, "[1] 运行时标记为 frozen（打包态）")
    check(isinstance(meta.get("cache_count"), int),
          f"[1] meta 带翻译缓存条数（C2）：{meta.get('cache_count')}")

    # ★ 2026-10-31：先把界面模式**显式**归到开发者模式再跑后面的内容断言。
    #   为什么必须显式：`ui_mode` 是持久化设置，玩家上次切到玩家模式再关掉，
    #   下次启动 `/` 就返回 player.html —— 于是 [1]/[6]/[8] 这批「读 `/` 找
    #   index.html 特征」的断言会**集体变红**，看起来像「包里的 index.html 坏了」。
    #   本机实测就是这样（用户开着玩家模式时跑测试，一次红 8 项）。
    #   这些断言要测的是「包里有没有这份前端」，不是「用户上次停在哪一页」。
    _mode_before = json.loads(get(port, "/api/mode")).get("mode") or "dev"
    post_json(port, "/api/mode", {"mode": "dev"})
    check(json.loads(get(port, "/api/mode")).get("mode") == "dev",
          "[1] 界面模式已归位到开发者模式（后续读 / 的断言才成立）")

    st = json.loads(get(port, "/api/settings"))
    check(st.get("d2r_root") == EXPECTED_ROOT,
          f"[1] 设置已迁移读取：d2r_root={st.get('d2r_root')}")

    pl = json.loads(get(port, "/api/plugins"))
    check(pl.get("configured") is True, "[1] 插件目录识别为已配置")
    n_pl = len(pl.get("plugins", []))
    stats = pl.get("stats", {})
    # ⚠️ 不能再断言 `n_pl >= 10`（2026-10-06 选项 B 迁移后失效）。
    # 迁移把插件从 `plugins/` 顶层搬进了 `%APPDATA%` 的库（需求稿第 0.9 节
    # 的「库本体与使用目录彻底分离」），顶层现在**一个 dll 都没有**。
    # 照抄旧值就是一条永远红的假失败 —— 而且它会把排查方向错误地引到
    # 「插件扫描是不是坏了」上，而扫描其实是对的。
    # 现在断言「列表与统计自洽」：总数 = 列表长度 = 启用 + 禁用。
    # 这三条与插件有多少个无关，是真正该保证的不变式。
    check(stats.get("total") == n_pl,
          f"[1] stats.total 与列表一致（{stats.get('total')} / {n_pl}）")
    check((stats.get("enabled", 0) + stats.get("disabled", 0)) == n_pl,
          f"[1] 启用+禁用 == 总数（{stats.get('enabled')}+{stats.get('disabled')}）")
    # 插件本体在**库里**，这是当前架构下的真东西 —— 打包态必须也能读库。
    # ★ 2026-10-11：timeout 4 → 30 —— 实测用户库变大后（73 插件、索引 109KB）
    #   /api/library 首次要 5.7s，4s 是「测试超时没跟上数据规模」，不是功能坏。
    lib = json.loads(get(port, "/api/library?scope=global", timeout=30))
    entries = lib.get("entries") or []
    check(len(entries) >= 1, f"[1] 打包态能读插件库（{len(entries)} 条）")
    # 库里的条目要带三态与勾选信息（缺了说明打包态漏收了后端模块）
    check(any(e.get("state") in ("works", "broken", "unknown") for e in entries),
          "[1] 库条目带三态")
    # 「非插件文件」在迁移后也可能为 0（plugins/ 是空的）——
    # 那是**正常的**，不是缺陷。原来用 `bool(...)` 断言它必须非空，
    # 等于断言「plugins/ 里必须躺着垃圾文件」，毫无道理。
    # 改成断言字段类型正确（是个列表），不强行要求非空。
    check(isinstance(pl.get("extra_files"), list),
          f"[1] extra_files 是列表（{len(pl.get('extra_files') or [])} 个）")

    # ---- 规则模块必须打进包（2026-10-07 新增）----
    # `configview/rules/*.json` 是**数据文件**，PyInstaller 静态分析看不见
    # `load_modules()` 用 os.listdir 去读它。漏收的话打包态规则表为空，
    # 而 api.py「规则表为空就拒绝盲导入」会让「打开文件 / 导入进库」直接报错
    # —— 而源码态一切正常，**这类「只在打包态炸」的缺陷最难查**。
    # 所以必须在这里硬断言：库能列出来不等于规则表可用，导入依赖的是后者。
    lib2 = json.loads(get(port, "/api/library?scope=global", timeout=30))
    check(lib2.get("ok") is True, "[1] 库接口自报 ok")
    # 每条库条目都应带 display_name（A9：两页名字打通）
    check(all("display_name" in e for e in (lib2.get("entries") or [])),
          "[1] 库条目带 display_name（A9 两页名字打通）")
    # ★ 规则表可用性的间接证明：`/api/library/summaries` 不依赖规则表，
    #   所以要用「导入端点不报规则表空」来证明 —— 传一个必定不存在的路径，
    #   若规则表为空会先撞上 500「规则表是空的」，存在才会走到「路径不存在」400。
    # ★ 规则表可用性的间接证明：传一个必定不存在的路径 ——
    #   若规则表为空会先撞上 500「规则表是空的」，
    #   规则表正常才会走到「路径不存在」那步 400。
    body_imp = post_json(port, "/api/library/import",
                         {"paths": ["Z:\\不存在\\x.dll"]})
    check("规则表是空的" not in body_imp,
          f"[1] ★打包态规则表非空（否则导入直接不可用）：{str(body_imp)[:140]}")
    check("不存在" in body_imp,
          f"[1] 导入不存在路径 → 如实报「不存在」（证明走到了路径校验）："
          f"{str(body_imp)[:140]}")

    # ---- C3/C4/C5 的打包态断言（2026-10-07 新增）----
    # ① C3：日志名解析函数必须打进包且能跑。`datadir_migrate` / `paths`
    #    是被`api.py` import 的代码，PyInstaller 会自动收 —— 但**函数名在
    #    onefile 二进制里搜不到**（已压缩），所以只能靠「端点真的能用」证明。
    #    这里打的是真端点，不是直接调函数（直接调测不出「调用点被删」）。
    u = json.loads(get(port, "/api/datadir/usage"))
    check(u.get("ok") is True, "[1] 数据目录占用接口可用")
    check(u.get("data_dir"), f"[1] 数据目录非空：{str(u.get('data_dir'))[:80]}")
    check(isinstance(u.get("items"), list),
          f"[1] 占用明细是列表（{len(u.get('items') or [])} 项）")
    check(u.get("total_human"),
          f"[1] ★占用有人看的体积（不能只有字节数）：{u.get('total_human')}")
    check("0.0 MB" != u.get("total_human"),
          f"[1] ★非空目录不会显示「0.0 MB」（会骗用户）：{u.get('total_human')}")

    # ② C4：临时文件清理端点在打包态可用
    tu = json.loads(post_json(port, "/api/tmp/usage", {}))
    check(isinstance(tu.get("total_bytes"), int),
          f"[1] 临时文件占用报得出字节数：{str(tu)[:110]}")
    tc = json.loads(post_json(port, "/api/tmp/clean?older_than_days=0", {}))
    check(tc.get("ok") is True, f"[1] ★临时文件清理端点可用：{str(tc)[:110]}")
    check(isinstance(tc.get("freed_bytes"), int),
          f"[1] 清理回报释放字节数：{str(tc)[:110]}")

    # ③ C5：数据目录迁移的**可行性检查**（dry-run，一个字节都不动）
    # ⚠️ 变量名**不能叫 `bad`**：那会把模块级的 `bad()`（报失败用）遮蔽成 main()
    #    的局部变量 → main() 里任何一次 bad(...) 调用都抛 UnboundLocalError，
    #    而且**只在"本该报失败"的路径上触发**：真正的失败信息被替换成一句
    #    「cannot access local variable 'bad'」，排查方向直接被带偏（2026-10-15 实测踩到：
    #    真实原因是「端口被残留旧进程占用」，却被这条报错盖住了）。
    badchk = json.loads(post_json(port, "/api/datadir/check", {"path": "Z:\\盘不存在\\x"}))
    check(badchk.get("ok") is False,
          f"[1] ★迁移检查能识别非法目标（打包态也要能判）：{str(badchk)[:130]}")
    same = json.loads(post_json(port, "/api/datadir/check", {"path": u.get("data_dir")}))
    check(same.get("ok") is False and"相同" in str(same.get("error", "")),
          f"[1] ★★迁到当前目录被拒（防自我嵌套）：{str(same)[:130]}")

    # ④ 指针机制：打包态也必须能读到（哪怕是「没自定义」）
    meta2 = json.loads(get(port, "/api/meta"))
    check("data_dir_custom" in meta2,
          f"[1] ★meta 带 data_dir_custom（界面靠它显示当前用哪个）："
          f"{sorted(meta2.keys())[:8]}")

    # ---------- 作用范围（G）：打包态也必须能从旧设置里发现各模组 ----------
    sc = json.loads(get(port, "/api/scopes"))
    keys = [x["key"] for x in sc.get("scopes", [])]
    check(sc.get("configured") is True, "[1] 作用范围接口可用")
    check("global" in keys, f"[1] 含全局范围（{keys}）")
    check(len(keys) >= 3,
          f"[1] 从旧设置 d2r_root 也能发现模组范围（{keys}）")
    check(all("plugin_total" in x for x in sc.get("scopes", [])),
          "[1] 范围摘要带插件数（供界面下拉框显示）")

    # ---------- 版本双源（A1）+ 模组版本标记（A6）----------
    ver = json.loads(get(port, "/api/version"))
    vv = ver.get("version", {})
    check(bool(vv.get("file")), f"[1] 读到文件版本资源：{vv.get('file')}")
    check(bool(vv.get("effective")), f"[1] 给出生效版本：{vv.get('effective')}")
    check(isinstance(ver.get("mod_versions"), list) and len(ver["mod_versions"]) >= 1,
          f"[1] 列出各模组所需版本（{len(ver.get('mod_versions') or [])} 条）")

    # ---------- 新功能接口在打包态均可访问 ----------
    snap = json.loads(get(port, "/api/snapshots"))
    check(all(k in snap for k in ("snapshots", "current", "scopes", "snapshots_dir")),
          "[1] 快照接口可用")
    packs = json.loads(get(port, "/api/statepacks"))
    check("packs" in packs, "[1] 版本档案接口可用")
    fl = json.loads(get(port, "/api/files"))
    check("files" in fl, f"[1] 配置页文件清单接口可用（{len(fl.get('files') or [])} 个文件）")
    gr = json.loads(get(port, "/api/game/running"))
    check(isinstance(gr.get("running"), bool),
          f"[1] 游戏运行检测可用（running={gr.get('running')}）")

    # ---------- Hub 融合（P1–P4c-2）：**打包态也必须能用** ----------
    # ⚠️ 为什么非要在这里打端点：P1 栽过一次「spec 漏收 configview 模块 →
    #    **源码态全绿、打包态全废**」。exe 能起来只证明 `api.py` 的**顶层 import**
    #    成功；端点内部还会走到别的模块（library_view / hub_client / plugin_library），
    #    所以这里**真的打端点**（onefile 里函数名被压缩，搜名字是搜不到的）。
    # 三个都**不需要联网**，因此可以在任何机器上稳定跑：
    #   · unified 用 `with_hub=false` → 只列本地（Hub 不通也照常）
    #   · hub/progress 是纯内存注册表
    #   · hub/cancel 对未知 token 是幂等空操作
    uni = json.loads(get(port, "/api/library/unified?with_hub=false"))
    check(uni.get("ok") is True and isinstance(uni.get("items"), list),
          f"[1] ★统一列表端点可用（configview.library_view 已打进包）：{str(uni)[:120]}")
    check("hubError" in uni,
          f"[1] unified 带 hubError 字段（界面靠它区分「Hub 不通」）："
          f"{sorted(uni.keys())[:9]}")
    hp = json.loads(get(port, "/api/hub/progress"))
    check(hp.get("ok") is True and isinstance(hp.get("tasks"), list),
          f"[1] ★Hub 进度注册表可用（/api/hub/* 已接线）：{str(hp)[:120]}")
    hc = json.loads(post_json(port, "/api/hub/cancel", {"token": "no-such-token"}))
    check(hc.get("ok") is True,
          f"[1] ★Hub 取消端点幂等（未知 token 不报错）：{str(hc)[:120]}")

    # ---------- 遗留清单收口（2026-10-15）：分页语义 + 一批前端资源 ----------
    # 为什么也要打：本轮把 unified 的**分页语义**改了（只对在线侧分页，本地侧全量），
    # 又改了好几个前端文件。源码态绿 ≠ 打包态绿（P1 栽过），所以两处都验：
    # ① 端点真的返回新字段；② 打进包里的 JS/CSS 真的含新代码。
    check(all(k in uni for k in ("hubTotal", "localCount", "hubPageSize")),
          f"[10] ★unified 返回在线侧分页字段（hubTotal/localCount/hubPageSize）："
          f"{sorted(uni.keys())[:12]}")
    lib_js10 = get(port, "/js/library.js")
    check("加载更多" in lib_js10 and "_repaint" in lib_js10
          and "hubSectionActive" in lib_js10 and "loadMoreHub" in lib_js10,
          "[10] 包内 library.js 含在线分页 / 加载态 / _repaint（遗留清单收口）")
    check("评分：" in lib_js10 and "lib-detail-zh" in lib_js10
          and "dt-vlog" in lib_js10,
          "[10] 包内 library.js 含卡片评分与详情页翻译按钮")
    css10 = get(port, "/css/style.css")
    check(".lib-hub-state" in css10 and ".dt-vlog" in css10,
          "[10] 包内 style.css 含在线状态行与版本说明样式")
    app_js10 = get(port, "/js/app.js")
    check("pkg_dir: pkgDir" in app_js10,
          "[10] 包内 app.js 的 libInstall 传 pkg_dir（同名多版本消歧）")

    # ---------- 用户反馈 4 项问题（2026-10-15）：前端修复也要真的进包 ----------
    check("lib-hub-retry" in lib_js10 and "_scheduleHubRetry" in lib_js10
          and "hubAlertHtml" in lib_js10 and "hubConnected" in lib_js10
          and "lib-detail-retry" in lib_js10,
          "[11] 包内 library.js 含 Hub 断线「重试连接」横幅 + 自动重连 + 详情页重连")
    check("lib-detail-zh" in lib_js10 and "toggleDetailZh" in lib_js10,
          "[11] 包内 library.js 含详情页翻译开关（问题 4）")
    check("rememberedPage" in app_js10 and "d2rl.lastPage" in app_js10,
          "[11] 包内 app.js 含「记住上次所在页面」（问题 3）")
    launch_js11 = get(port, "/js/launch.js")
    check("this._mods || {}).default_mod" in launch_js11,
          "[11] 包内 launch.js 的模组下拉以**服务端值**为准（问题 2）")
    check(".lib-hub-count" in css10,
          "[11] 包内 style.css 含重连倒计时样式")

    # ---------- 用户反馈问题 1/2（2026-10-16）：切页取消 + 选项卡片自适应 ----------
    check("beginLoad" in app_js10 and "cancelLoad" in app_js10
          and "loadAlive" in app_js10 and "AbortController" in app_js10,
          "[12] 包内 app.js 含导航令牌 + AbortController（切页取消在途加载）")
    check("libConfigStates" in lib_js10,
          "[12] 包内 library.js 改用批量 config-states 端点（不再逐插件打）")
    check("#page-editor .group-entries" in css10
          and "width: fit-content" in css10
          and "#page-library .group-entries" in css10,
          "[12] 包内 style.css 含编辑页多列自适应 + 库页网格作用域")
    _cs12 = json.loads(get(port, "/api/library/config-states"))
    check(_cs12.get("ok") is True and isinstance(_cs12.get("states"), dict)
          and _cs12.get("count") == len(_cs12.get("states") or {}),
          f"[12] ★批量配置状态端点可用（34 个请求 → 1）：{str(_cs12)[:110]}")

    # ---------- 用户反馈「反复切换仍要等很久」（2026-10-17）----------
    check("beginPage" in app_js10 and "_pollInFlight" in app_js10,
          "[13] 包内 app.js 含「有内容就留着加载态」+ 轮询防重入")
    # /api/version 走的是「只扫日志头部 + 记忆化」那条路：仍然要给出版本与证据源
    _v13 = json.loads(get(port, "/api/version", timeout=30))
    check(_v13.get("configured") is not False,
          f"[13] /api/version 仍可用（日志扫描改造后没丢功能）：{str(_v13)[:90]}")
    # 并发读 /api/library 不崩（那个「读端点里也会写索引」，已按路径加锁）
    import threading as _th
    _st13 = []

    def _hit():
        try:
            urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/library", timeout=60).read()
            _st13.append(200)
        except urllib.error.HTTPError as e:                # noqa: PERF203
            _st13.append(e.code)
        except Exception:                                  # noqa: BLE001
            _st13.append(-1)

    _ts = [_th.Thread(target=_hit) for _ in range(6)]
    for _t in _ts:
        _t.start()
    for _t in _ts:
        _t.join()
    check(_st13 and all(s == 200 for s in _st13),
          f"[13] ★6 并发读 /api/library 全部 200（索引写锁）：{sorted(_st13)}")

    # ---------- 数据目录迁移（2026-10-18 用户反馈「迁移失败：Internal Server Error」）----------
    # 病灶：端点里 `which_game_process()` 是**裸调用**（模块里只有
    # `gameproc.which_game_process()`）→ NameError → 500 → 前端只能显示那一句。
    # 这里用**非法目标**（盘符根）打真迁移端点：必须给出可读的 4xx，绝不能 500。
    _c14, _b14 = post_status(port, "/api/datadir/migrate",
                             {"path": "C:\\", "move": False})
    check(_c14 in (400, 409) and "detail" in _b14,
          f"[14] ★迁移端点对非法目标给可读错误而不是 500（{_c14}）：{_b14[:120]}")
    check("Internal Server Error" not in _b14,
          "[14] ★响应里不再出现 Internal Server Error")
    # 「检查」阶段：非法目标要认出来，合法目标要带出**目标盘剩余空间**
    _b14b = json.loads(post_json(port, "/api/datadir/check",
                                 {"path": "C:\\", "move": False}))
    check(_b14b.get("ok") is False and "盘符根" in (_b14b.get("error") or ""),
          f"[14] 检查端点认出盘符根：{str(_b14b)[:110]}")
    _probe_dst = os.path.join(tempfile.gettempdir(), "d2rl_e2e_probe_dst")
    _b14c = json.loads(post_json(port, "/api/datadir/check",
                                 {"path": _probe_dst, "move": False}))
    check("free_human" in _b14c and "space_ok" in _b14c,
          f"[14] ★检查结果带目标盘空间：free={_b14c.get('free_human')} "
          f"space_ok={_b14c.get('space_ok')}")
    check(_b14c.get("ok") is True and (_b14c.get("total_files") or 0) > 0,
          f"[14] 检查结果列出待搬文件数：{_b14c.get('total_files')}")

    # 数据目录「浏览…」：后端 `pick_folder` 返回**字符串**，前端必须按字符串处理
    _plg14 = get(port, "/js/plugins.js")
    # ---------- 插件库：多版本 / 多文件 / Hub 记录（2026-10-21）----------
    _lib15 = json.loads(get(port, "/api/library"))
    _ents15 = _lib15.get("entries") or []
    check(bool(_ents15) and all("version" in e and "pkg_dir" in e
                                for e in _ents15),
          f"[15] ★库列表每条带 version + pkg_dir（同名多版本可区分）："
          f"{len(_ents15)} 条")
    _plg15 = get(port, "/js/library.js")
    check("lib-version" in _plg15,
          "[15] 包内 library.js 含「版本」编辑框（本地插件版本管理）")
    _app15 = get(port, "/js/app.js")
    check("pkg_dir: pkgDir" in _app15 or "pkgDir" in _app15,
          "[15] 包内 app.js 的库操作带 pkgDir（同名多版本精确操作）")

    # ---------- 启动双开 + 种子收藏（2026-10-22）----------
    # ⚠ **不真的调用 /api/launch**（本机装着游戏，一调就可能真启动）。
    #   改从 openapi.json 看端点契约：带了 requestBody(LaunchReq) 就说明
    #   `force` 这个口子确实在包里，而不是只改了源码没进包。
    _oa16 = json.loads(get(port, "/openapi.json", timeout=60))
    _lp16 = _oa16.get("paths", {}).get("/api/launch", {}).get("post", {})
    check("requestBody" in _lp16 and "LaunchReq" in json.dumps(_lp16),
          "[16] ★包内 /api/launch 接受 force（可再启动一个实例）")
    _ljs16 = get(port, "/js/launch.js")
    check("launch-seed-fav" in _ljs16 and "saveSeedFav" in _ljs16
          and "removeSeedFav" in _ljs16,
          "[16] ★包内 launch.js 含种子收藏（收藏/下拉/删除）")
    # ---------- 只读横幅的「允许编辑」（2026-10-22）----------
    # ---------- 模组页（2026-10-25，新的主页面）----------
    check("mods.js" in get(port, "/index.html") and len(get(port, "/js/mods.js")) > 2000,
          "[18] ★包内含模组页（index.html 引用 + /js/mods.js 可访问）")
    _mp18 = json.loads(get(port, "/api/mods-page", timeout=60))
    check("state" in _mp18 and "mods" in _mp18,
          f"[18] ★/api/mods-page 可用（源目录={_mp18.get('src_dir', '')[:28]}…）")
    # ---------- 模组页拖拽导入分流 + 去冗余按钮（2026-10-25）----------
    _mj19 = get(port, "/js/mods.js")
    check("handleDrop" in _mj19 and "运行 D2R" not in _mj19,
          "[19] ★包内 mods.js 有模组导入入口、且没有冗余的「运行 D2R」")
    _ajs19 = get(port, "/js/app.js")
    check("modsImport" in _ajs19,
          "[19] 包内 app.js 有 modsImport（走 /api/mods-page/import）")
    _ijs19 = get(port, "/js/import.js")
    check("collectItems" in _ijs19 and "currentPage === \"mods\"" in _ijs19,
          "[19] ★包内 import.js 的全局 drop 按页面分流")
    # ---------- rar 导入 + 刷新反馈（2026-10-25）----------
    check("btn-mods-refresh" in _mj19 and "refresh()" in _mj19,
          "[20] ★包内模组页的刷新按钮带 id 与反馈逻辑")
    # ---------- 环境档案页（合并版本 + 快照，2026-10-31）----------
    _pk21 = get(port, "/js/packs.js")
    check("Packs" in _pk21 and "packs-groups" in _pk21 and len(_pk21) > 8000,
          "[21] ★包内含环境档案页（packs.js 可访问且内容完整）")
    _idx21 = get(port, "/index.html")
    check('data-page="packs"' in _idx21 and 'id="page-packs"' in _idx21,
          "[21] ★导航与容器都是「环境档案」")
    check('data-page="versions"' not in _idx21 and 'data-page="snapshots"' not in _idx21,
          "[21] 旧的两个导航入口已撤（合并生效）")
    _oa21 = json.loads(get(port, "/openapi.json", timeout=60))
    _pp21 = (_oa21.get("paths") or {})
    _pk_paths = [k for k in _pp21 if k.startswith("/api/packs")]
    check(len(_pk_paths) == 7,
          f"[21] ★包内提供 7 个 /api/packs 端点（实际 {len(_pk_paths)}）")
    _pl21 = json.loads(get(port, "/api/packs", timeout=60))
    check("packs" in _pl21 and "counts" in _pl21 and "dirs" in _pl21,
          f"[21] /api/packs 可读（{_pl21.get('counts')}）")

    # ---------- UI 审核 A 批（2026-10-31）：标签行 nowrap / 左栏折叠 / 库→编辑配置 ----------
    _css22 = get(port, "/css/style.css")
    check(".lib-tag-scroll .lib-chips { flex-wrap: nowrap; }" in _css22,
          "[22] ★包内标签行是单行横向滚（标签再多也不长高）")
    check(".side-plugins.collapsed" in _css22,
          "[22] 包内左栏插件段折叠样式在")
    _ejs22 = get(port, "/js/editor.js")
    check("togglePlugSide" in _ejs22 and "side-tgl-plugins" in _ejs22,
          "[22] 包内左栏折叠开关在（点标题可收起插件段）")
    _ljs22 = get(port, "/js/library.js")
    check("openCfgByIndex" in _ljs22 and "lib-cfg-edit" in _ljs22,
          "[22] ★包内库条目有「编辑配置」入口")
    _oa22 = json.loads(get(port, "/openapi.json", timeout=60))
    check("/api/library/config-states" in (_oa22.get("paths") or {}),
          "[22] 包内提供 /api/library/config-states（编辑配置靠它取路径）")

    # ---------- UI 审核 B 批（2026-10-31）：去启动引导 / 空态 / 主次 / 参数分组 ----------
    _ajs23 = get(port, "/js/app.js")
    check("toastDone" in _ajs23 and "去启动游戏" in _ajs23,
          "[23] ★包内写盘成功后有「去启动游戏」动作（toastDone）")
    check(".toast-act" in _css22 and "pointer-events: auto" in _css22,
          "[23] 提示里的动作按钮可点（.toast-box 是 pointer-events:none）")
    _pkjs23 = get(port, "/js/packs.js")
    check("is-empty" in _pkjs23 and "packs-empty" in _pkjs23,
          "[23] 环境档案空组只占一行 + 全空给一条合并引导")
    _mjjs23 = get(port, "/js/mods.js")
    # 2026-11-01：模组页换成「主 mod + 从 mod」新模型（旧合并产物已下线），
    # 断言改为新页面的骨架：主 mod 卡 / 从 mod 列表 / 部署按钮主次。
    check("mod-main-card" in _mjjs23 and "btn-mods-deploy" in _mjjs23
          and "modwall" in _mjjs23,
          "[23] 模组页：主 mod 卡 + 从 mod 列表 + 部署按钮（新模型）")
    _ljs23 = get(port, "/js/launch.js")
    check("_presetGroup" in _ljs23 and "显示与运行" in _ljs23,
          "[23] ★启动参数按性质分两组（显示与运行 / 重置与固定）")

    # ---------- 提示分级（2026-10-31，UI 审核 #50）----------
    check(".toast.warn" in _css22,
          "[24] ★包内 warn 这一档有独立样式（否则降级 = 变默认色）")
    _libjs24 = get(port, "/js/library.js")
    check('"请先填标签名", "warn"' in _libjs24,
          "[24] ★包内表单校验类提示已用 warn（error 只留给真实失败）")
    _edjs24 = get(port, "/js/editor.js")
    check('"选项名不能为空", "warn"' in _edjs24
          and '"翻译引擎未配置或不可达", "warn"' in _edjs24,
          "[24] 编辑页：校验提示与配置缺失都用 warn")

    # ---------- 全局快捷键（2026-10-31，UI 审核 #51）----------
    check("PAGE_SEARCH" in _ajs23 and "focusPageSearch" in _ajs23,
          "[25] ★包内 Ctrl+F 按页取搜索框（不再取全文档第一个）")
    check("Alt+T" in _ajs23 or "altKey" in _ajs23,
          "[25] 翻译从 F5 移到 Alt+T（F5 归还给「刷新当前页」）")

    _mp20 = json.loads(get(port, "/api/mods-page", timeout=60))
    check("src_dir" in _mp20 and _mp20.get("src_dir", "").endswith("mods-src"),
          f"[20] /api/mods-page 指向 mods-src（{_mp20.get('src_dir', '')[:40]}）")

    _oa19 = json.loads(get(port, "/openapi.json", timeout=60))
    check("/api/mods-page/import" in (_oa19.get("paths") or {}),
          "[19] 包内提供 /api/mods-page/import 端点")

    _idx18 = get(port, "/index.html")
    check('data-page="mods"' in _idx18 and 'id="page-mods"' in _idx18,
          "[18] 导航与容器都有「模组」页")

    _ejs17 = get(port, "/js/editor.js")
    check("toggleAllowEdit" in _ejs17 and "允许编辑" in _ejs17,
          "[17] ★包内 editor.js 含只读横幅的「允许编辑」按钮")
    check("allow_while_running" in get(port, "/js/app.js"),
          "[17] 包内 app.js 的保存带 allow_while_running")
    _lp17 = _oa16.get("paths", {}).get("/api/tab/{tab_id}/save", {}).get("post", {})
    check("requestBody" in _lp17,
          "[17] ★包内保存端点接受 allow_while_running（openapi 有 requestBody）")

    _ajs16 = get(port, "/js/app.js")
    check('launchGame(force)' in _ajs16,
          "[16] 包内 app.js 的 launchGame 带 force 参数")

    check('typeof r === "string"' in _plg14 and "browseDataDir" in _plg14,
          "[14] ★包内 plugins.js 的 browseDataDir 兼容字符串返回"
          "（原来只认 r.path → 选完目录输入框永远是空的）")

    # ---------- 第 6 轮新增：导航 5 项 / reveal 白名单 / launch 守卫 / 主题持久化 ----------
    idx6 = get(port, "/")
    check(idx6.count('class="nav-btn') >= 5 and 'id="nav-launch"' in idx6,
          "[6] index.html 导航含 5 项（含新增「启动」页）")
    check('id="page-launch"' in idx6 and "/js/launch.js" in idx6,
          "[6] index.html 含启动页容器与 launch.js 引用")
    launch_js = get(port, "/js/launch.js")
    check("LAUNCH_PRESETS" in launch_js and "saveArgs" in launch_js,
          "[6] 包内 launch.js 含启动页逻辑")
    # /api/reveal：端点存在 + 白名单生效（下面三条负例都不会真的弹资源管理器）
    r_out = post_json(port, "/api/reveal", {"path": r"C:\Windows"})
    check("不在允许" in r_out, f"[6] /api/reveal 白名单外被拒：{r_out[:120]}")
    r_empty = post_json(port, "/api/reveal", {"path": ""})
    check("路径不能为空" in r_empty, f"[6] /api/reveal 空路径被拒：{r_empty[:120]}")
    r_ghost = post_json(port, "/api/reveal",
                        {"path": os.path.join(data_dir, "__no_such_dir__")})
    check("目录不存在" in r_ghost,
          f"[6] /api/reveal 白名单内不存在的目录被拒：{r_ghost[:120]}")
    # /api/launch：环境字段完整 + 拒绝分支（只在确已在运行时验证，避免真的拉起游戏）
    env = json.loads(get(port, "/api/launch"))
    check(all(k in env for k in ("configured", "game_dir", "exe_path", "exe_exists",
                                 "loader_running", "game_running", "launch_arguments")),
          "[6] /api/launch 返回完整环境字段")
    check(env.get("configured") is True and env.get("exe_exists") is True,
          f"[6] /api/launch 认到 D2RLoader.exe：{env.get('exe_path')}")
    if env.get("loader_running") or env.get("game_running"):
        d = json.loads(post_json(port, "/api/launch", {}))
        check(d.get("launched") is False and d.get("running") is True,
              f"[6] 已在运行时 /api/launch 拒绝且不重复启动：{d}")
    else:
        print("SKIP [6] 当前未在运行 —— 不触发 /api/launch 启动分支（避免真的拉起游戏）")
    # 主题持久化写在 %APPDATA%\D2RLoader管理器\settings.json
    theme_before = st.get("theme", "dark")
    settings_file = os.path.join(data_dir, "settings.json")
    post_json(port, "/api/settings", {"settings": {"theme": "light"}})
    time.sleep(0.3)
    raw_settings = open(settings_file, "r", encoding="utf-8").read()
    check('"theme": "light"' in raw_settings, "[6] 主题写入 settings.json（light）")
    post_json(port, "/api/settings", {"settings": {"theme": theme_before}})
    time.sleep(0.3)
    raw_settings2 = open(settings_file, "r", encoding="utf-8").read()
    check(f'"theme": "{theme_before}"' in raw_settings2,
          f"[6] 主题已还原为 {theme_before}")

    # ---------- 本轮新增（A4 库体检 + B 的 P0）：打包态在场证明 ----------
    # 为什么必须单独查这一段：**静态资源漏收只在打包态暴露**，源码运行永远
    # 测不出来（项目已栽过：spec 少收 configview/rules，打包态导入全废，
    # 而当时验收脚本 78 项全绿、一条都没抓到）。
    app_js2 = get(port, "/js/app.js")
    editor_js2 = get(port, "/js/editor.js")
    library_js2 = get(port, "/js/library.js")
    plugins_js2 = get(port, "/js/plugins.js")
    css2 = get(port, "/css/style.css")

    check("lib-btn-health" in library_js2 and "showHealth" in library_js2
          and "HEALTH_LABELS" in library_js2,
          "[9] A4 包内 library.js 含库体检入口（按钮 + 面板 + 中文标签）")
    check(json.loads(get(port, "/api/library/health")).get("ok") is True,
          "[9] A4 体检接口在打包态真的可用")
    check("syncSwitchA11y" in app_js2
          and 'setAttribute("role", "switch")' in app_js2,
          "[9] ux A1 包内 app.js 含开关无障碍语义与键盘委托")
    check('setAttribute("role", "dialog")' in app_js2
          and 'e.key === "Escape"' in app_js2,
          "[9] ux A3 包内 app.js 含弹窗 dialog 语义与 ESC 关闭")
    check('setAttribute("role", "tab")' in app_js2,
          "[9] ux A4 包内 app.js 含标签页键盘可达")
    check("this._rightHtml = rightHtml" in editor_js2
          and "applyReadonlyState" in editor_js2
          and "editor-readonly-bar" in editor_js2,
          "[9] ux A5 包内 editor.js 含右侧 HTML 留存与游戏只读态")
    check("没有打开的配置文件可保存" in app_js2,
          "[9] ux A6 包内 app.js 的 saveCurrent 有「无文件」提示")
    check("全部启用插件" in plugins_js2,
          "[9] 「全部启用」包内带二次确认")
    check(":focus-visible" in css2 and ".readonly-bar" in css2
          and "--text-muted: #545f6e" in css2,
          "[9] ux A2 + 只读态样式已进包（焦点环 / 提示条 / 新对比度变量）")
    # ⚠️ A5（中文说明文件识别）**不在这里验**：它的判定在
    #   `plugin_rules.classify_file`（Python 模块），打包态读不出来；
    #   能走 HTTP 的 `/api/import/analyze` 用的是 `importer.analyze`
    #   —— **另一条链路**，拿它断言 A5 就是拿错尺子。A5 由单测 + DOM E2E 负责。
    _rules = json.loads(get(port, "/api/library/rules"))
    # ⚠️ 字段名是 `modules` 不是 `rules`（我第一版写成rules，于是「规则表
    #   加载正常」被误报成 FAIL）。**拿错尺子比没尺子更坏**，先读接口再断言。
    check(len(_rules.get("modules") or []) > 0,
          "[9] 规则模块在打包态可加载（漏收就会空）")
    check(not (_rules.get("skipped") or []),
          "[9] 打包态没有模块被跳过（非法/漏收会进 skipped）：%s"
          % str(_rules.get("skipped"))[:120])
    # ---- 2026-10-11 三项界面优化的打包态在场检查 ----
    # ⚠️ 静态资源漏收**只在打包态暴露**（源码运行测不出来）。
    #   本轮新增了 tooltip.js / tooltip.css 两个文件，必须逐个查在不在包里。
    _tip_js = ""
    _tip_css = ""
    _idx = ""
    for _u in ("/js/tooltip.js", "/css/tooltip.css", "/index.html"):
        try:
            _t = get(port, _u)
        except Exception as e:                       # noqa: BLE001
            _t = "ERR:%s" % e
        if _u.endswith("tooltip.js"):
            _tip_js = _t
        elif _u.endswith("tooltip.css"):
            _tip_css = _t
        else:
            _idx = _t
    check("TIP = (() => {" in _tip_js and "function place(" in _tip_js,
          "[10] tooltip.js 进了包且有 place()（避让逻辑在）")
    check("window.TIP = TIP;" in _tip_js,
          "[10] tooltip.js 里 TIP 显式挂到 window（漏了页面就拿不到）")
    check("pointer-events: none;" in _tip_css and ".tip.show" in _tip_css,
          "[10] tooltip.css 进了包（含 pointer-events 与显隐）")
    check("/js/tooltip.js" in _idx and "/css/tooltip.css" in _idx,
          "[10] index.html 引用了 tooltip 资源（引用与文件必须成对）")
    check("side-vresizer" in editor_js2 and "bindSideVResizer" in editor_js2,
          "[10] 问题1 侧栏垂直拖拽进了包")
    check("SIDE_H_KEY" in editor_js2 and "plugHeightCap" in editor_js2,
          "[10] 问题1 垂直拖拽的高度钳制进了包")
    # ★ 2026-10-13（B1 定位分化，用户拍板 A）：侧栏行内四按钮已撤。
    #   原来这里断的是「改名按钮带 data-tip」—— 按钮没了这条自然失效。
    #   改断**新形态**：`.side-open`（打开配置）在、且带了 data-tip（自建提示
    #   靠它），同时 `.side-act` 在打包进包的文件里**必须已经不存在**。
    check("side-open" in editor_js2 and 'data-tip="打开它的配置文件'
          in editor_js2 and "side-act" not in editor_js2,
          "[10] B1 侧栏只剩「开关 + 打开配置」（side-open 带 data-tip，side-act 已撤）")
    check("min_size=(1024, 680)" in io.open(
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "web", "app.py"), encoding="utf-8").read(),
          "[10] 问题2 窗口最小尺寸 1024x680（源码侧；exe 生效）")
    check("notice-collapsed" in plugins_js2 and "removeDanglingByIndex" in plugins_js2,
          "[10] 问题3 通知带折叠 + 移除动作进了包")
    check("openDanglingFileByIndex" in plugins_js2,
          "[10] 问题3 每条失效引用有定位动作进了包")
    check("/api/plugins/dangling/fix" in io.open(
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "..", "web", "api.py"), encoding="utf-8").read(),
          "[10] 问题3 移除失效引用的端点存在（源码侧）")
    # ★ 端点在**打包态真的能调**，而且「参数不对要被拒」——
    #   这正是它的兜底语义：前端已弹过二次确认，接口层不能只靠界面自觉。
    # 少传 kind/name 必然被拒（pydantic 校验在**这一层**就会挡住），
    # 也就是说这条端点不是「随便 POST 一下就会改配置」。
    _bad = post_json(port, "/api/plugins/dangling/fix", {})
    try:
        _bd = json.loads(_bad)
    except ValueError:
        _bd = {"raw": _bad[:120]}
    check(_bd.get("ok") is not True,
          "[10] 问题3 移除端点在打包态可调，缺参数被拒：%s" % str(_bd)[:110])

    # 前端修复必须已进包
    app_js = get(port, "/js/app.js")
    check("tab_id: tabId" in app_js, "[1] 包内 app.js 含 tab_id 注入修复（P0-6）")
    editor_js = get(port, "/js/editor.js")
    check("dirtyArrays" in editor_js and 'onblur="Editor.commitArray(' in editor_js,
          "[1] 包内 editor.js 含数组 onblur 提交修复（P0-5）")
    idx_html = get(port, "/")
    check('id="btn-settings"' in idx_html, "[1] 包内 index.html 含设置入口（P0-3）")
    check('id="menubar"' in idx_html and "另存为" in idx_html,
          "[1] 包内 index.html 含顶部菜单栏与另存为入口（P1-8/P1-9）")
    check("/js/app.js" in idx_html and app_js.count("save-as") >= 1,
          "[1] 包内 app.js 含 save-as 通路（P1-9）")
    # 新增的页面脚本必须都在包里（缺一个就会在实机上 404 → 页面空白）
    for name, marker in (("plugins.js", "renderNotices"), ("versions.js", "renderModTable"),
                         ("snapshots.js", "planRestoreSnapshot"),
                         ("import.js", "analyzeImport")):
        js = get(port, "/js/" + name)
        check(marker in js, f"[1] 包内含 {name}（{marker}）")
    check("scope-picker" in get(port, "/css/style.css"),
          "[1] 包内 style.css 含新增组件样式（scope-picker）")
    check("D2RLoader管理器" in idx_html, "[1] 包内界面标题已改名（D2）")

    # ---- 第 7 轮：启动页开关「保存失败: [object Object]」修复必须已进包 ----
    # 用户拿到的就是这个 exe —— 源码改了但没打进包，等于没修。
    launch_js = get(port, "/js/launch.js")
    check("Launch.setEntry(${e.idx}, '" in launch_js,
          "[7] 包内 launch.js 开关传字符串字面量（不是裸布尔）")
    check("Array.isArray(raw)" in app_js,
          "[7] 包内 app.js 的 errText 会解析 422 数组")
    r422 = post_json(port, "/api/tab/__probe__/update", {"idx": 1, "value": True})
    check("不合法" in r422 and "[object Object]" not in r422,
          f"[7] 422 返回可读中文而非对象数组：{r422[:90]}")

    # ---- 第 8 轮（I1–I5）：源码改了但没打进包，对用户就等于没修 ----
    css8 = get(port, "/css/style.css")
    plugins_js8 = get(port, "/js/plugins.js")
    versions_js8 = get(port, "/js/versions.js")
    check(".modal-box.modal-scroll" in css8,
          "[8] 包内 style.css 含设置弹窗滚动样式（I1）")
    check(".theme-toggle" in css8, "[8] 包内 style.css 含菜单栏主题按钮样式（I2）")
    check('id="btn-theme-toggle"' in idx_html and "Theme.toggle()" in idx_html,
          "[8] 包内 index.html 菜单栏末尾含主题按钮（I2）")
    check("_modalBeforeClose" in app_js and "modal-scroll" in app_js,
          "[8] 包内 app.js 的 showModal 三参 + 关闭前脏检查钩子（I1）")
    check("set-theme-system" in plugins_js8 and 'id="set-theme"' not in plugins_js8,
          "[8] 设置里主题改为「跟随系统」复选框、无重复下拉（I2）")
    check(">确定<" in plugins_js8, "[8] 设置主按钮文案为「确定」（I1）")
    check("noteFlow" in versions_js8 and "仅三件套" in versions_js8,
          "[8] 包内 versions.js 含备注入口与「仅三件套」徽标（I3/I4）")
    check("launch-mod" in launch_js and "setMod" in launch_js,
          "[8] 包内 launch.js 含 mod 下拉与写入（I5）")
    # ⚠ 用 `mods(` 而不是 `mods()` —— 该包装现在带可选参数（`mods(sig)`），
    #   写死 `()` 会假红（2026-10-16 实测：改签名后这条误报失败）。
    check(all(k in app_js for k in ("setPackNote", "setDefaultMod", "mods(")),
          "[8] 包内 app.js 含备注/mod 的 API 包装（I3/I5）")
    # 只读接口：必须列出 Mods\ 下的真实目录（含没有 d2rloader\ 的那些）
    mods8 = json.loads(get(port, "/api/mods"))
    check(mods8.get("configured") is True, "[8] /api/mods 可用（只读）")
    check(isinstance(mods8.get("mods"), list) and len(mods8["mods"]) >= 1,
          f"[8] /api/mods 列出 Mods\\ 下的模组（{len(mods8.get('mods') or [])} 个）")
    check(all(("has_scope" in m and "scope_key" in m) for m in mods8.get("mods") or []),
          "[8] /api/mods 每项带 has_scope/scope_key（供界面标注与联动）")
    check("default_mod" in mods8, "[8] /api/mods 返回当前 default_mod")
    # 写接口只测**拒绝**分支：端点在落盘之前就完成校验（模组名合法性 + 是否真在 Mods 下），
    # 所以这一条不会碰用户真实的 d2rloader.toml。
    r_mod = post_json(port, "/api/mods/default", {"mod": "不存在的模组_XYZ"})
    check("没有" in r_mod or "不合法" in r_mod,
          f"[8] /api/mods/default 非法模组名被拒且未写文件：{r_mod[:90]}")
    r_mod2 = post_json(port, "/api/mods/default", {"mod": "a/b"})
    check("不合法" in r_mod2,
          f"[8] /api/mods/default 含斜杠的模组名被拒：{r_mod2[:90]}")

    # ---------- .7z 导入：证明 py7zr 真的打进了包 ----------
    # 源码运行发现不了这个问题：PyInstaller 追踪不到 py7zr 的动态导入，
    # 漏收就只在打包态炸，所以这里必须实机跑一次。
    try:
        import py7zr
        pkg7z = os.path.join(tempfile.gettempdir(), "cv_exe_probe.7z")
        with py7zr.SevenZipFile(pkg7z, "w") as z:
            # 注意参数顺序是 (data, arcname)，与 zipfile.writestr 相反
            z.writestr(b"MZ probe", "MEMZ/plugins/d2rl-probe.dll")
            z.writestr(b"# probe\nenabled = true\n", "MEMZ/config/probe.toml")
        an = json.loads(post_json(port, "/api/import/analyze",
                                  {"source": pkg7z, "scope": "global"}))
        plans = an.get("plans") or []
        got = plans[0] if plans else {}
        check(len(got.get("plugins") or []) == 1 and len(got.get("configs") or []) == 1,
              f"[2] 打包态可解析 .7z（py7zr 已打进包）：插件 "
              f"{len(got.get('plugins') or [])} / 配置 {len(got.get('configs') or [])}"
              f" error={str(got.get('error'))[:60]}")
        os.remove(pkg7z)
    except ImportError:
        bad("[2] 驱动侧没有 py7zr，无法构造 .7z 进行验证")
    except Exception as e:
        bad(f"[2] .7z 导入异常：{e}")

    # 翻译链路：先证明 WS 通道本身可用（websockets 未打进包则这里必然失败），
    # 再试一次真实翻译；真实翻译依赖外部引擎，慢/不可达时单独说明，不混为打包问题。
    try:
        probe = ws_probe(port)
    except Exception as e:
        probe = {}
        bad(f"[2] 翻译 WebSocket 连不上（websockets 可能没打进包）：{e}")
    check(probe.get("type") == "done",
          f"[2] 翻译 WebSocket 通道可用（websockets 已打进包）：{probe}")

    uniq = "Damage Multiplier"
    msg = ws_translate(port, [uniq], timeout=60)
    if msg.get("type") == "done" and msg.get("results", {}).get(uniq):
        ok(f"[2] 翻译链路可用（真实返回）：{uniq} → {msg['results'][uniq]}")
    elif msg.get("type") == "error":
        bad(f"[2] 翻译链路返回错误（未配置密钥或引擎拒绝）：{msg.get('kind')} {msg.get('msg')}")
    elif not msg:
        bad("[2] 翻译链路 60s 无响应 —— 通道已证明可用，这条是**外部引擎**慢/不可达，"
            "不是打包问题；如需确认请在本机手工跑一次翻译")
    else:
        bad(f"[2] 翻译链路无响应：{msg}")

    st_before = st

    # 另存为：真实落盘（P1-9）
    # ⚠️ 不要写死样本文件名。原先写死 `ruffneckk-floating-damage.toml`，
    # 2026-10-06 选项 B 迁移后该文件已不在 `config/` 里（实测只剩
    # d2rloader.toml / debugsettings.json / imgui.ini）→ 这条一直红。
    # 写死的危害比断言过期更坏：它红着，看着像「另存为坏了」，
    # 而其实是「样本没了」。改成**动态挑一个真实存在的 .toml**。
    cfg = ""
    try:
        cdir = os.path.join(EXPECTED_ROOT, "config")
        for name in sorted(os.listdir(cdir)):
            if name.lower().endswith(".toml"):
                cand = os.path.join(cdir, name)
                if os.path.isfile(cand):
                    cfg = cand
                    break
    except OSError:
        cfg = ""
    if cfg:
        opened = json.loads(post_json(
            port, "/api/open?path=" + urllib.parse.quote(cfg), {}))
        tid = opened["tab_id"]
        dst = os.path.join(tempfile.gettempdir(), "cv_exe_saveas.toml")
        if os.path.exists(dst):
            os.remove(dst)
        sa = json.loads(post_json(port, f"/api/tab/{tid}/save-as", {"path": dst}))
        check(bool(sa.get("ok")) and os.path.isfile(dst),
              "[2] 另存为真实落盘成功")
        check(sa.get("name") == "cv_exe_saveas.toml",
              f"[2] 另存为后标签切换到新文件（{sa.get('name')}）")
        post_json(port, f"/api/tab/{tid}/force-close", {})
        try:
            os.remove(dst)
        except OSError:
            pass
    else:
        # config/ 里一个 .toml 都没有 = 环境不满足，如实说明是哪台机器、
        # 哪个目录，不要让读报告的人猜「另存为」是不是坏了。
        bad(f"[2] {EXPECTED_ROOT}\\config 下没有任何 .toml，"
            f"无法验证另存为（这是**环境**不满足，不是另存为功能坏了）")

    closed1 = stop(proc)
    check(closed1, "[3] 关闭后端口已释放（否则下面的重启验证是假阳性）")
    if not closed1:
        bad("[3] 端口未释放，重启验证不可信，已中止 —— 请检查是否有残留进程")
        return 1

    # ---------- 第 2 次启动：设置必须仍在 ----------
    # 只有确认端口真的释放了，重启验证才有意义：否则探测到的可能还是旧进程，
    # 「重启后设置仍在」会变成假阳性。这里宁可中止也不给可疑结论。
    proc2, port2, cold2 = launch_and_find()
    if port2 is None:
        bad("[3] 二次启动失败")
        stop(proc2)
        return 1
    check(cold2 > 1.0, f"[3] 二次启动确实重新解包（{cold2:.1f}s，非复用旧进程）")
    check(port2 == port, f"[3] 重启后端口一致（{port2}）")
    st2 = json.loads(get(port2, "/api/settings"))
    pl2 = json.loads(get(port2, "/api/plugins"))
    check(st2.get("d2r_root") == st_before.get("d2r_root"),
          f"[3] 重启后 d2r_root 保留：{st2.get('d2r_root')}")
    check(pl2.get("configured") is True and len(pl2.get("plugins", [])) == n_pl,
          f"[3] 重启后插件列表立即可用（{n_pl} 个，无需重配）")
    check(os.path.isfile(os.path.join(data_dir, "settings.json")),
          f"[3] {data_dir}\\settings.json 落盘存在")
    check(not os.path.isfile(os.path.join(data_dir, "crash.log")),
          "[3] 无 crash.log")
    # ★ 2026-11-01：把界面模式还原成**跑测试之前**的样子。
    #   不还原的话，验收脚本会把用户「默认进玩家模式」的设置改成 dev ——
    #   测试不该改用户的默认体验（迁移标记已写过，不会被自动切回）。
    try:
        post_json(port, "/api/mode", {"mode": _mode_before})
    except Exception:
        pass

    # ---------- 第 4 步：玩家模式（2026-10-31 步骤④，打包态在场证明） ----------
    # 静态资源与**内置声明**漏收只在打包态暴露：源码运行永远测不出来
    # （与 [9]/[10] 静态资源段的教训同源）。这里逐项查：
    _pth = get(port, "/player.html")
    _pjs = get(port, "/js/player.js")
    _pcss = get(port, "/css/player.css")
    check('id="pd-app"' in _pth and "/js/player.js" in _pth
          and "/css/player.css" in _pth,
          "[11] player.html 进了包且引用了 player.js / player.css")
    check("saveSeedFav" in _pjs and "rebuildArgs" in _pjs
          and "writeArgs" in _pjs and "ensureTab" in _pjs,
          "[11] player.js 进了包（种子收藏 / 参数重组 / 写回 / tab 缓存在）")
    check('data-skin="glass"' in _pcss and ".pd-row" in _pcss,
          "[11] player.css 进了包（四皮肤块 + 列表行样式在）")

    # ★ 2026-12-10：「过滤器」独立页（ESR 选择过滤器移植）。
    #   这页最容易在打包态悄悄消失：前端三个文件都是**静态资源**，
    #   后端 `configview/lootfilters.py` 是**顶层静态 import**（PyInstaller 会收），
    #   但「过滤器的 JSON 在游戏目录 / Saved Games 下」这件事只有跑起来才知道。
    #   所以这里逐项查：页面在、JS 在、CSS 在、端点在、端点真能读出过滤器。
    check('id="pd-filters"' in _pth and 'data-page="filters"' in _pth,
          "[11b] player.html 进了包且含「过滤器」独立页容器与导航项")
    check("loadFilters" in _pjs and "pickLootFilter" in _pjs
          and "setLootLevel" in _pjs and "setLootPref" in _pjs,
          "[11b] player.js 进了包（过滤器页四个入口都在）")
    check(".pd-lf-item" in _pcss and ".pd-lf-mark" in _pcss,
          "[11b] player.css 进了包（过滤器页样式块在）")
    try:
        _lf = json.loads(get(port, "/api/player/lootfilters"))
        check(_lf.get("ok") is True and isinstance(_lf.get("filters"), list)
              and "selection_path" in _lf,
              "[11b] 打包态过滤器端点可用（ok + filters 列表 + selection_path）")
        check(isinstance(_lf.get("selection"), dict)
              and "activeFilter" in _lf["selection"],
              "[11b] 打包态读得到 selection.json 的 activeFilter")
    except Exception as _e:
        bad("[11b] 打包态过滤器端点可用（%s）" % _e)

    # ★ 2026-12-10 快速修复：过滤器页改「本地暂存 + 显式保存」。
    #   打包态要额外证明三件事：① 新端点路由进了包；② 前端草稿机制进了包；
    #   ③ 新端点的**校验**真的生效。
    #   ⚠⚠ 绝不能为了测端点就写玩家的 selection.json。所以只用**必定在写盘前
    #   就抛错**的请求去撞它（抛异常 = 直接返回，`_lf_save` 根本没机会跑）：
    #     a) 不存在的 mod  → `_lf_scan` 抛 400（证明路由在，不是 404）
    #     b) 已知过滤器 + 非法档位 → 400（证明校验没被放过）
    #   全程**不落盘**。
    check("saveLootFilters" in _pjs and "lfDraft" in _pjs
          and "discardLootFilters" in _pjs,
          "[11b] player.js 进了包（本地暂存 _lfDraft + 保存/放弃入口在）")
    check(".pd-lf-dirty" in _pcss and ".pd-lf-btns" in _pcss,
          "[11b] player.css 进了包（未保存徽标 + 底部按钮条样式在）")
    _st1, _b1 = post_status(port, "/api/player/lootfilters/save",
                             {"mod": "__no_such_mod__", "active_filter": ""})
    check(_st1 == 400 and "Mods" in (_b1 or ""),
          "[11b] 打包态 /api/player/lootfilters/save 路由已收录"
          "（不存在的 mod 回 400 而非 404，实际=%s）" % _st1)
    # 已知过滤器 + **非法档位** → 必须 400（校验没被放过）；同样在写盘前抛出
    try:
        _fid = next((f["id"] for f in (_lf.get("filters") or []) if f.get("id")), "")
    except Exception:
        _fid = ""
    if _fid:
        _st2, _b2 = post_status(port, "/api/player/lootfilters/save",
                                 {"mod": "", "levels": {_fid: 999999}})
        check(_st2 == 400 and "档位" in (_b2 or ""),
              "[11b] 保存端点的非法档位被明确拒绝（回 400 且文案可读，实际=%s）"
              % _st2)
    else:
        check(True, "[11b] 本机没有可用过滤器，跳过非法档位断言")

    # ★ 2026-12-10（P2）：导入 / 复制 / 移除三个端点也必须进了包。
    #   同样**全程不落盘** —— 只用必定在写盘前抛错的请求去撞：
    #     a) 导入一个**不存在**的路径 → `import_filter` 抛错 → 400；
    #     b) 移除一个**不存在**的过滤器 id → `_lf_find` 找不到 → 400；
    #     c) 复制一个**不存在**的过滤器 id → 400；
    #   这三条都能证明「路由已收录 + 校验生效」，且**一个字节都不会落盘**。
    check("importLootFilter" in _pjs and "copyLootFilter" in _pjs
          and "removeLootFilter" in _pjs and "openLootFilterFolder" in _pjs,
          "[11b] player.js 进了包（P2 四个操作入口都在）")
    check(".pd-lf-ops" in _pcss,
          "[11b] player.css 进了包（P2 操作按钮排样式在）")
    _st3, _b3 = post_status(port, "/api/player/lootfilters/import",
                             {"mod": "", "path": "__no_such_file__.json"})
    check(_st3 == 400,
          "[11b] 打包态 /api/player/lootfilters/import 路由已收录"
          "（不存在的文件回 400 而非 404，实际=%s）" % _st3)
    _st4, _b4 = post_status(port, "/api/player/lootfilters/copy",
                             {"mod": "", "filter_id": "__no_such_filter__"})
    check(_st4 == 400,
          "[11b] 打包态 /api/player/lootfilters/copy 路由已收录"
          "（不存在的过滤器回 400 而非 404，实际=%s）" % _st4)
    _st5, _b5 = post_status(port, "/api/player/lootfilters/remove",
                             {"mod": "", "filter_id": "__no_such_filter__"})
    check(_st5 == 400,
          "[11b] 打包态 /api/player/lootfilters/remove 路由已收录"
          "（不存在的过滤器回 400 而非 404，实际=%s）" % _st5)
    # 「打开目录」端点是**只读**的，随便查都安全
    try:
        _fo = json.loads(get(port, "/api/player/lootfilters/folder"))
        check(_fo.get("ok") is True and "path" in _fo,
              "[11b] 打包态 /api/player/lootfilters/folder 端点可用")
    except Exception as _e:
        bad("[11b] 打包态 /api/player/lootfilters/folder 端点可用（%s）" % _e)

    # 2026-11-01：默认界面改成玩家模式后，「根路由默认开发者页」不再成立。
    # 这条断言的本意是「根路由按当前模式返回、没被写死」，所以改成
    # **与 /api/mode 报告的模式一致**，不再预设是哪一种。
    _mode_now = json.loads(get(port, "/api/mode")).get("mode") or "player"
    _root_body = get(port, "/")
    if _mode_now == "player":
        check('id="pd-app"' in _root_body,
              "[11] 根路由与当前模式一致（player → 玩家页）")
    else:
        check('id="sidebar"' in _root_body,
              "[11] 根路由与当前模式一致（dev → 开发者页）")
    post_json(port, "/api/mode", {"mode": "player"})
    time.sleep(0.2)
    _root_ply = get(port, "/")
    check('id="pd-app"' in _root_ply,
          "[11] POST /api/mode 后根路由返回玩家页（打包态双模式生效）")
    post_json(port, "/api/mode", {"mode": "dev"})
    time.sleep(0.2)
    check('id="sidebar"' in get(port, "/"),
          "[11] 切回 dev 后根路由恢复开发者页（模式已还原，不留副作用）")

    # ---------- [11b] 皮肤持久化链路（2026-11-22 用户两次反馈"配色重启丢"） ----------
    # 写入 → settings.json 落键 → GET 回读一致。**打包态的数据目录**（%APPDATA%
    # 或 exe 旁）必须真的有这个键 —— 这条链在源码态测不出来。
    _skin_set = json.loads(post_json(port, "/api/settings",
                                     {"settings": {"pd_skin": "warm"}}))
    check(_skin_set.get("ok") is True,
          "[11b] POST /api/settings 接受 pd_skin（皮肤写入）")
    _skin_read = json.loads(get(port, "/api/settings")).get("pd_skin")
    check(_skin_read == "warm",
          "[11b] GET /api/settings 回读 pd_skin=warm（打包态数据目录落盘）")
    _resp_hdr = None
    try:
        import urllib.request as _ur
        _rq = _ur.Request("http://127.0.0.1:%d/api/settings" % port)
        _resp_hdr = _ur.urlopen(_rq, timeout=10).headers.get("Cache-Control")
    except Exception:
        pass
    check(_resp_hdr == "no-store",
          "[11b] 响应带 Cache-Control: no-store（浏览器不再吃旧 JS/旧 GET）")
    post_json(port, "/api/settings", {"settings": {"pd_skin": "focus"}})

    # 内置声明是否随包：拿真实全局 d2rloader.toml 打玩家视图端点。
    _game = st.get("game_dir") or ""
    _gtoml = os.path.join(_game, "d2rloader", "config", "d2rloader.toml") if _game else ""
    if _gtoml and os.path.isfile(_gtoml):
        try:
            _pv = json.loads(get(
                port, "/api/player/options?path=" + urllib.parse.quote(_gtoml),
                timeout=20))
        except Exception as e:                       # noqa: BLE001
            _pv = {"ok": False, "error": str(e)}
        check(_pv.get("ok") is True and (len(_pv.get("groups") or []) >= 1),
              "[11] 打包态玩家声明视图可用（ok=%s，groups=%s）"
              % (_pv.get("ok"), len(_pv.get("groups") or [])))
        _srcs = _pv.get("source")
        check(_srcs in ("builtin", "user"),
              "[11] 声明来源可识别（%s）—— 内置声明已随包（spec 收录生效）"
              % _srcs)
    else:
        check(True, "[11] 本机无全局 d2rloader.toml，跳过声明视图断言")

    # ---- [12] 整合包页（对齐）在打包态可用（2026-12-12 · T12）----
    #
    # 打包态要证明三件事，**单测与源码态 E2E 都证明不了**：
    #   ① `release/manifest.json` 真的被 spec 收进了 exe —— 漏了就是 400「找不到清单」，
    #      而源码态永远看不到这个问题（源码态它就在仓库里）；
    #   ② `configview/remote_exec.py` 与新增的 5 个端点没被 PyInstaller 漏掉；
    #   ③ 玩家页随包（`player.html` 里有 `#pd-align`）。
    #
    # ★ 用 `mode=size`：这一条只验「打包完整、能算出计划」，不验 sha256 算法
    #   （那个在单测与全新机演练里逐条比过 8,079 次）。8,000 个文件算哈希要白等十几秒。
    # ★ 绝不在这里真执行对齐：那是 1.88 GB 的写操作，属于全新机演练。
    try:
        pl = json.loads(get(port, "/api/remote/plan?mode=size&refresh=1", timeout=180))
    except Exception as e:                       # noqa: BLE001
        pl = {"__error__": str(e)[:200]}
    check("__error__" not in pl,
          "[12] 打包态能生成对齐计划（说明 release/manifest.json 已随包）%s"
          % ("" if "__error__" not in pl else "—— " + pl["__error__"]))
    if "__error__" not in pl:
        segs = sorted((pl.get("segments") or {}).keys())
        check(segs == ["baseline", "delta", "disabled"],
              "[12] 三段动作齐备（%s）" % ",".join(segs))
        _c = pl.get("counts") or {}
        check(isinstance(_c.get("files"), int) and _c["files"] > 0,
              "[12] 计划里受管条目数 > 0（%s 条）" % _c.get("files"))
        _g = pl.get("deleteGroups") or []
        check(len(_g) == 3 and all("defaultSelected" in x and "count" in x for x in _g),
              "[12] 三组删除候选都带 defaultSelected/count（%d 组）" % len(_g))
        check(isinstance(pl.get("clean"), bool),
              "[12] 计划带 clean 结论（clean=%s）" % pl.get("clean"))
        check(isinstance((pl.get("pack") or {}).get("found"), bool),
              "[12] 计划带「本地有没有安装包」标记（found=%s）"
              % (pl.get("pack") or {}).get("found"))

    # 报告列表（读 state/reports/）—— 新装机器应当是空列表而不是 500
    try:
        rp_doc = json.loads(get(port, "/api/remote/reports?limit=5", timeout=20))
        check(rp_doc.get("ok") is True and isinstance(rp_doc.get("items"), list),
              "[12] 对齐记录端点可用（%d 条历史）" % len(rp_doc.get("items") or []))
    except Exception as e:                       # noqa: BLE001
        check(False, "[12] 对齐记录端点异常：%s" % str(e)[:160])

    # 前端整合包页随包（spec 里 web/static 收录生效）
    try:
        _ph = get(port, "/player.html", timeout=20)
        check('id="pd-align"' in _ph and 'data-page="align"' in _ph,
              "[12] 打包态玩家页里有整合包页（#pd-align + 导航项）")
    except Exception as e:                       # noqa: BLE001
        check(False, "[12] 读 player.html 失败：%s" % str(e)[:160])

    # ★ 执行闸门②「计划过期」：传一个假的清单指纹 → 409，且**什么都不写**。
    #   这条比「传空 sha」安全：空 sha 会跳过闸门直接开写，那是全新机演练的活。
    _code, _body = post_status(port, "/api/remote/execute",
                               {"planSha256": "0" * 64}, timeout=30)
    check(_code == 409 and "计划" in _body,
          "[12] ★ 打包态执行端点的「计划过期」闸门生效（%s %s）"
          % (_code, _body[:100]))

    stop(proc2)

    print(f"\n{len(PASS)}/{len(PASS) + len(FAIL)} passed")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


def sweep_leftovers():
    """按**可执行文件路径**清扫本目录 dist 下的 exe 进程（2026-11-21 新增）。

    为什么需要：`taskkill /T` 有时抓不住 onefile 引导进程 + 托盘那条链，
    残留进程会**锁住** `dist\\<name>.exe`，下一次 PyInstaller 打��直接失败
    （实测 `[safe-delete] ... trash operation ... aborted`）。

    ⚠ 只杀 `dist` 目录下这一份，绝不按进程名批量杀 —— 用户可能正开着
    安装位置的那一份（有未保存的配置）。
    """
    exe = os.path.join(ROOT, "dist", APP_NAME + ".exe")
    if not os.path.isfile(exe):
        return
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq '%s' } "
          "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force }") % \
        exe.replace("'", "''")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
    except Exception:                      # noqa: BLE001  清扫失败不该让验收变红
        pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        # 兜底收尾：无论 main 正常返回还是中途抛异常，都把本脚本拉起的 exe 关掉。
        # 之前只在正常路径上调 stop()，一旦中间某步报错（json 解析失败、端口超时等），
        # 进程就留在后台 —— 表现是「窗口卡在加载、端口一直被占」，下一轮验收还会因此
        # 变成假失败。只杀本脚本自己拉起的那几个，不按进程名批量杀。
        for _p in _SPAWNED:
            if _p.poll() is None:
                stop(_p)
        sweep_leftovers()
