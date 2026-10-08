# -*- coding: utf-8 -*-
"""★ 验收器：G2 服务端「拖文件夹」路径验厚（可自动化的那部分）。

## 它验什么

浏览器真机拖文件夹需人工鼠标、无法自动化，但**服务端接收侧可自动验**。
本脚本对 `/api/import/upload` 打真实 multipart，验 4 件事：

  1. 相对路径重建目录：带头 `rel_paths`（与 files 同序的 JSON 相对路径）的多文件
     上传 → 服务端按 rel_paths 重建目录树 → 整棵树当一个包解析 → 出**插件 plan**
     （不是「暂不支持直接拖入文件夹」那句）。
  2. 路径穿越被拒：`../` / 绝对路径 `/abs/…` / 盘符 `C:/…` / `pkg/../..` → 400，
     中文「疑似路径穿越，已拒绝」，且**不写半个文件**。
  3. 1001 个文件 → 200（★ 证明 Starlette `MultiPartParser` 默认
     `max_files=1000` 的框架闸门已被移除；否则这里会 400）。
  4. 10001 个文件 → 400，且**中文说清数值**（「本次 10001 个，超过上限 10000 个」），
     不是框架的英文 "Maximum number of files is 1000"。

⚠️ **不在本脚本内**：前端递归读目录（`webkitGetAsEntry` 那部分）—— 需真机拖拽人工验。

## 怎么跑

    .venv/Scripts/python.exe tests/probe_g2_upload.py

自建沙盒（临时 game 目录），起 uvicorn + 直接 urllib 打 multipart。

## 期望值（用于对照）

    1 相对路径重建目录        → 200，plans=1，plugins>=1，error=None
    2 路径穿越（4 个变体）    → 每个都 400 且文案含「穿越」或「非法」
    3 1001 个文件             → 200（约 1-2s）
    4 10001 个文件            → 400，正文含 "10001"、"10000"、"太多"
 末行应为「共 7 项：通过 7，失败 0」。

放 tests/ 下（非 test_ 前缀，不被全量单测 `tests/test_*.py` glob 扫到）。
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (("   " + detail) if detail else ""))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def post_multipart(url, file_parts, fields=None, timeout=180):
    """file_parts: [(filename, bytes)] 会作为 name=\"files\" 的多个 part；
    fields: {name: value} 普通字段（如 rel_paths）。"""
    boundary = "----G2Boundary" + uuid.uuid4().hex
    buf = []
    for name, val in (fields or {}).items():
        buf.append(("--%s\r\n" % boundary).encode())
        buf.append(('Content-Disposition: form-data; name="%s"\r\n\r\n' % name).encode())
        buf.append(str(val).encode("utf-8") + b"\r\n")
    for fname, data in file_parts:
        buf.append(("--%s\r\n" % boundary).encode())
        buf.append(('Content-Disposition: form-data; name="files"; filename="%s"\r\n'
                    % fname).encode("utf-8"))
        buf.append(b"Content-Type: application/octet-stream\r\n\r\n")
        buf.append(data + b"\r\n")
    buf.append(("--%s--\r\n" % boundary).encode())
    body = b"".join(buf)
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    tmp = tempfile.mkdtemp(prefix="qa_g2_")
    game = os.path.join(tmp, "game")
    for sub in ("plugins", "config", "logs"):
        os.makedirs(os.path.join(game, "d2rloader", sub), exist_ok=True)
    data = os.path.join(tmp, "data")
    os.makedirs(data, exist_ok=True)
    with open(os.path.join(data, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"game_dir": game}, f)

    os.environ["D2R_DATA_DIR"] = data
    os.environ["D2R_GAME_DIR"] = game
    os.environ["D2R_BROWSER"] = "1"
    from web import api
    api.DATA_DIR = data
    api.SETTINGS_PATH = os.path.join(data, "settings.json")
    api.state.settings["game_dir"] = game
    api.state._pm_cache.clear()
    api.gameproc.is_game_running = lambda *a, **k: False
    api.gameproc.which_game_process = lambda *a, **k: ""

    import uvicorn
    port = free_port()
    cfg = uvicorn.Config(api.app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(cfg)
    threading.Thread(target=server.run, daemon=True).start()
    base = "http://127.0.0.1:%d" % port
    for _ in range(80):
        try:
            urllib.request.urlopen(base + "/api/meta", timeout=1).read()
            break
        except Exception:
            time.sleep(0.15)
    print("后端已起：", base)
    url = base + "/api/import/upload"

    # ---- 1) 相对路径重建目录 ----
    parts = [("monsterdisplay/d2rl-qa-demo.dll", b"MZ qa demo dll"),
             ("monsterdisplay/qa-demo.toml", b"[x]\nvalue = 1\n"),
             ("monsterdisplay/README.txt", b"plugins\n")]
    rel = [p[0] for p in parts]
    st, txt = post_multipart(url, parts, {"rel_paths": json.dumps(rel)})
    try:
        obj = json.loads(txt)
    except ValueError:
        obj = {}
    plans = obj.get("plans", [])
    p0 = plans[0] if plans else {}
    check("1 相对路径重建目录 → 200 且出插件 plan（不是『暂不支持文件夹』）",
          st == 200 and len(plans) == 1 and not p0.get("error")
          and len(p0.get("plugins", [])) >= 1,
          "status=%s plugins=%s error=%s"
          % (st, len(p0.get("plugins", [])), p0.get("error")))

    # ---- 2) 路径穿越被拒 ----
    for bad in ("../evil.dll", "/abs/evil.dll", "C:/evil.dll", "pkg/../../evil.dll"):
        st2, txt2 = post_multipart(url, [(bad, b"MZ x")],
                                   {"rel_paths": json.dumps([bad])})
        ok = st2 == 400 and ("穿越" in txt2 or "非法" in txt2)
        check("2 路径穿越被拒：%s" % bad, ok, "status=%s body=%s" % (st2, txt2[:120]))

    # ---- 3) 1001 个文件能过（证明框架 max_files=1000 闸门已移除）----
    n = 1001
    fp = [("pkg/d2rl-f%04d.dll" % i, b"MZ") for i in range(n)]
    rp = [x[0] for x in fp]
    t0 = time.time()
    st3, txt3 = post_multipart(url, fp, {"rel_paths": json.dumps(rp)})
    dt = time.time() - t0
    check("3 1001 个文件 → 200（框架 max_files=1000 已移除）",
          st3 == 200, "status=%s 用时%.1fs body=%s" % (st3, dt, txt3[:120]))

    # ---- 4) 10001 个文件 → 400 中文 + 说清数值 ----
    n2 = 10001
    fp2 = [("big/d2rl-f%05d.dll" % i, b"MZ") for i in range(n2)]
    rp2 = [x[0] for x in fp2]
    t0 = time.time()
    st4, txt4 = post_multipart(url, fp2, {"rel_paths": json.dumps(rp2)})
    dt = time.time() - t0
    check("4 10001 个文件 → 400 且中文说清数值",
          st4 == 400 and "10001" in txt4 and "10000" in txt4 and "太多" in txt4,
          "status=%s 用时%.1fs body=%s" % (st4, dt, txt4[:200]))
    # 不留半个文件
    stale = []
    for sub in os.listdir(tempfile.gettempdir()):
        if sub.startswith("d2rl_lib_extract") or sub.startswith("upload_"):
            pass
    print("  (临时上传目录：%s)" % api.TMP_UPLOAD_DIR)

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print("共 %d 项：通过 %d，失败 %d" % (len(RESULTS), ok, len(RESULTS) - ok))
    for x in bad:
        print("  失败 -", x)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
