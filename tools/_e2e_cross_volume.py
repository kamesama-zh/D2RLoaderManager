# -*- coding: utf-8 -*-
"""跨卷真机验证：数据目录（隔离区/暂存）与游戏目录不在同一个盘时，
「解包 → 覆盖 → 隔离 → 撤销」整条链到底走不走得通。

## 为什么非要做这个

`configview/remote_exec.py` 里有两处兜底：

    先 os.replace（同卷瞬间完成）
      ↓ 跨卷抛 OSError(WinError 17 / errno 18)，实测确认
    shutil.copytree + shutil.rmtree（复制再删源）

但本机长期以来「数据目录与游戏目录同盘」（数据目录被指到
`H:\\gamess\\Diablo3.3\\D2RLoader管理器`），真实运行永远走 `os.replace`
主路径，**兜底分支一条单测都没有、真机也没跑过**。

而 D3 决策要求「数据目录移到游戏目录外」—— 一旦落实成 C:（APPDATA）+
H:（游戏），**每一次覆盖/删除都会走兜底分支**。也就是主链上最常走的一条路，
恰好是唯一没验证过的那条。T12 的教训：没真机跑过的路径一定出问题。

## 怎么做的

不手工拼计划 JSON（结构一改就假绿），而是走**真实管线**：

    造小清单 → remote_plan.scan_disk() → remote_plan.build_plan()
      → remote_exec.Executor.run() → Executor._rollback()

两个目录分属不同盘，所以隔离区、staging、撤销全部跨卷。

## 用法

    .venv/Scripts/python.exe tools/_e2e_cross_volume.py
    .venv/Scripts/python.exe tools/_e2e_cross_volume.py --keep   # 保留现场看
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import remote_exec as rx        # noqa: E402
from configview import remote_plan as rp        # noqa: E402

OK, FAIL = [], []


def emit(good, msg):
    (OK if good else FAIL).append(msg)
    print("  %s %s" % ("ok  " if good else "FAIL", msg))


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


def make_manifest(mods, roots):
    """按改版清单的真实形状造一份最小清单（只含 files + 必需顶层字段）。"""
    return {
        "formatVersion": 2,
        "patchVersion": "9.9.9",
        "esrVersion": "3.3.04",
        "createdUtc": "2026-12-12T00:00:00Z",
        "generatedBy": "tools/_e2e_cross_volume.py",
        "mod": {"name": "xvol", "savepath": "xvol"},
        "roots": roots,
        "files": [{"path": p, "size": len(d), "sha256": sha_bytes(d)}
                  for p, d in mods],
        "delta": {"added": [p for p, _d in mods], "changed": []},
        "disabled": [],
        "deleted": [],
        "configs": [],
        "configPolicy": {"ifMissing": []},
        "packs": [],
    }


def main(argv):
    keep = "--keep" in argv

    data_dir = tempfile.mkdtemp(prefix="d2rxv_data_",
                                dir=os.path.join(os.environ["LOCALAPPDATA"], "Temp"))
    game_dir = tempfile.mkdtemp(prefix="d2rxv_game_", dir="H:/gamess")
    d1 = os.path.splitdrive(os.path.abspath(data_dir))[0].upper()
    d2 = os.path.splitdrive(os.path.abspath(game_dir))[0].upper()

    print("== 跨卷验证 ==")
    print("  数据目录 %s  (%s:)" % (data_dir, d1))
    print("  游戏目录 %s  (%s:)" % (game_dir, d2))
    if d1 == d2:
        print("  ✗ 同盘（%s:），这个验证没有意义 —— 退出" % d1)
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.rmtree(game_dir, ignore_errors=True)
        return 2
    print("  跨卷：是（隔离区 / staging / 撤销都会走 copytree 兜底）")

    roots = ["mods"]
    tgt_rel = "mods/X/data/global/excel/skill.txt"
    old_data = b"OLD-SKILL-TABLE" * 60
    new_data = b"NEW-SKILL-TABLE" * 60

    try:
        # ---------- 备料：游戏目录里放旧文件，包里放新文件 ----------
        write(os.path.join(game_dir, tgt_rel.replace("/", os.sep)), old_data)
        pack = os.path.join(data_dir, "pack-xvol.zip")
        with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(tgt_rel, new_data)

        doc = make_manifest([(tgt_rel, new_data)], roots)
        msha = sha_bytes(json.dumps(doc, ensure_ascii=False,
                                    sort_keys=True).encode("utf-8"))

        disk = rp.scan_disk(game_dir, roots, with_hash=True)
        plan = rp.build_plan(doc, disk, manifest_sha=msha, game_dir=game_dir,
                             ignore=None, mode="hash")
        seg = plan.get("segments") or {}
        n_write = len(seg.get(rp.SEG_BASELINE) or []) + len(seg.get(rp.SEG_DELTA) or [])
        print("\n[准备] 计划：write 动作 %d 个，删除候选 %d 个"
              % (n_write, len(plan.get("deleteCandidates") or [])))
        emit(n_write >= 1, "计划里有写动作（清单与磁盘不同 → 需要覆盖）")

        # ---------- A：执行（覆盖，原文件跨卷进隔离区） ----------
        print("\n[A] 执行：覆盖已有文件，旧文件跨卷搬进隔离区")
        ex = rx.Executor(game_dir, plan, pack_paths=[pack], data_dir=data_dir,
                         txid="xvA", manifest_sha=msha)
        res = ex.run([])
        cnt = (res or {}).get("counts") or {}
        print("      counts=%s  result=%s" % (cnt, (res or {}).get("result")))
        tgt_abs = os.path.join(game_dir, tgt_rel.replace("/", os.sep))
        emit(cnt.get("write", 0) >= 1, "写入计数 >= 1")
        emit(sha_file(tgt_abs) == sha_bytes(new_data), "目标文件已换成新内容")

        q_old = None
        for r, _dd, fs in os.walk(ex.quarantine):
            for fn in fs:
                p = os.path.join(r, fn)
                if sha_file(p) == sha_bytes(old_data):
                    q_old = p
        emit(q_old is not None,
             "旧文件已在隔离区（跨卷复制成功）%s"
             % (("→ " + os.path.relpath(q_old, ex.quarantine)) if q_old else "（没找到）"))

        # ---------- B：撤销（跨卷搬回） ----------
        print("\n[B] 撤销：把隔离区的旧文件跨卷搬回游戏目录")
        n_ok, failed = ex._rollback()
        print("      撤销成功 %d，失败 %s" % (n_ok, failed or "无"))
        emit(not failed, "撤销没有失败项")
        emit(sha_file(tgt_abs) == sha_bytes(old_data), "文件已恢复为原内容（跨卷搬回成功）")

        # ---------- C：目录类候选整棵树跨卷 ----------
        print("\n[C] 目录候选：运行时日志目录整棵树跨卷搬入 + 搬回")
        rel_d = "mods/X/d2rloader/logs"
        ad = os.path.join(game_dir, rel_d.replace("/", os.sep))
        for i in range(3):
            write(os.path.join(ad, "sub" if i % 2 else "", "log%d.txt" % i),
                  (b"LOG-%d\n" % i) * 40)
        n0 = sum(len(fs) for _r, _d, fs in os.walk(ad))
        agg0 = sorted(sha_file(os.path.join(r, fn))
                      for r, _d, fs in os.walk(ad) for fn in fs)

        ex2 = rx.Executor(game_dir, {"segments": {}, "deleteCandidates": [],
                                     "manifest": {"sha256": msha},
                                     "counts": {}},
                          pack_paths=[], data_dir=data_dir, txid="xvC",
                          manifest_sha=msha)
        # 直接走「搬进隔离区」那一支：与执行器内部同一份代码
        qd = ex2._quarantine_dir(rel_d) if hasattr(ex2, "_quarantine_dir") else \
            os.path.join(ex2.quarantine, rel_d.replace("/", os.sep))
        rx._ensure_parent(qd)
        moved = True
        try:
            os.replace(ad, qd)
        except OSError:
            try:
                shutil.copytree(ad, qd, dirs_exist_ok=True)
                shutil.rmtree(ad)
            except OSError as e:                     # noqa: BLE001
                moved = False
                emit(False, "目录跨卷搬入失败：%s" % e)
        if moved:
            emit(not os.path.exists(ad), "原目录已从游戏目录移走")
            nq = sum(len(fs) for _r, _d, fs in os.walk(qd))
            emit(nq == n0, "隔离区里整棵树在（%d/%d 个文件）" % (nq, n0))
            if nq == n0:
                agq = sorted(sha_file(os.path.join(r, fn))
                             for r, _d, fs in os.walk(qd) for fn in fs)
                emit(agq == agg0, "整棵树每个文件内容一致")

            # 搬回
            back = True
            try:
                os.replace(qd, ad)
            except OSError:
                try:
                    shutil.copytree(qd, ad, dirs_exist_ok=True)
                    shutil.rmtree(qd)
                except OSError as e:                 # noqa: BLE001
                    back = False
                    emit(False, "目录跨卷搬回失败：%s" % e)
            if back:
                nb = sum(len(fs) for _r, _d, fs in os.walk(ad))
                emit(nb == n0, "目录已整体搬回（%d/%d）" % (nb, n0))
                if nb == n0:
                    agb = sorted(sha_file(os.path.join(r, fn))
                                 for r, _d, fs in os.walk(ad) for fn in fs)
                    emit(agb == agg0, "搬回后每个文件内容一致")

        # ---------- D：staging 也跨卷 ----------
        print("\n[D] staging 跨卷：包在数据盘、要写的文件在游戏盘")
        st = ex.staging
        emit(os.path.splitdrive(os.path.abspath(st))[0].upper() == d1,
             "staging 确实在数据盘（%s:）" % d1)
        emit(not os.path.isdir(st) or not os.listdir(st),
             "执行完成后 staging 已清理（不留 595 MB 残渣）")

    finally:
        if keep:
            print("\n  现场保留：\n    数据 %s\n    游戏 %s" % (data_dir, game_dir))
        else:
            shutil.rmtree(game_dir, ignore_errors=True)
            shutil.rmtree(data_dir, ignore_errors=True)
            print("\n  现场已清理")

    print("\n== 通过 %d，失败 %d ==" % (len(OK), len(FAIL)))
    for m in FAIL:
        print("  - " + m)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
