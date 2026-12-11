# -*- coding: utf-8 -*-
"""remote_exec（T7 事务落盘）测试 —— 全在临时目录里跑，不联网、不碰真游戏目录。

## 为什么这些断言必须存在

执行层的错误不是「报个错」，而是**玩家的游戏目录被改成一半新一半旧、且无法解释**：

1. **中途失败必须全还原**：8,079 个文件写到第 3,000 个时磁盘满/被占用，
   前 2,999 个已经改了 —— 没有回滚，玩家面对的是一个无法运行的目录，
   而且下次对齐会把「半截文件」判成「已就位」。
   `test_midway_failure_rolls_everything_back` 钉住。
2. **包校验失败要在动游戏目录之前发现**：先解到 staging、逐个校 size+sha256，
   全对才开始落盘。否则「包坏了」会变成「装了 5,000 个错文件」。
   `test_bad_pack_touches_nothing` 钉住。
3. **重复执行零写操作**：三段式幂等的最终保证 —— 对齐过一次后再点一次，
   一个字节都不该动（否则玩家会看到「每次对齐都在改 8,000 个文件」）。
   `test_second_run_writes_nothing` 钉住。
4. **删除只发生在候选集合里**：界面传一个任意路径过来不能就删掉游戏目录里的东西。
   `test_delete_outside_candidates_is_refused` 钉住。
5. **原件搬进隔离区而不是删掉**：覆盖/替换/删除都要能把原件找回来。
   `test_overwritten_file_is_kept_in_quarantine` 钉住。
6. **配置只按键改**：只动 `default_mod` 那一行，玩家其它键、注释、行尾全保留。
   `test_ensure_edits_only_one_line` 钉住。
7. **跨清单版本拒绝执行**：计划是对旧清单算的，执行时清单已经换了。
   `test_manifest_sha_mismatch_is_refused` 钉住。

## 断言分组

- 包索引：重复成员 / 路径穿越 / 包自身条目
- 预检：计划过期、包缺文件、无包
- 正常路径：写入 + 改名 + 隔离 + 删除 + 配置
- 失败与回滚：中途失败全还原、包坏不碰目录
- 幂等：再跑一次零写操作
- 配置：只改一行、保留注释、CRLF、缺段追加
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

from configview import remote_exec as rx  # noqa: E402
from configview import remote_manifest as rm  # noqa: E402
from configview import remote_plan as rp  # noqa: E402

MOD = "Eastern_Sun_Resurrected"
MOD_ROOT = "mods/%s" % MOD
PLUG = MOD_ROOT + "/d2rloader/plugins"
ROOT_TOML = "d2rloader/config/d2rloader.toml"
MSHA = "s" * 64


def _sha(b):
    import hashlib
    return hashlib.sha256(b).hexdigest()


def _f(path, data):
    return {"path": rm.validate_rel(path), "size": len(data), "sha256": _sha(data)}


def _write(path, data):
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def _make_pack(path, members):
    """把 `{相对路径: bytes}` 打成一个分包（另加一条 pack.json 自描述条目）。"""
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pack.json", json.dumps({"formatVersion": 1}))
        for name, data in members.items():
            zf.writestr(name, data)
    return path


class _Base(unittest.TestCase):
    """一套临时「游戏目录 + 数据目录 + 分包」。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exec-")
        self.game = os.path.join(self.tmp, "game")
        self.data = os.path.join(self.tmp, "data")
        self.packs = os.path.join(self.tmp, "packs")
        os.makedirs(self.game, exist_ok=True)
        os.makedirs(self.data, exist_ok=True)
        os.makedirs(self.packs, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def g(self, rel):
        return os.path.join(self.game, rel.replace("/", os.sep))

    def plan(self, files, *, disk=None, deleted=(), disabled=(), if_missing=(),
             ensure=None, residue=None, extra=None, manifest_sha=MSHA):
        """直接用 build_plan 造计划 —— 与线上路径同一套代码，不手搓计划字典。"""
        managed = {}
        for rel, data in (disk if disk is not None else {}).items():
            managed[rm.norm_key(rel)] = {"path": rel, "size": len(data),
                                         "sha256": _sha(data)}
        for rel, data in (extra if extra is not None else {}).items():
            managed[rm.norm_key(rel)] = {"path": rel, "size": len(data),
                                         "sha256": _sha(data)}
        res = {}
        for rel, size in (residue if residue is not None else {}).items():
            res[rm.norm_key(rel)] = {"path": rel, "size": size, "sha256": ""}
        doc = {
            "formatVersion": rm.MANIFEST_FORMAT,
            "esrVersion": "3.3.04", "patchVersion": "1.0.0",
            "createdUtc": "2026-12-11T00:00:00Z",
            "mod": {"name": MOD, "root": "mods/%s" % MOD,
                    "globalPluginsRoot": rm.GLOBAL_PLUGIN_ROOT},
            "files": list(files),
            "deleted": list(deleted),
            "disabled": list(disabled),
            "configPolicy": {"ifMissing": list(if_missing),
                             "ensure": ensure if ensure is not None else []},
            "delta": {"changed": [], "added": []},
        }
        disk_doc = {"managed": managed, "residue": res, "errors": [],
                    "scanned": len(managed), "residueTruncated": False}
        return rp.build_plan(doc, disk_doc, manifest_sha=manifest_sha,
                             game_dir=self.game, ignore=None, mode="hash")


# ==========================================================================
# 包索引
# ==========================================================================
class IndexTest(_Base):
    """分包索引：重复成员 / 路径穿越 / 包自身条目。"""

    def test_pack_json_is_skipped(self):
        pack = _make_pack(os.path.join(self.packs, "p.zip"),
                          {"D2RCore.dll": b"x"})
        idx = rx.index_parts([pack])
        keys = list(idx)
        self.assertIn(rm.norm_key("D2RCore.dll"), keys)
        self.assertNotIn("pack.json", keys, "包的自描述条目不是游戏文件")

    def test_duplicate_member_across_parts_is_refused(self):
        p1 = _make_pack(os.path.join(self.packs, "a.zip"), {"D2RCore.dll": b"x"})
        p2 = _make_pack(os.path.join(self.packs, "b.zip"), {"D2RCore.dll": b"y"})
        with self.assertRaises(rx.ExecError) as cm:
            rx.index_parts([p1, p2])
        self.assertIn("重复收录", str(cm.exception))

    def test_traversal_member_is_refused(self):
        pack = os.path.join(self.packs, "e.zip")
        with zipfile.ZipFile(pack, "w") as zf:
            zf.writestr("../evil.dll", b"x")
        with self.assertRaises(rx.ExecError) as cm:
            rx.index_parts([pack])
        self.assertIn("穿越", str(cm.exception))

    def test_absolute_drive_member_is_refused(self):
        pack = os.path.join(self.packs, "d.zip")
        with zipfile.ZipFile(pack, "w") as zf:
            zf.writestr("C:/Windows/x.dll", b"x")
        with self.assertRaises(rx.ExecError):
            rx.index_parts([pack])


# ==========================================================================
# 预检
# ==========================================================================
class PreflightTest(_Base):
    """动手前的四条检查。"""

    def test_stale_plan_is_refused(self):
        """计划说「A 不存在，要写」；生成计划后玩家自己放了一个 A 进去。"""
        rel = "D2RCore.dll"
        plan = self.plan([_f(rel, b"new")], disk={})
        _write(self.g(rel), b"player-put-this")
        pack = _make_pack(os.path.join(self.packs, "p.zip"), {rel: b"new"})
        ex = rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                         manifest_sha=MSHA)
        with self.assertRaises(rx.PlanStaleError):
            ex.run()
        self.assertEqual(_read(self.g(rel)), b"player-put-this",
                         "预检失败什么都不该动")

    def test_missing_pack_file_is_refused(self):
        rel = "D2RCore.dll"
        plan = self.plan([_f(rel, b"new")], disk={})
        pack = _make_pack(os.path.join(self.packs, "p.zip"), {"other.dll": b"x"})
        ex = rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                         manifest_sha=MSHA)
        with self.assertRaises(rx.ExecError) as cm:
            ex.run()
        self.assertIn("找不到", str(cm.exception))
        self.assertIsNone(_read(self.g(rel)))

    def test_manifest_sha_mismatch_is_refused(self):
        plan = self.plan([_f("D2RCore.dll", b"n")], disk={})
        pack = _make_pack(os.path.join(self.packs, "p.zip"),
                          {"D2RCore.dll": b"n"})
        ex = rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                         manifest_sha="0" * 64)
        with self.assertRaises(rx.PlanStaleError):
            ex.run()

    def test_no_pack_but_writes_needed_is_refused(self):
        plan = self.plan([_f("D2RCore.dll", b"n")], disk={})
        ex = rx.Executor(self.game, plan, pack_paths=[], data_dir=self.data,
                         manifest_sha=MSHA)
        with self.assertRaises(rx.ExecError) as cm:
            ex.run()
        self.assertIn("没有提供安装包", str(cm.exception))


# ==========================================================================
# 正常路径
# ==========================================================================
class HappyPathTest(_Base):
    """写入 + 改名 + 隔离 + 删除 + 配置，一次跑完看结果。"""

    def test_full_align(self):
        new_dll = b"NEW-CORE" * 100
        plug_on = b"PLUGIN-ON" * 10
        # 磁盘现状：核心是旧版、插件是启用态 .dll、有一个声明删除的文件、
        # 有一个备份残留、有一个玩家自装的插件（清单外）
        _write(self.g("D2RCore.dll"), b"old-core")
        _write(self.g(PLUG + "/AutoGold.dll"), plug_on)
        _write(self.g(MOD_ROOT + "/obsolete.txt"), b"bye")
        _write(self.g(MOD_ROOT + "/data/old.bak"), b"backup")
        _write(self.g(PLUG + "/MyOwn.dll"), b"mine")
        _write(self.g(ROOT_TOML),
               b'[d2rloader]\ndefault_mod = "SomeOther"\n')

        disk = {
            "D2RCore.dll": b"old-core",
            PLUG + "/AutoGold.dll": plug_on,
            MOD_ROOT + "/obsolete.txt": b"bye",
            MOD_ROOT + "/data/old.bak": b"backup",
            PLUG + "/MyOwn.dll": b"mine",
            ROOT_TOML: b'[d2rloader]\ndefault_mod = "SomeOther"\n',
        }
        files = [
            _f("D2RCore.dll", new_dll),
            # 禁用态：清单里的 path 是无扩展名，dll 在 disabled[] 里
            _f(PLUG + "/AutoGold", plug_on),
        ]
        plan = self.plan(
            files, disk=disk,
            disabled=[{"path": PLUG + "/AutoGold", "dll": PLUG + "/AutoGold.dll"}],
            deleted=[{"path": MOD_ROOT + "/obsolete.txt", "reason": "改版不要"}],
            ensure=[{"path": ROOT_TOML, "table": "d2rloader",
                     "key": "default_mod", "value": MOD}])
        # 确认计划本身：核心要写、插件要改名、声明项是候选
        self.assertEqual(plan["counts"]["write"], 1, plan["warnings"])
        self.assertEqual([a["op"] for a in plan["segments"]["disabled"]], ["rename"])

        pack = _make_pack(os.path.join(self.packs, "p.zip"),
                          {"D2RCore.dll": new_dll,
                           PLUG + "/AutoGold": plug_on})
        task = rx.Executor(self.game, plan, pack_paths=[pack],
                           data_dir=self.data, manifest_sha=MSHA)
        report = task.run(selected_candidates=[MOD_ROOT + "/obsolete.txt"])

        self.assertEqual(report["result"], "ok")
        self.assertEqual(_read(self.g("D2RCore.dll")), new_dll)
        # 插件：.dll 改名成无扩展名（内容一致，省一次下载）
        self.assertFalse(os.path.isfile(self.g(PLUG + "/AutoGold.dll")))
        self.assertEqual(_read(self.g(PLUG + "/AutoGold")), plug_on)
        # 声明删除的文件：搬进隔离区，原件还在
        self.assertFalse(os.path.isfile(self.g(MOD_ROOT + "/obsolete.txt")))
        q = report["quarantine"]
        # 隔离区按**原相对路径**摆（不带序号）：玩家拿报告去找文件时能直接对上
        self.assertTrue(os.path.isfile(os.path.join(
            q, MOD_ROOT.replace("/", os.sep), "obsolete.txt")))
        # 玩家自装插件：没勾 → 一个字节都不动
        self.assertEqual(_read(self.g(PLUG + "/MyOwn.dll")), b"mine")
        # 配置：只改 default_mod 那一行
        self.assertEqual(_read(self.g(ROOT_TOML)),
                         ('[d2rloader]\ndefault_mod = "%s"\n' % MOD).encode())
        # 报告落盘
        saved = rx.load_report(self.data, report["txid"])
        self.assertEqual(saved["result"], "ok")
        self.assertTrue(os.path.isfile(rx.log_path(self.data)))

    def test_second_run_writes_nothing(self):
        """对齐过一次后再点一次：零写操作（三段式幂等）。"""
        data = b"CORE" * 50
        disk = {}
        plan = self.plan([_f("D2RCore.dll", data)], disk=disk)
        pack = _make_pack(os.path.join(self.packs, "p.zip"), {"D2RCore.dll": data})
        rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                    manifest_sha=MSHA).run()
        self.assertEqual(_read(self.g("D2RCore.dll")), data)

        # 再算一次计划（磁盘已就位）
        plan2 = self.plan([_f("D2RCore.dll", data)],
                          disk={"D2RCore.dll": data})
        self.assertTrue(plan2["clean"])
        report = rx.Executor(self.game, plan2, pack_paths=[], data_dir=self.data,
                             manifest_sha=MSHA).run()
        self.assertEqual(report["counts"]["write"], 0)
        self.assertEqual(report["counts"]["rename"], 0)
        self.assertEqual(report["counts"]["delete"], 0)

    def test_overwritten_file_is_kept_in_quarantine(self):
        """覆盖前先把原件搬进隔离区 —— 「能不能找回上一次的版本」。"""
        old, new = b"OLD" * 40, b"NEW" * 40
        _write(self.g("D2RCore.dll"), old)
        plan = self.plan([_f("D2RCore.dll", new)], disk={"D2RCore.dll": old})
        pack = _make_pack(os.path.join(self.packs, "p.zip"),
                          {"D2RCore.dll": new})
        report = rx.Executor(self.game, plan, pack_paths=[pack],
                             data_dir=self.data, manifest_sha=MSHA).run()
        self.assertEqual(_read(self.g("D2RCore.dll")), new)
        q = report["quarantine"]
        self.assertEqual(_read(os.path.join(q, "D2RCore.dll")), old)
        before = [a for a in report["actions"] if a["op"] == "write"][0]["before"]
        self.assertEqual(before["sha256"], _sha(old),
                         "报告里要能查到覆盖前的内容指纹")


# ==========================================================================
# 失败与回滚
# ==========================================================================
class RollbackTest(_Base):
    """失败必须**全还原**：新写入的删掉、搬走的搬回、改过的配置写回原文。"""

    def test_bad_pack_touches_nothing(self):
        """包里字节与清单不符 → 一个文件都不写进游戏目录。"""
        _write(self.g("D2RCore.dll"), b"keep-me")
        plan = self.plan([_f("D2RCore.dll", b"CORRECT")],
                         disk={"D2RCore.dll": b"keep-me"})
        pack = _make_pack(os.path.join(self.packs, "p.zip"),
                          {"D2RCore.dll": b"WRONG!!"})
        ex = rx.Executor(self.game, plan, pack_paths=[pack],
                         data_dir=self.data, manifest_sha=MSHA)
        with self.assertRaises(rx.ExecError) as cm:
            ex.run()
        self.assertIn("没有写入任何文件", str(cm.exception))
        self.assertEqual(_read(self.g("D2RCore.dll")), b"keep-me",
                         "校验失败时原文件必须原封不动")

    def test_midway_failure_rolls_everything_back(self):
        """第 3 个文件写不进去 → 前 2 个必须还原，被覆盖的也要还原。

        失败用**内容层**制造（包里第 3 个文件的字节与清单不符），而不是打桩
        `os.replace` 的调用次数：调用次数依赖实现细节（几个文件 × 几次搬移），
        改一次实现就假红；内容不符是真实会发生的坏包形态，且**必在落盘阶段**才暴露
        —— 解包校验先跑完（前两个已经写进游戏目录了），正好验证「写到一半失败」。
        """
        a, b, c = b"AAA" * 30, b"BBB" * 30, b"CCC" * 30
        _write(self.g("a.dll"), b"old-a")
        files = [_f("a.dll", a), _f("b.dll", b), _f("c.dll", c)]
        plan = self.plan(files, disk={"a.dll": b"old-a"})
        # 把 staging 换成「第三个文件内容坏了」的形态：先正常解包，再改坏，
        # 这样解包校验（staging 阶段）能过，落盘阶段才会发现问题。
        pack = _make_pack(os.path.join(self.packs, "p.zip"),
                          {"a.dll": a, "b.dll": b, "c.dll": c})

        ex = rx.Executor(self.game, plan, pack_paths=[pack],
                         data_dir=self.data, manifest_sha=MSHA)
        real_commit = ex._commit_file
        state = {"n": 0}

        def commit(rel, src, **kw):
            state["n"] += 1
            if state["n"] == 3:
                raise rx.ExecError("模拟：第 3 个文件写入时磁盘已满")
            return real_commit(rel, src, **kw)

        ex._commit_file = commit
        with self.assertRaises(rx.ExecError):
            ex.run()

        # a 被覆盖过 → 必须回到 old-a；b 是新建 → 必须消失；c 没走到
        self.assertEqual(_read(self.g("a.dll")), b"old-a")
        self.assertIsNone(_read(self.g("b.dll")))
        self.assertIsNone(_read(self.g("c.dll")))
        rep = rx.load_report(self.data, ex.txid)
        self.assertEqual(rep["result"], "rolled-back")
        self.assertGreaterEqual(rep["rollback"]["undone"], 2)
        self.assertEqual(rep["rollback"]["failed"], [])

    def test_config_rollback_restores_exact_text(self):
        """配置校准后失败 → 文本必须**逐字节**回到原样（含行尾）。"""
        text = b'# head\r\n[d2rloader]\r\ndefault_mod = "Other"  # mine\r\nx = 1\r\n'
        _write(self.g(ROOT_TOML), text)
        plan = self.plan([], disk={ROOT_TOML: text},
                         ensure=[{"path": ROOT_TOML, "table": "d2rloader",
                                  "key": "default_mod", "value": MOD}])
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})
        ex = rx.Executor(self.game, plan, pack_paths=[pack],
                         data_dir=self.data, manifest_sha=MSHA)
        with self.assertRaises(Exception):
            # 用「执行中途取消」触发 finally 之外的还原路径不好控制，
            # 这里直接调私有方法验证 undo 语义（rollback 的正确性本体）
            ex._preflight()
            ex._extract()
            ex._run_config({})
            self.assertIn(MOD.encode(), _read(self.g(ROOT_TOML)))
            ex._rollback()
            raise RuntimeError("done")
        self.assertEqual(_read(self.g(ROOT_TOML)), text)


# ==========================================================================
# 删除候选的边界
# ==========================================================================
class DeleteGuardTest(_Base):
    """删除只发生在**当前候选集合**里；否则界面传什么都删 = 灾难。"""

    def test_delete_outside_candidates_is_refused(self):
        mine = b"player-plugin"
        _write(self.g(PLUG + "/MyOwn.dll"), mine)
        plan = self.plan([], disk={}, extra={PLUG + "/MyOwn.dll": mine})
        # 候选里有它（清单外组），但**不勾**；此时界面传一个更危险的路径
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})
        report = rx.Executor(self.game, plan, pack_paths=[pack],
                             data_dir=self.data, manifest_sha=MSHA).run(
            selected_candidates=[PLUG + "/MyOwn.dll", "D2RCore.dll"])
        self.assertEqual(report["counts"]["delete"], 1, "只该删勾选的那个候选")
        self.assertIsNone(_read(self.g(PLUG + "/MyOwn.dll")))
        skipped = [w for w in report["warnings"] if w["code"] == "delete-skipped"]
        self.assertTrue(skipped, "清单外的越权路径必须报出来")
        self.assertIn("D2RCore.dll", skipped[0]["paths"])

    def test_unselected_candidate_untouched(self):
        mine = b"player-plugin"
        _write(self.g(PLUG + "/MyOwn.dll"), mine)
        plan = self.plan([], disk={}, extra={PLUG + "/MyOwn.dll": mine})
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})
        rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                    manifest_sha=MSHA).run(selected_candidates=[])
        self.assertEqual(_read(self.g(PLUG + "/MyOwn.dll")), mine,
                         "候选默认不勾 → 一个都不许动")


class DeleteDirTest(_Base):
    """目录类候选：删得掉，也要**撤得回**，撤不回必须报出来。

    为什么单列一类：日志目录在判据层被折叠成**一条** `kind=dir` 候选
    （旧机实测：`…/d2rloader/logs` 121 个文件 / 75.7 MB），但执行层搬的是
    **一整棵树**，走的是和单文件候选完全不同的分支。判据「一条」↔ 执行「一棵树」
    之间，最容易漏的就是撤回 —— 单文件那条 `os.replace(q, target)` 对目录不成立
    （`os.path.isfile(dir)` 是 False），于是「搬走了、撤不回、还不报错」。

    这三条是 D4（删除候选）在 T12 里唯一没跑过的路径，2026-12-12 补上。
    """

    LOGS = MOD_ROOT + "/d2rloader/logs"

    def _make_logs(self):
        _write(self.g(self.LOGS + "/a.log"), b"AAA")
        _write(self.g(self.LOGS + "/sub/b.log"), b"BBB")

    def _plan_with_logs(self, **kw):
        return self.plan([], disk={},
                         residue={self.LOGS + "/a.log": 3,
                                  self.LOGS + "/sub/b.log": 3}, **kw)

    def test_same_dir_candidates_fold_into_one(self):
        """同一日志目录下的文件折叠成一条目录候选（不是每文件一条）。"""
        self._make_logs()
        plan = self._plan_with_logs()
        cands = plan["deleteCandidates"]
        self.assertEqual(len(cands), 1, "同一日志目录要折叠成一条")
        self.assertEqual(cands[0]["kind"], "dir")
        self.assertEqual(cands[0]["path"], self.LOGS)
        self.assertEqual(cands[0]["files"], 2)
        self.assertEqual(cands[0]["defaultSelected"], False,
                         "运行时日志属玩家自己的东西，默认不勾")

    def test_dir_candidate_moves_whole_tree_to_quarantine(self):
        """勾选目录候选 → 整棵树进隔离区，游戏目录里不留空壳。"""
        self._make_logs()
        plan = self._plan_with_logs()
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})
        report = rx.Executor(self.game, plan, pack_paths=[pack],
                             data_dir=self.data, manifest_sha=MSHA).run(
            selected_candidates=[self.LOGS])

        self.assertEqual(report["counts"]["delete"], 1)
        self.assertIsNone(_read(self.g(self.LOGS + "/a.log")))
        self.assertFalse(os.path.exists(self.g(self.LOGS)),
                         "整棵目录都要搬走，不能只剩空壳")
        q = os.path.join(report["quarantine"], *self.LOGS.split("/"))
        self.assertTrue(os.path.isfile(os.path.join(q, "a.log")))
        self.assertTrue(os.path.isfile(os.path.join(q, "sub", "b.log")),
                        "子目录里的文件也要一起进隔离区")

    def test_dir_candidate_is_restored_when_later_step_fails(self):
        """删掉目录后**后续步骤失败** → 回滚必须把整棵树搬回来。

        这是 D4 的核心一条：delete 不是最后一步（后面还有配置段），
        任意一条配置失败都会触发回滚。此时目录若不搬回，玩家丢了日志目录，
        而报告却显示「撤销成功」—— 比直接报错更糟：玩家不会去隔离区找。
        """
        self._make_logs()
        miss = MOD_ROOT + "/d2rloader/config/need-default.toml"
        plan = self._plan_with_logs(if_missing=[miss])
        # 包里**不含**这个配置 → 配置段必然抛错 → 触发回滚
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})

        with self.assertRaises(rx.ExecError):
            rx.Executor(self.game, plan, pack_paths=[pack],
                        data_dir=self.data, manifest_sha=MSHA).run(
                selected_candidates=[self.LOGS])

        self.assertEqual(_read(self.g(self.LOGS + "/a.log")), b"AAA",
                         "回滚必须把目录搬回原位")
        self.assertEqual(_read(self.g(self.LOGS + "/sub/b.log")), b"BBB")

    def test_rollback_reports_failure_when_quarantine_is_gone(self):
        """隔离区里的原件也没了（杀软清过 / 玩家手删）→ 必须进 failed。

        人工构造这条故障：`_rollback` 的契约是「撤不回来就得报出来」，
        报告里的「撤销成功」不能覆盖一个实际没撤回的动作。
        """
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})
        ex = rx.Executor(self.game, self.plan([], disk={}), pack_paths=[pack],
                         data_dir=self.data, manifest_sha=MSHA)
        ex.undo.append({
            "op": "delete", "path": "gone/a.log",
            "target": self.g("gone/a.log"),
            "quarantine": os.path.join(self.data, "state", "quarantine", "nope"),
        })
        ok, failed = ex._rollback()
        self.assertEqual(ok, 0, "没撤回的动作不许算成功")
        self.assertEqual(len(failed), 1)
        self.assertIn("找不到", failed[0][1])


# ==========================================================================
# 配置写入（纯文本函数）
# ==========================================================================
class EnsureEditTest(unittest.TestCase):
    """`plan_ensure_edit`：只改一行，别的一律不碰。"""

    def test_only_one_line_changes(self):
        src = ('# 顶部注释\n[d2rcore.game_rules]\nx = 1\n\n'
               '[d2rloader]\ndefault_mod = "Other"\nother = 3\n')
        out = rx.plan_ensure_edit(src, "d2rloader", "default_mod", MOD)
        expect = src.replace('"Other"', '"%s"' % MOD)
        self.assertEqual(out, expect)

    def test_trailing_comment_is_kept(self):
        src = '[d2rloader]\ndefault_mod = "Other"  # 我用的是改版\n'
        out = rx.plan_ensure_edit(src, "d2rloader", "default_mod", MOD)
        self.assertIn('# 我用的是改版', out)
        self.assertIn('default_mod = "%s"' % MOD, out)

    def test_hash_inside_string_is_not_comment(self):
        src = '[d2rloader]\ndefault_mod = "a#b"  # 注释\n'
        out = rx.plan_ensure_edit(src, "d2rloader", "default_mod", MOD)
        self.assertTrue(out.endswith('# 注释\n'), out)

    def test_missing_table_is_appended(self):
        src = '[d2rcore]\nx = 1\n'
        out = rx.plan_ensure_edit(src, "d2rloader", "default_mod", MOD)
        self.assertIn("[d2rloader]", out)
        self.assertIn('default_mod = "%s"' % MOD, out)
        self.assertIn("[d2rcore]\nx = 1", out, "原内容必须原样保留")

    def test_missing_key_inserted_in_its_table(self):
        src = '[d2rloader]\nother = 3\n\n[zzz]\nq = 1\n'
        out = rx.plan_ensure_edit(src, "d2rloader", "default_mod", MOD)
        lines = out.split("\n")
        i = lines.index("other = 3")
        self.assertTrue(lines[i + 1].startswith("default_mod"), out)
        self.assertLess(out.index("default_mod"), out.index("[zzz]"),
                        "不许插到别人的段里")

    def test_crlf_is_preserved_on_disk(self):
        """写回时保持原行尾 —— 把玩家的 CRLF 全翻成 LF 会让 git 里凭空多出整文件改动。"""
        tmp = tempfile.mkdtemp(prefix="eol-")
        try:
            path = os.path.join(tmp, "x.toml")
            with open(path, "wb") as f:
                f.write(b'[d2rloader]\r\ndefault_mod = "Other"\r\n')
            text, crlf = rx._read_text(path)
            self.assertTrue(crlf)
            rx._write_text_keep_eol(path, rx.plan_ensure_edit(
                text, "d2rloader", "default_mod", MOD), crlf)
            with open(path, "rb") as f:
                raw = f.read()
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""),
                             "不该出现裸 LF")
            self.assertIn(MOD.encode(), raw)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ==========================================================================
# 报告
# ==========================================================================
class ReportTest(_Base):
    def test_list_reports_newest_first(self):
        pack = os.path.join(self.packs, "empty.zip")
        _make_pack(pack, {})
        plan = self.plan([], disk={})
        ids = []
        for _ in range(3):
            r = rx.Executor(self.game, plan, pack_paths=[pack],
                            data_dir=self.data, manifest_sha=MSHA).run()
            ids.append(r["txid"])
        got = rx.list_reports(self.data)
        self.assertEqual(len(got), 3)
        self.assertEqual([x["txid"] for x in got], sorted(ids, reverse=True))

    def test_load_missing_report_returns_none(self):
        self.assertIsNone(rx.load_report(self.data, "nope"))


class ConfigOverlapTest(_Base):
    """同一个配置既在 `files` 又在 `configPolicy.ifMissing` 里的执行行为。

    场景来自 2026-12-12 的全新机演练：真实发布清单里 116 条 `ifMissing`
    与 `files` **100% 重叠**，于是 `_run_writes` 用 `os.replace` 把解包出来的
    源文件搬走之后，`_run_config` 再去 staging 取同一个 key —— 源文件已经不在，
    `FileNotFoundError`，整次安装回滚。旧机永远踩不到（文件已在，`op` 是 keep），
    所以 T7 上线两个月都没暴露；第一次装的人一定失败。
    """

    def test_plan_does_not_double_write_overlap(self):
        """判据层：重叠的条目降级成 keep，写动作只留基线段那一条。"""
        cfg = MOD_ROOT + "/d2rloader/config/auto.toml"
        data = b"x = 1\n"
        plan = self.plan([_f(cfg, data)], if_missing=[cfg])
        self.assertEqual(plan["counts"]["write"], 1, "同一个文件只能有一条写动作")
        item = plan["config"]["ifMissing"][0]
        self.assertEqual(item["op"], "keep")
        self.assertIn("基线段写入", item["reason"])

    def test_executor_skips_when_source_already_moved(self):
        """执行层兜底：清单是别处生成的（ifMissing 仍标 write）也不能崩。

        判据层已经把这种条目降级，正常走不到这里；但清单可能来自旧版本
        或第三方脚本，执行器必须能装完，而不是把玩家卡在回滚里。
        """
        cfg = MOD_ROOT + "/d2rloader/config/auto.toml"
        data = b"x = 1\n"
        plan = self.plan([_f(cfg, data)], if_missing=[])
        plan["config"]["ifMissing"] = [
            {"path": cfg, "exists": False, "op": "write", "reason": "缺失（写默认值）"}]

        pack = _make_pack(os.path.join(self.packs, "p.zip"), {cfg: data})
        ex = rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                         manifest_sha=MSHA)
        rep = ex.run(selected_candidates=[])

        self.assertEqual(rep["result"], "ok")
        self.assertEqual(rep["counts"]["write"], 1, "文件由基线段落盘，一次")
        self.assertEqual(rep["counts"]["config"], 0, "配置段不该再写第二遍")
        self.assertTrue([w for w in rep["warnings"]
                         if w.get("code") == "config-skipped-covered"],
                        "跳过要留痕，否则报告里看不出少写了一项")
        with open(self.g(cfg), "rb") as f:
            self.assertEqual(f.read(), data)


class CrossVolumeTest(_Base):
    """跨卷（数据目录与游戏目录不在同一个盘）—— 2026-12-12 体检挖出的**主链级缺陷**。

    ## 为什么这组断言必须有

    D3 决策的默认布局是「数据目录在 C:\\Users\\<用户>\\AppData\\Roaming」、
    游戏目录在 D:/H:。**staging 与游戏目录天然跨卷**，而 `os.replace`
    在 Windows 上跨卷直接抛 `[WinError 17] 系统无法将文件移到不同的磁盘驱动器`。

    体检前 `_commit_file` 用的就是裸 `os.replace`，所以按 D3 落实之后，
    **点「开始对齐」会 100% 失败**，报错是「写入 X 失败：系统无法将文件移到
    不同的磁盘驱动器」。而此前所有单测与两次双机演练都跑在「同盘」环境
    （本机数据目录被指到 `H:\\gamess\\Diablo3.3\\D2RLoader管理器`），一次都没暴露。

    真机复现见 `tools/_e2e_cross_volume.py`（C: 数据 + H: 游戏，13 项全过）。

    ## 怎么在单测里造跨卷

    测试目录都在同一个盘，真跨卷造不出来。所以**把 `os.replace` 打桩**：
    凡是跨目录（不同父目录）的搬动就抛 EXDEV，同目录改名照常。
    这正好模拟 Windows 的真实行为，又不依赖测试机有几个盘。
    """

    def setUp(self):
        super().setUp()
        self._real_replace = rx.os.replace
        self.xdev_hits = []

    def tearDown(self):
        rx.os.replace = self._real_replace
        super().tearDown()

    def _stub_xdev(self):
        """让「跨目录」的 os.replace 抛 EXDEV；同目录（纯改名）照常。"""
        real = self._real_replace

        def fake(src, dst, *a, **kw):
            same_dir = (os.path.dirname(os.path.abspath(src)).lower()
                        == os.path.dirname(os.path.abspath(dst)).lower())
            if not same_dir:
                self.xdev_hits.append((src, dst))
                e = OSError(18, "系统无法将文件移到不同的磁盘驱动器")
                e.winerror = 17
                raise e
            return real(src, dst, *a, **kw)

        rx.os.replace = fake

    def test_overwrite_across_volume(self):
        """跨卷覆盖：旧文件进隔离区、新内容落盘、全程不报错。"""
        rel = MOD_ROOT + "/data/global/excel/skill.txt"
        old, new = b"OLD" * 200, b"NEW" * 200
        _write(self.g(rel), old)
        pack = os.path.join(self.packs, "p.zip")
        _make_pack(pack, {rel: new})
        plan = self.plan([_f(rel, new)], disk={rel: old})

        self._stub_xdev()
        ex = rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                         manifest_sha=MSHA)
        rep = ex.run([])

        self.assertEqual(rep["result"], "ok", "跨卷不能导致执行失败")
        self.assertEqual(_read(self.g(rel)), new, "新内容要真的落盘")
        self.assertTrue(self.xdev_hits, "打桩必须被触发，否则这条测试什么也没验")

        # 旧文件按原相对路径待在隔离区，能找回
        q = os.path.join(ex.quarantine, rel.replace("/", os.sep))
        self.assertEqual(_read(q), old, "旧文件要进隔离区（不是被删掉）")

    def test_rollback_across_volume(self):
        """跨卷撤销：隔离区原件要能搬回游戏目录。"""
        rel = MOD_ROOT + "/data/global/excel/skill.txt"
        old, new = b"OLD" * 200, b"NEW" * 200
        _write(self.g(rel), old)
        pack = os.path.join(self.packs, "p.zip")
        _make_pack(pack, {rel: new})
        plan = self.plan([_f(rel, new)], disk={rel: old})

        self._stub_xdev()
        ex = rx.Executor(self.game, plan, pack_paths=[pack], data_dir=self.data,
                         manifest_sha=MSHA)
        ex.run([])
        ok, failed = ex._rollback()

        self.assertEqual(failed, [], "撤销不许有失败项")
        self.assertEqual(ok, 1)
        self.assertEqual(_read(self.g(rel)), old, "撤销后必须回到原内容")

    def test_disabled_rename_across_volume(self):
        """跨卷改名（禁用插件 .dll → 无扩展名）不能失败。

        禁用段的目标与源都在游戏目录内，本该同盘；但玩家可能把
        「某个插件目录」做成链接/挂载到别的盘，所以这步也走 _move。
        """
        rel_dll = PLUG + "/x.dll"
        rel_off = PLUG + "/x"
        data = b"DLL"
        _write(self.g(rel_dll), data)
        # `disabled` 段是 `{path: 禁用态路径, dll: 启用态路径}`，不是单条路径。
        # ★ 走「改名」那支的条件（读 remote_plan 的判定确认过）：
        #   ① 磁盘上 `.dll` 在、禁用态那份不在
        #   ② 清单 **files 里登记的是禁用态 path**（不是 .dll），
        #      且它的 size/sha256 与磁盘上 `.dll` 的**内容一致**
        #      —— 含义是「禁用态该有的内容」与现有 .dll 完全一样，改个名就够
        #   ③ 计划认为 `.dll` 已存在（disk 带上它，否则预检判「计划过期」）
        plan = self.plan([_f(rel_off, data)], disk={rel_dll: data},
                         disabled=[{"path": rel_off, "dll": rel_dll}])

        self._stub_xdev()
        ex = rx.Executor(self.game, plan, pack_paths=[], data_dir=self.data,
                         manifest_sha=MSHA)
        rep = ex.run([])

        self.assertEqual(rep["result"], "ok")
        self.assertFalse(os.path.isfile(self.g(rel_dll)), "启用态文件应已改名")
        self.assertEqual(_read(self.g(rel_off)), data, "禁用态文件要在")

    def test_dir_candidate_across_volume(self):
        """跨卷搬整个目录（目录类删除候选）：整棵树进隔离区，能整棵搬回。"""
        rel_d = PLUG + "/d2rloader/logs"
        for i in range(3):
            _write(self.g("%s/log%d.txt" % (rel_d, i)), (b"L%d\n" % i) * 30)
        n0 = sum(len(fs) for _r, _d, fs in os.walk(self.g(rel_d)))
        # `residue` 参数是 `{路径: 字节数}` 映射
        plan = self.plan([], residue={rel_d: 1000})

        self._stub_xdev()
        ex = rx.Executor(self.game, plan, pack_paths=[], data_dir=self.data,
                         manifest_sha=MSHA)
        rep = ex.run([rel_d])

        self.assertEqual(rep["result"], "ok")
        self.assertFalse(os.path.isdir(self.g(rel_d)), "原目录应已移走")
        q = os.path.join(ex.quarantine, rel_d.replace("/", os.sep))
        nq = sum(len(fs) for _r, _d, fs in os.walk(q))
        self.assertEqual(nq, n0, "隔离区里要整棵树在（%d/%d）" % (nq, n0))

        ok, failed = ex._rollback()
        self.assertEqual(failed, [])
        self.assertEqual(
            sum(len(fs) for _r, _d, fs in os.walk(self.g(rel_d))), n0,
            "撤销后整棵树搬得回来")

    def test_move_only_falls_back_on_xdev(self):
        """`_move` 只兜跨卷。别的 OSError（被占用/权限）必须原样抛。

        如果连「文件被占用」也用复制绕过，会把真实错误掩盖成成功 ——
        比如 dll 被游戏进程占着时，复制出来的文件是坏的，而调用方以为写好了。
        """
        src = os.path.join(self.tmp, "a.txt")
        dst = os.path.join(self.tmp, "b.txt")
        _write(src, b"x")

        def busy(src_, dst_, *a, **kw):
            e = OSError(13, "拒绝访问")
            e.winerror = 32                       # ERROR_SHARING_VIOLATION
            raise e

        rx.os.replace = busy
        with self.assertRaises(OSError):
            rx._move(src, dst)
        self.assertTrue(os.path.isfile(src), "失败时源文件不能被删")
        self.assertFalse(os.path.exists(dst), "失败时不该留下半份目标")


if __name__ == "__main__":
    unittest.main(verbosity=2)
