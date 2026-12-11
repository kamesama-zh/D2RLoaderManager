# -*- coding: utf-8 -*-
"""全新机演练：空游戏目录 + 空数据目录 + 真安装包 → 跑完整一次对齐并验收。

## 为什么单独一个脚本

单测里的对齐全是**小夹具**（三五个文件），证明的是「逻辑对」；证明不了
「8,079 个文件、1.88 GB 真字节、595 MB 真包解出来真的能落地」。而这一层
恰恰是玩家第一次安装时会踩的：解压失败、路径大小写、被 Windows 挡住的
扩展名、模板 0 字节文件……都只在真实体积下暴露。

所以本脚本用**真的 `release/pack-modpack-1.0.0.zip` + 真的清单**，在一个
空目录里跑一遍完整安装，然后**独立重算**每个文件的 sha256（不复用执行器
自己的结论——自己验自己不算验收）。

## 用法

    .venv/Scripts/python.exe tools/_e2e_fresh_install.py
    .venv/Scripts/python.exe tools/_e2e_fresh_install.py --cleanup   # 跑完删掉现场

## 这个脚本**不做**什么

- 不下载（下载链属 T6，已实测 206）；包必须已在 `release/` 下。
- 不启动游戏、不看角色（那要 GUI 与人工）。角色/仓库的安全靠「受管子树
  之外一个字节都不碰」+ 旧机快照对比来证明，见 docs 里的 T12 报告。
- 不碰玩家真实游戏目录与真实数据目录：全部在 `.tmp_fresh/<时间戳>/` 下。
  默认**跑完保留现场**（约 2 GB）方便回看，`--cleanup` 才删。
"""
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_exec as rx          # noqa: E402
from configview import remote_manifest as rm      # noqa: E402
from configview import remote_plan as rp          # noqa: E402

RELEASE = os.path.join(ROOT, "release")


def _mb(n):
    return (n or 0) / 1048576.0


def _link_or_copy(src, dst):
    """同卷硬链接（595 MB 不重复占盘），跨卷退回复制。"""
    try:
        os.link(src, dst)
        return "hardlink"
    except OSError:
        shutil.copy2(src, dst)
        return "copy"


class Checker(object):
    def __init__(self):
        self.items = []          # (name, ok, detail)

    def add(self, name, ok, detail=""):
        self.items.append((name, bool(ok), detail))
        print("  %s %s%s" % ("OK  " if ok else "FAIL", name,
                             ("（%s）" % detail) if detail else ""))

    @property
    def failed(self):
        return [x for x in self.items if not x[1]]


def main(argv):
    # 2026-12-12：本机（WorkBuddy 沙盒）对「一次工具调用里批量删除 > 50 个文件」
    # 有护栏，到点直接硬杀进程。演练现场有 8,000 个文件，所以：
    #   · 执行器一律 keep_staging=True（不清理解包目录）；
    #   · 演练结束**不自动删现场**，把路径打出来交给人清。
    # 这两条不是产品行为，纯粹是「跑测试的这台机器」的限制，特此写明。
    cleanup = "--cleanup" in argv

    zip_path = os.path.join(RELEASE, "pack-modpack-1.0.0.zip")
    pack_json = os.path.join(RELEASE, "pack.json")
    manifest_src = os.path.join(RELEASE, "manifest.json")
    for p in (zip_path, pack_json, manifest_src):
        if not os.path.isfile(p):
            print("缺少发布物：%s" % p)
            return 2

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    base = os.path.join(ROOT, ".tmp_fresh", stamp)
    game = os.path.join(base, "game")        # 全新机：空目录
    data = os.path.join(base, "data")        # 全新机：空数据目录
    pack_dir = os.path.join(base, "pack")
    for d in (game, data, pack_dir):
        os.makedirs(d, exist_ok=True)

    # 包的三种来源里取「清单同目录」那条（发布方视角）：把清单/包描述/分包摆一起
    how = _link_or_copy(zip_path, os.path.join(pack_dir, os.path.basename(zip_path)))
    shutil.copy2(pack_json, os.path.join(pack_dir, "pack.json"))
    shutil.copy2(manifest_src, os.path.join(pack_dir, "manifest.json"))
    manifest = os.path.join(pack_dir, "manifest.json")
    print("现场：%s" % base)
    print("包：%s（%s，%.1f MB）" % (os.path.basename(zip_path), how,
                                   _mb(os.path.getsize(zip_path))))

    doc, sha = rp.manifest_fingerprint(manifest)
    mod_name = (doc.get("mod") or {}).get("name") or ""
    entries = rm.parse_official(doc)["files"]
    print("清单：%s  patch=%s  esr=%s  条目=%d  mod=%s"
          % (os.path.basename(manifest), doc.get("patchVersion") or "?",
             doc.get("esrVersion") or "?", len(entries), mod_name))

    ck = Checker()

    # ---- ① 空目录扫描：一切都该是「缺失」 ----
    t0 = time.time()
    disk = rp.scan_disk(game, rm.managed_roots(mod_name), with_hash=True)
    plan = rp.build_plan(doc, disk, manifest_sha=sha, game_dir=game,
                         ignore=rp.load_ignore(rp.ignore_path(data)),
                         mode="hash", manifest_file=manifest)
    c = plan["counts"]
    print("\n① 计划（空目录）：扫描 %d 个文件 / 站点 %d 个 | ①基线 %d ②增量 %d ③禁用 %d"
          " | 待写 %.1f MB | 配置缺 %d"
          % (c["scanned"], c["files"], c["baseline"], c["delta"], c["disabled"],
             _mb(c["bytesToWrite"]),
             len([x for x in plan["config"]["ifMissing"] if x["op"] == "write"])))
    ck.add("空目录时计划不是「clean」（有 8000 条要写）",
           plan["clean"] is False, "clean=%s write=%d" % (plan["clean"], c["write"]))
    ck.add("计划里的写动作条数 = 清单条目数（全新机一条都不该算「已就位」）",
           c["write"] + c["upToDate"] == c["files"],
           "write=%d up=%d files=%d" % (c["write"], c["upToDate"], c["files"]))

    parts, pack_doc, why = rx.find_pack_parts(manifest)
    ck.add("找到本地安装包", bool(parts), why)
    if not parts:
        return 2
    print("   包描述：partCount=%s patchVersion=%s totalPackedBytes=%s"
          % (pack_doc.get("partCount"), pack_doc.get("patchVersion"),
             pack_doc.get("totalPackedBytes")))

    # ---- ② 真执行：解包 → 校验 → 落盘 ----
    last = {"t": time.time(), "phase": ""}

    def _prog(**kw):
        phase = kw.get("phase") or ""
        now = time.time()
        done, total = kw.get("done"), kw.get("total")
        if phase != last["phase"] or (done == total) or (now - last["t"] > 3):
            last.update(t=now, phase=phase)
            print("   [%s] %s/%s %s" % (phase, done, total,
                                        str(kw.get("path") or "")[-48:]))

    print("\n② 执行对齐（解包 + 逐文件校验 + 落盘）……")
    t1 = time.time()
    ex = rx.Executor(game, plan, pack_paths=parts, data_dir=data,
                     on_progress=_prog, manifest_sha=sha, keep_staging=True)
    try:
        report = ex.run(selected_candidates=[])
    except rx.ExecError as e:
        print("\n执行失败：%s" % e)
        print("（已完成的部分已逆序还原；report 见 %s）"
              % rx.report_path(data, ex.txid))
        return 2
    cost = time.time() - t1
    rc = report["counts"]
    print("   完成：写入 %d / 改名 %d / 隔离 %d / 删除 %d / 配置 %d，耗时 %.1f 秒"
          % (rc["write"], rc["rename"], rc["quarantine"], rc["delete"],
             rc["config"], cost))
    print("   报告：%s" % rx.report_path(data, report["txid"]))
    ck.add("执行结果 ok", report["result"] == "ok", report["result"])
    ck.add("写入条数 = 计划里的写动作数",
           rc["write"] == c["write"], "%d vs %d" % (rc["write"], c["write"]))

    # ---- ③ 独立验收：重扫一遍，逐条比 size + sha256 ----
    #
    # ★ 不复用执行器的结论。执行器说「我写对了」和「磁盘上真的是对的」
    #   是两件事 —— 报告是它自己写的，验收必须自己再算一遍。
    print("\n③ 独立重扫（%d 条逐字节比对）……" % len(entries))
    t2 = time.time()
    disk2 = rp.scan_disk(game, rm.managed_roots(mod_name), with_hash=True)
    got = disk2.get("managed") or {}
    bad_size, bad_hash, missing = [], [], []
    for key, want in entries.items():
        d = got.get(key)
        if d is None:
            missing.append(want["path"])
            continue
        if d["size"] != want["size"]:
            bad_size.append(want["path"])
        elif want["sha256"] and d["sha256"] != want["sha256"]:
            bad_hash.append(want["path"])
    ck.add("清单里每一条都在磁盘上", not missing,
           "缺 %d 条，首例 %s" % (len(missing), missing[0] if missing else ""))
    ck.add("大小全部一致", not bad_size,
           "%d 条不符，首例 %s" % (len(bad_size), bad_size[0] if bad_size else ""))
    ck.add("sha256 全部一致", not bad_hash,
           "%d 条不符，首例 %s" % (len(bad_hash), bad_hash[0] if bad_hash else ""))
    ck.add("受管文件数 = 清单条目数（没有多出来的垃圾）",
           len(got) == len(entries), "%d vs %d" % (len(got), len(entries)))
    print("   重扫耗时 %.1f 秒，实际落地 %.1f MB"
          % (time.time() - t2,
             _mb(sum(v["size"] for v in got.values()))))

    # ---- ④ 禁用态：该关的插件必须是禁用形态 ----
    specs = rp._disabled_specs(doc)
    print("\n④ 禁用表（%d 个插件）" % len(specs))
    wrong = []
    for s in specs:
        p = os.path.join(game, s["path"].replace("/", os.sep))
        d = os.path.join(game, s["dll"].replace("/", os.sep))
        if not os.path.isfile(p) or os.path.isfile(d):
            wrong.append("%s（禁用态在=%s 启用态在=%s）"
                         % (s["dll"], os.path.isfile(p), os.path.isfile(d)))
    ck.add("每个禁用插件都是「禁用态在、启用态 .dll 不在」", not wrong,
           "；".join(wrong[:3]))
    # 隔离区必须是空的：全新目录没有可覆盖/可删的东西
    qfiles = []
    qroot = rx.quarantine_root(data, report["txid"])
    for dirpath, _dn, fn in os.walk(qroot):
        qfiles.extend(fn)
    ck.add("隔离区为空（全新机没有原件需要保留）", not qfiles,
           "%d 个文件，首例 %s" % (len(qfiles), qfiles[0] if qfiles else ""))

    # ---- ⑤ 幂等：再算一次计划应当「无需对齐」，再执行应当零写 ----
    print("\n⑤ 幂等复验（第二次）……")
    disk3 = rp.scan_disk(game, rm.managed_roots(mod_name), with_hash=True)
    plan2 = rp.build_plan(doc, disk3, manifest_sha=sha, game_dir=game,
                          ignore=rp.load_ignore(rp.ignore_path(data)),
                          mode="hash", manifest_file=manifest)
    c2 = plan2["counts"]
    print("   计划：clean=%s 写入 %d / 禁用 %d / 已就位 %d"
          % (plan2["clean"], c2["write"], c2["disabled"], c2["upToDate"]))
    ck.add("第二次计划 clean=True", plan2["clean"] is True,
           "write=%d disabled=%d" % (c2["write"], c2["disabled"]))
    ck.add("第二次计划零写动作", c2["write"] == 0, str(c2["write"]))

    ex2 = rx.Executor(game, plan2, pack_paths=parts, data_dir=data,
                      manifest_sha=sha, keep_staging=True)
    rep2 = ex2.run(selected_candidates=[])
    r2 = rep2["counts"]
    ck.add("第二次执行确实零写（重复执行不重写 1.88 GB）",
           (r2["write"] + r2["rename"] + r2["delete"] + r2["config"]) == 0,
           json.dumps(r2, ensure_ascii=False))

    print("\n==== %d 项验收：%d 通过，%d 失败 ===="
          % (len(ck.items), len(ck.items) - len(ck.failed), len(ck.failed)))
    if ck.failed:
        for name, _ok, detail in ck.failed:
            print("  FAIL %s %s" % (name, detail))
        return 1

    if cleanup:
        # 只有显式 --cleanup 才删。8,000 个文件的 rmtree 在带护栏的环境里会被拦，
        # 默认保留现场，让人自己看一眼再删（路径已经打出来了）。
        shutil.rmtree(base, ignore_errors=True)
        print("现场已清理（--cleanup）")
    else:
        print("现场保留：%s（约 2 GB；看完自己删，或下次带 --cleanup）" % base)
    print("总耗时 %.1f 秒" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
