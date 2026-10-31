# -*- coding: utf-8 -*-
"""打包态·玩家模式隔离探针（2026-10-31 步骤④）。

为什么不直接跑 e2e_exe：本机有一个**用户自己打开的**管理器窗口占着
17260 端口、且指向用户真实数据目录；e2e_exe 的前置检查会（正确地）
拒绝在残留进程下开跑。本探针用**临时 APPDATA** 起一份独立 exe：
- 数据目录落临时目录（不读写用户数据）；
- 端口另择（不碰用户进程）；
- 只验「玩家模式在打包态是否真的可用」这一组断言。

跑法：.venv/Scripts/python.exe tests/_probe_exe_player.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
EXE = os.path.join(ROOT, "dist", "D2RLoader管理器.exe")

RES = []


def ok(m):
    RES.append((True, m))
    print("  PASS " + m)


def bad(m):
    RES.append((False, m))
    print("  FAIL " + m)


def get(port, path, timeout=10):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
        return r.read().decode("utf-8")


def post_json(port, path, body, timeout=15):
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def find_port(start=17310, end=17360):
    import socket
    for p in range(start, end):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return None


if not os.path.isfile(EXE):
    print("找不到 dist exe，请先打包")
    sys.exit(1)

tmp = tempfile.mkdtemp(prefix="exeplayer_")
env = dict(os.environ)
env["APPDATA"] = tmp                      # exe 数据目录 → 临时
proc = subprocess.Popen([EXE], env=env, cwd=os.path.dirname(EXE))
port = None
try:
    # 轮询等待（exe 自选端口 17260-17300；用户进程占着 17260，会顺延）
    deadline = time.time() + 60
    cand = [17260, 17261, 17262, 17263, 17264]
    # 认领条件：/api/meta 的 data_dir 必须指向**本次的临时 APPDATA** ——
    # 本机同时有一个用户自己开的旧实例（也监听 17260 且同样应答），
    # 只看「有服务」会把它的端口认成自己的（实测：拿旧 exe 测 /player.html → 404）。
    tmplow = os.path.normcase(tmp)
    while time.time() < deadline and port is None:
        for p in cand:
            try:
                _m = json.loads(get(p, "/api/meta", timeout=1.5))
                if os.path.normcase(str(_m.get("data_dir", ""))).startswith(tmplow):
                    port = p
                    break
            except Exception:
                pass
        if port is None:
            time.sleep(0.6)
    if port is None:
        bad("[0] 60s 内未发现 exe 服务端口")
        sys.exit(1)
    ok(f"[0] exe 启动并监听 {port}（数据目录={tmp}）")

    _pth = get(port, "/player.html")
    _pjs = get(port, "/js/player.js")
    _pcss = get(port, "/css/player.css")
    ok("[11] player.html 进包") if ('id="pd-app"' in _pth
                                    and "/js/player.js" in _pth) else bad("[11] player.html 进包")
    ok("[11] player.js 进包（关键函数在）") if ("saveSeedFav" in _pjs
        and "rebuildArgs" in _pjs and "writeArgs" in _pjs) else bad("[11] player.js 进包")
    ok("[11] player.css 进包（四皮肤在）") if ('data-skin="glass"' in _pcss) else bad("[11] player.css 进包")

    _rd = get(port, "/")
    ok("[11] 根路由默认开发者页") if 'id="sidebar"' in _rd else bad("[11] 根路由默认开发者页")
    post_json(port, "/api/mode", {"mode": "player"})
    time.sleep(0.3)
    ok("[11] 切玩家模式后根路由返回玩家页") if 'id="pd-app"' in get(port, "/") \
        else bad("[11] 切玩家模式后根路由返回玩家页")
    post_json(port, "/api/mode", {"mode": "dev"})
    time.sleep(0.3)
    ok("[11] 切回 dev 恢复开发者页") if 'id="sidebar"' in get(port, "/") \
        else bad("[11] 切回 dev 恢复开发者页")

    # 内置声明随包：临时数据目录里没有用户声明 → source 必为 builtin。
    # 造一份临时 d2rloader.toml，走玩家视图端点。
    tdir = os.path.join(tmp, "g", "d2rloader", "config")
    os.makedirs(tdir, exist_ok=True)
    tpath = os.path.join(tdir, "d2rloader.toml")
    with open(tpath, "w", encoding="utf-8") as f:
        f.write("[d2rloader]\ntext_locale = \"zhCN\"\n"
                "[d2rcore.automap]\nshow_area_name = true\n")
    v = json.loads(get(port, "/api/player/options?path="
                       + urllib.parse.quote(tpath), timeout=20))
    ok("[11] 打包态玩家声明视图 ok（groups=%d）" % len(v.get("groups") or [])) \
        if v.get("ok") is True and (v.get("groups") or []) else bad("[11] 声明视图不可用")
    ok("[11] 声明来源=builtin（内置声明已随包）") if v.get("source") == "builtin" \
        else bad("[11] 声明来源=%r（内置声明未随包？）" % v.get("source"))
    _opts = [o for g in (v.get("groups") or []) for o in (g.get("options") or [])]
    _hit = [o for o in _opts if o.get("present")]
    ok("[11] 声明键命中现场值（%d/%d）" % (len(_hit), len(_opts))) if _hit \
        else bad("[11] 声明键未命中现场值")
finally:
    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    shutil.rmtree(tmp, ignore_errors=True)

n_ok = sum(1 for c, _ in RES if c)
print(f"\n{n_ok}/{len(RES)} passed")
sys.exit(0 if n_ok == len(RES) else 1)
