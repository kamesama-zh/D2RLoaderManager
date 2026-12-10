# -*- coding: utf-8 -*-
"""remote_fetch（T6 下载层）测试 —— **全程打桩，不联网**。

## 为什么这些断言必须存在

下载层错了，玩家拿到的是「看起来下完了」的坏包，而坏包在解压/对齐阶段才炸：

1. **206 续写把起点算错** → 拼出来的文件长度对、内容错，sha256 只能事后发现；
2. **200 无视 Range 时仍 append** → 文件头部重复，解压报「压缩包已损坏」；
3. **416 时不看本地 `.part` 是否已完整** → 已经下完的 600 MB 白删重下；
4. **校验不过仍改名** → 半截包以最终名就位，后续对齐把它当成「已就位」；
5. **中断就把 `.part` 删了** → 断一次从头再来，0.6 GB 的包在弱网下永远装不完；
6. **身份不符还硬续** → 拿上一个版本的字节前缀去拼新文件。

## 断言分组

- URL：资产端点形状、外部输入（owner/repo/asset id）白名单
- 全新下载：落盘 + 改名 + 不留 `.part`/meta + 进度单调
- 三分支：206 追加 / 200 截断重写 / 416 提升或重下
- 中断与取消：同一次调用内续传、跨调用续传、重试用尽仍保留 `.part`
- 完整性：sha256 不符丢弃、大小不符早退、已有成品零网络跳过
- 计划：pack.json 校验（路径穿越 / 坏 sha / 未知版本）
- release API：取 asset id、坏 JSON、404、限流提示、按计划批量下载
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error

from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_fetch as rf  # noqa: E402

BODY = bytes(bytearray(range(256))) * 8          # 2048 字节，内容可预测
SHA = __import__("hashlib").sha256(BODY).hexdigest()


# --------------------------------------------------------------------------
# 桩：假响应 / 假服务器（GitHub 资产端点）
# --------------------------------------------------------------------------
class _Headers(dict):
    """大小写不敏感的 header 字典（真实 HTTPResponse 就是这样）。"""

    def __init__(self, items=()):
        dict.__init__(self)
        for k, v in dict(items).items():
            self[str(k).lower()] = v

    def get(self, key, default=None):
        return dict.get(self, str(key).lower(), default)


class _Resp(object):
    """假 HTTPResponse：`.status` / `.headers` / `.read(n)` / `.close()`。"""

    def __init__(self, body, status=200, headers=None, fail_after=None):
        self._body = body
        self.status = status
        self.code = status
        self.headers = _Headers(headers or {})
        self._pos = 0
        self._fail_after = fail_after
        self.closed = False

    def read(self, n=-1):
        if self._fail_after is not None and self._pos >= self._fail_after:
            raise ConnectionResetError("连接被重置（桩）")
        if n is None or n < 0:
            n = len(self._body) - self._pos
        if self._fail_after is not None:
            n = min(n, max(0, self._fail_after - self._pos))
        out = self._body[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def close(self):
        self.closed = True


def _hdr(req, name):
    for k, v in (req.headers or {}).items():
        if k.lower() == name.lower():
            return v
    return None


class _Server(object):
    """模拟资产端点：支持 Range（206）/ 无视 Range（200）/ 416 / 中断 / 指定 HTTP 错误。"""

    def __init__(self, body=BODY, *, ignore_range=False, fail_after=None,
                 fail_times=0, http_error=None, advertised=None):
        self.body = body
        self.ignore_range = ignore_range
        self.fail_after = fail_after
        self.fail_times = fail_times
        self.http_error = http_error
        self.advertised = advertised
        self.calls = []

    def __call__(self, req, timeout=None):
        self.calls.append(req)
        if self.http_error:
            code, headers = self.http_error
            raise urllib.error.HTTPError(req.full_url, code, "stub", _Headers(headers), None)

        fail = self.fail_times > 0
        if fail:
            self.fail_times -= 1
        fail_after = self.fail_after if fail else None

        rng = _hdr(req, "Range")
        if rng and not self.ignore_range:
            start = int(str(rng).split("=")[1].split("-")[0])
            if start >= len(self.body):
                raise urllib.error.HTTPError(
                    req.full_url, 416, "Range Not Satisfiable",
                    _Headers({"Content-Range": "bytes */%d" % len(self.body)}), None)
            rest = self.body[start:]
            return _Resp(rest, status=206, fail_after=fail_after, headers={
                "Content-Length": str(len(rest)),
                "Content-Range": "bytes %d-%d/%d" % (start, len(self.body) - 1,
                                                     len(self.body)),
            })
        return _Resp(self.body, status=200, fail_after=fail_after, headers={
            "Content-Length": str(self.advertised if self.advertised is not None
                                  else len(self.body)),
        })


def _never(req, timeout=None):
    raise AssertionError("不该发起网络请求")


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class _Fixture(object):
    """临时下载目录 + 便捷构造（`.part`、meta、fetcher）。"""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="fetch-")
        self.dest = os.path.join(self.dir, "pack-modpack-1.0.0.zip")
        self.paths = rf.part_paths(self.dest)

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def fetcher(self, server, **kw):
        kw.setdefault("backoff", 0.0)
        kw.setdefault("sleep", lambda s: None)
        kw.setdefault("chunk_size", 64)
        return rf.Fetcher(urlopen=server, **kw)

    def put_part(self, data, *, asset_id=7, sha=None, total=None):
        """预置半成品 + 续传元数据（模拟「上次下到一半进程被杀」）。"""
        _write(self.paths["part"], data)
        _write(self.paths["meta"], json.dumps({
            "formatVersion": 1,
            "assetId": asset_id,
            "url": "https://api.github.com/repos/o/r/releases/assets/%d" % asset_id,
            "expectedSha256": SHA if sha is None else sha,
            "expectedBytes": len(BODY) if total is None else total,
            "bytesOnDisk": len(data),
        }).encode("utf-8"))

    def assert_no_temp_files(self, case):
        case.assertFalse(os.path.exists(self.paths["part"]), "不应残留 .part")
        case.assertFalse(os.path.exists(self.paths["meta"]), "不应残留 .partmeta.json")


# --------------------------------------------------------------------------
# URL 与外部输入白名单
# --------------------------------------------------------------------------
class UrlTest(unittest.TestCase):
    def test_asset_url_uses_api_endpoint(self):
        url = rf.Fetcher().asset_url("Owner", "Repo", 42)
        self.assertEqual(url, "https://api.github.com/repos/Owner/Repo/releases/assets/42")
        self.assertNotIn("github.com/Owner/Repo/releases/download", url,
                         "browser_download_url 在本机 000，不能出现在下载路径里")

    def test_asset_id_must_be_positive_int(self):
        f = rf.Fetcher()
        for bad in ("abc", "0", -1, "", None, "12/../../x"):
            with self.assertRaises(rf.FetchError):
                f.asset_url("o", "r", bad)

    def test_owner_repo_reject_traversal(self):
        f = rf.Fetcher()
        for bad in ("../x", "a b", "", "o?x=1", "o/../p"):
            with self.assertRaises(rf.FetchError):
                f.asset_url(bad, "r", 1)

    def test_release_url_by_tag_and_latest(self):
        f = rf.Fetcher()
        self.assertTrue(f.release_url("o", "r", "v1.0.0").endswith("/releases/tags/v1.0.0"))
        self.assertTrue(f.release_url("o", "r").endswith("/releases/latest"))


# --------------------------------------------------------------------------
# 全新下载
# --------------------------------------------------------------------------
class FreshDownloadTest(unittest.TestCase):
    def setUp(self):
        self.fx = _Fixture()

    def tearDown(self):
        self.fx.cleanup()

    def test_downloads_and_promotes(self):
        srv = _Server()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                         expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["status"], "downloaded")
        self.assertEqual(r["attempts"], 1)
        self.assertEqual(r["resumedFrom"], 0)
        self.assertEqual(r["sha256"], SHA)
        self.assertEqual(_read(self.fx.dest), BODY)
        self.assertEqual(len(srv.calls), 1)
        self.fx.assert_no_temp_files(self)

    def test_sends_octet_stream_and_no_range_on_fresh(self):
        srv = _Server()
        self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest, expect_sha256=SHA)
        req = srv.calls[0]
        self.assertEqual(_hdr(req, "Accept"), "application/octet-stream")
        self.assertIsNone(_hdr(req, "Range"), "全新下载不该带 Range")

    def test_token_becomes_bearer(self):
        srv = _Server()
        self.fx.fetcher(srv, token="t0ken").download("o", "r", 7, self.fx.dest,
                                                     expect_sha256=SHA)
        self.assertEqual(_hdr(srv.calls[0], "Authorization"), "Bearer t0ken")

    def test_progress_is_monotonic_and_ends_at_total(self):
        seen = []
        self.fx.fetcher(_Server()).download(
            "o", "r", 7, self.fx.dest, expect_sha256=SHA, expect_bytes=len(BODY),
            on_progress=lambda done, total: seen.append((done, total)))
        self.assertTrue(seen)
        done = [d for d, _ in seen]
        self.assertEqual(done, sorted(done), "进度必须单调")
        self.assertEqual(done[-1], len(BODY))
        self.assertEqual(seen[-1][1], len(BODY), "总长应可报")


# --------------------------------------------------------------------------
# 三分支：206 续写 / 200 重下 / 416
# --------------------------------------------------------------------------
class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.fx = _Fixture()

    def tearDown(self):
        self.fx.cleanup()

    def test_206_appends_from_offset(self):
        self.fx.put_part(BODY[:512])
        srv = _Server()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["status"], "resumed")
        self.assertEqual(r["resumedFrom"], 512)
        self.assertEqual(_hdr(srv.calls[0], "Range"), "bytes=512-")
        self.assertEqual(_read(self.fx.dest), BODY, "续写结果必须是完整文件")
        self.fx.assert_no_temp_files(self)

    def test_200_ignoring_range_restarts_without_duplication(self):
        self.fx.put_part(BODY[:512])
        srv = _Server(ignore_range=True)          # 服务端无视 Range → 200 + 全量
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["status"], "restarted")
        self.assertTrue(r["restarted"])
        self.assertEqual(_read(self.fx.dest), BODY,
                         "200 时必须截断重写，否则前缀会重复")
        self.fx.assert_no_temp_files(self)

    def test_206_with_wrong_start_restarts(self):
        self.fx.put_part(BODY[:512])
        srv = _Server()
        srv.body = BODY

        real = srv.__call__

        def shifting(req, timeout=None):
            # 第一次故意给出错误的起点（模拟中间代理改写 Range）
            if not getattr(shifting, "done", False):
                shifting.done = True
                srv.calls.append(req)
                rest = BODY[0:]
                return _Resp(rest, status=206, headers={
                    "Content-Length": str(len(rest)),
                    "Content-Range": "bytes 0-%d/%d" % (len(BODY) - 1, len(BODY)),
                })
            return real(req, timeout)

        shifting.done = False
        r = self.fx.fetcher(shifting).download("o", "r", 7, self.fx.dest,
                                              expect_sha256=SHA,
                                              expect_bytes=len(BODY))
        self.assertEqual(r["attempts"], 2, "起点不符应清 .part 后重下一次")
        self.assertEqual(_read(self.fx.dest), BODY)
        self.fx.assert_no_temp_files(self)

    def test_416_promotes_complete_part(self):
        self.fx.put_part(BODY)                    # 已下完但没改名（进程在改名前后被杀）
        srv = _Server()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["status"], "promoted")
        self.assertEqual(_read(self.fx.dest), BODY)
        self.fx.assert_no_temp_files(self)
        self.assertEqual(len(srv.calls), 1, "416 走提升路径，不应再有第二次请求")

    def test_416_incomplete_part_clears_meta_and_restarts(self):
        self.fx.put_part(BODY[:300])

        class _Bad416(_Server):
            def __call__(self, req, timeout=None):
                if _hdr(req, "Range"):
                    self.calls.append(req)
                    raise urllib.error.HTTPError(
                        req.full_url, 416, "stub",
                        _Headers({"Content-Range": "bytes */%d" % len(BODY)}), None)
                return _Server.__call__(self, req, timeout)

        srv = _Bad416()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["attempts"], 2)
        self.assertEqual(_read(self.fx.dest), BODY)
        self.assertIsNone(_hdr(srv.calls[-1], "Range"), "清 meta 后应从 0 重下")
        self.fx.assert_no_temp_files(self)

    def test_416_full_size_wrong_hash_restarts(self):
        wrong = bytes(bytearray([9])) * len(BODY)
        self.fx.put_part(wrong)                   # 长度对、内容错
        srv = _Server()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(_read(self.fx.dest), BODY)
        self.fx.assert_no_temp_files(self)


# --------------------------------------------------------------------------
# 中断与取消
# --------------------------------------------------------------------------
class InterruptTest(unittest.TestCase):
    def setUp(self):
        self.fx = _Fixture()

    def tearDown(self):
        self.fx.cleanup()

    def test_interrupt_then_resume_in_same_call(self):
        srv = _Server(fail_after=200, fail_times=1)   # 第一次下到 200 字节断网
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["attempts"], 2)
        self.assertEqual(r["resumedFrom"], 200, "第二次必须从断点续，而不是从 0")
        self.assertEqual(_read(self.fx.dest), BODY)
        self.assertEqual(_hdr(srv.calls[1], "Range"), "bytes=200-")
        self.fx.assert_no_temp_files(self)

    def test_interrupt_exhausts_retries_keeps_part(self):
        # fail_after 是**每个响应**的断点：第一次下到 200 断、续传再下 200 又断，
        # 所以两次尝试后文件里是 400 字节。断言不写死 400，只钉「报给上层的字节数
        # == 磁盘上 .part 的实际长度」——那才是续传能接着用的充要条件。
        srv = _Server(fail_after=200, fail_times=99)
        with self.assertRaises(rf.FetchInterrupted) as ctx:
            self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY),
                                          max_attempts=2)
        on_disk = os.path.getsize(self.fx.paths["part"])
        self.assertGreaterEqual(on_disk, 200, "第一次尝试的 200 字节必须留下")
        self.assertEqual(ctx.exception.bytes_kept, on_disk,
                         "已下字节必须等于磁盘上的 .part 长度，否则续传起点会错")
        self.assertTrue(os.path.exists(self.fx.paths["meta"]),
                        "meta 必须保留，否则下次无法确认这份 .part 是谁的")
        self.assertFalse(os.path.exists(self.fx.dest), "不应产出最终文件")

    def test_new_call_resumes_after_interrupt(self):
        srv = _Server(fail_after=200, fail_times=99)
        with self.assertRaises(rf.FetchInterrupted):
            self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY),
                                          max_attempts=1)
        srv2 = _Server()
        r = self.fx.fetcher(srv2).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertEqual(r["status"], "resumed")
        self.assertEqual(r["resumedFrom"], 200)
        self.assertEqual(_read(self.fx.dest), BODY)
        self.fx.assert_no_temp_files(self)

    def test_cancel_keeps_part(self):
        state = {"n": 0}

        def cancel():
            state["n"] += 1
            return state["n"] > 3

        with self.assertRaises(rf.FetchCancelled):
            self.fx.fetcher(_Server()).download(
                "o", "r", 7, self.fx.dest, expect_sha256=SHA,
                expect_bytes=len(BODY), cancel=cancel)
        self.assertGreater(os.path.getsize(self.fx.paths["part"]), 0,
                           "取消要保留已下字节，否则弱网永远装不完")
        self.assertTrue(os.path.exists(self.fx.paths["meta"]))
        self.assertFalse(os.path.exists(self.fx.dest))


# --------------------------------------------------------------------------
# 完整性：sha256 / 大小 / 已有成品
# --------------------------------------------------------------------------
class IntegrityTest(unittest.TestCase):
    def setUp(self):
        self.fx = _Fixture()

    def tearDown(self):
        self.fx.cleanup()

    def test_hash_mismatch_discards(self):
        bad = "0" * 64
        with self.assertRaises(rf.FetchHashMismatchError):
            self.fx.fetcher(_Server()).download("o", "r", 7, self.fx.dest,
                                                expect_sha256=bad)
        self.assertFalse(os.path.exists(self.fx.dest), "校验不过绝不能落成最终名")
        self.fx.assert_no_temp_files(self)

    def test_size_mismatch_aborts_before_writing(self):
        with self.assertRaises(rf.FetchSizeMismatchError):
            self.fx.fetcher(_Server()).download("o", "r", 7, self.fx.dest,
                                                expect_sha256=SHA,
                                                expect_bytes=len(BODY) + 10)
        self.assertFalse(os.path.exists(self.fx.paths["part"]),
                         "大小对不上应在写字节之前就失败")
        self.assertFalse(os.path.exists(self.fx.dest))

    def test_existing_good_final_skips_network(self):
        _write(self.fx.dest, BODY)
        r = self.fx.fetcher(_never).download("o", "r", 7, self.fx.dest,
                                             expect_sha256=SHA,
                                             expect_bytes=len(BODY))
        self.assertEqual(r["status"], "skipped")
        self.assertEqual(r["attempts"], 0)
        self.assertEqual(r["sha256"], SHA)

    def test_existing_bad_final_is_replaced(self):
        _write(self.fx.dest, bytes(bytearray([7])) * len(BODY))
        srv = _Server()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertTrue(r["replaced"], "旧成品内容不可信，必须记下来重下过")
        self.assertEqual(_read(self.fx.dest), BODY)
        self.assertEqual(len(srv.calls), 1, "内容不对的旧成品不应被当成续传前身")

    def test_missing_meta_discards_part(self):
        _write(self.fx.paths["part"], BODY[:512])   # 有 .part 但身份无从确认
        srv = _Server()
        r = self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                          expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertIsNone(_hdr(srv.calls[0], "Range"), "无 meta 不能续传，只能从 0")
        self.assertEqual(_read(self.fx.dest), BODY)

    def test_meta_for_other_asset_discards_part(self):
        self.fx.put_part(BODY[:512], asset_id=99)
        srv = _Server()
        self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                      expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertIsNone(_hdr(srv.calls[0], "Range"), "meta 属于别的 asset，不能续传")

    def test_meta_with_other_sha_discards_part(self):
        self.fx.put_part(BODY[:512], sha="1" * 64)
        srv = _Server()
        self.fx.fetcher(srv).download("o", "r", 7, self.fx.dest,
                                      expect_sha256=SHA, expect_bytes=len(BODY))
        self.assertIsNone(_hdr(srv.calls[0], "Range"), "期望 sha 变了，不能续传")

    def test_unreadable_final_is_not_deleted(self):
        # 「读不出来」被判成「内容不对」就会把一个可能完好的 600 MB 包白白删掉
        _write(self.fx.dest, BODY)
        with mock.patch.object(rf.fsutil, "sha256_file", return_value=None):
            with self.assertRaises(rf.FetchError):
                self.fx.fetcher(_never).download("o", "r", 7, self.fx.dest,
                                                 expect_sha256=SHA)
        self.assertTrue(os.path.exists(self.fx.dest), "读失败不能毁掉已有成品")

    def test_unreadable_part_keeps_scene(self):
        self.fx.put_part(BODY)
        # .part 已完整 → 服务端回 416 → 走提升路径，此处 hash 读不出来
        with mock.patch.object(rf.fsutil, "sha256_file", return_value=None):
            with self.assertRaises(rf.FetchError):
                self.fx.fetcher(_Server()).download("o", "r", 7, self.fx.dest,
                                                    expect_sha256=SHA,
                                                    expect_bytes=len(BODY))
        self.assertTrue(os.path.exists(self.fx.paths["part"]), "读失败不能删 .part")
        self.assertFalse(os.path.exists(self.fx.dest), "读失败不能当成校验通过改名")


# --------------------------------------------------------------------------
# pack.json → 计划
# --------------------------------------------------------------------------
class PlanTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="plan-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _pack(self, parts):
        return {"formatVersion": 1, "purpose": "modpack", "parts": parts}

    def test_plan_reads_parts_and_marks_done_by_size(self):
        _write(os.path.join(self.dir, "part-1.zip"), b"x" * 10)
        pack = self._pack([
            {"index": 2, "file": "part-2.zip", "bytes": 20, "sha256": "b" * 64},
            {"index": 1, "file": "part-1.zip", "bytes": 10, "sha256": "a" * 64},
        ])
        plan = rf.plan_parts(pack, self.dir)
        self.assertEqual([p["file"] for p in plan["parts"]],
                         ["part-1.zip", "part-2.zip"], "应按 index 排序")
        self.assertTrue(plan["parts"][0]["done"])
        self.assertFalse(plan["parts"][1]["done"])
        self.assertEqual(plan["totalBytes"], 30)
        self.assertEqual(plan["pendingBytes"], 20)

    def test_plan_rejects_traversal_name(self):
        for bad in ("../evil.zip", "a/b.zip", "..", ""):
            with self.assertRaises(rf.FetchError):
                rf.plan_parts(self._pack([
                    {"file": bad, "bytes": 1, "sha256": "a" * 64}]), self.dir)

    def test_plan_rejects_bad_sha(self):
        for bad in ("", "abc", "z" * 64, None):
            with self.assertRaises(rf.FetchError):
                rf.plan_parts(self._pack([
                    {"file": "a.zip", "bytes": 1, "sha256": bad}]), self.dir)

    def test_plan_rejects_unknown_format(self):
        with self.assertRaises(rf.FetchError):
            rf.plan_parts({"formatVersion": 99, "parts": [
                {"file": "a.zip", "bytes": 1, "sha256": "a" * 64}]}, self.dir)

    def test_plan_rejects_empty_parts(self):
        with self.assertRaises(rf.FetchError):
            rf.plan_parts({"formatVersion": 1, "parts": []}, self.dir)


# --------------------------------------------------------------------------
# release API：取 asset id
# --------------------------------------------------------------------------
class ReleaseApiTest(unittest.TestCase):
    def _srv_json(self, doc, status=200, headers=None):
        body = json.dumps(doc).encode("utf-8") if not isinstance(doc, bytes) else doc
        hdrs = {"Content-Length": str(len(body))}
        hdrs.update(headers or {})

        def opener(req, timeout=None):
            opener.calls.append(req)
            return _Resp(body, status=status, headers=hdrs)

        opener.calls = []
        return opener

    def test_lists_asset_ids_by_name(self):
        opener = self._srv_json({"tag_name": "v1.0.0", "assets": [
            {"id": 11, "name": "pack-modpack-1.0.0.zip", "size": 100,
             "content_type": "application/zip", "state": "uploaded"},
            {"id": 12, "name": "manifest.json", "size": 10},
        ]})
        got = rf.Fetcher(urlopen=opener).list_release_assets("o", "r", "v1.0.0")
        self.assertEqual(got["count"], 2)
        self.assertEqual(got["byName"]["pack-modpack-1.0.0.zip".casefold()]["id"], 11)
        self.assertIn("/releases/tags/v1.0.0", opener.calls[0].full_url)

    def test_bad_json_raises_server_error(self):
        opener = self._srv_json(b"<html>blocked</html>")
        with self.assertRaises(rf.FetchServerError):
            rf.Fetcher(urlopen=opener).list_release_assets("o", "r", "v1")

    def test_bad_asset_id_type_raises_server_error(self):
        # 带假 id 去下载 = 下错文件；宁可整条拒绝
        opener = self._srv_json({"assets": [{"id": "not-a-number", "name": "a.zip"}]})
        with self.assertRaises(rf.FetchServerError):
            rf.Fetcher(urlopen=opener).list_release_assets("o", "r", "v1")

    def test_404_maps_to_not_found(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", None, None)
        with self.assertRaises(rf.FetchNotFoundError):
            rf.Fetcher(urlopen=opener).list_release_assets("o", "r", "nope")

    def test_403_rate_limit_mention_in_message(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url, 403, "Forbidden",
                _Headers({"X-RateLimit-Remaining": "0"}), None)
        with self.assertRaises(rf.FetchForbiddenError) as ctx:
            rf.Fetcher(urlopen=opener).list_release_assets("o", "r", "v1")
        self.assertIn("配额", str(ctx.exception))

    def test_offline_maps_to_offline_error(self):
        def opener(req, timeout=None):
            raise urllib.error.URLError("连接被重置")
        with self.assertRaises(rf.FetchOfflineError):
            rf.Fetcher(urlopen=opener).list_release_assets("o", "r", "v1")


# --------------------------------------------------------------------------
# 按计划批量下载
# --------------------------------------------------------------------------
class DownloadPlanTest(unittest.TestCase):
    def setUp(self):
        self.fx = _Fixture()

    def tearDown(self):
        self.fx.cleanup()

    def test_plan_download_skips_done_and_fetches_missing(self):
        done_file = os.path.join(self.fx.dir, "part-1.zip")
        _write(done_file, b"x" * 10)
        pack = {"formatVersion": 1, "parts": [
            {"index": 1, "file": "part-1.zip", "bytes": 10,
             "sha256": __import__("hashlib").sha256(b"x" * 10).hexdigest()},
            {"index": 2, "file": "part-2.zip", "bytes": len(BODY), "sha256": SHA},
        ]}
        plan = rf.plan_parts(pack, self.fx.dir)
        srv = _Server(BODY)
        assets = {"byName": {"part-2.zip": {"id": 77, "name": "part-2.zip"}}}
        res = self.fx.fetcher(srv).download_plan(plan, assets, owner="o", repo="r")
        self.assertEqual(res["results"][0]["status"], "skipped")
        self.assertEqual(res["results"][1]["status"], "downloaded")
        self.assertEqual(res["results"][1]["assetId"], 77)
        self.assertEqual(len(srv.calls), 1, "已完成的包不应再发请求")
        self.assertEqual(_read(os.path.join(self.fx.dir, "part-2.zip")), BODY)

    def test_plan_download_missing_asset_raises(self):
        pack = {"formatVersion": 1, "parts": [
            {"index": 1, "file": "part-9.zip", "bytes": 1, "sha256": "a" * 64}]}
        plan = rf.plan_parts(pack, self.fx.dir)
        with self.assertRaises(rf.FetchNotFoundError):
            self.fx.fetcher(_never).download_plan(plan, {"byName": {}},
                                                 owner="o", repo="r")


def main():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.stdout.flush()
    total = result.testsRun
    bad = len(result.failures) + len(result.errors)
    print("\n" + "=" * 66)
    print("共 %d 项：通过 %d，失败 %d" % (total, total - bad, bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
