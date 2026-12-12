# -*- coding: utf-8 -*-
"""T8 第三选「彻底删除」（purge）的执行层约束。

## 规格与铁律的冲突怎么解

T8 要求候选三选：忽略 / 隔离 / 删除。但项目铁律是「对齐从不粉碎文件」。
解法是**顺序**：`purge` 不是 `os.remove(原件)`，而是

    ① 把原件搬进隔离区（和默认路径完全一样）
    ② 搬成功之后，才删隔离区里的那一份

这样任何一步失败，原件都还在隔离区 —— 报告能如实说「已隔离、未删」，
不存在「删到一半什么都没了」。

## 这条测试钉什么

1. 默认（不传 purge）→ 只隔离，隔离区有原件，可撤销
2. 传 purge → 游戏目录里的没了、隔离区里的也没了，且报告有不可恢复警告
3. **安全边界**：`_purge_quarantined` 只删隔离区内的路径，传外部路径必须拒绝
4. purge 里的路径若不在 `delete` 里 → 不生效（子集语义）
5. 报告 `counts.purged` 计数正确
"""
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import remote_exec as re_      # noqa: E402
from configview import remote_plan as rp      # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


MOD = "Eastern_Sun_Resurrected"
ROOT = "mods/%s" % MOD


def _manifest(extra_paths=None, core_sha=None, core_size=4):
    """最小清单：只声明一个受管文件，其余靠 residue 组变候选。

    `core_sha` 必须传**磁盘上那份的真 sha**，否则计划会产出写动作、
    执行器要求 staging 里有源文件（测试没有包）→ 报「内部错误」。
    第一版写死 "a"*64，实测立刻撞上这个。
    """
    return {
        "formatVersion": 2,
        "esrVersion": "3.3.04",
        "patchVersion": "1.0.0",
        "mod": {"name": MOD, "root": ROOT},
        "files": [{"path": "D2RCore.dll", "size": core_size,
                   "sha256": core_sha or ("a" * 64)}],
        "deleted": [],
        "disabled": [],
        "configPolicy": {"ifMissing": [], "ensure": []},
        "delta": {"changed": [], "added": []},
    }


def _setup():
    """造一个临时游戏目录：一个受管文件 + 两个残留候选（一个文件、一个目录）。"""
    g = tempfile.mkdtemp(prefix="purge_game_")
    os.makedirs(os.path.join(g, MOD_ROOT_DIR := ROOT.replace("/", os.sep),
                             "d2rloader"), exist_ok=True)
    # 受管文件（内容与清单一致 → 不产生写动作）
    open(os.path.join(g, "D2RCore.dll"), "wb").write(b"core")
    # 残留候选 1：单文件 `- 副本`
    junk1 = os.path.join(g, ROOT.replace("/", os.sep), "d2rloader",
                         "a.txt - 副本")
    open(junk1, "wb").write(b"junk-file")
    # 残留候选 2：日志目录（121 个文件那种形态，这里放 3 个）
    logdir = os.path.join(g, ROOT.replace("/", os.sep), "d2rloader", "logs")
    os.makedirs(logdir, exist_ok=True)
    for i in range(3):
        open(os.path.join(logdir, "run%d.log" % i), "wb").write(b"x" * 100)
    return g, junk1, logdir


def _build(game, data_dir):
    import hashlib
    core = os.path.join(game, "D2RCore.dll")
    data = open(core, "rb").read() if os.path.isfile(core) else b""
    doc = _manifest(core_sha=hashlib.sha256(data).hexdigest(), core_size=len(data))
    disk = rp.scan_disk(game, rp.rm.managed_roots(MOD), with_hash=True)
    plan = rp.build_plan(doc, disk, manifest_sha="s" * 64, game_dir=game)
    plan["_pack"] = None
    return plan


def _executor(game, plan, data_dir):
    # 直接构造 Executor；跳过解包（这里没有写动作，不需要包）
    ex = re_.Executor(game, plan, pack_paths=(), data_dir=data_dir)
    return ex


# ---------------- 1. 默认：只隔离 ----------------
g, junk1, logdir = _setup()
d = tempfile.mkdtemp(prefix="purge_data_")
try:
    plan = _build(g, d)
    cands = {c["path"]: c for c in plan["deleteCandidates"]}
    check("[候选] 生成了 2 个残留候选", len(cands) >= 2, str(list(cands)))

    # 只选单文件那个，不传 purge
    target_rel = [p for p in cands if p.endswith("a.txt - 副本")][0]
    # 绕开 _extract（没有写动作时它会直接返回空）
    ex = re_.Executor(g, plan, pack_paths=(), data_dir=d)
    ex._preflight = lambda: None          # 跳过 preflight（它要包）
    ex._extract = lambda: {}
    report = ex.run(selected_candidates=[target_rel])

    src_abs = os.path.join(g, *target_rel.split("/"))
    check("[默认] 游戏目录里那个文件已移走", not os.path.isfile(src_abs))
    qfile = os.path.join(ex.quarantine, *target_rel.split("/"))
    check("[默认] 隔离区里**有**原件（可找回）", os.path.isfile(qfile), qfile)
    check("[默认] 报告 counts.purged = 0",
          report["counts"].get("purged") == 0, str(report["counts"].get("purged")))
finally:
    shutil.rmtree(g, ignore_errors=True)
    shutil.rmtree(d, ignore_errors=True)

# ---------------- 2. purge：隔离 + 删隔离区 ----------------
g, junk1, logdir = _setup()
d = tempfile.mkdtemp(prefix="purge_data2_")
try:
    plan = _build(g, d)
    cands = {c["path"]: c for c in plan["deleteCandidates"]}
    file_rel = [p for p in cands if p.endswith("a.txt - 副本")][0]
    dir_rel = [p for p in cands if p.rstrip("/").endswith("logs")][0]

    ex = re_.Executor(g, plan, pack_paths=(), data_dir=d)
    ex._preflight = lambda: None
    ex._extract = lambda: {}
    report = ex.run(selected_candidates=[file_rel, dir_rel],
                    purge=[file_rel, dir_rel])

    check("[purge] 游戏目录里文件没了",
          not os.path.exists(os.path.join(g, *file_rel.split("/"))))
    check("[purge] 游戏目录里目录没了",
          not os.path.exists(os.path.join(g, *dir_rel.split("/"))))
    qf = os.path.join(ex.quarantine, *file_rel.split("/"))
    qd = os.path.join(ex.quarantine, *dir_rel.split("/"))
    check("[purge] 隔离区里文件也没了（彻底删）", not os.path.exists(qf), qf)
    check("[purge] 隔离区里目录也没了（彻底删）", not os.path.exists(qd), qd)
    check("[purge] 报告 counts.purged = 2",
          report["counts"].get("purged") == 2, str(report["counts"].get("purged")))
    # ★ 必须告知不可恢复
    codes = [w.get("code") for w in report.get("warnings") or []]
    check("[purge] 报告有「无法通过撤销找回」警告",
          "purged-not-recoverable" in codes, str(codes))
    # 别的文件不受牵连
    check("[purge] 受管文件仍在",
          os.path.isfile(os.path.join(g, "D2RCore.dll")))
finally:
    shutil.rmtree(g, ignore_errors=True)
    shutil.rmtree(d, ignore_errors=True)

# ---------------- 3. 安全边界：只删隔离区内 ----------------
g, junk1, logdir = _setup()
d = tempfile.mkdtemp(prefix="purge_data3_")
try:
    ex = re_.Executor(g, {"deleteCandidates": [], "manifest": {}}, pack_paths=(),
                      data_dir=d)
    os.makedirs(ex.quarantine, exist_ok=True)

    outside = os.path.join(g, "D2RCore.dll")       # 隔离区外的真实文件
    ok, why = ex._purge_quarantined(outside)
    check("[边界] 拒绝删隔离区外的路径", not ok and "隔离区" in why, why)
    check("[边界] 那个文件还在", os.path.isfile(outside))

    inside = os.path.join(ex.quarantine, "x", "y.txt")
    os.makedirs(os.path.dirname(inside), exist_ok=True)
    open(inside, "wb").write(b"q")
    ok2, _ = ex._purge_quarantined(inside)
    check("[边界] 隔离区内的能删", ok2 and not os.path.exists(inside))

    # 不存在的（已被清理）→ 如实报，不崩
    ok3, why3 = ex._purge_quarantined(os.path.join(ex.quarantine, "nope.txt"))
    check("[边界] 隔离区里没有 → 报明原因不崩", not ok3 and why3, why3)
finally:
    shutil.rmtree(g, ignore_errors=True)
    shutil.rmtree(d, ignore_errors=True)

# ---------------- 4. purge 必须是 delete 的子集 ----------------
g, junk1, logdir = _setup()
d = tempfile.mkdtemp(prefix="purge_data4_")
try:
    plan = _build(g, d)
    cands = {c["path"]: c for c in plan["deleteCandidates"]}
    file_rel = [p for p in cands if p.endswith("a.txt - 副本")][0]
    dir_rel = [p for p in cands if p.rstrip("/").endswith("logs")][0]

    ex = re_.Executor(g, plan, pack_paths=(), data_dir=d)
    ex._preflight = lambda: None
    ex._extract = lambda: {}
    # 只 delete 文件，但 purge 里塞了目录（不在 delete 里）
    report = ex.run(selected_candidates=[file_rel], purge=[dir_rel])
    check("[子集] delete 之外的 purge 不生效（目录仍在游戏目录）",
          os.path.isdir(os.path.join(g, *dir_rel.split("/"))))
    check("[子集] 只删了 delete 里那一项",
          report["counts"].get("delete") == 1,
          str(report["counts"].get("delete")))
finally:
    shutil.rmtree(g, ignore_errors=True)
    shutil.rmtree(d, ignore_errors=True)

# ---------------- 5. 前端契约 ----------------
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
js = io.open(os.path.join(root, "web", "static", "js", "player.js"),
             encoding="utf-8").read()
check("[前端] 有彻底删交互 alPurge", "alPurge: function" in js)
check("[前端] 请求里带 purge", "purge: Object.keys" in js)
check("[前端] 确认文案单列「彻底删」后果",
      "事后无法找回" in js or "无法找回" in js)
check("[前端] 未勾选时彻底删为 disabled", "disabled" in js and "彻底删" in js)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
