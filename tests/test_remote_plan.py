# -*- coding: utf-8 -*-
"""remote_plan（T5 对齐计划）测试 —— 只读纯函数，不联网、不写游戏目录。

## 为什么这些断言必须存在

计划判错的后果不是「报个错」，而是**玩家环境被改坏且说不清改了什么**：

1. **把禁用态文件当「清单外多余」** → 候选里出现 `plugins/AutoGoldPickup`，
   玩家一勾，禁用记录被删；下次对齐又把 `.dll` 装回来 → 「我明明关掉的插件又开了」。
   这是可行性评审里的 P0，本文件用 `test_disabled_files_never_extra_candidates` 钉住。
2. **声明删除的文件留在「疑似多余」组** → 默认不勾，于是永远不删；而它又在清单外，
   下次对齐继续出现，界面永远是「有 N 项待处理」。
3. **禁用段排到基线写入之前** → 基线写 `x`、禁用改名 `x.dll`→`x` 会把刚写的覆盖掉。
   本文件钉「禁用段只做幂等动作」+「改名能省下的下载被算出来」。
4. **保留记忆不绑清单指纹** → 发布新版本后，玩家上次「保留」的旧文件永远不再提示，
   而新清单可能正是要求删它。`test_keep_memory_bound_to_manifest_sha` 钉住。
5. **`ifMissing` 的配置被当成「要写」** → 玩家调过的参数每次对齐都被重置。

## 断言分组

- 三段划分：基线 / 增量 / 禁用，各自只收该收的
- 写与不写：缺失、大小不符、同大小内容不符、只比大小模式
- 禁用幂等与三种形态：已禁用 / 只有 .dll（内容一致→改名)/(内容不一致→隔离) / 两份都在
- 候选分组与默认勾选
- 保留记忆：命中即不出现在候选、换清单即重新出现、清空、坏文件
- 配置段：存在即保留、缺失即写、ensure 校准判定（含读不出）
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

from configview import remote_manifest as rm  # noqa: E402
from configview import remote_plan as rp  # noqa: E402

MOD = "Eastern_Sun_Resurrected"
MOD_ROOT = "mods/%s" % MOD
PLUG = MOD_ROOT + "/d2rloader/plugins"
SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64


def _f(path, size=100, sha=SHA_A):
    rel = rm.validate_rel(path)
    return {"path": rel, "size": size, "sha256": sha}


def _disk(path, size=100, sha=SHA_A):
    rel = rm.validate_rel(path)
    return {rm.norm_key(rel): {"path": rel, "size": size, "sha256": sha}}


def _manifest(files, *, deleted=(), disabled=(), delta=None, if_missing=(),
              ensure=None, patch="1.0.0", fv=rm.MANIFEST_FORMAT, mod=MOD):
    return {
        "formatVersion": fv,
        "esrVersion": "3.3.04",
        "patchVersion": patch,
        "createdUtc": "2026-12-11T00:00:00Z",
        "mod": {"name": mod, "root": "mods/%s" % mod,
                "globalPluginsRoot": rm.GLOBAL_PLUGIN_ROOT},
        "files": list(files),
        "deleted": list(deleted),
        "disabled": list(disabled),
        "configPolicy": {"ifMissing": list(if_missing),
                         "ensure": ensure if ensure is not None else []},
        "delta": delta or {"changed": [], "added": []},
    }


def _plan(doc, disk, *, sha="s" * 64, game=None, ignore=None, mode="hash"):
    return rp.build_plan(doc, {"managed": disk, "residue": {}, "errors": [],
                              "scanned": len(disk), "residueTruncated": False},
                         manifest_sha=sha, game_dir=game or tempfile.gettempdir(),
                         ignore=ignore, mode=mode)


class SegmentTest(unittest.TestCase):
    """三段划分：哪些动作进基线、哪些进增量。"""

    def test_baseline_and_delta_split_by_manifest_delta(self):
        doc = _manifest(
            [_f("D2RCore.dll"), _f(PLUG + "/new.dll", sha=SHA_B)],
            delta={"changed": [], "added": [PLUG + "/new.dll"]})
        plan = _plan(doc, {})
        base = [a["path"] for a in plan["segments"][rp.SEG_BASELINE]]
        dlt = [a["path"] for a in plan["segments"][rp.SEG_DELTA]]
        self.assertEqual(base, ["D2RCore.dll"])
        self.assertEqual(dlt, [PLUG + "/new.dll"])
        self.assertEqual(plan["counts"]["baseline"], 1)
        self.assertEqual(plan["counts"]["delta"], 1)

    def test_changed_bucket_counts_as_delta(self):
        path = MOD_ROOT + "/data/global/excel/uniqueitems.txt"
        doc = _manifest([_f(path)], delta={"changed": [path], "added": []})
        plan = _plan(doc, _disk(path, sha=SHA_C))     # 磁盘内容不符
        self.assertEqual([a["path"] for a in plan["segments"][rp.SEG_DELTA]], [path])
        self.assertEqual(plan["segments"][rp.SEG_DELTA][0]["reason"][:4], "内容不符")

    def test_up_to_date_produces_no_action(self):
        doc = _manifest([_f("D2RCore.dll")])
        plan = _plan(doc, _disk("D2RCore.dll"))
        self.assertEqual(plan["counts"]["write"], 0)
        self.assertEqual(plan["counts"]["upToDate"], 1)
        self.assertTrue(plan["clean"])


class WriteDetectionTest(unittest.TestCase):
    """写与不写：三种不一致都要被抓到，且带上「磁盘现状」。"""

    def test_missing_file(self):
        doc = _manifest([_f("d2rloader.mpq", size=5000)])
        plan = _plan(doc, {})
        act = plan["segments"][rp.SEG_BASELINE][0]
        self.assertEqual(act["op"], "write")
        self.assertEqual(act["reason"], "缺失")
        self.assertIsNone(act["have"])
        self.assertEqual(plan["counts"]["bytesToWrite"], 5000)

    def test_size_mismatch_reports_both_sides(self):
        doc = _manifest([_f("D2RCore.dll", size=100)])
        plan = _plan(doc, _disk("D2RCore.dll", size=99))
        act = plan["segments"][rp.SEG_BASELINE][0]
        self.assertIn("99", act["reason"])
        self.assertIn("100", act["reason"])
        self.assertEqual(act["have"]["size"], 99)

    def test_same_size_different_hash_is_caught(self):
        # 510 个文件是「size 相同、内容被改」——只比大小会漏掉这一整批
        doc = _manifest([_f("D2RCore.dll", size=100, sha=SHA_A)])
        plan = _plan(doc, _disk("D2RCore.dll", size=100, sha=SHA_B))
        self.assertEqual(plan["counts"]["write"], 1)
        self.assertIn("内容被改过", plan["segments"][rp.SEG_BASELINE][0]["reason"])

    def test_size_only_mode_misses_hash_change_but_warns(self):
        doc = _manifest([_f("D2RCore.dll", size=100, sha=SHA_A)])
        plan = _plan(doc, _disk("D2RCore.dll", size=100, sha=SHA_B), mode="size")
        self.assertEqual(plan["counts"]["write"], 0)
        codes = [w["code"] for w in plan["warnings"]]
        self.assertIn("size-only", codes)


class DisabledEnforcementTest(unittest.TestCase):
    """禁用表强制：幂等 + 三种磁盘形态。"""

    def _disabled(self):
        return [{"path": PLUG + "/AutoGoldPickup",
                 "dll": PLUG + "/AutoGoldPickup.dll",
                 "bothPresent": False, "mode": "renamed"}]

    def test_already_disabled_is_idempotent(self):
        doc = _manifest([_f(PLUG + "/AutoGoldPickup", size=10, sha=SHA_B)],
                        disabled=self._disabled())
        plan = _plan(doc, _disk(PLUG + "/AutoGoldPickup", size=10, sha=SHA_B))
        self.assertEqual(plan["segments"][rp.SEG_DISABLED], [])
        self.assertEqual(plan["counts"]["write"], 0)
        self.assertTrue(plan["clean"], "已对齐的机器重复跑必须零动作")

    def test_dll_only_with_matching_content_becomes_rename(self):
        # .dll 的内容与「禁用态应有内容」一致 → 改名即可，不必下一份同样的字节
        path, dll = PLUG + "/AutoGoldPickup", PLUG + "/AutoGoldPickup.dll"
        doc = _manifest([_f(path, size=10, sha=SHA_B)], disabled=self._disabled())
        plan = _plan(doc, _disk(dll, size=10, sha=SHA_B))
        acts = plan["segments"][rp.SEG_DISABLED]
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts[0]["op"], "rename")
        self.assertEqual(acts[0]["path"], path)
        self.assertEqual(acts[0]["target"], dll)
        self.assertEqual(plan["counts"]["write"], 0, "改名能满足这条基线写入，不该再写一遍")
        self.assertEqual(plan["counts"]["avoidedDownloadBytes"], 10)

    def test_dll_only_with_wrong_content_keeps_write_and_quarantines(self):
        path, dll = PLUG + "/AutoGoldPickup", PLUG + "/AutoGoldPickup.dll"
        doc = _manifest([_f(path, size=10, sha=SHA_B)], disabled=self._disabled())
        plan = _plan(doc, _disk(dll, size=10, sha=SHA_A))
        self.assertEqual(plan["counts"]["write"], 1, "内容不符，必须从清单补正确文件")
        acts = plan["segments"][rp.SEG_DISABLED]
        self.assertEqual([a["op"] for a in acts], ["quarantine"])
        self.assertEqual(acts[0]["path"], dll)

    def test_both_present_quarantines_dll(self):
        path, dll = PLUG + "/AutoGoldPickup", PLUG + "/AutoGoldPickup.dll"
        spec = self._disabled()
        spec[0]["bothPresent"] = True
        doc = _manifest([_f(path, size=10, sha=SHA_B)], disabled=spec)
        disk = {}
        disk.update(_disk(path, size=10, sha=SHA_B))
        disk.update(_disk(dll, size=10, sha=SHA_B))
        plan = _plan(doc, disk)
        acts = plan["segments"][rp.SEG_DISABLED]
        self.assertEqual([a["op"] for a in acts], ["quarantine"])
        self.assertIn("实际是启用的", acts[0]["reason"])
        codes = [w["code"] for w in plan["warnings"]]
        self.assertIn("both-present", codes)

    def test_neither_present_is_only_a_warning(self):
        doc = _manifest([_f(PLUG + "/AutoGoldPickup", size=10, sha=SHA_B)],
                        disabled=self._disabled())
        plan = _plan(doc, {})
        self.assertEqual(plan["segments"][rp.SEG_DISABLED], [])
        codes = [w["code"] for w in plan["warnings"]]
        self.assertIn("disabled-missing", codes)
        self.assertEqual(plan["counts"]["write"], 1, "基线段会补回禁用态文件")


class CandidateTest(unittest.TestCase):
    """两组删除候选：内容、默认勾选、以及那条 P0 排除。"""

    def test_disabled_files_never_extra_candidates(self):
        # ★ P0：禁用态文件不在清单 files 里（清单里是 .dll 那条的兄弟形态），
        #   若不显式排除，会被判「清单外」→ 默认不勾也仍然是候选，
        #   玩家勾了就等于删掉禁用记录
        path, dll = PLUG + "/StashSearch", PLUG + "/StashSearch.dll"
        doc = _manifest([_f(PLUG + "/StashSearch.dll2")],
                        disabled=[{"path": path, "dll": dll,
                                   "bothPresent": False, "mode": "renamed"}])
        plan = _plan(doc, _disk(path, size=7))
        paths = [c["path"] for c in plan["deleteCandidates"]]
        self.assertNotIn(path, paths)
        self.assertEqual(plan["counts"]["extra"], 0)

    def test_deleted_path_is_declared_not_extra(self):
        path = PLUG + "/chronicle.dll"
        doc = _manifest([], deleted=[{"path": path, "reason": "改版关闭"}])
        plan = _plan(doc, _disk(path, size=5))
        self.assertEqual([c["path"] for c in plan["deleteCandidates"]], [path])
        self.assertEqual(plan["deleteCandidates"][0]["group"], rp.GROUP_DECLARED)
        self.assertTrue(plan["deleteCandidates"][0]["defaultSelected"],
                        "声明删除组默认必须勾上")
        self.assertEqual(plan["counts"]["extra"], 0)

    def test_declared_already_absent_is_not_a_candidate(self):
        doc = _manifest([], deleted=[{"path": PLUG + "/gone.dll", "reason": "x"}])
        plan = _plan(doc, {})
        self.assertEqual(plan["deleteCandidates"], [])
        self.assertTrue(plan["clean"])

    def test_extra_group_not_selected_by_default(self):
        doc = _manifest([_f("D2RCore.dll")])
        plan = _plan(doc, dict(_disk("D2RCore.dll"),
                               **{rm.norm_key(PLUG + "/MyOwn.dll"):
                                  {"path": PLUG + "/MyOwn.dll", "size": 9, "sha256": ""}}))
        extra = [c for c in plan["deleteCandidates"] if c["group"] == rp.GROUP_EXTRA]
        self.assertEqual(len(extra), 1)
        self.assertFalse(extra[0]["defaultSelected"],
                         "可能是玩家自装的插件，默认不能勾")
        groups = {g["key"]: g for g in plan["deleteGroups"]}
        self.assertFalse(groups[rp.GROUP_EXTRA]["defaultSelected"])

    def test_residue_runtime_logs_collapsed_into_one_dir(self):
        logs = MOD_ROOT + "/d2rloader/logs"
        disk = {"managed": {}, "errors": [], "scanned": 0,
                "residue": {
                    rm.norm_key(logs + "/a.log"): {"path": logs + "/a.log",
                                                    "size": 10, "sha256": ""},
                    rm.norm_key(logs + "/b.log"): {"path": logs + "/b.log",
                                                    "size": 20, "sha256": ""},
                }, "residueTruncated": False}
        plan = rp.build_plan(_manifest([]), disk, manifest_sha="s" * 64,
                             game_dir=tempfile.gettempdir())
        cands = [c for c in plan["deleteCandidates"] if c["group"] == rp.GROUP_RESIDUE]
        self.assertEqual(len(cands), 1, "121 个日志要折叠成一条，不能逐条列")
        self.assertEqual(cands[0]["path"], logs)
        self.assertEqual(cands[0]["kind"], "dir")
        self.assertEqual(cands[0]["files"], 2)
        self.assertEqual(cands[0]["bytes"], 30)
        self.assertFalse(cands[0]["defaultSelected"])

    def test_residue_file_outside_runtime_dir_listed_individually(self):
        bak = MOD_ROOT + "/data/global/excel/uniqueitems.txt.bak165"
        disk = {"managed": {}, "errors": [], "scanned": 0,
                "residue": {rm.norm_key(bak): {"path": bak, "size": 77,
                                               "sha256": ""}},
                "residueTruncated": False}
        plan = rp.build_plan(_manifest([]), disk, manifest_sha="s" * 64,
                             game_dir=tempfile.gettempdir())
        cands = plan["deleteCandidates"]
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["kind"], "file")
        self.assertEqual(cands[0]["bytes"], 77)

    def test_all_groups_summarized(self):
        plan = _plan(_manifest([]), {})
        self.assertEqual([g["key"] for g in plan["deleteGroups"]],
                         [rp.GROUP_DECLARED, rp.GROUP_RESIDUE, rp.GROUP_EXTRA])

    # ---- 2026-12-12：Unity `*.meta`（HTTP 缓存元数据）三处口径 ----
    #
    # 真机实测：esr-wiki-overlay 的 46 个 .meta 里 15 个在玩家进游戏后被
    # Unity 重写（远端 ETag 变了），主体文件 840 个全部原样。
    # 口径：.meta 随包发（首次安装要初值）但对齐不比对、不进清理候选。

    def test_meta_files_not_compared_by_plan(self):
        """清单里的 .meta 不产生写动作，也不计入 up_to_date / files。"""
        htm = PLUG + "/esr-wiki-overlay/locale-zhCN-web-armors.htm"
        meta = htm + ".meta"
        # 磁盘上没有 .meta（模拟 Unity 还没写过 / 被删了）—— 计划必须当没看见
        doc = _manifest([_f(htm), _f(meta)])
        plan = _plan(doc, _disk(htm))           # managed 只放主体文件
        seg = plan["segments"]
        self.assertEqual(seg[rp.SEG_BASELINE] + seg[rp.SEG_DELTA], [],
                         "磁盘上没有 .meta 也不许判「缺失」而重写")
        self.assertTrue(plan["clean"])
        self.assertEqual(plan["counts"]["files"], 1,
                         "分母不含 runtime 产物（46 个 .meta 不算「待比对」）")
        self.assertEqual(plan["counts"]["runtimeOutputs"], 1)
        self.assertEqual(plan["counts"]["upToDate"], 1)

    def test_meta_files_are_not_delete_candidates(self):
        """`.meta` 出现在 residue 里也不进清理候选 —— 删了下次进游戏整批重下。

        真实链路里 _scan_residue 已经不收 .meta；这里是最后一道防线：
        就算别处把 .meta 塞进了 residue（旧快照 / 保留记忆 / 未来改动），
        _residue_candidates 也不许把它列成候选。
        """
        meta = PLUG + "/esr-wiki-overlay/x.htm.meta"
        log = MOD_ROOT + "/d2rloader/logs/p.log"
        bak = MOD_ROOT + "/data/global/excel/x.bak165"
        disk = {"managed": {}, "errors": [], "scanned": 0,
                "residue": {
                    rm.norm_key(meta): {"path": meta, "size": 46, "sha256": ""},
                    rm.norm_key(log): {"path": log, "size": 100, "sha256": ""},
                    rm.norm_key(bak): {"path": bak, "size": 50, "sha256": ""},
                }, "residueTruncated": False}
        plan = rp.build_plan(_manifest([]), disk, manifest_sha="s" * 64,
                             game_dir=tempfile.gettempdir())
        paths = [c["path"] for c in plan["deleteCandidates"]]
        self.assertNotIn(meta, paths, ".meta 不是垃圾，删了 Unity 会整批重下")
        # 日志折叠成目录条目；备份逐文件列出
        self.assertIn(MOD_ROOT + "/d2rloader/logs", paths)
        self.assertIn(bak, paths)

    def test_meta_files_still_packaged(self):
        """`.meta` 必须能进清单（首次安装要初值）—— 打包口径不变。"""
        self.assertTrue(rm.is_runtime_output(PLUG + "/x/x.htm.meta"))
        self.assertFalse(rm.is_residue(PLUG + "/x/x.htm.meta"),
                         ".meta 不是备份，打包不能排除它")
        self.assertFalse(rm.is_runtime_log(PLUG + "/x/x.htm.meta"),
                         "只有日志才进清理候选；.meta 不是日志")


class CleanTest(unittest.TestCase):
    def test_clean_requires_pending_config_too(self):
        doc = _manifest([_f("D2RCore.dll")],
                        ensure=[{"path": "d2rloader/config/d2rloader.toml",
                                 "table": "d2rloader", "key": "default_mod",
                                 "value": MOD}])
        plan = _plan(doc, _disk("D2RCore.dll"))     # 配置文件不存在 → 读不出 → 要校准
        self.assertFalse(plan["clean"])
        self.assertEqual(plan["config"]["ensure"][0]["op"], "set")

    def test_optional_candidates_do_not_block_clean(self):
        # 一台完全对齐的机器上也会有「备份/日志」这类可选清理项；
        # 若把它们算进「需要对齐」，界面会永远显示需要处理
        bak = MOD_ROOT + "/data/x.txt.bak"
        disk = {"managed": _disk("D2RCore.dll"), "errors": [], "scanned": 1,
                "residue": {rm.norm_key(bak): {"path": bak, "size": 9,
                                               "sha256": ""}},
                "residueTruncated": False}
        plan = rp.build_plan(_manifest([_f("D2RCore.dll")]), disk,
                             manifest_sha="s" * 64, game_dir=tempfile.gettempdir())
        self.assertEqual(plan["counts"]["candidates"], 1)
        self.assertTrue(plan["clean"], "没有必须做的动作就是 clean，候选是可选清理")


class ConfigTest(unittest.TestCase):
    """配置段：存在即保留（保护玩家参数）、缺失即写默认、ensure 只报不改。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="plancfg-")
        self.cfg = os.path.join(self.dir, "d2rloader", "config")
        os.makedirs(self.cfg, exist_ok=True)
        self.toml = os.path.join(self.cfg, "d2rloader.toml")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write_toml(self, text):
        with open(self.toml, "w", encoding="utf-8") as f:
            f.write(text)

    def test_if_missing_existing_file_is_kept(self):
        rel = MOD_ROOT + "/d2rloader/config/auto.toml"
        doc = _manifest([_f(rel)], if_missing=[rel])
        plan = _plan(doc, _disk(rel), game=self.dir)
        item = plan["config"]["ifMissing"][0]
        self.assertTrue(item["exists"])
        self.assertEqual(item["op"], "keep")
        self.assertIn("不覆盖", item["reason"])
        self.assertEqual(plan["counts"]["write"], 0)

    def test_if_missing_edited_file_is_not_rewritten(self):
        """玩家改过的配置**不能被对齐冲掉** —— T7 一执行就是真事故。

        判据必须锚在「文件是否存在」，不能锚在「内容是否相符」：
        逐字节比对对被改过的配置必然判「内容不符」→ 产出写动作 → 执行层照做
        → 每次对齐都把玩家调过的参数重置成默认值，而清单里写的是「存在即保留」。
        这条在 T5 只出计划时看不出来（不写盘），必须在这里钉住。
        """
        rel = MOD_ROOT + "/d2rloader/config/auto.toml"
        doc = _manifest([_f(rel, size=100, sha=SHA_A)], if_missing=[rel])
        plan = _plan(doc, _disk(rel, size=100, sha=SHA_B), game=self.dir)
        self.assertEqual(plan["counts"]["write"], 0)
        self.assertEqual(plan["segments"]["baseline"], [])
        self.assertEqual(plan["segments"]["delta"], [])
        self.assertEqual(plan["config"]["preservedEdits"], [rel])
        self.assertEqual(plan["counts"]["editsPreserved"], 1)
        self.assertTrue(plan["clean"], "玩家改过配置不等于机器需要对齐")

    def test_if_missing_missing_file_is_written(self):
        """缺失的配置仍然会写 —— 但由**基线**写，配置段不再重复发一次写动作。

        ★ 2026-12-12 改：原来这里断言 `config.ifMissing[0].op == "write"`，等于把
        「同一个文件写两遍」写成了规格。清单的不变量是「ifMissing 必须在 files 里」
        （见 test_remote_manifest），于是这条路径**必然**同时被两段写：
        基线段 `os.replace` 把解包源搬走后，配置段再取就是 FileNotFoundError。
        全新机演练实测 116 条 100% 重叠 → 第一次安装必定失败；旧机永远踩不到。
        """
        rel = MOD_ROOT + "/d2rloader/config/auto.toml"
        doc = _manifest([_f(rel)], if_missing=[rel])
        plan = _plan(doc, {}, game=self.dir)
        item = plan["config"]["ifMissing"][0]
        self.assertEqual(item["op"], "keep")
        self.assertIn("基线段写入", item["reason"])
        # 文件还是要落的：一次，走基线
        self.assertEqual(plan["counts"]["write"], 1)
        self.assertEqual([x["path"] for x in plan["segments"]["baseline"]], [rel])
        # 计划要说清为什么不再单独补，否则下次改的人会以为这是漏写
        self.assertTrue([w for w in plan["warnings"]
                         if w.get("code") == "config-also-in-files"])

    def test_ensure_reports_current_value_and_set(self):
        rel = "d2rloader/config/d2rloader.toml"
        self._write_toml('[d2rloader]\ndefault_mod = "SomeOtherMod"\n')
        doc = _manifest([_f("D2RCore.dll")],
                        ensure=[{"path": rel, "table": "d2rloader",
                                 "key": "default_mod", "value": MOD}])
        plan = _plan(doc, _disk("D2RCore.dll"), game=self.dir)
        item = plan["config"]["ensure"][0]
        self.assertEqual(item["op"], "set")
        self.assertEqual(item["current"], "SomeOtherMod")
        self.assertTrue(item["readable"])
        self.assertIn("SomeOtherMod", item["reason"])

    def test_ensure_ok_when_value_matches(self):
        rel = "d2rloader/config/d2rloader.toml"
        self._write_toml('[d2rloader]\ndefault_mod = "%s"\n' % MOD)
        doc = _manifest([_f("D2RCore.dll")],
                        ensure=[{"path": rel, "table": "d2rloader",
                                 "key": "default_mod", "value": MOD}])
        plan = _plan(doc, _disk("D2RCore.dll"), game=self.dir)
        self.assertEqual(plan["config"]["ensure"][0]["op"], "ok")
        self.assertTrue(plan["clean"])

    def test_ensure_path_is_never_whole_file_rewritten(self):
        """根级 `d2rloader.toml` 属于玩家：切模组改了 `default_mod` ≠ 「要整文件覆盖」。

        这台文件的实况：9,329 字节、装着全部 `[d2rcore.*]` 规则，而启动器切模组
        只改 `default_mod` 一个键。若按「sha256 不符 → 写」处理，玩家一点「切换模组」，
        下次对齐就把整份文件换成包里的默认值 —— 玩家调过的核心规则全部归零，
        且界面上看不出发生了什么（清单说「配置已就位」）。
        """
        rel = "d2rloader/config/d2rloader.toml"
        self._write_toml('[d2rcore.game_rules]\nx = 1\n\n[d2rloader]\n'
                         'default_mod = "SomeOtherMod"\n')
        doc = _manifest([_f(rel, size=100, sha=SHA_A)],
                        ensure=[{"path": rel, "table": "d2rloader",
                                 "key": "default_mod", "value": MOD}])
        plan = _plan(doc, _disk(rel, size=100, sha=SHA_B), game=self.dir)
        self.assertEqual(plan["counts"]["write"], 0,
                         "整文件覆盖会把玩家改过的 [d2rcore.*] 全部归零")
        self.assertEqual(plan["config"]["ensure"][0]["op"], "set")
        self.assertIn(rel, plan["config"]["preservedEdits"])
        self.assertFalse(plan["clean"], "default_mod 还要校准，所以不算已对齐")

    def test_ensure_unreadable_treated_as_need_fix(self):
        rel = "d2rloader/config/d2rloader.toml"
        self._write_toml("this is not toml [\n")
        doc = _manifest([_f("D2RCore.dll")],
                        ensure=[{"path": rel, "table": "d2rloader",
                                 "key": "default_mod", "value": MOD}])
        plan = _plan(doc, _disk("D2RCore.dll"), game=self.dir)
        item = plan["config"]["ensure"][0]
        self.assertEqual(item["op"], "set",
                         "读不出内容时必须假定不符合：假定符合会让改版根本不加载")
        self.assertFalse(item["readable"])


class IgnoreMemoryTest(unittest.TestCase):
    """保留记忆：绑定清单指纹、命中即不出现在候选、可清空、坏文件不炸。"""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="planignore-")
        self.store = os.path.join(self.dir, "state", "remoteignore.json")
        self.path = PLUG + "/MyOwn.dll"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _disk(self):
        return {rm.norm_key(self.path): {"path": self.path, "size": 9,
                                         "sha256": ""}}

    def test_keep_removes_from_candidates(self):
        rp.remember_keep([self.path], manifest_sha="s" * 64, store_path=self.store)
        ignore = rp.load_ignore(self.store)
        plan = _plan(_manifest([]), self._disk(), ignore=ignore)
        self.assertEqual(plan["deleteCandidates"], [], "保留过的文件不该再出现在候选里")
        self.assertEqual(plan["counts"]["ignoredByMemory"], 1)
        self.assertTrue(plan["clean"])

    def test_keep_memory_bound_to_manifest_sha(self):
        # 发布新版本（清单 sha 变了）→ 旧保留决定失效，文件重新出现让人复核
        rp.remember_keep([self.path], manifest_sha="s" * 64, store_path=self.store)
        ignore = rp.load_ignore(self.store)
        plan = _plan(_manifest([]), self._disk(), ignore=ignore,
                     sha="n" * 64)
        self.assertEqual([c["path"] for c in plan["deleteCandidates"]], [self.path])
        self.assertEqual(plan["counts"]["ignoredByMemory"], 0)

    def test_clear_ignore(self):
        rp.remember_keep([self.path], manifest_sha="s" * 64, store_path=self.store)
        got = rp.clear_ignore(store_path=self.store)
        self.assertEqual(got["removed"], 1)
        self.assertEqual(rp.load_ignore(self.store)["entries"], {})
        plan = _plan(_manifest([]), self._disk(),
                     ignore=rp.load_ignore(self.store))
        self.assertEqual(len(plan["deleteCandidates"]), 1)

    def test_forget_single_path(self):
        other = PLUG + "/Other.dll"
        rp.remember_keep([self.path, other], manifest_sha="s" * 64,
                         store_path=self.store)
        got = rp.forget([self.path], store_path=self.store)
        self.assertEqual(got["removed"], 1)
        entries = rp.load_ignore(self.store)["entries"]
        self.assertNotIn(rm.norm_key(self.path), entries)
        self.assertIn(rm.norm_key(other), entries)

    def test_corrupt_store_is_treated_as_empty(self):
        os.makedirs(os.path.dirname(self.store), exist_ok=True)
        with open(self.store, "w", encoding="utf-8") as f:
            f.write("{not json")
        doc = rp.load_ignore(self.store)
        self.assertEqual(doc["entries"], {},
                         "读到坏文件必须退化成空记忆，而不是让计划打不开")

    def test_remember_requires_manifest_sha(self):
        with self.assertRaises(rp.PlanError):
            rp.remember_keep([self.path], manifest_sha="", store_path=self.store)

    def test_remember_rejects_traversal_path(self):
        with self.assertRaises(rm.ManifestPathError):
            rp.remember_keep(["../x"], manifest_sha="s" * 64, store_path=self.store)


class GuardTest(unittest.TestCase):
    def test_official_manifest_rejected(self):
        doc = _manifest([_f("D2RCore.dll")], fv=1)
        with self.assertRaises(rp.PlanError) as ctx:
            _plan(doc, {})
        self.assertIn("formatVersion", str(ctx.exception))

    def test_missing_sha_rejected(self):
        with self.assertRaises(rp.PlanError):
            rp.build_plan(_manifest([]), {"managed": {}}, manifest_sha="",
                          game_dir=tempfile.gettempdir())

    def test_plan_is_json_serializable(self):
        path, dll = PLUG + "/AutoGoldPickup", PLUG + "/AutoGoldPickup.dll"
        doc = _manifest([_f(path, size=10, sha=SHA_B)],
                        deleted=[{"path": PLUG + "/x.dll", "reason": "r"}],
                        disabled=[{"path": path, "dll": dll,
                                   "bothPresent": True, "mode": "renamed"}],
                        if_missing=[MOD_ROOT + "/d2rloader/config/a.toml"])
        plan = _plan(doc, _disk(dll, size=10, sha=SHA_B))
        text = json.dumps(plan, ensure_ascii=False)
        self.assertIn("planFormatVersion", text)

    def test_no_absolute_paths_in_plan(self):
        """计划里的路径必须是相对游戏根 —— 前端与报告都按这个口径渲染。"""
        doc = _manifest([_f("D2RCore.dll")],
                        deleted=[{"path": PLUG + "/x.dll", "reason": "r"}])
        plan = _plan(doc, _disk(PLUG + "/x.dll", size=3))
        for c in plan["deleteCandidates"]:
            self.assertFalse(c["path"].startswith("/") or ":" in c["path"], c["path"])


# --------------------------------------------------------------------------
# 集成：真的扫一个临时游戏目录
# --------------------------------------------------------------------------
class ScanIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="planscan-")
        self.plug = os.path.join(self.dir, MOD_ROOT.replace("/", os.sep),
                                 "d2rloader", "plugins")
        os.makedirs(self.plug, exist_ok=True)
        self._write(os.path.join(self.dir, "D2RCore.dll"), b"core")
        self._write(os.path.join(self.plug, "AutoGoldPickup"), b"ag")
        self._write(os.path.join(self.plug, "MyOwn.dll"), b"own")
        self._write(os.path.join(self.plug, "junk - 副本.dll"), b"dup")
        self._write(os.path.join(self.dir, MOD_ROOT.replace("/", os.sep),
                                 "d2rloader", "logs", "a.log"), b"log")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    @staticmethod
    def _write(path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    def test_scan_separates_managed_and_residue(self):
        roots = rm.managed_roots(MOD)
        got = rp.scan_disk(self.dir, roots)
        managed = {v["path"] for v in got["managed"].values()}
        residue = {v["path"] for v in got["residue"].values()}
        self.assertIn("D2RCore.dll", managed)
        self.assertIn(PLUG + "/AutoGoldPickup", managed)
        self.assertIn(PLUG + "/MyOwn.dll", managed)
        self.assertNotIn(PLUG + "/junk - 副本.dll", managed)
        self.assertIn(PLUG + "/junk - 副本.dll", residue)
        self.assertIn(MOD_ROOT + "/d2rloader/logs/a.log", residue)
        self.assertEqual(got["residueTruncated"], False)

    def test_end_to_end_plan_on_temp_dir(self):
        doc = _manifest(
            [_f("D2RCore.dll", size=4, sha=rm._sha256(
                os.path.join(self.dir, "D2RCore.dll"))),
             _f(PLUG + "/AutoGoldPickup", size=2, sha=rm._sha256(
                 os.path.join(self.plug, "AutoGoldPickup")))],
            disabled=[{"path": PLUG + "/AutoGoldPickup",
                       "dll": PLUG + "/AutoGoldPickup.dll",
                       "bothPresent": False, "mode": "renamed"}])
        disk = rp.scan_disk(self.dir, rm.managed_roots(MOD))
        plan = rp.build_plan(doc, disk, manifest_sha="s" * 64,
                             game_dir=self.dir)
        self.assertEqual(plan["counts"]["write"], 0)
        self.assertEqual(plan["segments"][rp.SEG_DISABLED], [])
        groups = {g["key"]: g["count"] for g in plan["deleteGroups"]}
        self.assertEqual(groups[rp.GROUP_EXTRA], 1, "MyOwn.dll 是清单外的")
        self.assertEqual(groups[rp.GROUP_RESIDUE], 2, "副本文件 + 日志目录各一条")


# --------------------------------------------------------------------------
# T14 强制恢复（mode="restore"）
# --------------------------------------------------------------------------
class RestoreModeTest(unittest.TestCase):
    """「重装但不重新下载」：无视存在即保留与运行时产物口径，全部回清单值。

    规格（需求清单 T14）钉四条：
    ① 玩家配置（configPolicy.ifMissing）被改过 → 重写；没改过 → 跳过
       但**仍要记进 resetConfigs**（内容一致的静默跳过不算数）；
    ② 运行时产物（*.meta）被改过 → 重写并记进 resetRuntime；原样 → 跳过；
    ③ 普通受管文件与普通对齐同口径（缺失/不符 → 写）；
    ④ mode 参数校验：非法值拒绝。
    """

    def test_restore_rewrites_edited_config(self):
        # 玩家改过的配置：普通对齐保留（editsPreserved），restore 重写
        doc = _manifest([_f("mods/%s/x.toml" % MOD, sha=SHA_A)],
                        if_missing=["mods/%s/x.toml" % MOD])
        edited = _disk("mods/%s/x.toml" % MOD, sha=SHA_B)
        normal = _plan(doc, edited, mode="hash")
        self.assertEqual(normal["counts"]["write"], 0)
        self.assertEqual(normal["counts"]["editsPreserved"], 1)
        rs = _plan(doc, edited, mode="restore")
        self.assertEqual(rs["counts"]["write"], 1, str(rs["counts"]))
        self.assertEqual(rs["segments"][rp.SEG_BASELINE][0]["path"],
                         "mods/%s/x.toml" % MOD)
        self.assertIn("恢复", rs["segments"][rp.SEG_BASELINE][0]["reason"])
        self.assertTrue(rs["isRestore"])

    def test_restore_skips_untouched_config_but_records_it(self):
        # 没改过的配置：restore 也零动作，但 resetConfigs 要记下这条
        doc = _manifest([_f("mods/%s/x.toml" % MOD, sha=SHA_A)],
                        if_missing=["mods/%s/x.toml" % MOD])
        same = _disk("mods/%s/x.toml" % MOD, sha=SHA_A)
        rs = _plan(doc, same, mode="restore")
        self.assertEqual(rs["counts"]["write"], 0)
        self.assertEqual(rs["counts"]["configsReset"], 1, str(rs["counts"]))
        self.assertEqual(rs["resetConfigs"], ["mods/%s/x.toml" % MOD])
        # 普通对齐里这条是"已就位"，不算 preservedEdits（没被改过）
        normal = _plan(doc, same, mode="hash")
        self.assertEqual(normal["counts"]["editsPreserved"], 0)

    def test_restore_resets_edited_meta(self):
        # 被改过的 .meta：普通对齐完全不碰（runtime_output），restore 重写
        meta = MOD_ROOT + "/d2rloader/plugins/esr-wiki-overlay/x.png.meta"
        doc = _manifest([_f(meta, sha=SHA_A), _f(PLUG + "/a.dll", sha=SHA_A)])
        edited_meta = _disk(meta, sha=SHA_C)
        edited_meta.update(_disk(PLUG + "/a.dll", sha=SHA_A))
        normal = _plan(doc, edited_meta, mode="hash")
        self.assertEqual(normal["counts"]["write"], 0,
                         "普通对齐对 .meta 必须零动作")
        self.assertEqual(normal["counts"]["runtimeOutputs"], 1)
        rs = _plan(doc, edited_meta, mode="restore")
        self.assertEqual(rs["counts"]["write"], 1, str(rs["counts"]))
        self.assertEqual(rs["counts"]["runtimeReset"], 1)
        self.assertEqual(rs["resetRuntime"], [meta])
        paths = [a["path"] for a in rs["segments"][rp.SEG_BASELINE]]
        self.assertEqual(paths, [meta])

    def test_restore_skips_untouched_meta(self):
        # 原样的 .meta：restore 也不能全量重写（840 个原样不该陪着重下）
        meta = MOD_ROOT + "/d2rloader/plugins/esr-wiki-overlay/x.png.meta"
        doc = _manifest([_f(meta, sha=SHA_A)])
        same = _disk(meta, sha=SHA_A)
        rs = _plan(doc, same, mode="restore")
        self.assertEqual(rs["counts"]["write"], 0, str(rs["counts"]))
        self.assertEqual(rs["counts"]["runtimeReset"], 0)

    def test_restore_never_touches_logs(self):
        # 日志即使在 restore 下也不该进计划（那是每次运行的输出，恢复无意义）
        log = MOD_ROOT + "/d2rloader/logs/run.log"
        doc = _manifest([_f(log, sha=SHA_A)])
        changed = _disk(log, sha=SHA_B)
        rs = _plan(doc, changed, mode="restore")
        self.assertEqual(rs["counts"]["write"], 0, str(rs["counts"]))

    def test_restore_regular_files_same_as_align(self):
        # 普通受管文件：restore 与 hash 模式动作一致（缺失/不符都写）
        doc = _manifest([_f(PLUG + "/a.dll", sha=SHA_A),
                         _f(PLUG + "/b.json", sha=SHA_B)])
        disk = {}
        disk.update(_disk(PLUG + "/a.dll", sha=SHA_C))     # 内容被改
        rs = _plan(doc, disk, mode="restore")
        self.assertEqual(rs["counts"]["write"], 2, "缺失的 b.json 也要补")
        paths = {a["path"] for a in rs["segments"][rp.SEG_BASELINE]}
        self.assertEqual(paths, {PLUG + "/a.dll", PLUG + "/b.json"})

    def test_restore_mode_validated(self):
        doc = _manifest([_f(PLUG + "/a.dll")])
        with self.assertRaises(rp.PlanError):
            _plan(doc, {}, mode="nonsense")

    def test_restore_scan_disk_includes_runtime(self):
        # ★ scan_roots(include_runtime=True)：.meta 必须能被扫到，否则
        #   restore 计划把它们全判「缺失」→ 840 个原样 .meta 被全量重写
        #   （2026-12-12 实现时踩到：默认扫描把 .meta 整个排除）。
        base = tempfile.mkdtemp(prefix="restore-scan-")
        try:
            img_rel = (MOD_ROOT + "/d2rloader/plugins/esr-wiki-overlay/images/a.png")
            meta_rel = img_rel + ".meta"
            log_rel = MOD_ROOT + "/d2rloader/logs/run.log"
            img = os.path.join(base, *img_rel.split("/"))
            meta = img + ".meta"
            log = os.path.join(base, *log_rel.split("/"))
            for p, data in ((img, b"img"), (meta, b"meta-changed"), (log, b"log")):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as f:
                    f.write(data)
            normal = rp.scan_disk(base, rm.managed_roots(MOD), with_hash=True)
            self.assertNotIn(rm.norm_key(meta_rel), normal["managed"],
                             "普通扫描不含 .meta")
            rs = rp.scan_disk(base, rm.managed_roots(MOD), with_hash=True,
                              include_runtime=True)
            self.assertIn(rm.norm_key(meta_rel), rs["managed"],
                          "restore 扫描必须含 .meta")
            self.assertNotIn(rm.norm_key(log_rel), rs["managed"],
                             "日志即使在 restore 下也不收")
        finally:
            shutil.rmtree(base, ignore_errors=True)


def main():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.stdout.flush()
    total = result.testsRun
    bad = len(result.failures) + len(result.errors)
    print("\n" + "=" * 66)
    print("共 %d 项：通过 %d，失败 %d" % (total, total - bad, bad))
    return 0 if bad == 0 else 1


class RuntimeConfigNotCandidateTest(unittest.TestCase):
    """`d2rloader/config` 里的非 toml **不能**进「可选清理」候选。

    2026-12-13 实测踩到：把该目录纳入扫描根后，残留扫描把
    `imgui.ini` / `cheatsettings.json` / `*.learned.txt` / `d2rl-auto-organize.json`
    全都列成了候选，还带「彻底删」开关 —— 删掉等于重置玩家的窗口布局、
    作弊开关、已学词条。日志可以当候选（越积越大、删了无害），这类状态不行。
    """

    def test_state_files_are_not_residue(self):
        import tempfile
        tmp = tempfile.mkdtemp(prefix="cfgplan-")
        cfg = os.path.join(tmp, "d2rloader", "config")
        os.makedirs(cfg, exist_ok=True)
        for name in ("imgui.ini", "cheatsettings.json",
                     "buff-list-text.learned.txt", "d2rl-auto-organize.json",
                     "chain-hook.toml"):
            with open(os.path.join(cfg, name), "w", encoding="utf-8") as f:
                f.write("x")
        # 日志放在 mod 子树下（root 里才有它；根级 d2rloader/logs 不在扫描根内）
        logs = os.path.join(tmp, "mods", "M", "d2rloader", "logs")
        os.makedirs(logs, exist_ok=True)
        with open(os.path.join(logs, "a.log"), "w", encoding="utf-8") as f:
            f.write("log")

        disk = rp.scan_disk(tmp, rp.rm.managed_roots("M"), with_hash=False)
        keys = list((disk.get("residue") or {}).keys())
        for name in ("imgui.ini", "cheatsettings.json",
                     "buff-list-text.learned.txt", "d2rl-auto-organize.json"):
            self.assertFalse(any(k.endswith(name) for k in keys),
                             "运行期状态文件不该进候选：%s" % name)
        self.assertTrue(any(k.endswith("a.log") for k in keys),
                        "日志仍然要进候选（可清理）")


if __name__ == "__main__":
    sys.exit(main())
