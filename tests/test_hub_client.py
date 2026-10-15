# -*- coding: utf-8 -*-
"""Hub 客户端（`configview/hub_client.py`）的打桩单测 —— **全程不联网**。

怎么做到不联网：客户端的 `urlopen` 支持**实例级注入**，这里注入一个假实现，
按 URL 分派返回本地 fixture（结构照 `docs/Hub融合可行性分析-2026-10-13.md`
§1.2 / §1.3 的实测契约）。另有一条测试专门验证「模块级 `_urlopen` 被换成
会抛错的函数时，注入了假实现的客户端照样工作」—— 证明确实没有第二条网络通道。

覆盖：基址来源（设置项 / 缺省 / 去尾斜杠）、meta、list（参数与解析）、
**pageSize 夹到 50 不触发 400**、服务端 400/404/5xx → 类型化错误、
离线/超时 → `HubOfflineError`、非法 slug / releaseId → **不发请求**、
下载成功写盘 + 哈希、**哈希不符时丢弃不落盘**、自动翻页。

运行：.venv/Scripts/python.exe tests/test_hub_client.py
"""
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from configview import hub_client as H  # noqa: E402

META = {
    "loaderVersions": [{"id": "lv1", "version": "1.3.1"},
                       {"id": "lv0", "version": "1.0.0"}],
    "tags": [{"id": "t1", "name": "QoL", "slug": "qol"},
             {"id": "t2", "name": "UI", "slug": "ui"}],
    "uploads": {"maxBytes": 104857600, "virusTotalEnabled": True,
                "virusTotalConsentRequired": True},
}

RELEASE_BYTES = b"PK\x03\x04fake-zip-payload-for-hub-client-tests"
RELEASE_SHA = H.sha256_hex(RELEASE_BYTES)


def _http_error(code, url):
    return urllib.error.HTTPError(url, code, "err", {}, None)


class FakeResp(object):
    def __init__(self, body):
        self._body = body if isinstance(body, bytes) else \
            json.dumps(body).encode("utf-8")
        self._pos = 0

    def read(self, n=None):
        """分块读（P4c：客户端改成**流式**下载，会带 size 调 read）。

        ⚠️ 必须**推进游标**：写成 `body[:n]` 的话，流式下载的 while 循环
        永远读到非空 → 死循环（实测差点踩到）。
        """
        if not n:
            out = self._body[self._pos:]
            self._pos = len(self._body)
            return out
        out = self._body[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def close(self):
        self._pos = len(self._body)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeHub(object):
    """假 hub：按 URL 分派，记录调用过的 URL。"""

    def __init__(self, total=59, per_page_cap=50, mode="ok"):
        self.calls = []
        self.total = total
        self.mode = mode

    # ---- fixture 构造 ----
    def _plugin(self, slug):
        return {
            "id": "id-" + slug, "slug": slug, "name": slug.upper(),
            "summary": "摘要 " + slug, "type": "plugin",
            "author": {"id": "a1", "name": "作者", "image": None},
            "tags": [{"id": "t1", "name": "QoL", "slug": "qol"}],
            "loaderVersion": {"id": "lv1", "version": "1.3.1"},
            "downloadCount": 12, "ratingAverage": 4.5, "ratingCount": 3,
            "license": "MIT", "sourceUrl": "https://github.com/x/y",
            "createdAt": "2026-01-01T00:00:00Z",
            "updatedAt": "2026-10-12T19:29:08Z",
            "latestRelease": {
                "id": "r-" + slug, "version": "1.5.3",
                "fileName": slug + ".zip", "sizeBytes": len(RELEASE_BYTES),
                "mimeType": "application/zip", "sha256": RELEASE_SHA,
                "publishedAt": "2026-10-12T19:29:08Z",
            },
        }

    def _items(self, page, ps):
        start = (page - 1) * ps
        end = min(start + ps, self.total)
        return [self._plugin("p%02d" % i) for i in range(start, end)]

    # ---- 假 urlopen ----
    def urlopen(self, req, timeout):
        url = req.full_url
        self.calls.append(url)
        p = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(p.query)

        if self.mode == "offline":
            raise urllib.error.URLError("getaddrinfo failed")
        if self.mode == "timeout":
            raise TimeoutError("timed out")
        if self.mode == "notjson":
            return FakeResp(b"<html>not json</html>")

        if p.path.endswith("/meta"):
            return FakeResp(META)

        if p.path.endswith("/plugins"):
            if qs.get("q", [""])[0] == "__bad__":
                raise _http_error(400, url)          # 服务端真实行为样本
            ps = int(qs.get("pageSize", ["50"])[0])
            if ps > 50:                              # >50 → 400（实测行为）
                raise _http_error(400, url)
            page = int(qs.get("page", ["1"])[0])
            return FakeResp({"items": self._items(page, ps), "page": page,
                             "pageSize": ps, "total": self.total})

        m = re.search(r"/plugins/(.+)$", p.path)
        if m:
            slug = urllib.parse.unquote(m.group(1))
            if slug == "missing":
                raise _http_error(404, url)
            if slug == "boom":
                raise _http_error(500, url)
            d = self._plugin(slug)
            d["releases"] = [d["latestRelease"]]
            d["comments"] = []
            return FakeResp(d)

        m = re.search(r"/releases/([^/]+)/download$", p.path)
        if m:
            if self.mode == "hashbad":
                return FakeResp(b"corrupted-not-the-real-zip")
            return FakeResp(RELEASE_BYTES)

        raise AssertionError("意外请求：%s" % url)


def _client(fake, **kw):
    return H.HubClient(urlopen=fake.urlopen, **kw)


# --------------------------------------------------------------------------
# 基址
# --------------------------------------------------------------------------
def test_base_url_default_and_override():
    assert H.HubClient().base == H.DEFAULT_BASE, H.HubClient().base
    assert H.DEFAULT_BASE.startswith("https://"), "默认必须是 https"
    c = H.HubClient(settings={"hub_base_url": "https://mirror.local/api/v1/hub/"})
    assert c.base == "https://mirror.local/api/v1/hub", c.base   # 去尾斜杠
    c2 = H.HubClient(base_url="http://127.0.0.1:9/hub")
    assert c2.base == "http://127.0.0.1:9/hub"


def test_base_url_is_not_hardcoded_in_requests():
    fake = FakeHub()
    c = _client(fake, settings={"hub_base_url": "https://mirror.local/api/v1/hub"})
    c.meta()
    assert fake.calls and fake.calls[0].startswith("https://mirror.local/"), fake.calls
    assert "d2rloader.net" not in fake.calls[0], "基址走了设置项，不该再出现缺省域名"


# --------------------------------------------------------------------------
# meta / list / detail
# --------------------------------------------------------------------------
def test_meta_parses():
    fake = FakeHub()
    m = _client(fake).meta()
    assert len(m["loaderVersions"]) == 2, m
    assert [t["slug"] for t in m["tags"]] == ["qol", "ui"], m
    assert m["uploads"]["maxBytes"] == 104857600


def test_list_sends_params_and_parses():
    fake = FakeHub(total=59)
    d = _client(fake).list_plugins(q="damage", type="patch", tag="qol",
                                   sort="updated", page=1)
    assert d["total"] == 59 and len(d["items"]) == 50, (d["total"], len(d["items"]))
    assert d["page"] == 1 and d["pageSize"] == 50
    q = urllib.parse.parse_qs(urllib.parse.urlparse(fake.calls[-1]).query)
    assert q["q"] == ["damage"], q
    assert q["type"] == ["patch"], q
    assert q["tag"] == ["qol"], q
    assert q["sort"] == ["updated"], q


def test_page_size_clamped_to_server_limit():
    fake = FakeHub()
    d = _client(fake).list_plugins(page_size=999)         # 用户/上层要 999
    q = urllib.parse.parse_qs(urllib.parse.urlparse(fake.calls[-1]).query)
    assert q["pageSize"] == ["50"], q                     # 夹到上限
    assert d["pageSize"] == 50
    # 夹过之后不会碰到服务端的 400（fake 在 >50 时才抛 400）
    assert H.MAX_PAGE_SIZE == 50, "服务端实测上限变了要同步改文档与测试"


def test_list_all_plugins_pages_through():
    fake = FakeHub(total=59)
    items = _client(fake).list_all_plugins()
    assert len(items) == 59, len(items)
    assert len(fake.calls) == 2, fake.calls              # 59 条 = 2 页
    assert len({it["slug"] for it in items}) == 59, "翻页不该有重复"


def test_detail_parses_and_encodes_slug():
    fake = FakeHub()
    d = _client(fake).plugin_detail("floating-damage")
    assert d["slug"] == "floating-damage"
    assert d["latestRelease"]["sha256"] == RELEASE_SHA
    assert isinstance(d["releases"], list) and isinstance(d["comments"], list)


# --------------------------------------------------------------------------
# 错误映射：一律类型化，不把 urllib 原始异常抛上去
# --------------------------------------------------------------------------
def test_server_400_maps_to_bad_request():
    fake = FakeHub()
    try:
        _client(fake).list_plugins(q="__bad__")
        raise AssertionError("应当抛 HubBadRequestError")
    except H.HubBadRequestError:
        pass


def test_404_maps_to_not_found():
    fake = FakeHub()
    try:
        _client(fake).plugin_detail("missing")
        raise AssertionError("应当抛 HubNotFoundError")
    except H.HubNotFoundError:
        pass


def test_5xx_maps_to_server_error():
    fake = FakeHub()
    try:
        _client(fake).plugin_detail("boom")
        raise AssertionError("应当抛 HubServerError")
    except H.HubServerError:
        pass


def test_offline_maps_to_offline_error():
    for mode in ("offline", "timeout"):
        fake = FakeHub(mode=mode)
        try:
            _client(fake).meta()
            raise AssertionError("应当抛 HubOfflineError（%s）" % mode)
        except H.HubOfflineError:
            pass


def test_non_json_maps_to_server_error():
    fake = FakeHub(mode="notjson")
    try:
        _client(fake).meta()
        raise AssertionError("应当抛 HubServerError")
    except H.HubServerError:
        pass


def test_all_errors_share_base_class():
    for cls in (H.HubOfflineError, H.HubNotFoundError, H.HubBadRequestError,
                H.HubServerError, H.HubHashMismatchError):
        assert issubclass(cls, H.HubError), cls


# --------------------------------------------------------------------------
# 输入校验：非法 slug / releaseId 必须**在发请求之前**被拦下
# --------------------------------------------------------------------------
def test_invalid_slug_is_rejected_without_request():
    fake = FakeHub()
    for bad in ("../etc/passwd", "a/b", "", "  ", "x" * 80, "a?b=1",
                "..", "a..b", "#frag"):
        try:
            _client(fake).plugin_detail(bad)
            raise AssertionError("应当拒绝非法 slug：%r" % bad)
        except H.HubBadRequestError:
            pass
    assert fake.calls == [], "校验没过就不该发请求：%s" % fake.calls


def test_invalid_release_id_is_rejected_without_request():
    fake = FakeHub()
    tmp = tempfile.mkdtemp(prefix="hubtest_")
    try:
        for bad in ("../x", "", "a b", "x" * 100, "..", "a/../b", "a?b"):
            try:
                _client(fake).download_release(bad, os.path.join(tmp, "a.zip"))
                raise AssertionError("应当拒绝非法 releaseId：%r" % bad)
            except H.HubBadRequestError:
                pass
        assert fake.calls == [], fake.calls
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# 下载与哈希
# --------------------------------------------------------------------------
def test_download_ok_writes_file_and_verifies_hash():
    fake = FakeHub()
    tmp = tempfile.mkdtemp(prefix="hubtest_")
    try:
        dest = os.path.join(tmp, "sub", "pkg.zip")       # 顺带测「自动建目录」
        rep = _client(fake).download_release("r-p00", dest,
                                             expect_sha256=RELEASE_SHA.upper())
        assert os.path.isfile(dest), dest
        with open(dest, "rb") as f:
            assert f.read() == RELEASE_BYTES
        assert rep["sha256"] == RELEASE_SHA
        assert rep["sizeBytes"] == len(RELEASE_BYTES)
        assert not os.path.exists(dest + ".part"), "临时文件必须已改名，不留残留"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_download_hash_mismatch_discards_file():
    fake = FakeHub(mode="hashbad")
    tmp = tempfile.mkdtemp(prefix="hubtest_")
    try:
        dest = os.path.join(tmp, "pkg.zip")
        try:
            _client(fake).download_release("r-p00", dest, expect_sha256=RELEASE_SHA)
            raise AssertionError("应当抛 HubHashMismatchError")
        except H.HubHashMismatchError:
            pass
        # ★ 最要紧的一条：校验不过**绝不留半截文件**（否则后续入库会当成好东西）
        assert not os.path.exists(dest), "校验失败却把文件留下了"
        assert not os.path.exists(dest + ".part"), "校验失败却留下 .part"
        assert os.listdir(tmp) == [], os.listdir(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_realistic_ids_accepted():
    """真实形态的 id 必须放行：hub 的 releaseId 是 UUID，slug 带点/下划线/连字符。"""
    fake = FakeHub()
    c = _client(fake)
    assert c._check_release_id("8548fe9d-1a2b-3c4d-5e6f-7890abcdef12")
    assert c._check_slug("RuffnecKk-floating-damage")
    assert c._check_slug("my.plugin_v2")
    assert H.HubClient._check_slug("p00") == "p00"


def test_download_without_expect_hash_still_reports_sha():
    fake = FakeHub()
    tmp = tempfile.mkdtemp(prefix="hubtest_")
    try:
        rep = _client(fake).download_release("r-p00", os.path.join(tmp, "a.zip"))
        assert rep["sha256"] == RELEASE_SHA
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# 「只有一个网络通道」的证明
# --------------------------------------------------------------------------
def test_no_second_network_path():
    """把模块级 _urlopen 换成会炸的函数：注入过假实现的客户端照样跑通。

    这条是为了钉住「网络只走注入进来的那个口子」—— 万一以后有人在类里
    偷偷直接调 `urllib.request.urlopen`，这条会立刻红。
    """
    fake = FakeHub()
    orig = H._urlopen
    H._urlopen = lambda req, timeout: (_ for _ in ()).throw(
        AssertionError("走到了模块级 _urlopen：说明有第二条网络通道"))
    try:
        m = _client(fake).meta()
        assert len(m["tags"]) == 2
        assert fake.calls, "假实现应当被调用"
    finally:
        H._urlopen = orig


def test_default_urlopen_is_the_module_level_one():
    """不注入时，客户端用的就是模块级 `_urlopen`（translator.py 的同一范式）。

    只做**一次**真实调用会把外部依赖引进单测 —— 所以这里只断言「绑定关系」，
    用替换过的 _urlopen 观察是否被调用（它的返回值刻意是错的，调用即暴露）。
    """
    called = {"n": 0}

    class _Boom(object):
        def read(self):
            return b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def spy(req, timeout):
        called["n"] += 1
        return _Boom()

    orig = H._urlopen
    H._urlopen = spy
    try:
        H.HubClient().meta()          # 没注入 → 走模块级
        assert called["n"] == 1, called
    finally:
        H._urlopen = orig


# --------------------------------------------------------------------------
# P4c（2026-10-15）：流式下载的进度与取消
# --------------------------------------------------------------------------
class _ChunkResp(object):
    """会**分块吐字节**的假响应，并带 Content-Length（真响应就是这个形状）。"""

    def __init__(self, body, headers=True):
        self._body = body
        self._pos = 0
        self.headers = ({"Content-Length": str(len(body))} if headers else {})
        self.closed = False

    def read(self, n=None):
        if not n:
            out = self._body[self._pos:]
            self._pos = len(self._body)
            return out
        out = self._body[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def close(self):
        self.closed = True


BIG = b"PK\x03\x04" + b"x" * (H.CHUNK_SIZE * 3 + 123)     # 跨 4 块


def _prog_client(body, headers=True):
    def opener(req, timeout):
        return _ChunkResp(body, headers=headers)
    return H.HubClient(urlopen=opener)


def test_download_reports_progress_monotonically():
    """进度**单调递增**、首帧 (0,total)、末帧 (total,total)，且包完整落盘。"""
    tmp = tempfile.mkdtemp()
    seen = []
    rep = _prog_client(BIG).download_release(
        "r-p00", os.path.join(tmp, "a.zip"),
        on_progress=lambda d, t: seen.append((d, t)))
    assert seen[0] == (0, len(BIG)), seen[0]
    assert [d for d, _ in seen] == sorted(d for d, _ in seen), seen
    assert seen[-1] == (len(BIG), len(BIG)), seen[-1]
    # 分块读 → 回调**不止一次**（一次性 read 只有 1 次，那就是「没有进度」）
    assert len(seen) >= 3, len(seen)
    assert rep["sizeBytes"] == len(BIG)
    assert rep["sha256"] == H.sha256_hex(BIG)


def test_download_without_content_length_still_reports_bytes():
    """服务端没给 Content-Length → total 为 None，但**已下字节数照样报**。"""
    tmp = tempfile.mkdtemp()
    seen = []
    _prog_client(BIG, headers=False).download_release(
        "r-p00", os.path.join(tmp, "a.zip"),
        on_progress=lambda d, t: seen.append((d, t)))
    assert all(t is None for _, t in seen), seen[:2]
    assert seen[-1][0] == len(BIG), seen[-1]


def test_progress_callback_error_does_not_break_download():
    """进度回调抛异常**不能**把下载搞崩（上报失败不该影响正确性）。"""
    tmp = tempfile.mkdtemp()
    dest = os.path.join(tmp, "a.zip")

    def boom(d, t):
        raise RuntimeError("回调炸了")

    rep = _prog_client(BIG).download_release("r-p00", dest, on_progress=boom)
    assert rep["sizeBytes"] == len(BIG)
    with open(dest, "rb") as f:
        assert f.read() == BIG


def test_cancel_stops_download_and_leaves_nothing():
    """★ 取消：抛 HubCancelledError，且**一个文件都不留**（连 .part 都不能剩）。"""
    tmp = tempfile.mkdtemp()
    dest = os.path.join(tmp, "a.zip")
    seen = []
    n = {"v": 0}

    def should_cancel():
        n["v"] += 1
        return n["v"] >= 2          # 读完第一块之后再取消

    try:
        _prog_client(BIG).download_release(
            "r-p00", dest, on_progress=lambda d, t: seen.append(d),
            cancel=should_cancel)
        raise AssertionError("取消没有生效")
    except H.HubCancelledError:
        pass
    assert seen and seen[-1] < len(BIG), ("取消前不该读完整包", seen)
    assert not os.path.exists(dest), "取消后不该有目标文件"
    assert not os.path.exists(dest + ".part"), "取消后不该留 .part"


def test_cancel_error_is_in_the_hub_family():
    """取消属于 HubError 家族 —— 上层按类型化错误处理，不会被当成崩溃。"""
    assert issubclass(H.HubCancelledError, H.HubError)
    assert not issubclass(H.HubCancelledError, H.HubOfflineError)


def test_cancel_before_first_chunk_reads_nothing():
    """一上来就取消 → 一块都不读、不建文件（取消要「立刻」生效）。"""
    tmp = tempfile.mkdtemp()
    dest = os.path.join(tmp, "a.zip")
    try:
        _prog_client(BIG).download_release("r-p00", dest, cancel=lambda: True)
        raise AssertionError("取消没有生效")
    except H.HubCancelledError:
        pass
    assert not os.path.exists(dest)
    assert not os.path.exists(dest + ".part")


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
