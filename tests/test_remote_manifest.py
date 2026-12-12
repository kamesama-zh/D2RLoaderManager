# -*- coding: utf-8 -*-
"""remote_manifest（改版清单生成）测试。

## 为什么这些断言必须存在

这份清单是 T2（打包）、T5（对齐）、T6（下载）三处的共同输入。它错了，
后果不是"清单不好看"，而是玩家磁盘被改坏：

1. **路径大小写不归一** → 同一个文件被判成「删一条 + 加一条」，对齐时反复覆盖，
   清单体积翻倍；Windows 上跑得通，换到别的系统就找不到文件。
2. **禁用表漏项** → 玩家关掉的插件在对齐时被重新下载补回，改动白做。
   本机 5 个关闭的插件里有 1 个是「直接删除」而非「改名禁用」，
   只认改名就会漏掉它。
3. **缺失项不分类** → 一次性损坏被当成「改版不要」写进声明，永久掩盖安装问题；
   或者反过来，真该删的被当缺失反复重下。
4. **sha256 为空** → 下载端每次都判「需要重下」，玩家看到每次都下载同一批文件。
5. **非原子写** → 中途断电留下半份清单，下次启动解析失败，整个远端功能不可用。

## 断言分组

- 路径：拒绝上跳 / 盘符 / 绝对路径 / 空段；大小写与反斜杠归一
- 残留：`*.bak` / `*.tmp` / `- 副本` 不入清单
- 差集：四类互斥且全覆盖
- 禁用表：改名命中、双份标记、彻底删除不误判
- 缺失分类：改名禁用 / 已声明删除 / 待确认三类
- 组装：空 sha256 拒绝、stats 自洽、路径排序稳定
- 落盘：原子写 + 末尾换行 + 可回读
- 真实清单：`release/manifest.json` 存在时做一次全量自洽校验
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_manifest as rm  # noqa: E402


def _base(*paths):
    """构造基线 files 表：路径 -> {path,size,sha256}。size/sha 取可预测的假值。"""
    out = {}
    for i, p in enumerate(paths):
        rel = rm.validate_rel(p)
        out[rm.norm_key(rel)] = {
            "path": rel, "size": 100 + i, "sha256": "a" * 63 + str(i % 10), "pack": "",
        }
    return out


def _disk(*paths):
    """构造磁盘 files 表（与基线同构，size 默认取同一个值以便判 same）。"""
    out = {}
    for i, p in enumerate(paths):
        rel = rm.validate_rel(p)
        out[rm.norm_key(rel)] = {
            "path": rel, "size": 100 + i, "sha256": "a" * 63 + str(i % 10),
        }
    return out


def _official(files_map=None):
    """把 `_base()` 的结果包成一份官方清单文档。"""
    return {
        "formatVersion": 1, "esrVersion": "3.3.04", "createdUtc": "",
        "files": dict(files_map or {}), "configs": [], "launcher": {}, "notes": [],
    }


class PathValidationTest(unittest.TestCase):
    """路径校验：清单里的 path 会被直接拼到玩家磁盘上，任何上跳都必须拦住。"""

    def test_rejects_parent_escape(self):
        for bad in ("../x.txt", "a/../../x", "a/../b"):
            with self.assertRaises(rm.ManifestPathError):
                rm.validate_rel(bad)

    def test_rejects_absolute(self):
        for bad in ("/etc/passwd", "\\\\server\\share\\x"):
            with self.assertRaises(rm.ManifestPathError):
                rm.validate_rel(bad)

    def test_rejects_drive(self):
        for bad in ("C:/Windows/x.dll", "d:\\x"):
            with self.assertRaises(rm.ManifestPathError):
                rm.validate_rel(bad)

    def test_rejects_empty(self):
        for bad in ("", "   ", "a//b", "/a/b/"):
            with self.assertRaises(rm.ManifestPathError):
                rm.validate_rel(bad)

    def test_accepts_normal_and_unifies_backslash(self):
        self.assertEqual(rm.validate_rel("mods\\X\\a.txt"), "mods/X/a.txt")
        self.assertEqual(rm.validate_rel("  mods/X/a.txt  "), "mods/X/a.txt")


class NormKeyTest(unittest.TestCase):
    """比较键：Windows 大小写不敏感，官方与磁盘写法不一致时必须归一。"""

    def test_casefold_equivalence(self):
        self.assertEqual(rm.norm_key("D2RCore.dll"), rm.norm_key("d2rcore.DLL"))

    def test_backslash_equivalence(self):
        self.assertEqual(rm.norm_key("mods\\X\\a"), rm.norm_key("mods/X/a"))

    def test_distinct_paths_differ(self):
        self.assertNotEqual(rm.norm_key("mods/X/a.dll"), rm.norm_key("mods/X/a"))

    def test_trailing_slash_ignored(self):
        self.assertEqual(rm.norm_key("mods/X/"), rm.norm_key("mods/X"))


class ResidueTest(unittest.TestCase):
    """历史备份与手工副本不进清单：它们不是「改版应有的文件」。"""

    def test_known_residue_forms(self):
        cases = [
            "mods/X/a.dll.bak",
            "mods/X/a.dll.bak-20261007-041357",
            "mods/X/a.tmp",
            "mods/X/a.orig",
            "mods/X/a.bak-20260101",
            "mods/X/plugin - 副本",
            "mods/X/plugin - 副本 (2)",
            "mods/X/存档- 副本.d2s",
        ]
        for p in cases:
            self.assertTrue(rm.is_residue(p), p)

    def test_normal_files_not_residue(self):
        for p in ("mods/X/a.dll", "mods/X/modinfo.json", "mods/X/LootFilters/sources.json"):
            self.assertFalse(rm.is_residue(p), p)

    def test_residue_dir_is_residue_name(self):
        # 目录名同样按文件名判：`xxx - 副本/` 整枝跳过
        self.assertTrue(rm.is_residue("mods/X/plugins - 副本/a.dll"))


class DiffTest(unittest.TestCase):
    """四类差集必须互斥且全覆盖（每一条只落一个桶）。"""

    def test_four_buckets(self):
        base = _base("a.txt", "b.txt", "c.txt")
        # a 完全一致；b 大小变了；c 不在磁盘（被删）；d 是新增
        disk = _disk("a.txt", "b.txt", "d.txt")
        disk[rm.norm_key("b.txt")]["size"] = 999
        got = rm.diff(base, disk)
        self.assertEqual(list(got["same"]), [rm.norm_key("a.txt")])
        self.assertEqual(list(got["changed"]), [rm.norm_key("b.txt")])
        self.assertEqual(list(got["removed"]), [rm.norm_key("c.txt")])
        self.assertEqual(list(got["added"]), [rm.norm_key("d.txt")])

    def test_total_covers_union(self):
        base = _base("a", "b", "c")
        disk = _disk("a", "c", "d", "e")
        got = rm.diff(base, disk)
        n = sum(len(v) for v in got.values())
        self.assertEqual(n, len(set(base) | set(disk)))

    def test_same_size_diff_hash_is_changed(self):
        base = _base("a")
        disk = _disk("a")
        disk[rm.norm_key("a")]["sha256"] = "f" * 64
        self.assertIn(rm.norm_key("a"), rm.diff(base, disk)["changed"])

    def test_missing_hash_does_not_mark_changed(self):
        # 只算 size 的预演模式：hash 为空时不能判「内容不同」，否则全量误报
        base = _base("a")
        disk = _disk("a")
        disk[rm.norm_key("a")]["sha256"] = ""
        self.assertIn(rm.norm_key("a"), rm.diff(base, disk)["same"])


class DisabledTest(unittest.TestCase):
    """禁用表：只认「改名」这一种形态；彻底删除必须留给 deleted 声明。"""

    def test_renamed_is_disabled(self):
        base = _base("p/x.dll")
        disk = _disk("p/x")
        got = rm.detect_disabled(base, disk)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["dll"], "p/x.dll")
        self.assertEqual(got[0]["path"], "p/x")
        self.assertFalse(got[0]["bothPresent"])
        self.assertEqual(got[0]["mode"], "renamed")

    def test_both_present_is_flagged(self):
        base = _base("p/x.dll")
        disk = _disk("p/x", "p/x.dll")
        got = rm.detect_disabled(base, disk)
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["bothPresent"])

    def test_fully_deleted_is_not_disabled(self):
        # 既无 .dll 也无去扩展名文件：无法与「玩家误删」区分，不能自动判禁用
        base = _base("p/x.dll")
        disk = _disk("other.txt")
        self.assertEqual(rm.detect_disabled(base, disk), [])

    def test_non_dll_is_ignored(self):
        base = _base("p/x.toml")
        disk = _disk("p/x")
        self.assertEqual(rm.detect_disabled(base, disk), [])

    def test_case_insensitive_match(self):
        base = _base("p/AutoGoldPickup.dll")
        disk = _disk("p/autogoldpickup")
        self.assertEqual(len(rm.detect_disabled(base, disk)), 1)


class ClassifyRemovedTest(unittest.TestCase):
    """缺失分类：把「改名禁用」与「真缺了」分开，避免把损坏固化成改版意图。"""

    def test_three_buckets(self):
        base = _base("p/a.dll", "p/b.dll", "p/c.dll")
        disk = _disk("p/a")  # a 改名禁用；b/c 缺失
        disabled = rm.detect_disabled(base, disk)
        removed = rm.diff(base, disk)["removed"]
        declared = [{"path": "p/b.dll", "reason": "改版不要"}]
        cls = rm.classify_removed(removed, disabled, declared)
        self.assertEqual(list(cls["renamed"]), [rm.norm_key("p/a.dll")])
        self.assertEqual(list(cls["declared"]), [rm.norm_key("p/b.dll")])
        self.assertEqual(list(cls["unexpected"]), [rm.norm_key("p/c.dll")])

    def test_suggest_deleted_lists_unexpected_only(self):
        base = _base("p/a.dll", "p/b.dll")
        disk = _disk("p/a")
        disabled = rm.detect_disabled(base, disk)
        sug = rm.suggest_deleted(rm.diff(base, disk)["removed"], disabled, "待确认")
        self.assertEqual([x["path"] for x in sug], ["p/b.dll"])
        self.assertEqual(sug[0]["reason"], "待确认")


class BuildManifestTest(unittest.TestCase):
    """组装：stats 必须自洽，缺 hash 的清单不能出厂。"""

    def _official(self, *paths):
        return {
            "formatVersion": 1, "esrVersion": "3.3.04", "createdUtc": "",
            "files": _base(*paths), "configs": [], "launcher": {}, "notes": [],
        }

    def test_rejects_missing_sha256(self):
        off = self._official("a", "b")
        disk = _disk("a", "b")
        disk[rm.norm_key("b")]["sha256"] = ""
        d = rm.diff(off["files"], disk)
        with self.assertRaises(rm.ManifestError):
            rm.build_manifest(off, d, mod_name="X", patch_version="1.0.0")

    def test_allow_incomplete_passes(self):
        off = self._official("a")
        disk = _disk("a")
        disk[rm.norm_key("a")]["sha256"] = ""
        d = rm.diff(off["files"], disk)
        doc = rm.build_manifest(off, d, mod_name="X", patch_version="1.0.0",
                                allow_incomplete=True)
        self.assertEqual(len(doc["files"]), 1)

    def test_stats_consistent(self):
        off = self._official("a", "b", "c")
        disk = _disk("a", "d")
        disk[rm.norm_key("d")]["size"] = 42
        d = rm.diff(off["files"], disk)
        doc = rm.build_manifest(off, d, mod_name="X", patch_version="1.0.0")
        st = doc["stats"]
        self.assertEqual(st["base"], 3)
        self.assertEqual(st["total"], len(doc["files"]))
        self.assertEqual(st["total"], st["same"] + st["changed"] + st["added"])
        self.assertEqual(st["same"], 1)      # a
        self.assertEqual(st["removed"], 2)   # b, c
        self.assertEqual(st["added"], 1)     # d

    def test_files_sorted_case_insensitively(self):
        off = self._official()
        disk = _disk("z/b.txt", "A/a.txt", "m/C.txt")
        doc = rm.build_manifest(off, rm.diff(off["files"], disk),
                                mod_name="X", patch_version="1.0.0")
        paths = [f["path"] for f in doc["files"]]
        self.assertEqual(paths, sorted(paths, key=str.casefold))

    def test_deleted_normalized_and_sorted(self):
        off = self._official()
        disk = _disk("a")
        doc = rm.build_manifest(
            off, rm.diff(off["files"], disk), mod_name="X", patch_version="1.0.0",
            deleted=["p/z.dll", {"path": "p/a.dll", "reason": "改版不要"}])
        self.assertEqual([d["path"] for d in doc["deleted"]], ["p/a.dll", "p/z.dll"])
        self.assertEqual(doc["deleted"][0]["reason"], "改版不要")

    def test_manifest_format_and_version(self):
        off = self._official("a")
        doc = rm.build_manifest(off, rm.diff(off["files"], _disk("a")),
                                mod_name="X", patch_version="9.9.9")
        self.assertEqual(doc["formatVersion"], rm.MANIFEST_FORMAT)
        self.assertEqual(doc["esrVersion"], "3.3.04")
        self.assertEqual(doc["patchVersion"], "9.9.9")
        self.assertEqual(doc["mod"]["name"], "X")


class ManagedRootsTest(unittest.TestCase):
    """扫描范围必须是白名单：全量扫游戏目录会把启动器自己的数据当受管文件。"""

    def test_contains_root_files_and_mod(self):
        roots = rm.managed_roots("Eastern_Sun_Resurrected")
        self.assertIn("D2RCore.dll", roots)
        self.assertIn("D2RLoader.exe", roots)
        self.assertIn("d2rloader.mpq", roots)
        # 2026-12-13：`d2rloader/config/d2rloader.toml` 不再单列 ——
        # 整个 `d2rloader/config` 都进扫描根了（只收 .toml），单列会导致
        # 同一文件被两个根重复命中，扫描器把它记成 scan 错误，
        # 界面就多出一条玩家看不懂的警告。
        self.assertIn("d2rloader/config", roots)
        self.assertNotIn("d2rloader/config/d2rloader.toml", roots,
                         "别单列该文件，否则与 d2rloader/config 重复命中")
        self.assertIn("d2rloader/plugins", roots)
        self.assertIn("mods/Eastern_Sun_Resurrected", roots)

    def test_no_duplicate(self):
        roots = rm.managed_roots("X", extra_roots=["mods/X", "mods/x"])
        keys = [rm.norm_key(r) for r in roots]
        self.assertEqual(len(keys), len(set(keys)))


class WriteManifestTest(unittest.TestCase):
    """落盘：原子写 + 末尾换行。半份清单会让下次启动解析失败。"""

    def test_roundtrip_and_trailing_newline(self):
        doc = {"formatVersion": 2, "files": [{"path": "a", "size": 1, "sha256": "x"}]}
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "sub", "manifest.json")
            rm.write_manifest(doc, dest)
            with open(dest, "rb") as f:
                raw = f.read()
            self.assertTrue(raw.endswith(b"\n"))
            self.assertEqual(json.loads(raw.decode("utf-8")), doc)

    def test_no_temp_file_left(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "m.json")
            rm.write_manifest({"files": []}, dest)
            leftovers = [n for n in os.listdir(td) if n.startswith(".manifest-")]
            self.assertEqual(leftovers, [])


class ScanRootsTest(unittest.TestCase):
    """磁盘扫描：只扫给定子树，残留文件与残留目录都不入表。"""

    def _mk(self, root, rel, content=b"x"):
        p = os.path.join(root, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(content)
        return p

    def test_scan_excludes_residue_and_outside(self):
        with tempfile.TemporaryDirectory() as td:
            self._mk(td, "mods/X/a.txt", b"aaa")
            self._mk(td, "mods/X/a.txt.bak", b"bak")
            self._mk(td, "mods/X/b - 副本/a.txt", b"copy")
            self._mk(td, "outside.txt", b"no")
            res = rm.scan_roots(td, ["mods/X"])
            paths = sorted(v["path"] for v in res["files"].values())
            self.assertEqual(paths, ["mods/X/a.txt"])
            self.assertEqual(res["errors"], [])

    def test_hash_matches_content(self):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            self._mk(td, "mods/X/a.txt", b"hello")
            res = rm.scan_roots(td, ["mods/X"])
            item = list(res["files"].values())[0]
            self.assertEqual(item["sha256"], hashlib.sha256(b"hello").hexdigest())
            self.assertEqual(item["size"], 5)

    def test_missing_root_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            res = rm.scan_roots(td, ["mods/Nope"])
            self.assertEqual(res["scanned"], 0)
            self.assertEqual(res["errors"][0][0], "mods/Nope")


class ExclusionTest(unittest.TestCase):
    """排除规则。

    这些路径一旦进清单，玩家的日志/备份就会被当成受管文件：
    日志每次游戏都会变 → 每次对齐都判 hash 不一致 → 反复重写同一批文件，
    而备份文件被写进清单意味着它会被当成「终态应该存在」而一直被保留下来。
    """

    def test_runtime_logs_excluded(self):
        """插件日志的真实落点：`d2rloader/logs/<plugin-id>.log`（全局与 mod 作用域都在这）。"""
        for p in ("mods/X/d2rloader/logs/a.log",
                  "mods/X/d2rloader/logs/",
                  "d2rloader/logs/a.log",
                  "mods/X/d2rloader/logs/deep/b.log"):
            self.assertTrue(rm.is_excluded(p), p)

    def test_logs_dir_elsewhere_not_excluded(self):
        """`logs` 只是目录名：不在 `d2rloader` 下就不是插件日志，可能是素材或说明。"""
        for p in ("mods/X/logs/a.log",
                  "mods/X/data/logs/readme.txt",
                  "mods/X/d2rloader/plugins/esr-wiki/logs/deep/b.log"):
            self.assertFalse(rm.is_runtime_output(p), p)

    def test_numeric_bak_excluded(self):
        """本机实测形态：`sizes.json.bak165`。`isalpha` 后缀判据抓不到。"""
        self.assertTrue(rm.is_residue("a/sizes.json.bak165"))
        self.assertTrue(rm.is_residue("a/sizes.json.bak167"))

    def test_sprite_old_excluded(self):
        self.assertTrue(rm.is_residue("a/globe.sprite_old"))
        # `.sprite` 是正常素材，不能被 `.sprite_old` 规则误伤
        self.assertFalse(rm.is_residue("a/globe.sprite"))

    def test_build_manifest_drops_excluded(self):
        """`build_manifest` 自己也要拦：调用方传入的差集可能来自旧版扫描。"""
        base = _base("keep.txt", "mods/X/d2rloader/logs/a.log")
        disk = _disk("keep.txt", "mods/X/d2rloader/logs/a.log")
        d = rm.diff(base, disk)
        doc = rm.build_manifest(_official(base), d, mod_name="X", patch_version="1.0.0")
        paths = [f["path"] for f in doc["files"]]
        self.assertEqual(paths, ["keep.txt"])
        self.assertEqual(doc["stats"]["excluded"], 1)


class ConfigPolicyTest(unittest.TestCase):
    """配置写入策略。

    两种失败都很难在事后发现：
    - 覆盖玩家配置 → 玩家调过的参数每次对齐被重置，只会觉得「设置老是丢」；
    - 不校准 `default_mod` → 文件全都到位但游戏进的不是改版。
    """

    def test_if_missing_excludes_root_toml(self):
        paths = ["d2rloader/config/d2rloader.toml",
                 "d2rloader/config/my-plugin.toml",
                 "mods/X/d2rloader/config/a.toml",
                 "mods/X/data/a.txt"]
        got = rm.config_if_missing(paths, "X")
        self.assertNotIn("d2rloader/config/d2rloader.toml", got)
        self.assertIn("d2rloader/config/my-plugin.toml", got)
        self.assertIn("mods/X/d2rloader/config/a.toml", got)
        self.assertNotIn("mods/X/data/a.txt", got)

    def test_ensure_keys_pins_default_mod(self):
        e = rm.ensure_keys("X")
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["path"], "d2rloader/config/d2rloader.toml")
        self.assertEqual((e[0]["table"], e[0]["key"], e[0]["value"]),
                         ("d2rloader", "default_mod", "X"))

    def test_policy_present_in_manifest(self):
        base = _base("mods/X/d2rloader/config/a.toml")
        doc = rm.build_manifest(_official(base), rm.diff(base, _disk(
            "mods/X/d2rloader/config/a.toml")), mod_name="X", patch_version="1.0.0")
        self.assertEqual(doc["configPolicy"]["ifMissing"],
                         ["mods/X/d2rloader/config/a.toml"])
        self.assertEqual(doc["configPolicy"]["ensure"][0]["value"], "X")


class DeltaTest(unittest.TestCase):
    """`delta` 是 T2 增量包与 T5 对齐报告的共同输入，必须与 `files` 自洽。"""

    def test_delta_matches_files(self):
        base = _base("same.txt", "changed.txt", "gone.txt")
        disk = _disk("same.txt", "changed.txt", "new.txt")
        disk[rm.norm_key("changed.txt")]["size"] = 999
        doc = rm.build_manifest(_official(base), rm.diff(base, disk),
                               mod_name="X", patch_version="1.0.0")
        files = {rm.norm_key(f["path"]) for f in doc["files"]}
        self.assertEqual([rm.norm_key(p) for p in doc["delta"]["changed"]],
                         [rm.norm_key("changed.txt")])
        self.assertEqual([rm.norm_key(p) for p in doc["delta"]["added"]],
                         [rm.norm_key("new.txt")])
        for p in doc["delta"]["changed"] + doc["delta"]["added"]:
            self.assertIn(rm.norm_key(p), files, "delta 里的路径必须也在 files 里：%s" % p)

    def test_delta_excludes_runtime_output(self):
        log = "mods/X/d2rloader/logs/a.log"
        base = _base("same.txt")
        disk = _disk("same.txt", log)
        doc = rm.build_manifest(_official(base), rm.diff(base, disk),
                               mod_name="X", patch_version="1.0.0")
        self.assertEqual(doc["delta"]["added"], [])


@unittest.skipUnless(
    os.path.isfile(os.path.join(ROOT, "release", "manifest.json")),
    "release/manifest.json 不存在，跳过真实清单自洽校验")
class RealManifestTest(unittest.TestCase):
    """真实产物自洽校验：任何一条不成立，这份清单就不能用于发布。"""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "release", "manifest.json"),
                  "r", encoding="utf-8") as f:
            cls.doc = json.load(f)
        cls.files = cls.doc["files"]

    def test_format_version(self):
        self.assertEqual(self.doc["formatVersion"], 2)

    def test_no_duplicate_paths(self):
        keys = [rm.norm_key(f["path"]) for f in self.files]
        self.assertEqual(len(keys), len(set(keys)))

    def test_all_paths_valid(self):
        for f in self.files:
            self.assertEqual(rm.validate_rel(f["path"]), f["path"])

    def test_all_sha256_complete(self):
        for f in self.files:
            self.assertEqual(len(f["sha256"]), 64, f["path"])
            int(f["sha256"], 16)

    def test_stats_match_files(self):
        st = self.doc["stats"]
        self.assertEqual(st["total"], len(self.files))
        self.assertEqual(st["total"], st["same"] + st["changed"] + st["added"])

    def test_disabled_files_present_in_files(self):
        """禁用态文件必须出现在 files 里（终态要存在），否则对齐会把它删掉。"""
        file_keys = {rm.norm_key(f["path"]) for f in self.files}
        for d in self.doc["disabled"]:
            self.assertIn(rm.norm_key(d["path"]), file_keys, d["path"])
            self.assertNotIn(rm.norm_key(d["dll"]), file_keys,
                             "禁用的 .dll 不该出现在 files 里：%s" % d["dll"])

    def test_deleted_not_in_files(self):
        file_keys = {rm.norm_key(f["path"]) for f in self.files}
        for d in self.doc["deleted"]:
            self.assertNotIn(rm.norm_key(d["path"]), file_keys,
                             "声明删除的文件不该出现在 files 里：%s" % d["path"])

    def test_roots_are_whitelist(self):
        self.assertNotIn("mods", self.doc["roots"])
        self.assertIn("mods/%s" % self.doc["mod"]["name"], self.doc["roots"])

    def test_no_residue_in_files(self):
        for f in self.files:
            self.assertFalse(rm.is_residue(f["path"]), f["path"])

    def test_no_runtime_output_in_files(self):
        """日志/备份不许进清单；`*.meta`（Unity 缓存元数据）**允许**进。

        2026-12-12 口径更新：`.meta` 是 UnityWebRequest 的 HTTP 缓存元数据
        （ETag + Last-Modified），首次安装要有初值（否则进游戏整批重下），
        所以**随包发**；但运行时 Unity 会自动重写它们，所以**对齐不比对**
        （build_plan 跳过、scan_roots 不收）。原来一刀切「清单不许有
        runtime 产物」，现在只禁**日志与备份**这两类真正会越积越大的。
        """
        for f in self.files:
            self.assertFalse(rm.is_residue(f["path"]) or rm.is_runtime_log(f["path"]),
                             f["path"])
        # `.meta` 若在清单里，必须都是插件缓存元数据（不会被 build_plan 比对）
        for f in self.files:
            if f["path"].endswith(".meta"):
                self.assertTrue(rm.is_runtime_output(f["path"]),
                                "清单里的 .meta 应被识别为运行时产物（对齐跳过）：%s"
                                % f["path"])

    def test_config_policy_self_consistent(self):
        files = {rm.norm_key(f["path"]) for f in self.files}
        policy = self.doc.get("configPolicy") or {}
        for p in policy.get("ifMissing") or []:
            self.assertIn(rm.norm_key(p), files, "ifMissing 指向的文件必须在 files 里：%s" % p)
        ensure = policy.get("ensure") or []
        self.assertEqual(len(ensure), 1)
        self.assertEqual(ensure[0]["key"], "default_mod")
        self.assertEqual(ensure[0]["value"], self.doc["mod"]["name"])
        self.assertIn(rm.norm_key(ensure[0]["path"]), files,
                      "ensure 的配置文件必须随包发，否则首次安装没有初值")

    def test_delta_within_files(self):
        files = {rm.norm_key(f["path"]) for f in self.files}
        delta = self.doc.get("delta") or {}
        for p in (delta.get("changed") or []) + (delta.get("added") or []):
            self.assertIn(rm.norm_key(p), files, "delta 里的路径必须也在 files 里：%s" % p)


class GlobalConfigTest(unittest.TestCase):
    """全局插件配置（`d2rloader/config`）的收录与排除。

    这条是 2026-12-13 补的：`managed_roots()` 之前只列了 `d2rloader/plugins`，
    没列 `d2rloader/config` → 磁盘上 30 多个插件 toml 一条都没进清单，
    玩家缺配置时「补齐官方文件」不会补，配置改动也发不下去。

    但整目录收进来会把运行期状态文件一起扫进去（`imgui.ini` 在拖窗口时变、
    `*.learned.txt` 在游戏内学词条时变），那会让每次对齐都判「不一致」。
    所以规则是：该子树**只收 .toml**。
    """

    def test_root_is_managed(self):
        roots = rm.managed_roots("TestMod")
        self.assertIn("d2rloader/config", roots)
        self.assertIn("d2rloader/plugins", roots)

    def test_toml_kept(self):
        for p in ("d2rloader/config/chain-hook.toml",
                  "d2rloader/config/ruffneckk-mapsense.toml",
                  "d2rloader/config/d2rloader.toml"):
            self.assertFalse(rm.is_excluded(p), "应保留：%s" % p)

    def test_runtime_state_dropped(self):
        for p in ("d2rloader/config/imgui.ini",
                  "d2rloader/config/cabbycodes.imgui.ini",
                  "d2rloader/config/debugsettings.json",
                  "d2rloader/config/cheatsettings.json",
                  "d2rloader/config/d2rl-auto-organize.json",
                  "d2rloader/config/d2rl-auto-organize.state.txt",
                  "d2rloader/config/buff-list-text.learned.txt"):
            self.assertTrue(rm.is_excluded(p), "应排除（运行期会变）：%s" % p)

    def test_other_dirs_unaffected(self):
        # 规则只在 d2rloader/config 下生效，别误伤别处同扩展名文件
        for p in ("d2rloader/plugins/x.ini",
                  "mods/TestMod/d2rloader/config/a.toml",
                  "d2rloader.mpq/data/x.json"):
            self.assertFalse(rm.is_excluded(p), "不该被这条规则排除：%s" % p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
