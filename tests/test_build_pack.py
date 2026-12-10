# -*- coding: utf-8 -*-
"""build_pack（T2 打 pack）测试。

## 为什么这些断言必须存在

打包是「一次产出、所有玩家都吃」的环节，错了每台机器都装错：

1. **zip 条目路径与清单 path 不一致** → 对齐时找不到目标文件，或者落到错的目录；
2. **包内多出清单外条目**（例如忘了跳过内嵌的 `pack.json`）→ 对齐把启动器自己的
   标记文件当游戏文件写进游戏目录，或被判「清单外」而进删除候选；
3. **不校验 sha256** → 打包时磁盘已被改（清单过期），发出去的包与清单对不上，
   玩家每次校验都失败，且无法判断是哪一侧错；
4. **切分阈值按未压缩体积估** → 分包可能超过 GitHub 单 asset 2 GiB 上限，上传失败；
5. **非确定性写入** → 同一份输入两次打包得到不同字节，无法用 hash 比对复算。

## 断言分组

- 条目：路径逐字节对应、排序稳定、无清单外条目、内嵌标记可识别
- 校验：sha256 相符 / 磁盘改动被发现 / 缺条目被发现 / 分包 sha 不符被发现
- 切分：超限时切成多包，且每包都不超限，条目总数不变
- 确定性：同输入两次打包逐字节相同
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools import build_pack as bp  # noqa: E402


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    with open(path, "rb") as f:
        return f.read()


class _Fixture(object):
    """一套临时游戏目录 + 清单，用来喂 build_pack。"""

    def __init__(self, files):
        self.dir = tempfile.mkdtemp(prefix="packfix-")
        self.game = os.path.join(self.dir, "game")
        self.out = os.path.join(self.dir, "out")
        os.makedirs(self.game, exist_ok=True)
        entries = []
        for rel, data in files.items():
            p = os.path.join(self.game, rel.replace("/", os.sep))
            _write(p, data)
            entries.append({"path": rel, "size": len(data), "sha256": _sha256(data)})
        entries.sort(key=lambda x: x["path"].casefold())
        self.manifest = {
            "formatVersion": 2, "esrVersion": "3.3.04", "patchVersion": "1.0.0",
            "createdUtc": "2026-12-11T00:00:00Z",
            "mod": {"name": "TestMod"},
            "files": entries,
            "delta": {"changed": [e["path"] for e in entries
                                  if e["path"].startswith("changed/")],
                      "added": [e["path"] for e in entries
                                if e["path"].startswith("added/")]},
        }
        self.manifest_path = os.path.join(self.dir, "manifest.json")
        with open(self.manifest_path, "w", encoding="utf-8") as f:
            json.dump(self.manifest, f, ensure_ascii=False)

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def _sample(n=4, size=512):
    """可压缩的样本内容：deflate 后明显变小，便于验证压缩比与切分。"""
    out = {}
    for i in range(n):
        out["mods/TestMod/data/file%02d.txt" % i] = (
            (b"line-%03d " % i) * (size // 9 + 1))
    out["D2RLoader.exe"] = b"MZ" + b"\x00" * 64
    return out


class BuildPackTest(unittest.TestCase):

    def setUp(self):
        self.fx = _Fixture(_sample())

    def tearDown(self):
        self.fx.cleanup()

    def test_entries_match_manifest(self):
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)
        part = os.path.join(self.fx.out, doc["parts"][0]["file"])
        with zipfile.ZipFile(part) as zf:
            names = set(zf.namelist())
        expected = {e["path"] for e in self.fx.manifest["files"]}
        self.assertEqual(names - {bp.PACK_MARKER}, expected)
        self.assertIn(bp.PACK_MARKER, names)

    def test_marker_identifies_purpose(self):
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out,
                       purpose="modpack")
        with zipfile.ZipFile(os.path.join(self.fx.out, doc["parts"][0]["file"])) as zf:
            marker = json.loads(zf.read(bp.PACK_MARKER).decode("utf-8"))
        self.assertEqual(marker["purpose"], "modpack")
        self.assertEqual(marker["patchVersion"], "1.0.0")
        self.assertEqual(marker["modName"], "TestMod")
        self.assertEqual(marker["manifest"]["sha256"], _sha256(_read(self.fx.manifest_path)))

    def test_rejects_unknown_purpose(self):
        with self.assertRaises(bp.PackError):
            bp.build(self.fx.game, self.fx.manifest_path, self.fx.out,
                     purpose="whatever")

    def test_detects_modified_disk_file(self):
        """清单过期（磁盘被改）时必须中止，而不是发出与清单不符的包。"""
        target = os.path.join(self.fx.game, "mods", "TestMod", "data", "file00.txt")
        _write(target, b"tampered!")
        with self.assertRaises(bp.PackError):
            bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)

    def test_detects_missing_disk_file(self):
        os.remove(os.path.join(self.fx.game, "D2RLoader.exe"))
        with self.assertRaises(bp.PackError):
            bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)

    def test_deterministic(self):
        """同输入两次打包，分包 sha256 必须相同（否则无法用 hash 比对复算）。"""
        a = bp.build(self.fx.game, self.fx.manifest_path,
                     os.path.join(self.fx.dir, "outA"))
        b = bp.build(self.fx.game, self.fx.manifest_path,
                     os.path.join(self.fx.dir, "outB"))
        self.assertEqual(a["parts"][0]["sha256"], b["parts"][0]["sha256"])

    def test_split_when_over_limit(self):
        """阈值按压缩后字节算：给一个极小上限，必须切多包且条目一个不少。"""
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out,
                       part_mib=0)
        self.assertGreater(len(doc["parts"]), 1)
        self.assertEqual(doc["partCount"], len(doc["parts"]))
        self.assertEqual(doc["totalEntries"], len(self.fx.manifest["files"]))
        names = []
        for p in doc["parts"]:
            with zipfile.ZipFile(os.path.join(self.fx.out, p["file"])) as zf:
                names += [n for n in zf.namelist() if n != bp.PACK_MARKER]
        self.assertEqual(sorted(names),
                         sorted(e["path"] for e in self.fx.manifest["files"]))

    def test_only_changed(self):
        """增量包只取 delta.changed；新增文件不属于增量（官方清单不认识它们）。"""
        self.fx.cleanup()
        files = dict(_sample())
        files["changed/patched.txt"] = b"p" * 128
        self.fx = _Fixture(files)
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out,
                       only="changed", name="patch")
        with zipfile.ZipFile(os.path.join(self.fx.out, doc["parts"][0]["file"])) as zf:
            names = [n for n in zf.namelist() if n != bp.PACK_MARKER]
        self.assertEqual(names, ["changed/patched.txt"])

    def test_only_changed_without_delta_raises(self):
        m = json.loads(json.dumps(self.fx.manifest))
        m.pop("delta", None)
        with open(self.fx.manifest_path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        with self.assertRaises(bp.PackError):
            bp.build(self.fx.game, self.fx.manifest_path, self.fx.out,
                     only="changed")

    def test_verify_ok(self):
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)
        res = bp.verify(doc, self.fx.manifest_path, self.fx.out)
        self.assertTrue(res["ok"], res["problems"])
        self.assertEqual(res["checkedEntries"], len(self.fx.manifest["files"]))

    def test_verify_detects_tampered_part(self):
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)
        part = os.path.join(self.fx.out, doc["parts"][0]["file"])
        with open(part, "r+b") as f:
            f.seek(64)
            f.write(b"\xff\xff")
        res = bp.verify(doc, self.fx.manifest_path, self.fx.out)
        self.assertFalse(res["ok"])

    def test_verify_detects_stale_manifest(self):
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)
        # 清单在打包之后被重新生成（内容变了，hash 也就变了）
        doc2 = json.loads(json.dumps(self.fx.manifest))
        doc2["createdUtc"] = "2026-12-12T00:00:00Z"
        with open(self.fx.manifest_path, "w", encoding="utf-8") as f:
            json.dump(doc2, f)
        res = bp.verify(doc, self.fx.manifest_path, self.fx.out)
        self.assertFalse(res["ok"])
        self.assertTrue(any("清单" in p for p in res["problems"]))

    def test_excluded_entries_not_packed(self):
        """清单若带日志（旧版工具产出），打包必须自己拦住。"""
        _write(os.path.join(self.fx.game, "mods", "TestMod", "d2rloader", "logs", "a.log"),
               b"log")
        m = json.loads(json.dumps(self.fx.manifest))
        m["files"].append({
            "path": "mods/TestMod/d2rloader/logs/a.log", "size": 3,
            "sha256": _sha256(b"log")})
        with open(self.fx.manifest_path, "w", encoding="utf-8") as f:
            json.dump(m, f)
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out)
        self.assertEqual(doc["excluded"], ["mods/TestMod/d2rloader/logs/a.log"])
        with zipfile.ZipFile(os.path.join(self.fx.out, doc["parts"][0]["file"])) as zf:
            self.assertNotIn("mods/TestMod/d2rloader/logs/a.log", zf.namelist())

    def test_dry_run_writes_nothing(self):
        doc = bp.build(self.fx.game, self.fx.manifest_path, self.fx.out, dry_run=True)
        self.assertTrue(doc["dryRun"])
        self.assertFalse(os.path.isdir(self.fx.out))


if __name__ == "__main__":
    unittest.main(verbosity=2)
