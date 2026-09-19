# -*- coding: utf-8 -*-
"""打包 exe 实机验收（P0 批次）。

在同一个进程里启动 dist\\ConfigView.exe、发现它的端口、跑完整 P0 链路，
最后关掉再重启一次，验证"设置重启保留"。

运行：.venv/Scripts/python.exe tests/e2e_exe.py
"""
import json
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
EXE = os.path.join(ROOT, "dist", "ConfigView.exe")
EXPECTED_ROOT = r"H:\gamess\D2r3.29777\d2rloader"

PASS, FAIL = [], []


def ok(m):
    PASS.append(m)
    print("PASS", m)


def bad(m):
    FAIL.append(m)
    print("FAIL", m)


def check(cond, m):
    (ok if cond else bad)(m)


def get(port, path, timeout=4):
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


def launch_and_find(timeout=60):
    """启动 exe，返回 (proc, port, 冷启动耗时秒)。

    用并发端口扫描（见 portscan.py）：串行扫会把扫描自身耗时算进冷启动。
    """
    proc = subprocess.Popen([EXE], cwd=os.path.dirname(EXE),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < timeout:
        for port in open_ports():
            try:
                body = get(port, "/api/meta", timeout=1.5)
                if "data_dir" in body:
                    return proc, port, time.time() - t0
            except Exception:
                continue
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


def ws_translate(port, texts):
    """走真实 WebSocket 翻译，返回收到的 done 消息。"""
    from websockets.sync.client import connect as ws_connect
    with ws_connect(f"ws://127.0.0.1:{port}/ws/translate", open_timeout=10) as ws:
        ws.send(json.dumps({"tab_id": None, "texts": texts,
                            "entries": [{"kind": "key", "idx": 0, "text": texts[0]}]}))
        deadline = time.time() + 30
        while time.time() < deadline:
            msg = json.loads(ws.recv(timeout=30))
            if msg.get("type") in ("done", "error"):
                return msg
    return {}


def main():
    if not os.path.isfile(EXE):
        print("找不到 dist/ConfigView.exe，请先 build.bat")
        return 1

    data_dir = os.path.join(os.environ.get("APPDATA", ""), "ConfigView")

    # ---------- 第 1 次启动 ----------
    proc, port, cold = launch_and_find()
    if port is None:
        bad("[1] exe 启动后未监听到端口（可能启动即崩溃，检查 %APPDATA%\\ConfigView\\crash.log）")
        stop(proc)
        return 1
    ok(f"[1] exe 启动成功，端口 {port}，冷启动 {cold:.1f}s")

    meta = json.loads(get(port, "/api/meta"))
    check(os.path.normcase(meta.get("data_dir", "")) == os.path.normcase(data_dir),
          f"[1] 数据目录为持久位置：{meta.get('data_dir')}")
    check(meta.get("frozen") is True, "[1] 运行时标记为 frozen（打包态）")

    st = json.loads(get(port, "/api/settings"))
    check(st.get("d2r_root") == EXPECTED_ROOT,
          f"[1] 设置已迁移读取：d2r_root={st.get('d2r_root')}")

    pl = json.loads(get(port, "/api/plugins"))
    check(pl.get("configured") is True, "[1] 插件目录识别为已配置")
    check(len(pl.get("plugins", [])) == 12,
          f"[1] 扫描到 12 个插件（实际 {len(pl.get('plugins', []))}）")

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

    # 翻译链路：真实 WebSocket（websockets 未打进包则这里必然失败）
    uniq = "Damage Multiplier"
    msg = ws_translate(port, [uniq])
    if msg.get("type") == "done" and msg.get("results", {}).get(uniq):
        ok(f"[2] 翻译链路可用（真实返回）：{uniq} → {msg['results'][uniq]}")
    elif msg.get("type") == "error":
        bad(f"[2] 翻译链路返回错误（未配置密钥或引擎拒绝）：{msg.get('kind')} {msg.get('msg')}")
    else:
        bad(f"[2] 翻译链路无响应：{msg}")

    st_before = st

    # 另存为：真实落盘（P1-9）
    cfg = os.path.join(EXPECTED_ROOT, "config", "ruffneckk-floating-damage.toml")
    if os.path.isfile(cfg):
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
        bad(f"[2] 真实配置文件不存在，无法验证另存为：{cfg}")

    closed1 = stop(proc)
    check(closed1, "[3] 关闭后端口已释放（否则下面的重启验证是假阳性）")

    # ---------- 第 2 次启动：设置必须仍在 ----------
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
    check(pl2.get("configured") is True and len(pl2.get("plugins", [])) == 12,
          "[3] 重启后插件列表立即可用（12 个，无需重配）")
    check(os.path.isfile(os.path.join(data_dir, "settings.json")),
          f"[3] {data_dir}\\settings.json 落盘存在")
    check(not os.path.isfile(os.path.join(data_dir, "crash.log")),
          "[3] 无 crash.log")
    stop(proc2)

    print(f"\n{len(PASS)}/{len(PASS) + len(FAIL)} passed")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
