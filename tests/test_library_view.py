# -*- coding: utf-8 -*-
"""「插件库统一列表」的测试（Hub 融合 P4a，2026-10-15）。

两层：
  ① `configview/library_view.py` 的**纯函数**（状态判定 / 合并 / 筛选排序分页）——
     不联网、不读盘，可以逐条钉住；
  ② `/api/library/unified` 端点 —— 用 `api.HUB_CLIENT_STUB` 注入假 Hub，**不联网**。

重点覆盖：本地与远端按 slug 配对、**同一 slug 的多个本地版本**、
Hub 拉不到时**降级为只显示本地**（不把页面搞崩）、以及排序时「本地条目缺
下载数/评分」不能被骗成 0 顶到最前面。

运行：.venv/Scripts/python.exe tests/test_library_view.py
"""
import atexit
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
from configview import library_view as LV  # noqa: E402
from configview import hub_client as H  # noqa: E402
from configview import plugin_library as lib_mod  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="d2rl_libview_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
client = TestClient(api.app, raise_server_exceptions=False)

SHA_A = "a" * 64
SHA_B = "b" * 64


def remote(slug, sha=SHA_B, **kw):
    d = {"slug": slug, "name": slug.upper(), "summary": "摘要 " + slug,
         "type": "plugin", "downloadCount": 10, "ratingAverage": 4.0,
         "updatedAt": "2026-10-12T00:00:00Z",
         "sourceUrl": "https://github.com/x/" + slug,
         "author": {"name": "作者"},
         "tags": [{"name": "QoL"}],
         "latestRelease": {"id": "rel-" + slug, "version": "2.0", "sha256": sha,
                           "sizeBytes": 123, "loaderVersion": "1.3.1"}}
    d.update(kw)
    return d


def local(lib_name, pkg_dir, slug=None, sha=SHA_A, enabled=False, version="1.0",
          fetched="2026-10-01T00:00:00Z", tags=None):
    hub = None
    if slug:
        hub = {"slug": slug, "sha256": sha, "version": version,
               "fetchedAt": fetched, "releaseId": "rel-" + slug}
    return {"lib_name": lib_name, "pkg_dir": pkg_dir, "stem": lib_name.split(".")[0],
            "hub": hub, "installed": {"state": "enabled"} if enabled else {},
            "tags": list(tags or []), "size": 100, "author": "本地作者"}


# ==========================================================================
# ① 纯函数
# ==========================================================================
def test_status_of_four_states():
    assert LV.status_of(None, remote("x"))["status"] == "not_downloaded"
    # 本地与远端哈希一致 → 已下载（不是可更新）
    assert LV.status_of(local("a.dll", "a", "x", sha=SHA_B),
                        remote("x", sha=SHA_B))["status"] == "downloaded"
    assert LV.status_of(local("a.dll", "a", "x", enabled=True),
                        remote("x"))["status"] == "installed"
    st = LV.status_of(local("a.dll", "a", "x", sha=SHA_A), remote("x", sha=SHA_B))
    assert st["status"] == "update_available" and st["updateAvailable"] is True, st


def test_status_prefers_installed_and_still_flags_update():
    """「已装且有新版」：主状态是 installed，但 updateAvailable 必须同时为真。

    一个字段装不下两件事 —— 界面要同时显示「当前安装」和「可更新」。
    """
    st = LV.status_of(local("a.dll", "a", "x", sha=SHA_A, enabled=True),
                      remote("x", sha=SHA_B))
    assert st["status"] == "installed", st
    assert st["updateAvailable"] is True and st["downloaded"] is True


def test_status_no_local_hash_is_not_an_update():
    """本地没有 hub 哈希（旧索引/手工导入）→ 无从比较，**不算可更新**。"""
    st = LV.status_of(local("a.dll", "a"), None)
    assert st["status"] == "downloaded" and st["updateAvailable"] is False, st
    st2 = LV.status_of({"lib_name": "z.dll", "pkg_dir": "z", "hub": {"slug": "z",
                        "sha256": ""}}, remote("z", sha=SHA_B))
    assert st2["updateAvailable"] is False, st2


def test_merge_pairs_by_slug_and_keeps_unpaired_locals():
    items = LV.merge_items(
        [local("a.dll", "a", "paired"),
         local("solo.dll", "solo")],                       # 无 hub 记录
        [remote("paired"), remote("onlyremote")])
    by = {it["key"]: it for it in items}
    assert len(items) == 3, [it["key"] for it in items]
    assert by["hub:paired"]["source"] == "both" and by["hub:paired"]["libName"] == "a.dll"
    assert by["hub:onlyremote"]["source"] == "hub"
    assert by["hub:onlyremote"]["status"] == "not_downloaded"
    solo = [it for it in items if it["source"] == "local" and not it["slug"]][0]
    assert solo["libName"] == "solo.dll" and solo["status"] == "downloaded"


def test_merge_multiple_local_versions_of_same_slug():
    """同一 slug 有多个本地版本（同 lib_name、不同 pkg_dir）：全部列出，最新那条当代表。"""
    old = local("a.dll", "a", "x", fetched="2026-01-01T00:00:00Z", version="1.0")
    new = local("a.dll", "a (2)", "x", fetched="2026-09-01T00:00:00Z",
                version="2.0", enabled=True)
    it = [i for i in LV.merge_items([old, new], [remote("x")])
          if i["key"] == "hub:x"][0]
    assert len(it["localVersions"]) == 2, it["localVersions"]
    assert it["localVersions"][0]["version"] == "2.0", "最新的应排在最前"
    assert it["version"]["local"] == "2.0" and it["pkgDir"] == "a (2)"
    assert it["status"] == "installed"


def test_author_accepts_both_shapes():
    """★ 作者的**两种形状**都要认。

    实测（2026-10-15 直接打真实 hub）：
      · 列表 `/plugins`        → `author` 是**纯字符串**（"MadMike"）
      · 详情 `/plugins/{slug}` → `author` 是**对象** `{id,name,image}`
    只认对象，列表与卡片上就永远显示「未知作者」（用户实测反馈的正是这条）。
    """
    items = LV.merge_items([], [
        remote("a", author="MadMike"),                       # 列表形状（str）
        remote("b", author={"id": "x", "name": "RuffnecKk"}),  # 详情形状（dict）
        remote("c", author=None),                            # 缺失
    ])
    by = {it["slug"]: it["author"] for it in items}
    assert by["a"] == "MadMike", by
    assert by["b"] == "RuffnecKk", by
    assert by["c"] == "", "缺失时应是空串（界面自己兜「未知作者」）"


def test_author_alias_keys_and_blank():
    """对象里的别名字段也认；空白一律落成空串。"""
    assert LV._author_name({"username": "u1"}) == "u1"
    assert LV._author_name({"nickname": "n1"}) == "n1"
    assert LV._author_name({"name": "  "}) == ""
    assert LV._author_name({"id": "only-id"}) == ""
    assert LV._author_name("  MadMike  ") == "MadMike"
    assert LV._author_name(None) == ""


def test_local_entry_author_still_string():
    """本地条目的 author 本来就是个字符串 —— 走同一个归一函数不能把它弄坏。"""
    e = local("a.dll", "a")
    e["author"] = "手工作者"
    it = [i for i in LV.merge_items([e], []) if i["source"] == "local"][0]
    assert it["author"] == "手工作者", it["author"]


def test_merge_keeps_local_tags_when_paired():
    """★ 配对后本地标签不能丢：库里的标签是用户自己维护的，丢了「按本地标签筛选」就废了。"""
    it = [i for i in LV.merge_items(
        [local("a.dll", "a", "alpha", tags=["本地标签", "QoL"])],
        [remote("alpha", tags=[{"name": "QoL"}])]) if i["key"] == "hub:alpha"][0]
    assert "本地标签" in it["tags"], it["tags"]
    assert it["tags"].count("QoL") == 1, "重复标签应去掉：%s" % it["tags"]


def test_merge_flags_remote_gone():
    """有 hub 记录、但远端已经查不到（下架/拼错）→ 照常列出并如实标记。"""
    it = [i for i in LV.merge_items([local("a.dll", "a", "vanished")], [])][0]
    assert it["remoteGone"] is True and it["source"] == "local"
    assert it["slug"] == "vanished"


def test_query_search_filters_and_paging():
    items = LV.merge_items(
        [local("a.dll", "a", "alpha", tags=["工具"]),
         local("solo.dll", "solo")],
        [remote("alpha"), remote("beta", type="patch", tags=[{"name": "UI"}]),
         remote("gamma")])
    assert LV.query(items, q="beta")["total"] == 1
    assert LV.query(items, q="工具")["total"] == 1          # 本地标签也能搜到
    assert LV.query(items, type="patch")["total"] == 1
    assert LV.query(items, tag="UI")["total"] == 1
    assert LV.query(items, source="local")["total"] == 2     # 本地两条
    assert LV.query(items, source="hub")["total"] == 3
    # 注意总数是 4：本地 "alpha" 被远端同 slug 配对消费成了一条（不是两条）
    d = LV.query(items, page=1, page_size=2)
    assert d["total"] == 4 and len(d["items"]) == 2 and d["pageSize"] == 2, d["total"]
    d2 = LV.query(items, page=2, page_size=2)
    assert len(d2["items"]) == 2, d2
    assert LV.query(items, page=3, page_size=2)["items"] == []


def test_query_sort_downloads_puts_missing_last():
    """★ 本地条目没有下载数：不能当 0 排到前面（那是骗人）。"""
    items = LV.merge_items([local("solo.dll", "solo")], [remote("z")])
    # 把远端的下载数拉开
    for it in items:
        if it["slug"] == "z":
            it["downloads"] = 999
    got = LV.query(items, sort="downloads")["items"]
    assert got[0]["slug"] == "z", [ (i["slug"], i["downloads"]) for i in got ]
    assert got[-1]["downloads"] is None


def test_query_sort_name_and_updated():
    items = LV.merge_items([], [remote("b"), remote("a")])
    assert [i["slug"] for i in LV.query(items, sort="name")["items"]] == ["a", "b"]
    for it in items:
        it["updatedAt"] = "2026-01-01" if it["slug"] == "a" else "2026-12-01"
    assert LV.query(items, sort="updated")["items"][0]["slug"] == "b"
    # 没有 updatedAt 的排最后，不能靠"空字符串比较"抢到前面
    items[1]["updatedAt"] = ""
    assert LV.query(items, sort="updated")["items"][-1]["slug"] == "a"


def test_summarize_counts():
    items = LV.merge_items([local("a.dll", "a", "x", enabled=True),
                            local("solo.dll", "solo")],
                           [remote("x"), remote("y")])
    s = LV.summarize(items)
    assert s["total"] == 3, s
    assert s["installed"] == 1 and s["downloaded"] == 1 and s["not_downloaded"] == 1, s


# ==========================================================================
# ② 端点（假 Hub，不联网）
# ==========================================================================
class FakeHub(object):
    def __init__(self, items=None, mode="ok"):
        self.items = items or []
        self.mode = mode
        self.calls = 0

    def list_all_plugins(self, **kw):
        self.calls += 1
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        return self.items

    def plugin_detail(self, slug):
        """P4b 的详情端点要用它（P4a 时还没有这个方法）。"""
        self.calls += 1
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        for it in self.items:
            if it.get("slug") == slug:
                d = dict(it)
                d.setdefault("releases",
                             [it["latestRelease"]] if it.get("latestRelease") else [])
                return d
        raise H.HubNotFoundError("没有这个插件：%s" % slug)


def _fresh(lib_entries=(), hub=None):
    shutil.rmtree(api.DATA_DIR, ignore_errors=True)
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    lib = lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))
    lib.ensure_dirs()
    idx = lib.load_index()
    idx["entries"] = list(lib_entries)
    lib.save_index(idx)
    api.HUB_CLIENT_STUB = hub if hub is not None else FakeHub([])
    return lib


def test_init_env():
    api.DATA_DIR = os.path.join(ROOT, "data")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.STATE_PATH = os.path.join(api.DATA_DIR, "settings.json")
    api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
    api.state.translator.cache = {}
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": os.path.join(ROOT, "game")}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()


test_init_env()


def test_merge_prefers_current_on_same_second():
    """★ 同一秒内「装旧版 → 更新」：两条本地记录的 `fetchedAt` **完全相同**，
    代表条目必须选**与远端最新同哈希的那一份**（否则界面永远显示「可更新」，
    而 `/api/hub/check-updates` 已经是 0 —— 两条代码路径打架）。

    `fetchedAt` 只精确到秒，所以这个场景在真实使用里**很容易发生**
    （点一下更新、一秒内跑完）。
    """
    same = "2026-10-15T10:00:00Z"
    old = local("demo.dll", "demo", "demo", sha=SHA_A, version="1.0", fetched=same)
    new = local("demo.dll", "demo (2)", "demo", sha=SHA_B, version="2.0", fetched=same)
    for entries in ([old, new], [new, old]):
        it = [i for i in LV.merge_items(entries, [remote("demo", sha=SHA_B)])
              if i["key"] == "hub:demo"][0]
        assert it["status"] == "downloaded", (entries is entries, it["status"])
        assert it["version"]["local"] == "2.0", it["version"]


def test_merge_falls_back_to_last_appended_when_none_match():
    """两份本地都不等于远端最新（远端又出了新版）时，取**后入库**的那一份。"""
    same = "2026-10-15T10:00:00Z"
    v1 = local("demo.dll", "demo", "demo", sha=SHA_A, version="1.0", fetched=same)
    v2 = local("demo.dll", "demo (2)", "demo", sha=SHA_A, version="2.0", fetched=same)
    it = [i for i in LV.merge_items([v1, v2], [remote("demo", sha=SHA_B)])
          if i["key"] == "hub:demo"][0]
    assert it["status"] == "update_available", it["status"]
    assert it["version"]["local"] == "2.0", it["version"]


def test_local_type_public():
    """`local_type`：patches 目标 → patch；stem 以 -patch 结尾 → patch；其余 plugin。

    ★ 它是**公开入口**（P4c-3）：`/api/library` 用它给条目补 `lib_type`，
    前端「类型」筛选只读那个字段 —— 判定规则只有这一处。
    """
    assert LV.local_type({"target": "patches"}) == "patch"
    assert LV.local_type({"stem": "foo-patch"}) == "patch"
    assert LV.local_type({"stem": "foo"}) == "plugin"
    assert LV.local_type({}) == "plugin"
    assert LV.local_type(None) == "plugin"


def test_library_entries_expose_lib_type():
    """★ `/api/library` 每条条目都要带 `lib_type` —— 前端「类型」筛选只读它。"""
    _fresh([local("a.dll", "a", "alpha"),
            dict(local("p.dll", "p", "pp"), target="patches")])
    r = client.get("/api/library")
    assert r.status_code == 200, r.text
    es = r.json().get("entries") or []
    assert es and all("lib_type" in e for e in es), es
    assert sorted(e["lib_type"] for e in es) == ["patch", "plugin"], \
        [e["lib_type"] for e in es]


def test_endpoint_merges_and_summarizes():
    lib = _fresh([local("a.dll", "a", "alpha", enabled=True),
                  local("solo.dll", "solo")],
                 FakeHub([remote("alpha"), remote("beta")]))
    r = client.get("/api/library/unified")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and d["hubError"] == "" and d["hubCount"] == 2, d
    assert d["summary"]["total"] == 3, d["summary"]
    assert "QoL" in d["tags"], d["tags"]
    keys = [i["key"] for i in d["items"]]
    assert "hub:alpha" in keys and "hub:beta" in keys, keys


def test_endpoint_degrades_when_hub_offline():
    """★ Hub 不可用 → **200 + 本地那部分照常**，只把原因放进 hubError。"""
    _fresh([local("solo.dll", "solo")], FakeHub(mode="offline"))
    r = client.get("/api/library/unified")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["hubError"] and "连不上" in d["hubError"], d["hubError"]
    assert d["hubCount"] == 0
    assert [i["libName"] for i in d["items"]] == ["solo.dll"], d["items"]


def test_endpoint_with_hub_false_skips_hub():
    _fresh([local("solo.dll", "solo")], FakeHub([remote("x")]))
    d = client.get("/api/library/unified?with_hub=false").json()
    assert d["hubCount"] == 0 and d["hubError"] == ""
    assert len(d["items"]) == 1


def test_endpoint_rejects_bad_params():
    _fresh([], FakeHub([]))
    for url in ("/api/library/unified?sort=whatever",
                "/api/library/unified?type=exe",
                "/api/library/unified?source=nope",
                "/api/library/unified?page=0"):
        r = client.get(url)
        assert r.status_code == 400, (url, r.status_code)
        assert r.json()["detail"], url


def test_endpoint_paging_and_filters_passthrough():
    _fresh([local("a.dll", "a", "alpha")],
           FakeHub([remote("alpha"), remote("beta", type="patch")]))
    d = client.get("/api/library/unified?type=patch&page=1&page_size=1").json()
    assert d["total"] == 1 and d["items"][0]["slug"] == "beta", d
    d2 = client.get("/api/library/unified?q=alpha").json()
    assert d2["total"] == 1 and d2["items"][0]["source"] == "both", d2


def test_endpoint_paging_applies_to_hub_side_only():
    """★ 2026-10-15（遗留清单第 1 项）：`page` / `page_size` **只作用于在线侧**。

    为什么必须这样（这条就是那个坑的复现）：合并表按更新时间倒序，而**纯本地条目
    没有更新时间**（updatedAt 为空 → 排最后）。如果对合并表整体分页，page_size
    一旦小于总数，本地条目就全被截到最后一页 → 前端 `_hubFor()` 拿不到对应的统一
    条目 → 本地行的「当前安装 / 可更新 / 已下载」标签**集体消失**。
    """
    _fresh([local("a.dll", "a", "alpha", enabled=True), local("solo.dll", "solo")],
           FakeHub([remote("alpha"), remote("beta"), remote("gamma")]))
    d = client.get("/api/library/unified?page=1&page_size=1").json()
    assert d["hubTotal"] == 2, d            # 在线侧：beta + gamma（alpha 已配对，归本地侧）
    assert d["hubPage"] == 1 and d["hubPageSize"] == 1, d
    assert d["localCount"] == 2, d          # 本地侧两条
    assert d["total"] == 4, d
    keys = [i["key"] for i in d["items"]]
    # ★ 本地侧**一条都不能少** —— 被截掉的正是这两条
    assert "local:solo/solo.dll" in keys, keys
    assert "hub:alpha" in keys, keys
    h1 = [i["slug"] for i in d["items"] if i["source"] == "hub"]
    assert len(h1) == 1, h1                 # 在线侧只给一页
    d2 = client.get("/api/library/unified?page=2&page_size=1").json()
    h2 = [i["slug"] for i in d2["items"] if i["source"] == "hub"]
    assert len(h2) == 1 and h2 != h1, (h1, h2)
    # 两页拼起来 = 全部在线条目，且不重复（前端「加载更多」就是这么拼的）
    assert set(h1) | set(h2) == {"beta", "gamma"}, (h1, h2)
    # 本地侧**每一页都在**（分页只cut在线侧）
    assert "local:solo/solo.dll" in [i["key"] for i in d2["items"]], d2


def test_endpoint_source_filter_splits_sides():
    """`source=local` → 只留本地侧；`source=hub` → 只留在线侧（纯远端）。"""
    _fresh([local("a.dll", "a", "alpha"), local("solo.dll", "solo")],
           FakeHub([remote("alpha"), remote("beta")]))
    dl = client.get("/api/library/unified?source=local").json()
    srcs = {i["source"] for i in dl["items"]}
    assert srcs == {"local", "both"} and dl["hubTotal"] == 0, dl
    dh = client.get("/api/library/unified?source=hub").json()
    assert [i["source"] for i in dh["items"]] == ["hub"], dh
    assert dh["localCount"] == 0 and dh["hubTotal"] == 1, dh



# ==========================================================================
# P4b：版本清单（纯函数）+ 详情端点
# ==========================================================================
LOCAL_V1 = {"libName": "a.dll", "pkgDir": "a", "version": "1.0",
            "sha256": SHA_A, "fetchedAt": "2026-01-01T00:00:00Z",
            "enabled": False, "sizeBytes": 100}
LOCAL_V2 = {"libName": "a.dll", "pkgDir": "a (2)", "version": "2.0",
            "sha256": SHA_B, "fetchedAt": "2026-09-01T00:00:00Z",
            "enabled": True, "sizeBytes": 120}
REMOTE_V3 = {"id": "rel-3", "version": "3.0", "sha256": "c" * 64,
             "fileName": "a3.zip", "sizeBytes": 140,
             "publishedAt": "2026-10-12T00:00:00Z", "changelog": "x"}


def test_version_rows_orders_and_labels():
    """当前安装 → 本地其余 → 远端未下载；每版都要有状态。"""
    rows = LV.version_rows([LOCAL_V1, LOCAL_V2], [REMOTE_V3],
                           latest_sha="c" * 64)
    assert [r["status"] for r in rows] == ["installed", "downloaded",
                                          "not_downloaded"], rows
    # 当前安装的那一版：不是最新的 → 同时标「可更新」
    assert rows[0]["version"] == "2.0" and rows[0]["enabled"] is True
    assert rows[0]["updateAvailable"] is True, "旧版本应同时标出可更新"
    assert rows[2]["kind"] == "remote" and rows[2]["isLatest"] is True
    assert rows[1]["kind"] == "local" and rows[1]["enabled"] is False


def test_version_rows_dedupes_by_sha_and_marks_current_latest():
    """本地已经是远端最新（sha 相同）→ 不再列一条重复的远端版本，且标 isLatest。"""
    rows = LV.version_rows([dict(LOCAL_V2, sha256="c" * 64)], [REMOTE_V3],
                           latest_sha="c" * 64)
    assert len(rows) == 1, rows
    assert rows[0]["kind"] == "local" and rows[0]["isLatest"] is True
    assert rows[0]["updateAvailable"] is False


def test_version_rows_defensive():
    assert LV.version_rows(None, None) == []
    assert LV.version_rows(["junk", None], ["junk"]) == []


def test_endpoint_detail_composes_local_hub_and_versions():
    lib = _fresh([dict(local("a.dll", "a (2)", "alpha", sha="c" * 64,
                             enabled=True, version="2.0"),
                       display_name="A 插件")],
                 FakeHub([dict(remote("alpha", sha="c" * 64),
                               description="详细说明\n第二行")]))
    r = client.get("/api/library/detail?key=hub:alpha")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and d["key"] == "hub:alpha"
    assert d["item"]["slug"] == "alpha"
    assert d["hub"]["description"].startswith("详细说明"), d["hub"]
    assert "comments" not in d["hub"], "明确不做评论，不该带回来"
    vers = d["versions"]
    assert vers and vers[0]["status"] == "installed", vers
    assert vers[0]["version"] == "2.0"


def test_endpoint_detail_local_only_and_404():
    _fresh([local("solo.dll", "solo")], FakeHub([]))
    d = client.get("/api/library/detail?key=local:solo/solo.dll").json()
    assert d["item"]["libName"] == "solo.dll"
    assert d["hub"] is None and d["versions"], d
    assert d["versions"][0]["status"] == "downloaded", d["versions"]
    assert client.get("/api/library/detail?key=nope").status_code == 404
    assert client.get("/api/library/detail").status_code == 400


def test_endpoint_detail_degrades_when_hub_offline():
    _fresh([local("solo.dll", "solo")], FakeHub(mode="offline"))
    d = client.get("/api/library/detail?key=local:solo/solo.dll").json()
    assert d["ok"] and d["hubError"], d
    assert d["item"]["libName"] == "solo.dll", "本地那块必须照常给出来"


if __name__ == "__main__":
    api.HUB_CLIENT_STUB = None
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
