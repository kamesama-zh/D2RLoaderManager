# -*- coding: utf-8 -*-
"""Hub 融合 P4c 测试：下载**进度与取消**（后端）。

**全程不联网**：注入假客户端。假客户端的 `download_release` 按块 sleep，
好在**另一个线程**里观察进度、并真的触发一次取消。

覆盖：
  · 进度端点：未知 token → task 为 None（不是报错）
  · 取消端点：**幂等**（未知 token → ok=True + cancelled=False）
  · 注册表：有上限（长跑会话不无限增长）
  · 安装带 token → 结束时进度记录是 ok=True / phase=done / percent=100
  · ★ 并发取消：下载中途点取消 → **200 + cancelled=true（不是 4xx）**、
    一个包都不入库、库里没有该条目、`.part` 不留
  · 同步 `def`：`/api/hub/install` 必须是普通函数 —— 写成 `async def` 会占住
    事件循环，进度轮询根本得不到响应（这条用 AST/反射钉住）

运行：.venv/Scripts/python.exe tests/test_hub_p4c.py
"""
import atexit
import hashlib
import io
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from web import api  # noqa: E402
from configview import hub_client as H  # noqa: E402
from configview import plugin_library as lib_mod  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="d2rl_hub_p4c_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
client = TestClient(api.app, raise_server_exceptions=False)
# 轮询/取消用**另一个** client：避免与正在跑安装的请求抢同一个 portal
poller = TestClient(api.app, raise_server_exceptions=False)


def w(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if mode == "wb":
        with open(path, "wb") as f:
            f.write(text)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return path


def make_zip(payload, stored=True):
    """造真 zip（**不压缩**：重复载荷用 DEFLATE 会被压到几百字节 → 只够 1 块）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w",
                         zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED) as z:
        z.writestr("d2rl-p4c.dll", payload)
        z.writestr("README.md", "# p4c fixture\n")
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()


ZIP_BIG, SHA_BIG = make_zip(b"MZ p4c " + b"P" * 120000)      # 约 120KB → 多块


class SlowHub(object):
    """下载时**每块 sleep**，并如实响应 on_progress / cancel（与真客户端同形）。"""

    def __init__(self, zip_bytes, sha, chunk=16384, delay=0.05, slow=True):
        self.zip_bytes = zip_bytes
        self.sha = sha
        self.chunk = chunk
        self.delay = delay if slow else 0
        self.started = threading.Event()
        self.blocks = 0

    def _rel(self):
        return {"id": "rel-p4c", "version": "1.0", "fileName": "p4c.zip",
                "sizeBytes": len(self.zip_bytes), "sha256": self.sha,
                "publishedAt": "2026-10-12T00:00:00Z"}

    # ---- 与真客户端同形的接口 ----
    def plugin_detail(self, slug):
        return {"id": "pid-p4c", "slug": slug, "name": "P4C 插件",
                "summary": "s", "type": "plugin", "author": {"name": "a"},
                "tags": [], "updatedAt": "2026-10-12T00:00:00Z",
                "sourceUrl": "https://example.invalid/p4c",
                "loaderVersion": {"version": "1.3.1"},
                "latestRelease": self._rel(), "releases": [self._rel()],
                "comments": []}

    def download_release(self, release_id, dest_path, expect_sha256=None,
                         on_progress=None, cancel=None):
        data = self.zip_bytes
        h = hashlib.sha256()
        got = 0
        tmp = str(dest_path) + ".part"
        if on_progress:
            on_progress(0, len(data))
        self.started.set()
        try:
            with open(tmp, "wb") as f:
                for i in range(0, len(data), self.chunk):
                    if cancel is not None and cancel():
                        raise H.HubCancelledError("下载已取消。")
                    c = data[i:i + self.chunk]
                    f.write(c)
                    h.update(c)
                    got += len(c)
                    self.blocks += 1
                    if on_progress:
                        on_progress(got, len(data))
                    if self.delay:
                        time.sleep(self.delay)
            digest = h.hexdigest()
            if expect_sha256 and digest != str(expect_sha256).strip().lower():
                raise H.HubHashMismatchError("校验失败：%s" % digest)
            os.replace(tmp, dest_path)
        except BaseException:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise
        return {"path": dest_path, "sha256": digest, "sizeBytes": got}


def _fresh(hub):
    shutil.rmtree(api.DATA_DIR, ignore_errors=True)
    game = api.state.settings["game_dir"]
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config"):
        shutil.rmtree(os.path.join(dl, sub), ignore_errors=True)
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    lib = lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))
    lib.ensure_dirs()
    api.HUB_CLIENT_STUB = hub
    api.HUB_PROGRESS.clear()
    api._HUB_CANCEL.clear()
    api._HUB_CANCEL_EARLY.clear()
    return lib, dl


def _init_env():
    api.DATA_DIR = os.path.join(ROOT, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.state.translator.cache_path = os.path.join(ROOT, "translate_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None
    game = os.path.join(ROOT, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        w(os.path.join(game, n), "MZ fake loader")
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()


_init_env()


# ==========================================================================
def test_install_signature_is_sync_def():
    """★ `/api/hub/install` 必须是**同步 def**：写成 async 会占住事件循环，
    下载期间进度轮询根本得不到响应（P4c 实测踩到才改过来的）。"""
    import inspect
    assert not inspect.iscoroutinefunction(api.hub_install), \
        "hub_install 变成 async 了 —— 进度轮询会被它卡死"


def test_progress_unknown_token_is_none_not_error():
    _fresh(SlowHub(ZIP_BIG, SHA_BIG))
    r = poller.get("/api/hub/progress?token=nope")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True and r.json()["task"] is None, r.json()


def test_cancel_empty_token_is_noop():
    """空 token = 没有可取消的东西 → 200 + cancelled=False（不是 404/500）。"""
    _fresh(SlowHub(ZIP_BIG, SHA_BIG))
    r = poller.post("/api/hub/cancel", json={"token": ""})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "cancelled": False}, r.json()


def test_early_cancel_is_remembered_not_dropped():
    """★ 早到的取消**不能丢**。

    实测竞态：安装端点跑线程池（派发有延迟），取消端点在事件循环上立刻执行 ——
    「刚启动就点取消」时取消会先到，那时任务还没登记。第一版直接丢了它
    （返回 cancelled=false），下载照常跑完。正确语义：记下来，登记时立刻置位。
    """
    _fresh(SlowHub(ZIP_BIG, SHA_BIG))
    tok = "tk-early"
    r = poller.post("/api/hub/cancel", json={"token": tok}).json()
    assert r["ok"] is True and r["cancelled"] is True, r
    assert r.get("early") is True, r
    assert tok in api._HUB_CANCEL_EARLY, "没记住这次取消"

    api._hub_progress_new(tok, "s")          # 任务此刻才登记
    assert api._HUB_CANCEL[tok].is_set(), "早到的取消没有在登记时生效"
    assert tok not in api._HUB_CANCEL_EARLY, "消费过的早到取消要清掉"
    api._hub_progress_finish(tok, ok=False)


def test_install_is_cancelled_by_an_early_cancel():
    """端到端：先点取消、再启动安装 → 安装**必须**被取消掉（一个包都不入库）。"""
    hub = SlowHub(ZIP_BIG, SHA_BIG, chunk=4096, delay=0)
    lib, _dl = _fresh(hub)
    tok = "tk-early2"
    poller.post("/api/hub/cancel", json={"token": tok})      # 取消**先**到
    r = client.post("/api/hub/install",
                    json={"slug": "p4c", "mode": "new", "enable": False,
                          "token": tok}).json()
    assert r.get("cancelled") is True, r
    assert r.get("ok") is False, r
    assert r.get("added") == [], r
    entries = lib.load_index().get("entries") or []
    assert not [e for e in entries if (e.get("hub") or {}).get("slug") == "p4c"], entries
    t = poller.get("/api/hub/progress?token=%s" % tok).json()["task"]
    assert t["phase"] == "done" and t["ok"] is False, t


def test_progress_registry_is_bounded():
    """注册表只留最近 N 条 —— 长跑会话里不能无限增长。"""
    api.HUB_PROGRESS.clear()
    api._HUB_CANCEL.clear()
    api._HUB_CANCEL_EARLY.clear()
    for i in range(api.HUB_PROGRESS_MAX + 12):
        api._hub_progress_new("tk%02d" % i, "s")
    assert len(api.HUB_PROGRESS) <= api.HUB_PROGRESS_MAX, len(api.HUB_PROGRESS)
    # 最新的那条一定还在（界面正在用的就是它）
    assert ("tk%02d" % (api.HUB_PROGRESS_MAX + 11)) in api.HUB_PROGRESS
    assert len(api._HUB_CANCEL) <= api.HUB_PROGRESS_MAX, len(api._HUB_CANCEL)


def test_progress_helpers_lifecycle():
    api.HUB_PROGRESS.clear()
    api._HUB_CANCEL.clear()
    api._HUB_CANCEL_EARLY.clear()
    rec = api._hub_progress_new("tk", "slug-a")
    assert rec["phase"] == "starting" and rec["done"] == 0
    api._hub_progress_update("tk", phase="downloading", done=5, total=10, percent=50)
    api._hub_progress_finish("tk", ok=True)
    rec = api.HUB_PROGRESS["tk"]
    assert rec["phase"] == "done" and rec["ok"] is True and rec["percent"] == 50
    assert "tk" not in api._HUB_CANCEL, "结束后取消句柄要收掉，否则泄漏"
    # 未知 token 的更新/结束必须**静默无事**（不能抛）
    api._hub_progress_update("nope", done=1)
    api._hub_progress_finish("nope", ok=False)


def test_install_with_token_reports_done():
    """正常装完：进度记录收尾为 ok=True / phase=done / percent=100。"""
    hub = SlowHub(ZIP_BIG, SHA_BIG, chunk=16384, delay=0)   # 不 sleep，跑快
    lib, _dl = _fresh(hub)
    r = client.post("/api/hub/install",
                    json={"slug": "p4c", "mode": "new", "enable": False,
                          "token": "tk-ok"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True, r.json()
    t = poller.get("/api/hub/progress?token=tk-ok").json()["task"]
    assert t is not None and t["phase"] == "done", t
    assert t["ok"] is True and t["error"] == "", t
    assert t["percent"] == 100, t
    assert t["done"] == t["total"], t
    assert t["cancelled"] is False, t
    assert hub.blocks >= 2, ("必须是**多块**下载，否则「进度」只有 1 帧", hub.blocks)
    assert any(e["lib_name"].endswith(".dll")
               for e in lib.load_index()["entries"]), "装完却没入库"


def test_cancel_mid_download_is_not_a_failure():
    """★★ 下载中途取消：200 + cancelled=true（**不是 4xx**）、零入库、库内无条目。"""
    hub = SlowHub(ZIP_BIG, SHA_BIG, chunk=4096, delay=0.04)
    lib, dl = _fresh(hub)
    token = "tk-cancel"
    box = {}

    def run_install():
        box["r"] = client.post(
            "/api/hub/install",
            json={"slug": "p4c", "mode": "new", "enable": False,
                  "token": token}).json()

    th = threading.Thread(target=run_install)
    th.start()
    assert hub.started.wait(5), "假 Hub 的下载没有启动"

    # 等它真的开始下（done > 0），否则等于「还没开始就取消」
    t = None
    for _ in range(80):
        t = poller.get("/api/hub/progress?token=%s" % token).json().get("task")
        if t and t.get("done"):
            break
        time.sleep(0.05)
    assert t and t["done"] > 0, ("没观察到进度在走", t)
    assert t["phase"] == "downloading" and t["percent"] is not None, t
    assert 0 < t["percent"] <= 100, t

    c = poller.post("/api/hub/cancel", json={"token": token})
    assert c.status_code == 200 and c.json()["cancelled"] is True, c.json()
    th.join(timeout=15)
    assert not th.is_alive(), "取消后安装线程没收尾"

    r = box["r"]
    assert r.get("cancelled") is True, r
    assert r.get("ok") is False, r
    assert r.get("added") == [], r
    assert "取消" in " ".join(r.get("notes") or []), r

    # 库里**没有**这个条目（取消要真干净，不能留半截）
    entries = lib.load_index().get("entries") or []
    assert not [e for e in entries if (e.get("hub") or {}).get("slug") == "p4c"], entries

    # 进度记录标记结束 + 取消句柄收掉
    t2 = poller.get("/api/hub/progress?token=%s" % token).json()["task"]
    assert t2["phase"] == "done" and t2["ok"] is False, t2
    assert t2["cancelled"] is True, t2
    assert token not in api._HUB_CANCEL, "取消句柄没收掉（泄漏）"


def test_cancel_leaves_no_part_file():
    """取消后临时目录里**不能留 `.part`**（半截包会被后续流水线当成好东西）。"""
    hub = SlowHub(ZIP_BIG, SHA_BIG, chunk=4096, delay=0.04)
    _fresh(hub)
    token = "tk-part"
    box = {}

    def run_install():
        box["r"] = client.post(
            "/api/hub/install",
            json={"slug": "p4c", "mode": "new", "enable": False,
                  "token": token}).json()

    th = threading.Thread(target=run_install)
    th.start()
    assert hub.started.wait(5)
    for _ in range(80):
        t = poller.get("/api/hub/progress?token=%s" % token).json().get("task")
        if t and t.get("done"):
            break
        time.sleep(0.05)
    poller.post("/api/hub/cancel", json={"token": token})
    th.join(timeout=15)
    assert box["r"].get("cancelled") is True

    leftovers = []
    for base in (tempfile.gettempdir(), api.DATA_DIR):
        for dirpath, _dirs, files in os.walk(base):
            if "d2rl_hub_install" not in dirpath and dirpath != api.DATA_DIR:
                continue
            for fn in files:
                if fn.endswith(".part"):
                    leftovers.append(os.path.join(dirpath, fn))
    assert not leftovers, ("取消后还有 .part：%s" % leftovers)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS %s" % fn.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL %s: %s" % (fn.__name__, e))
        except Exception as e:
            failed += 1
            print("ERROR %s: %s: %s" % (fn.__name__, type(e).__name__, e))
    print("\n%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
