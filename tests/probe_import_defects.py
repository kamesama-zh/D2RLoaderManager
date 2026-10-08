# -*- coding: utf-8 -*-
"""改动前基线探针（QA 只跑、只记录，**不改任何源码/测试**）。

用途：在寇豆码动手修 G1/G2/G3 之前，把三条缺陷的「现状」用可复现的方式固化成证据，
修完才有对照 —— 才能分清哪些是这次引入的、哪些本来就在红。

放 `tests/` 下（**不是 /tmp**）：脚本用 `__file__` 反推 ROOT（与其它测试一致）；
放 /tmp 会让 ROOT 算成 `/`，`from configview import ...` 直接找不到。

覆盖：
  G1 —— 导入弹窗不开滚动：真起后端 + 真起 Chrome，喂长 plans 给 Import.showPlans，
        读真实 DOM：modal-box 的 className 有没有 modal-scroll、
        modal-body 的 scrollHeight vs clientHeight、footer 主按钮 top 是否超出视口。
  G2 —— 拖文件夹：代码级线索 + 后端两条路由对「文件夹」的真实返回（API 级复现）。
  G3 —— monsterdisplay.zip 的 scan_package 原样结果（走导入链路**同一个**解压函数）。

跑法：`.venv/Scripts/python.exe tests/_qa_baseline_probe.py`
"""
import atexit
import html
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

PKG_ZIP = os.path.join(_ROOT, "for d2rloader", "monsterdisplay.zip")

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    raise RuntimeError("找不到 Chrome / Edge")


def free_port(start=17500, end=17580):
    for p in range(start, end):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("没有可用端口")


# --------------------------------------------------------------------------
# G3：monsterdisplay.zip 的 scan_package 原样结果
# --------------------------------------------------------------------------
def probe_g3():
    from web import api
    from configview import importer, plugin_package, plugin_rules

    rules = plugin_rules.load_modules(api.PLUGIN_RULES_DIR)["rules"]
    out = {"zip": PKG_ZIP, "rules_loaded": len(rules)}

    # 走导入链路**同一个**解压函数，保证测的就是真实行为
    extract_root = api._extract_zip(PKG_ZIP)
    atexit.register(shutil.rmtree, extract_root, ignore_errors=True)
    out["extract_root"] = extract_root
    top = sorted(os.listdir(extract_root))
    out["extract_top_level"] = top

    # ① 导入链路实际会扫的那个目录 = 解压根
    #    ⚠️ 注意：工程师 2026-10-08 00:14:45 已在 scan_package 里加了 _wrapper_root()
    #    前置剥离步骤 → 下面这一项可能**已经反映修复后**的行为，不是纯基线。
    res_root = plugin_package.scan_package(extract_root, rules)
    out["scan_at_extract_root"] = {
        "packages": len(res_root["packages"]),
        "unmatched": len(res_root["unmatched"]),
        "unmatched_detail": res_root["unmatched"],
        "note": "含 _wrapper_root 修复时不再是纯改动前值",
    }
    out["code_has_wrapper_root_fix"] = hasattr(plugin_package, "_wrapper_root")

    # ①b ★ 确定性复现「改动前」行为（不依赖运气/时序）：
    #     旧 scan_package 的第一步就是 `items = _collect(pkg_dir, max_depth)`，
    #     而工程师只**在它前面**插了 _wrapper_root，`_collect` 函数体本身没改。
    #     所以直接对解压根调 _collect 就等价于旧的扫描结果。
    raw_items = plugin_package._collect(extract_root, plugin_rules.MAX_DEPTH)
    out["prechange_repro"] = {
        "collect_at_extract_root": {
            "n_items": len(raw_items),
            "item_names": [it["name"] for it in raw_items],
            "item_kinds": sorted({it["kind"] for it in raw_items}),
            "non_doc_items": len([it for it in raw_items
                                  if it["kind"] != plugin_rules.KIND_DOC]),
        },
        "derived": ("非 doc 项=0 → 旧 scan_package 归组后 packages 必为 0，"
                    "且 unmatched 也为 0（静默：界面显示『导入 0 个文件』）"),
    }

    # ② 对照：如果直接指向单层包装目录里面（monsterdisplay/），扫描器认不认？
    inner = os.path.join(extract_root, top[0]) if top else None
    if inner and os.path.isdir(inner):
        out["inner_dir"] = inner
        out["inner_top_level"] = sorted(os.listdir(inner))
        res_inner = plugin_package.scan_package(inner, rules)
        out["scan_at_inner"] = {
            "packages": len(res_inner["packages"]),
            "unmatched": len(res_inner["unmatched"]),
            "stems": [p["stem"] for p in res_inner["packages"]],
        }

    # ③ 对照：把 MAX_DEPTH 手动放宽到 3（修复方向）后，扫解压根能出几个包？
    res_deep = plugin_package.scan_package(extract_root, rules, max_depth=3)
    out["scan_at_extract_root_depth3"] = {
        "packages": len(res_deep["packages"]),
        "stems": [p["stem"] for p in res_deep["packages"]],
        "unmatched": len(res_deep["unmatched"]),
    }

    # ④ 对照：analyze()（导入弹窗走的是这条）认得多少
    plan = importer.analyze(PKG_ZIP)
    out["analyze"] = {
        "plugins": len(plan["plugins"]),
        "configs": len(plan["configs"]),
        "patches": len(plan["patches"]),
        "docs": len(plan["docs"]),
        "unrecognized": len(plan["unrecognized"]),
    }
    return out


# --------------------------------------------------------------------------
# G2：拖文件夹 —— 后端两条路由对「文件夹」的真实返回
# --------------------------------------------------------------------------
def _post_multipart(url, files):
    """files: [(fieldname, filename, bytes)]；返回 (status, text)。"""
    boundary = "----QAboundary" + uuid.uuid4().hex
    body = b""
    for field, fname, data in files:
        body += ("--%s\r\n" % boundary).encode()
        body += ('Content-Disposition: form-data; name="%s"; filename="%s"\r\n'
                 % (field, fname)).encode("utf-8")
        body += b"Content-Type: application/octet-stream\r\n\r\n"
        body += data + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode()
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _post_json(url, obj):
    data = json.dumps(obj).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _plans_summary(txt):
    """从 /api/import/* 的返回里抽出 plans 的关键信息（可读、不截断关键字段）。"""
    try:
        obj = json.loads(txt)
    except ValueError:
        return {"raw": txt[:300]}
    plans = obj.get("plans", [])
    out = {"ok": obj.get("ok"), "n_plans": len(plans), "plans": []}
    for p in plans:
        out["plans"].append({
            "source": p.get("source"),
            "kind": p.get("kind"),
            "error": p.get("error"),
            "installable": bool(p.get("installable")),
            "plugins": len(p.get("plugins", []) or []),
            "configs": len(p.get("configs", []) or []),
        })
    return out


def probe_g2(app_port):
    base = "http://127.0.0.1:%d" % app_port
    out = {}

    # 代码级：拖拽走哪条路（静态读源码里的关键行，作为文字线索的来源）
    out["drag_path"] = ("window 'drop' (import.js bindGlobalDrop) -> "
                        "Import.open() + Import.analyzeFiles(files) -> "
                        "API.uploadImport(files) -> fd.append('files', f) -> "
                        "POST /api/import/upload")

    # 扫描 import.js 是否有目录识别（webkitGetAsEntry / DataTransferItem）
    try:
        with open(os.path.join(_ROOT, "web", "static", "js", "import.js"),
                  "r", encoding="utf-8") as f:
            src = f.read()
        out["uses_webkitGetAsEntry"] = ("webkitGetAsEntry" in src
                                        or "getAsFileSystemHandle" in src)
        out["references_dataTransfer_items"] = ("dataTransfer.items" in src)
    except OSError as e:
        out["import_js_read_error"] = str(e)

    # ① 把「真实文件夹路径」交给 analyze 路由（= 若拖拽能拿到路径，会走这条）
    folder = os.path.join(_ROOT, "for d2rloader", "monsterdisplay")
    st, txt = _post_json(base + "/api/import/analyze", {"source": folder})
    out["analyze_folder_path"] = {"status": st, **_plans_summary(txt)}

    # ② 模拟拖文件夹后上传的是什么：占位文件 size=0、无扩展名、名字=文件夹名
    #    （浏览器拖目录时 dataTransfer.files 里就是这个形态）
    st2, txt2 = _post_multipart(
        base + "/api/import/upload?scope=",
        [("files", "monsterdisplay", b"")])
    out["upload_folder_like_blob"] = {"status": st2, **_plans_summary(txt2)}
    return out


# --------------------------------------------------------------------------
# G1：导入弹窗滚动 —— 真 Chrome 读真实 DOM
# --------------------------------------------------------------------------
_PROBE_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>qa-probe</title>
<link rel="stylesheet" href="http://127.0.0.1:__APP_PORT__/css/style.css">
</head>
<body>
<div id="modal-overlay" class="modal-overlay" style="display:none">
  <div id="modal-box" class="modal-box"></div>
</div>
<script src="http://127.0.0.1:__APP_PORT__/js/app.js"></script>
<script src="http://127.0.0.1:__APP_PORT__/js/import.js"></script>
<script>
var REAL_PLANS = __REAL_PLANS_JSON__;
var LONG_PLANS = __LONG_PLANS_JSON__;

function esc(s){return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");}

function measure(plans){
  Import.showPlans(plans);
  var box  = document.getElementById("modal-box");
  var body = box.querySelector(".modal-body");
  var foot = box.querySelector(".modal-footer");
  var btns = foot ? foot.querySelectorAll("button") : [];
  // 主按钮：优先找 .primary，否则最后一个
  var primary = foot ? (foot.querySelector("button.primary") || btns[btns.length-1]) : null;
  var pr = primary ? primary.getBoundingClientRect() : null;
  var fr = foot ? foot.getBoundingClientRect() : null;
  var cx = pr ? Math.round(pr.left + pr.width/2) : null;
  var cy = pr ? Math.round(pr.top + pr.height/2) : null;
  // 视口内该点最顶上的元素（点不到时会是 null 或被遮住）
  var hit = (cx!=null && cy!=null) ? document.elementFromPoint(cx, cy) : null;
  var hitIsBtn = false;
  if (primary && hit) { hitIsBtn = (hit === primary) || primary.contains(hit); }
  return {
    box_class: box ? box.className : null,
    has_modal_scroll: box ? box.className.indexOf("modal-scroll") >= 0 : null,
    box_maxHeight: box ? getComputedStyle(box).maxHeight : null,
    body_overflowY: body ? getComputedStyle(body).overflowY : null,
    body_scrollHeight: body ? body.scrollHeight : null,
    body_clientHeight: body ? body.clientHeight : null,
    body_content_overflows: body ? (body.scrollHeight > body.clientHeight + 1) : null,
    footer_top: fr ? Math.round(fr.top) : null,
    footer_bottom: fr ? Math.round(fr.bottom) : null,
    primary_btn_text: primary ? (primary.textContent || "").trim() : null,
    primary_btn_top: pr ? Math.round(pr.top) : null,
    primary_btn_cy: cy,
    win_innerHeight: window.innerHeight,
    primary_in_view: pr ? (pr.top < window.innerHeight) : null,
    element_at_primary_center: hit ? (hit.tagName + (hit.className ? "." + hit.className : "")) : null,
    primary_clickable_at_center: hitIsBtn
  };
}

function b64utf8(s){
  var bytes = new TextEncoder().encode(s);
  var bin = "";
  for (var i=0;i<bytes.length;i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

function emit(obj){
  var d = document.createElement("div");
  d.id = "QARESULT";
  d.setAttribute("data-b64", b64utf8(JSON.stringify(obj)));
  d.textContent = "QARESULT||" + b64utf8(JSON.stringify(obj));
  document.body.appendChild(d);
}

try {
  emit({
    viewport: {h: window.innerHeight, w: window.innerWidth},
    real_pkg: measure(REAL_PLANS),
    long_pkg: measure(LONG_PLANS)
  });
} catch (e) {
  emit({error: String(e), stack: e && e.stack});
}
</script>
</body></html>
"""


def _plan_for_js(plan, source_name):
    """把 importer.analyze 的 plan 转成 renderPlan 需要的形状。"""
    return {
        "source": source_name,
        "installable": True,
        "is_release": False,
        "error": None,
        "plugins": [{"name": p["name"], "resource": bool(p.get("resource")),
                     "conflict": False} for p in plan["plugins"]],
        "configs": [{"name": c["name"], "conflict": False} for c in plan["configs"]],
        "patches": [{"name": p["name"], "conflict": False} for p in plan["patches"]],
        "docs": list(plan["docs"]),
        "warnings": [],
        "conflicts": [],
        "unrecognized": list(plan["unrecognized"]),
        "metadata": None,
    }


def _start_app_server(port):
    import uvicorn
    from web.api import app as api_app
    cfg = uvicorn.Config(api_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return server
        time.sleep(0.25)
    raise RuntimeError("app 服务未在 15s 内就绪")


def _start_static_server(port, html_text):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = html_text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def probe_g1(app_port):
    from configview import importer

    real_plan = _plan_for_js(importer.analyze(PKG_ZIP), "monsterdisplay.zip")
    long_plans = []
    for k in range(3):
        long_plans.append({
            "source": "longpkg-%d.zip" % k, "installable": True, "is_release": False,
            "error": None,
            "plugins": [{"name": "d2rl-longpkg-%d-item-%02d.dll" % (k, i),
                         "resource": False, "conflict": False} for i in range(25)],
            "configs": [{"name": "longpkg-%d.toml" % k, "conflict": False}],
            "patches": [], "docs": [], "warnings": [], "conflicts": [],
            "unrecognized": [], "metadata": None,
        })

    page = (_PROBE_HTML
            .replace("__APP_PORT__", str(app_port))
            .replace("__REAL_PLANS_JSON__", json.dumps([real_plan]))
            .replace("__LONG_PLANS_JSON__", json.dumps(long_plans)))

    probe_port = free_port(17580, 17660)
    _start_static_server(probe_port, page)

    chrome = find_chrome()
    prof = tempfile.mkdtemp(prefix="qa_probe_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", "--user-data-dir=" + prof, "--incognito",
           "--disk-cache-size=0", "--window-size=1280,900",
           "--virtual-time-budget=8000", "--dump-dom",
           "http://127.0.0.1:%d/_qa_probe.html" % probe_port]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=180)
    dom = r.stdout or ""
    import base64
    import re
    m = re.search(r"QARESULT\|\|([A-Za-z0-9+/=]+)", dom)
    if not m:
        return {"error": "probe 没产出结果", "dom_head": dom[:600]}
    return json.loads(base64.b64decode(m.group(1)).decode("utf-8"))


def main():
    if not os.path.isfile(PKG_ZIP):
        print("找不到样本包：", PKG_ZIP)
        return 1

    print("=" * 70)
    print("G3 —— monsterdisplay.zip 的 scan_package 原样结果")
    print("=" * 70)
    g3 = probe_g3()
    print(json.dumps(g3, ensure_ascii=False, indent=2))

    app_port = free_port()
    _start_app_server(app_port)
    print("\napp 服务已起： http://127.0.0.1:%d" % app_port)

    print("\n" + "=" * 70)
    print("G2 —— 拖文件夹：代码级线索 + 后端两条路由对文件夹的返回")
    print("=" * 70)
    g2 = probe_g2(app_port)
    print(json.dumps(g2, ensure_ascii=False, indent=2))

    print("\n" + "=" * 70)
    print("G1 —— 导入弹窗滚动：真 Chrome 读真实 DOM")
    print("=" * 70)
    g1 = probe_g1(app_port)
    print(json.dumps(g1, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
