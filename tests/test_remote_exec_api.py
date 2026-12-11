# -*- coding: utf-8 -*-
"""`/api/remote/execute` 端点测试（T7）：执行 / 过期拦截 / 游戏在跑 / 报告 / 取消。

## 为什么端点还要单独测一遍（`remote_exec` 已有 24 项单测）

单测证明「事务本身对」，但端点这一步会犯的错是另一类，且都在真机上才会显现：

1. **拿缓存里的旧计划去执行**。执行端点若图省事复用 `_remote_plan_cache`，
   30 秒内玩家自己动过的文件会被当成「不存在」→ 覆盖 / 重复写。
   端点里必须**重新扫盘算计划**，本文件用 `test_execute_rescans_plan` 钉住。
2. **计划与清单不是同一份还照做**。发布方换了清单，浏览器还开着旧页面，
   点「对齐」= 用旧版本的计划写新版本的文件。`planSha256` 就是为这个拦的。
3. **游戏在跑还写**。dll/exe 被占用时写会写坏文件 —— 这个闸门在
   `_running_guard` 里，端点第一行就得调。
4. **执行完不刷缓存**。执行后现状已变，旧计划继续被 30 秒缓存返回，
   玩家会看到「还需要对齐 X 项」但实际上已经做完了。
"""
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


class RemoteExecApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="remoteexecapi-")
        self.game = os.path.join(self.tmp, "game")
        self.data = os.path.join(self.tmp, "data")
        self.rel = os.path.join(self.tmp, "release")
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.rel, exist_ok=True)

        # 清单里要有的文件（包里也带，且内容一致）
        self.want = {"D2RCore.dll": b"new-core" * 20,
                     "d2rloader/config/d2rloader.toml": b'[d2rloader]\n'
                                                       b'default_mod = "Other"\n',
                     PLUG + "/AutoGoldPickup": b"ag"}
        # 磁盘现状：核心是旧版、配置的 default_mod 指向别的 mod
        self.have = {"D2RCore.dll": b"old-core",
                     "d2rloader/config/d2rloader.toml": b'[d2rloader]\n'
                                                       b'default_mod = "Other"\n'}
        for rel, data in self.have.items():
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
            "files": [{"path": k, "size": len(v), "sha256": _sha(v)}
                      for k, v in self.want.items()],
            "deleted": [],
            "disabled": [],
            "configPolicy": {
                "ifMissing": [],
                "ensure": [{"path": "d2rloader/config/d2rloader.toml",
                            "table": "d2rloader", "key": "default_mod",
                            "value": MOD}],
            },
            "delta": {"changed": ["D2RCore.dll"], "added": []},
        }
        self.manifest = os.path.join(self.rel, "manifest.json")
        with open(self.manifest, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        self.doc = doc

        # 分包：pack.json 与它列出的 zip 都在同目录
        self.pack_name = "pack-modpack-1.0.0.zip"
        with zipfile.ZipFile(os.path.join(self.rel, self.pack_name), "w") as zf:
            zf.writestr("pack.json", "{}")
            for rel, data in self.want.items():
                zf.writestr(rel, data)
        with open(os.path.join(self.rel, "pack.json"), "w", encoding="utf-8") as f:
            json.dump({"formatVersion": 1, "purpose": "modpack", "name": "modpack",
                       "patchVersion": "1.0.0", "partCount": 1,
                       "parts": [{"file": self.pack_name, "index": 1}]}, f)

        self._old = (api_mod.DATA_DIR, dict(api_mod.state.settings),
                     api_mod._remote_manifest_path, api_mod.gameproc.which_game_process)
        api_mod.DATA_DIR = self.data
        api_mod.state.settings["game_dir"] = self.game
        api_mod._remote_manifest_path = lambda: self.manifest
        api_mod._remote_plan_cache.clear()
        self.running = ""
        api_mod.gameproc.which_game_process = lambda *a, **k: self.running
        self.client = TestClient(api_mod.app)

    def tearDown(self):
        (api_mod.DATA_DIR, settings, fn,
         api_mod.gameproc.which_game_process) = self._old
        api_mod.state.settings.clear()
        api_mod.state.settings.update(settings)
        api_mod._remote_manifest_path = fn
        api_mod._remote_plan_cache.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def g(self, rel):
        return os.path.join(self.game, rel.replace("/", os.sep))

    def _read(self, rel):
        try:
            with open(self.g(rel), "rb") as f:
                return f.read()
        except OSError:
            return None

    def _plan_sha(self):
        return self.client.get("/api/remote/plan").json()["manifest"]["sha256"]

    # -- 计划里带的包信息 --------------------------------------------------
    def test_plan_reports_local_pack(self):
        plan = self.client.get("/api/remote/plan").json()
        self.assertTrue(plan["pack"]["found"], plan.get("packError"))
        self.assertEqual(plan["pack"]["parts"], [self.pack_name])
        self.assertEqual(plan["pack"]["partCount"], 1)

    # -- 正常执行 ----------------------------------------------------------
    def test_execute_writes_and_reports(self):
        sha = self._plan_sha()
        r = self.client.post("/api/remote/execute", json={"planSha256": sha})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["result"], "ok")
        self.assertEqual(self._read("D2RCore.dll"), self.want["D2RCore.dll"])
        self.assertEqual(self._read(PLUG + "/AutoGoldPickup"),
                         self.want[PLUG + "/AutoGoldPickup"])
        # default_mod 被按键校准（只改这一行）
        toml = self._read("d2rloader/config/d2rloader.toml").decode()
        self.assertIn('default_mod = "%s"' % MOD, toml)

        # 报告可查
        rep = self.client.get("/api/remote/report/%s" % body["txid"])
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.json()["report"]["result"], "ok")
        lst = self.client.get("/api/remote/reports").json()
        self.assertEqual(lst["items"][0]["txid"], body["txid"])

    def test_execute_rescans_plan_not_cache(self):
        """先生成计划并把结果打进 30 秒缓存，再手工改一个文件 → 执行必须发现。"""
        self.client.get("/api/remote/plan")            # 填缓存
        # 玩家在这 30 秒里把 AutoGoldPickup 自己放好了（内容一致）
        p = self.g(PLUG + "/AutoGoldPickup")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(self.want[PLUG + "/AutoGoldPickup"])
        r = self.client.post("/api/remote/execute", json={})
        self.assertEqual(r.status_code, 200, r.text)
        # 它已经就位 → 不该被写第二次（写动作只剩核心那一个）
        self.assertEqual(r.json()["counts"]["write"], 1)

    def test_execute_clears_plan_cache(self):
        sha = self._plan_sha()
        self.assertEqual(self.client.get("/api/remote/plan").json()["cached"], True)
        self.client.post("/api/remote/execute", json={"planSha256": sha})
        after = self.client.get("/api/remote/plan").json()
        self.assertFalse(after["cached"], "执行后必须清缓存，否则界面看到的是旧现状")
        self.assertTrue(after["clean"], "执行完就该是「无需对齐」")

    # -- 三道闸门 ----------------------------------------------------------
    def test_game_running_is_409(self):
        self.running = "d2rloader.exe"
        r = self.client.post("/api/remote/execute", json={})
        self.assertEqual(r.status_code, 409)
        self.assertIn("d2rloader.exe", r.json()["detail"])
        self.assertEqual(self._read("D2RCore.dll"), b"old-core", "拦下时必须什么都没动")

    def test_stale_plan_sha_is_409(self):
        r = self.client.post("/api/remote/execute",
                             json={"planSha256": "0" * 64})
        self.assertEqual(r.status_code, 409)
        self.assertIn("过期", r.json()["detail"])
        self.assertEqual(self._read("D2RCore.dll"), b"old-core")

    def test_missing_pack_is_400_when_writes_needed(self):
        os.remove(os.path.join(self.rel, "pack.json"))
        r = self.client.post("/api/remote/execute", json={})
        self.assertEqual(r.status_code, 400)
        self.assertIn("安装包", r.json()["detail"])
        self.assertEqual(self._read("D2RCore.dll"), b"old-core")

    def test_bad_delete_path_does_not_touch_files(self):
        """传一个不在候选里的路径 → 不报错、不删、但在警告里说明。"""
        sha = self._plan_sha()
        r = self.client.post("/api/remote/execute",
                             json={"planSha256": sha, "delete": ["D2RCore.dll"]})
        self.assertEqual(r.status_code, 200, r.text)
        codes = [w["code"] for w in r.json()["warnings"]]
        self.assertIn("delete-skipped", codes)
        self.assertIsNotNone(self._read("D2RCore.dll"), "非候选路径绝不能被删")

    def test_delete_dir_candidate_keeps_original_layout(self):
        """勾选一条目录候选（日志目录）→ 整棵树进隔离区，路径按原样摆。

        玩家「找回」完全依赖这个布局：界面只说「原件在 state/quarantine/ 下，
        按原来的路径摆好，需要找回时直接去那里拿」。布局错了玩家就找不到。
        这条是 T12 报告里「未覆盖：删除候选一项未勾」第 4 条，2026-12-12 补上。
        """
        logs = MOD_ROOT + "/d2rloader/logs"
        for rel, data in ((logs + "/run.log", b"L1"),
                          (logs + "/sub/deep.log", b"L2")):
            p = self.g(rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data)

        plan = self.client.get("/api/remote/plan").json()
        dirs = [c for c in plan["deleteCandidates"] if c["kind"] == "dir"]
        self.assertEqual(len(dirs), 1, plan["deleteCandidates"])
        self.assertEqual(dirs[0]["path"], logs)
        self.assertEqual(dirs[0]["files"], 2, "两个日志折叠成一条候选")
        self.assertFalse(dirs[0]["defaultSelected"], "运行时日志默认不勾")

        sha = plan["manifest"]["sha256"]
        r = self.client.post("/api/remote/execute",
                             json={"planSha256": sha, "delete": [logs]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["counts"]["delete"], 1)
        self.assertFalse(os.path.exists(self.g(logs)), "整棵目录搬走，不留空壳")
        q = os.path.join(body["quarantine"], *logs.split("/"))
        self.assertTrue(os.path.isfile(os.path.join(q, "run.log")))
        self.assertTrue(os.path.isfile(os.path.join(q, "sub", "deep.log")),
                        "子目录里的文件也要一起进隔离区")

        # 报告逐条可查：玩家拿报告去隔离区对号
        rep = self.client.get("/api/remote/report/%s" % body["txid"]).json()["report"]
        acts = [a for a in rep["actions"] if a["op"] == "delete"]
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["kind"], "dir")
        self.assertEqual(acts[0]["quarantine"], q)

    # -- 取消 --------------------------------------------------------------
    def test_cancel_unknown_token_is_idempotent(self):
        r = self.client.post("/api/remote/execute/cancel", json={"token": "nope"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["cancelled"])

    def test_progress_lists_tasks(self):
        sha = self._plan_sha()
        self.client.post("/api/remote/execute",
                         json={"planSha256": sha, "token": "tok-1"})
        r = self.client.get("/api/remote/execute/progress?token=tok-1")
        self.assertEqual(r.status_code, 200)
        task = r.json()["task"]
        self.assertIsNotNone(task)
        self.assertEqual(task["phase"], "done")
        self.assertTrue(task["ok"])

    def test_bad_txid_rejected(self):
        r = self.client.get("/api/remote/report/..%2F..%2Fetc")
        self.assertIn(r.status_code, (400, 404))

    def test_concurrent_execute_is_409(self):
        """已经有一个对齐在跑时，第二次请求必须立刻 409，不能排队、不能并行。

        为什么必须是 409 而不是等：游戏目录只有一个，两个 Executor 同时写会
        让 staging / 隔离区 / 报告全部交错，回滚互相覆盖 —— 而且玩家看到
        「没反应」会再点一次，越等越糟。所以是非阻塞获取 + 立刻拒。

        这里用「人为占住锁」模拟「另一个对齐正在跑」，不必真起两个请求：
        锁本身是端点唯一的并发闸门，占住它等价于有人在跑。
        """
        acquired = api_mod._REMOTE_RUN_LOCK.acquire(blocking=False)
        self.assertTrue(acquired, "测试开始时锁应是空闲的")
        try:
            r = self.client.post("/api/remote/execute",
                                 json={"planSha256": "", "delete": [],
                                       "token": "t-conc"})
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("已经有一个对齐在跑", r.text)
        finally:
            api_mod._REMOTE_RUN_LOCK.release()

        # 锁放掉之后必须能正常进入（否则一次 409 就把入口永久卡死）
        r2 = self.client.post("/api/remote/execute",
                              json={"planSha256": "", "delete": [], "token": "t-conc2"})
        self.assertNotEqual(r2.status_code, 409, "放锁后不该再判并发")

    def test_lock_released_on_error_path(self):
        """body 里抛 400 的路径也必须把锁放掉。

        body 有 7 个 raise 出口（清单坏 / 计划过期 / 没包 / 游戏在跑…），
        任何一个漏放锁，对齐入口就永久卡死，只能重启程序。
        这里用「清单路径不存在」造一个必然 400 的请求。
        """
        self.assertTrue(api_mod._REMOTE_RUN_LOCK.acquire(blocking=False))
        api_mod._REMOTE_RUN_LOCK.release()
        # 直接调 body：让它抛，然后确认锁是空闲的
        orig = api_mod._remote_manifest_path
        api_mod._remote_manifest_path = lambda: os.path.join(self.tmp, "nope.json")
        try:
            r = self.client.post("/api/remote/execute",
                                 json={"planSha256": "", "delete": [], "token": "t-err"})
            self.assertGreaterEqual(r.status_code, 400)
        finally:
            api_mod._remote_manifest_path = orig
        self.assertTrue(api_mod._REMOTE_RUN_LOCK.acquire(blocking=False),
                        "错误路径之后锁必须已释放")
        api_mod._REMOTE_RUN_LOCK.release()


if __name__ == "__main__":
    unittest.main(verbosity=2)
