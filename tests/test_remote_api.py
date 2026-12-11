# -*- coding: utf-8 -*-
"""`/api/remote/*` 端点测试（T5）：只读计划 + 保留记忆。

## 为什么要有端点层测试

`remote_plan` 的单测证明「纯函数算得对」，但端点还有三类只在这里才会暴露的问题：

1. **参数接错层**（真实事故预演：`load_ignore(DATA_DIR)` 传数据目录而不是
   `state/remoteignore.json` 的路径 → 读不到 → 静默退化成空记忆，
   「保留」永远不生效，而接口返回 200）。
2. **缓存把人骗了**：执行完再打开页面拿到 30 秒前的旧计划。
   `refresh=1` 与「写记忆后清缓存」两条都要钉住。
3. **错的说法**：没配游戏目录 / 找不到清单时，必须回 400 + 中文原因，
   而不是 500 或「生成失败」。

## 做法

不碰真机：临时目录造一个小游戏树 + 小清单，`api._remote_manifest_path()` 与
`state.settings["game_dir"]` 都被指过去，`api.DATA_DIR` 指到临时数据目录。
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from configview import remote_manifest as rm  # noqa: E402
from configview import remote_plan as rp  # noqa: E402
from web import api as api_mod  # noqa: E402

MOD = "Eastern_Sun_Resurrected"
MOD_ROOT = "mods/%s" % MOD
PLUG = MOD_ROOT + "/d2rloader/plugins"


def _sha(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


class RemoteApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="remoteapi-")
        self.game = os.path.join(self.tmp, "game")
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data, exist_ok=True)
        self.files = {
            "D2RCore.dll": b"core-bytes",
            PLUG + "/AutoGoldPickup": b"ag",
            PLUG + "/MyOwn.dll": b"mine",
        }
        for rel, data in self.files.items():
            p = os.path.join(self.game, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)

        doc = {
            "formatVersion": rm.MANIFEST_FORMAT,
            "esrVersion": "3.3.04",
            "patchVersion": "1.0.0",
            "createdUtc": "2026-12-11T00:00:00Z",
            "mod": {"name": MOD, "root": MOD_ROOT,
                    "globalPluginsRoot": rm.GLOBAL_PLUGIN_ROOT},
            "files": [
                {"path": rel, "size": len(data), "sha256": _sha(data)}
                for rel, data in self.files.items()
                if not rel.endswith("MyOwn.dll")
            ],
            "deleted": [],
            "disabled": [{"path": PLUG + "/AutoGoldPickup",
                          "dll": PLUG + "/AutoGoldPickup.dll",
                          "bothPresent": False, "mode": "renamed"}],
            "configPolicy": {"ifMissing": [], "ensure": []},
            "delta": {"changed": [], "added": []},
        }
        self.manifest = os.path.join(self.tmp, "manifest.json")
        with open(self.manifest, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        self.doc = doc

        self._old = (api_mod.DATA_DIR, dict(api_mod.state.settings),
                     api_mod._remote_manifest_path)
        api_mod.DATA_DIR = self.data
        api_mod.state.settings["game_dir"] = self.game
        api_mod._remote_manifest_path = lambda: self.manifest
        api_mod._remote_plan_cache.clear()
        self.client = TestClient(api_mod.app)

    def tearDown(self):
        api_mod.DATA_DIR, settings, fn = self._old
        api_mod.state.settings.clear()
        api_mod.state.settings.update(settings)
        api_mod._remote_manifest_path = fn
        api_mod._remote_plan_cache.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- 计划 --------------------------------------------------------------
    def test_plan_returns_segments_and_clean(self):
        r = self.client.get("/api/remote/plan")
        self.assertEqual(r.status_code, 200, r.text)
        plan = r.json()
        self.assertTrue(plan["clean"], "三个文件都对上，必须判「无需对齐」")
        self.assertEqual(plan["counts"]["write"], 0)
        self.assertEqual(plan["segments"][rp.SEG_DISABLED], [])
        self.assertEqual(plan["manifest"]["entries"], 2)
        self.assertIn("manifestPath", plan)
        self.assertFalse(plan["cached"])

    def test_plan_lists_extra_candidate_not_selected(self):
        plan = self.client.get("/api/remote/plan").json()
        extra = [c for c in plan["deleteCandidates"] if c["group"] == rp.GROUP_EXTRA]
        self.assertEqual(len(extra), 1)
        self.assertFalse(extra[0]["defaultSelected"])

    def test_plan_cache_and_refresh(self):
        first = self.client.get("/api/remote/plan").json()
        self.assertFalse(first["cached"])
        second = self.client.get("/api/remote/plan").json()
        self.assertTrue(second["cached"], "30 秒内应命中缓存，避免每次等 12 秒")
        third = self.client.get("/api/remote/plan?refresh=1").json()
        self.assertFalse(third["cached"])

    def test_plan_size_mode_warns(self):
        plan = self.client.get("/api/remote/plan?mode=size").json()
        self.assertEqual(plan["mode"], "size")
        self.assertIn("size-only", [w["code"] for w in plan["warnings"]])

    def test_missing_game_dir_is_400(self):
        api_mod.state.settings["game_dir"] = ""
        r = self.client.get("/api/remote/plan")
        self.assertEqual(r.status_code, 400)
        self.assertIn("游戏目录", r.json()["detail"])

    def test_nonexistent_game_dir_is_400(self):
        api_mod.state.settings["game_dir"] = os.path.join(self.tmp, "nope")
        r = self.client.get("/api/remote/plan")
        self.assertEqual(r.status_code, 400)
        self.assertIn("不存在", r.json()["detail"])

    def test_missing_manifest_is_400_with_searched_paths(self):
        missing = os.path.join(self.tmp, "no-manifest.json")
        api_mod._remote_manifest_path = lambda: (_ for _ in ()).throw(
            api_mod.HTTPException(400, "找不到改版清单 manifest.json。找过：%s" % missing))
        r = self.client.get("/api/remote/plan")
        self.assertEqual(r.status_code, 400)
        self.assertIn("manifest.json", r.json()["detail"])

    def test_official_manifest_rejected_as_400(self):
        with open(self.manifest, "w", encoding="utf-8") as f:
            json.dump(dict(self.doc, formatVersion=1), f)
        api_mod._remote_plan_cache.clear()
        r = self.client.get("/api/remote/plan")
        self.assertEqual(r.status_code, 400)
        self.assertIn("formatVersion", r.json()["detail"])

    # -- 保留记忆 ----------------------------------------------------------
    def test_keep_hides_candidate_from_plan(self):
        plan = self.client.get("/api/remote/plan").json()
        path = [c for c in plan["deleteCandidates"] if c["group"] == rp.GROUP_EXTRA][0]["path"]
        r = self.client.post("/api/remote/ignore",
                             json={"action": "keep", "paths": [path]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["manifestSha256"], plan["manifest"]["sha256"])

        again = self.client.get("/api/remote/plan").json()
        self.assertEqual(again["deleteCandidates"], [],
                         "写记忆后必须清缓存，否则拿到的还是旧计划")
        self.assertEqual(again["counts"]["ignoredByMemory"], 1)

    def test_ignore_get_reports_entries_and_path(self):
        self.client.post("/api/remote/ignore",
                         json={"action": "keep", "paths": [PLUG + "/MyOwn.dll"]})
        got = self.client.get("/api/remote/ignore").json()
        self.assertTrue(got["ok"])
        self.assertEqual(got["count"], 1)
        self.assertTrue(got["path"].endswith("remoteignore.json"))
        self.assertIn(rm.norm_key(PLUG + "/MyOwn.dll"), got["entries"])

    def test_forget_and_clear(self):
        self.client.post("/api/remote/ignore",
                         json={"action": "keep", "paths": [PLUG + "/MyOwn.dll"]})
        r = self.client.post("/api/remote/ignore",
                             json={"action": "forget", "paths": [PLUG + "/MyOwn.dll"]})
        self.assertEqual(r.json()["removed"], 1)
        self.assertEqual(self.client.get("/api/remote/ignore").json()["count"], 0)

        self.client.post("/api/remote/ignore",
                         json={"action": "keep", "paths": [PLUG + "/MyOwn.dll"]})
        r = self.client.post("/api/remote/ignore", json={"action": "clear"})
        self.assertEqual(r.json()["removed"], 1)
        self.assertEqual(self.client.get("/api/remote/ignore").json()["count"], 0)

    def test_keep_without_paths_is_400(self):
        r = self.client.post("/api/remote/ignore", json={"action": "keep"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("paths", r.json()["detail"])

    def test_bad_action_is_400(self):
        r = self.client.post("/api/remote/ignore", json={"action": "nuke"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("keep", r.json()["detail"])

    def test_traversal_path_rejected(self):
        r = self.client.post("/api/remote/ignore",
                             json={"action": "keep", "paths": ["../evil"]})
        self.assertEqual(r.status_code, 400)

    def test_store_is_written_under_state_dir(self):
        self.client.post("/api/remote/ignore",
                         json={"action": "keep", "paths": [PLUG + "/MyOwn.dll"]})
        store = os.path.join(self.data, "state", "remoteignore.json")
        self.assertTrue(os.path.isfile(store), "记忆必须落在 state/ 下")
        with open(store, "r", encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["entries"]), 1)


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
