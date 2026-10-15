# -*- coding: utf-8 -*-
"""Hub 融合 P2 测试：索引 `hub{}` 字段 + `/api/hub/*` 三个端点。

**全程不联网**：端点用 `api.HUB_CLIENT_STUB` 注入假客户端；
另有一条专门验证「即使不设 stub，测试路径也不会去构造真 HubClient」。

隔离三重（项目硬约定）：改 `api.DATA_DIR` 的同时改 `api.SETTINGS_PATH` 与
`translator.cache_path` 并清缓存，否则会污染用户真实数据。

运行：.venv/Scripts/python.exe tests/test_hub_p2.py
"""
import atexit
import copy
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from web import api  # noqa: E402
from configview import hub_client as H  # noqa: E402
from configview import plugin_library as lib_mod  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="d2rl_hub_p2_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

# 隔离三重
api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}
api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": os.path.join(ROOT, "game")}
api.gameproc.is_game_running = lambda exe_name=None: False

client = TestClient(api.app, raise_server_exceptions=False)

SHA_A = "a" * 64
SHA_B = "b" * 64

META = {"loaderVersions": [{"id": "lv1", "version": "1.3.1"}],
        "tags": [{"id": "t1", "name": "QoL", "slug": "qol"}],
        "uploads": {"maxBytes": 104857600}}


def _plugin(slug, sha, version="1.0.0"):
    return {"id": "id-" + slug, "slug": slug, "name": slug, "summary": "s",
            "type": "plugin", "sourceUrl": "https://github.com/x/y",
            "updatedAt": "2026-10-12T19:29:08Z",
            "latestRelease": {"id": "rel-" + slug, "version": version,
                              "fileName": slug + ".zip", "sizeBytes": 100,
                              "sha256": sha}}


class FakeHub(object):
    """假 hub 客户端：可注入到 `api.HUB_CLIENT_STUB`。"""

    def __init__(self, plugins=None, mode="ok"):
        self.plugins = plugins if plugins is not None else []
        self.mode = mode
        self.calls = []
        self.list_kw = None

    def meta(self):
        self.calls.append("meta")
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        return META

    def list_plugins(self, **kw):
        self.calls.append("list")
        self.list_kw = kw
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        if self.mode == "bad":
            raise H.HubBadRequestError("远端 400")
        return {"items": self.plugins, "page": kw.get("page", 1),
                "pageSize": kw.get("page_size", 50), "total": len(self.plugins)}

    def check_updates(self, entries):
        self.calls.append("check")
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        return H.diff_updates(entries, H.build_sha_index(self.plugins))


def _use(fake):
    api.HUB_CLIENT_STUB = fake


def _lib():
    return lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))


def _mk_dll(name="p00.dll"):
    p = os.path.join(ROOT, name)
    with open(p, "wb") as f:
        f.write(b"MZ fake dll")
    return p


def _reset_lib(hub_entries=None, legacy=True):
    """把库索引重置成确定状态：若干带 hub 的条目 + 若干**旧索引条目**（无 hub）。"""
    d = lib_mod.library_dir(api.DATA_DIR)
    shutil.rmtree(d, ignore_errors=True)
    lib = _lib()
    lib.ensure_dirs()
    idx = lib.load_index()
    for e in (hub_entries or []):
        lib.import_file(_mk_dll(e["lib_name"]), hub=e.get("hub"))
    if legacy:
        # 旧索引形态：**完全没有 hub 键**
        idx = lib.load_index()
        idx["entries"].append({
            "lib_name": "legacy.dll", "pkg_dir": "legacy", "stem": "legacy",
            "sha256": "c" * 64, "size": 1, "mtime": 1, "tags": [],
            "plugin_id": None, "author": None, "state": "unknown",
            "mod_scope": "", "game_build": "", "loader_version": "",
            "manual_state": None, "config_name": None, "config_basename": None,
            "extras": [], "installed": {},
        })
        lib.save_index(idx)
    return lib


# ==========================================================================
# 纯逻辑（不联网）
# ==========================================================================
def test_latest_release_is_defensive():
    assert H.latest_release({}) == {}
    assert H.latest_release({"latestRelease": "oops"}) == {}
    assert H.latest_release(None) == {}
    assert H.latest_release_sha({"latestRelease": {"sha256": "x"}}) == "x"


def test_build_sha_index_skips_bad_items():
    idx = H.build_sha_index([{"slug": "a", "latestRelease": {"sha256": "1"}},
                             {"slug": ""}, {}, None, "junk"])
    assert list(idx) == ["a"], idx
    assert idx["a"]["sha256"] == "1"


def test_local_hub_index_skips_legacy_entries():
    entries = [{"lib_name": "legacy.dll"},                       # 旧索引：无 hub
               "junk", None,                                     # 索引被手改坏：非 dict
               {"lib_name": "x.dll", "hub": None},
               {"lib_name": "y.dll", "hub": "oops"},
               {"lib_name": "z.dll", "hub": {"slug": "s", "sha256": "1"}}]
    got = H.local_hub_index(entries)
    assert list(got) == ["s"], got
    assert got["s"]["lib_name"] == "z.dll"


def test_diff_updates_rules():
    entries = [{"lib_name": "same.dll", "hub": {"slug": "same", "sha256": SHA_A}},
               {"lib_name": "old.dll", "hub": {"slug": "old", "sha256": SHA_A}},
               {"lib_name": "gone.dll", "hub": {"slug": "gone", "sha256": SHA_A}},
               {"lib_name": "nohash.dll", "hub": {"slug": "nohash", "sha256": ""}},
               {"lib_name": "legacy.dll"}]      # 旧索引：无 hub
    remote = H.build_sha_index([
        _plugin("same", SHA_A),                # 相同 → 不算更新
        _plugin("old", SHA_B, version="beta"),  # 不同 → 算更新（版本号不规范也能判）
        _plugin("nohash", SHA_B),              # 本地没哈希 → 无从比较，不算
    ])
    ups = H.diff_updates(entries, remote)
    assert [u["slug"] for u in ups] == ["old"], ups
    u = ups[0]
    assert u["lib_name"] == "old.dll" and u["remoteSha256"] == SHA_B
    assert u["remoteVersion"] == "beta" and u["localSha256"] == SHA_A
    assert u["releaseId"] == "rel-old"


def test_annotate_local_flags():
    entries = [{"lib_name": "x.dll", "hub": {"slug": "a", "sha256": SHA_A}}]
    items = H.annotate_local([_plugin("a", SHA_A), _plugin("a2", SHA_B),
                              {"slug": "b", "latestRelease": {"sha256": SHA_A}}],
                             entries)
    assert items[0]["installed"] is True and items[0]["updateAvailable"] is False
    assert items[0]["lib_name"] == "x.dll"
    assert items[2]["installed"] is False and items[2]["updateAvailable"] is False
    assert items[0]["name"] == "a"           # 原字段不丢


# ==========================================================================
# 索引字段与旧索引兼容
# ==========================================================================
def test_import_file_stores_hub_and_legacy_still_works():
    lib = _reset_lib([{"lib_name": "h.dll",
                       "hub": {"slug": "s1", "sha256": SHA_A, "version": "1.0"}}])
    idx = lib.load_index()
    by = {e["lib_name"]: e for e in idx["entries"]}
    assert by["h.dll"]["hub"]["slug"] == "s1"
    assert by["h.dll"]["hub"]["sha256"] == SHA_A
    assert "hub" in by["h.dll"]
    # 旧条目：没有 hub 键，但也**没有被动过**
    assert "hub" not in by["legacy.dll"], by["legacy.dll"]
    # 非 hub 来源的新入库：显式写 None（形状统一，读取方仍用 .get 判 dict）
    lib.import_file(_mk_dll("plain.dll"))
    by = {e["lib_name"]: e for e in lib.load_index()["entries"]}
    assert by["plain.dll"]["hub"] is None


def test_set_hub_info_updates_and_clears():
    lib = _reset_lib([])
    lib.import_file(_mk_dll("x.dll"))
    def _entry(name):
        for e in lib.load_index()["entries"]:
            if e.get("lib_name") == name:
                return e
        return None

    assert lib.set_hub_info("x.dll", {"slug": "s", "sha256": SHA_A})["hub"]["slug"] == "s"
    assert _entry("x.dll")["hub"]["slug"] == "s"
    lib.set_hub_info("x.dll", None)
    assert _entry("x.dll")["hub"] is None
    # 旧索引条目（没有 hub 键）不受影响
    assert "hub" not in _entry("legacy.dll")
    assert lib.set_hub_info("nope.dll", {"slug": "s"}) is None


def test_old_index_without_hub_key_survives_endpoints():
    """旧索引（一条 hub 都没有）下，两个端点都必须照常工作、且不算出任何更新。"""
    lib = _reset_lib([], legacy=True)
    _use(FakeHub([_plugin("whatever", SHA_A)]))
    r = client.get("/api/hub/list")
    assert r.status_code == 200, r.text
    assert all(i["installed"] is False for i in r.json()["items"])
    r2 = client.post("/api/hub/check-updates")
    assert r2.status_code == 200, r2.text
    assert r2.json()["updates"] == [] and r2.json()["tracked"] == 0
    # 旧条目依然一个字节没变
    assert "hub" not in lib.load_index()["entries"][0]


# ==========================================================================
# 端点
# ==========================================================================
def test_endpoint_list_annotates_and_passes_filters():
    _reset_lib([{"lib_name": "a.dll", "hub": {"slug": "a", "sha256": SHA_A}}])
    fake = FakeHub([_plugin("a", SHA_B), _plugin("b", SHA_A)])
    _use(fake)
    r = client.get("/api/hub/list?q=damage&type=patch&tag=qol&sort=updated&page=2")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and d["total"] == 2
    a, b = d["items"]
    assert a["installed"] is True and a["updateAvailable"] is True
    assert b["installed"] is False
    assert fake.list_kw["q"] == "damage" and fake.list_kw["type"] == "patch"
    assert fake.list_kw["tag"] == "qol" and fake.list_kw["sort"] == "updated"
    assert fake.list_kw["page"] == 2


def test_endpoint_list_rejects_bad_filters():
    _use(FakeHub([]))
    for url in ("/api/hub/list?sort=whatever", "/api/hub/list?type=exe",
                "/api/hub/list?page=0", "/api/hub/list?page_size=-1"):
        r = client.get(url)
        assert r.status_code == 400, (url, r.status_code, r.text)
        assert r.json()["detail"], url          # 有中文文案，不是空


def test_endpoint_meta():
    fake = FakeHub([])
    _use(fake)
    r = client.get("/api/hub/meta")
    assert r.status_code == 200 and r.json()["meta"]["tags"][0]["slug"] == "qol"


def test_endpoint_offline_degrades_with_chinese_message():
    _use(FakeHub([], mode="offline"))
    for url in ("/api/hub/meta", "/api/hub/list"):
        r = client.get(url)
        assert r.status_code == 503, (url, r.status_code)
        assert "无法连接 Hub" in r.json()["detail"], r.json()
    r = client.post("/api/hub/check-updates")
    assert r.status_code == 503 and "无法连接 Hub" in r.json()["detail"]


def test_endpoint_check_updates_and_last_checked_stamp():
    lib = _reset_lib([
        {"lib_name": "old.dll", "hub": {"slug": "old", "sha256": SHA_A,
                                        "version": "1.0"}},
        {"lib_name": "same.dll", "hub": {"slug": "same", "sha256": SHA_B}},
    ], legacy=True)
    before = copy.deepcopy(lib.load_index()["entries"])
    legacy_before = [e for e in before if e["lib_name"] == "legacy.dll"][0]
    _use(FakeHub([_plugin("old", SHA_B, version="beta"), _plugin("same", SHA_B)]))
    r = client.post("/api/hub/check-updates")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["count"] == 1 and d["tracked"] == 2, d
    assert d["updates"][0]["slug"] == "old"
    assert d["updates"][0]["remoteVersion"] == "beta"
    after = {e["lib_name"]: e for e in lib.load_index()["entries"]}
    # 只给「本来就带 hub」的条目盖时间戳
    assert after["old.dll"]["hub"].get("lastCheckedAt"), after["old.dll"]
    assert after["same.dll"]["hub"].get("lastCheckedAt")
    # ★ 旧索引条目必须**一个字节都没变**
    assert after["legacy.dll"] == legacy_before, after["legacy.dll"]


def test_endpoints_never_construct_real_client():
    """不设 stub 时才会走真客户端；这里把真客户端换成「一构造就炸」，
    断言设了 stub 的端点是**另一条路**，也就证明了测试路径不联网。"""
    _use(FakeHub([_plugin("a", SHA_A)]))
    orig = api.hub_client.HubClient
    api.hub_client.HubClient = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("不该构造真 HubClient"))
    try:
        assert client.get("/api/hub/list").status_code == 200
        assert client.get("/api/hub/meta").status_code == 200
    finally:
        api.hub_client.HubClient = orig
        api.HUB_CLIENT_STUB = None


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
