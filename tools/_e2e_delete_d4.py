# -*- coding: utf-8 -*-
"""D4 真机验证：勾选删除候选 → 隔离区 → 找回，在真实游戏目录上跑一遍。

## 为什么要单独一个脚本

T12 报告写的「未覆盖」第 4 条是：**删除候选一项都没勾**。而这条路径动的
正是玩家文件，是整条链里风险最高、也唯一没在真实环境跑过的一段。
2026-12-12 的 P0（全新机必装不上）已经证明：没跑过的路径一定有雷。

## 怎么做到「真机验证」又「零风险」

关键取舍：**不在玩家的真实文件上验，而是在真实目录里造自己的测试文件。**

  · 真实的部分：真实游戏目录（`H:/gamess/Diablo3.3`）、真实数据目录
    （`%APPDATA%` 指针 → `H:/gamess/Diablo3.3/D2RLoader管理器`）、真实的
    exe、真实的跨卷路径（游戏在 H:，数据在 H:，包里在 F: —— 走的是
    生产同一条代码分支）。
  · 零风险的部分：勾选的残留**全部是本脚本刚造出来的**，命名带时间戳，
    跑完（含异常路径）一律删干净。玩家已有的 4 项真实候选**一项都不勾**。

## 验什么

1. 造出来的残留能被判据识别成候选（后缀 `.bak` / `.tmp` / `.old`）；
   日志目录要被**折叠成一条 `kind=dir`**（带文件数、默认不勾）；
2. 勾选后从游戏目录消失，且**整份内容**出现在
   `state/quarantine/<txid>/<原相对路径>`（UI 就靠这个布局让玩家找回）；
   目录要**整棵树**都在隔离区，游戏目录里不许留空壳；
3. 报告里逐条有 `op=delete` + `kind=file|dir` + `quarantine` 路径（玩家拿报告对号）；
4. 从隔离区**能真的搬回**，文件比 sha256、目录数文件个数（「能找回」的实证）；
5. 没有勾选的玩家候选**一个都不动**（前后 size+mtime 快照比对）。

## 用法

    .venv/Scripts/python.exe tools/_e2e_delete_d4.py
    .venv/Scripts/python.exe tools/_e2e_delete_d4.py --game H:/gamess/Diablo3.3
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from portscan import open_ports, wait_ports_closed  # noqa: E402

EXE = os.path.join(ROOT, "dist", "D2RLoader管理器.exe")
APP_NAME = "D2RLoader管理器"


def _get(port, path, timeout=300):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (port, path),
                                timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _post(port, path, body, timeout=1800):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def _answers(port):
    try:
        return "data_dir" in _get(port, "/api/meta", timeout=1.5)
    except Exception:
        return False


def _launch(timeout=60, ignore=()):
    proc = subprocess.Popen([EXE], cwd=os.path.dirname(EXE),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < timeout:
        for port in open_ports():
            if port in ignore:
                continue
            if _answers(port):
                return proc, port
        time.sleep(0.1)
    return proc, None


def _stop(proc):
    if proc is None:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=25)
    except Exception:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv):
    game = ""
    for i, a in enumerate(argv):
        if a == "--game" and i + 1 < len(argv):
            game = argv[i + 1]

    # 数据目录按 exe 的规矩解析（%APPDATA% + data_dir.txt 指针）
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    data_dir = os.path.join(appdata, APP_NAME)
    ptr = os.path.join(data_dir, "data_dir.txt")
    if os.path.isfile(ptr):
        with open(ptr, encoding="utf-8") as f:
            custom = f.read().strip()
        if custom:
            data_dir = custom
    if not game:
        try:
            with open(os.path.join(data_dir, "settings.json"), encoding="utf-8") as f:
                game = (json.load(f) or {}).get("game_dir") or ""
        except Exception:
            pass
    if not game or not os.path.isdir(game):
        print("找不到游戏目录：%r" % game)
        return 2
    game = os.path.abspath(game)

    if not os.path.isfile(EXE):
        print("没有 exe：%s（先打包）" % EXE)
        return 2

    from configview import gameproc
    if gameproc.which_game_process():
        print("游戏正在运行 —— 真点按钮也会被闸门拒掉，先关游戏。")
        return 4

    from configview import remote_manifest as rm
    from configview import remote_plan as rp
    mpath = os.path.join(ROOT, "release", "manifest.json")
    doc, _sha_m = rp.manifest_fingerprint(mpath)
    mod = (doc.get("mod") or {}).get("name") or ""

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    # 三个测试残留：小 / 中（跨卷复制）/ 另一子树里的
    mine = [
        ("mods/%s/__d4verify_%s_small.bak" % (mod, stamp), 120),
        ("mods/%s/__d4verify_%s_mid.tmp" % (mod, stamp), 1_600_000),
        ("d2rloader/plugins/__d4verify_%s_old.old" % stamp, 50_000),
    ]
    # ★ 目录候选单列一条：真实环境里唯一会折叠成 kind=dir 的是「d2rloader/logs」，
    #   而旧机那个真 logs 有 121 个文件 —— 整枝搬目录要遍历删掉上百个文件，
    #   在本机沙盒里会被批量删除护栏硬杀，验不了。
    #   所以造一个**只含 3 个文件**的小 logs（路径里带 `d2rloader/logs` 段，
    #   判据才认），既能走完目录那条分支，又不会触发护栏。
    #   注：本机数据目录与游戏目录同卷（都在 H:），落到的是 os.replace 那条主路径；
    #   跨卷的 copytree+rmtree 兜底只有单测覆盖，真机跑不到 —— 已记进报告的已知局限。
    dirs = [("d2rloader/plugins/d2rloader/logs", 3)]

    print("== D4 删除候选·真机验证 ==")
    print("  游戏目录 : %s" % game)
    print("  数据目录 : %s" % data_dir)
    print("  测试文件 : %d 个 + 目录 1 个（全部是本脚本造的，跑完必删）"
          % len(mine))

    made = []          # 造出来的绝对路径
    made_dirs = []     # 造出来的目录（清理时要整枝删）
    moved_back = []
    ok = True

    def _make_test_files():
        rnd = random.Random(20261212)
        for rel, size in mine:
            ap = os.path.join(game, rel.replace("/", os.sep))
            os.makedirs(os.path.dirname(ap), exist_ok=True)
            with open(ap, "wb") as f:
                f.write(bytes(rnd.getrandbits(8) for _ in range(min(size, 4096))) *
                        (size // 4096 + 1))
            made.append(ap)
        for rel_dir, n in dirs:
            ad = os.path.join(game, rel_dir.replace("/", os.sep))
            os.makedirs(os.path.join(ad, "sub"), exist_ok=True)
            made_dirs.append(ad)
            for i in range(n):
                sub = "" if i % 2 == 0 else "sub"
                ap = os.path.join(ad, sub, "__d4verify_%d.log" % i)
                with open(ap, "wb") as f:
                    f.write((b"LOG-%d\n" % i) * 40)
                made.append(ap)
        print("\n[1/6] 已造测试残留：")
        for rel, size in mine:
            print("      %-72s %8.1f KB" % (rel, size / 1024.0))
        for rel_dir, n in dirs:
            print("      %-72s %d 个文件（目录候选）" % (rel_dir + "/", n))

    try:
        _make_test_files()
        before = {rel: _sha256(os.path.join(game, rel.replace("/", os.sep)))
                  for rel, _s in mine}

        print("\n[2/6] 启动 exe（真实数据目录）…")
        pre = set(open_ports())
        proc, port = _launch(ignore=pre)
        if port is None:
            print("      exe 没有起来")
            return 2
        try:
            meta = json.loads(_get(port, "/api/meta", timeout=10))
            print("      端口 %d；数据目录 %s" % (port, meta.get("data_dir")))
            if os.path.normcase(os.path.abspath(str(meta.get("data_dir")))) != \
                    os.path.normcase(os.path.abspath(data_dir)):
                print("      数据目录与预期不符，停止（防止写错地方）")
                return 2

            print("\n[3/6] 生成计划，确认测试残留进入候选 …")
            plan = json.loads(_get(port, "/api/remote/plan?mode=hash&refresh=1",
                                   timeout=600))
            cands = {rm.norm_key(c["path"]): c
                     for c in plan.get("deleteCandidates") or []}
            want_files = [rm.norm_key(r) for r, _s in mine]
            want_dirs = [rm.norm_key(d) for d, _n in dirs]
            want = want_files + want_dirs
            hit = [k for k in want if k in cands]
            print("      全部候选 %d 项，其中测试残留命中 %d/%d"
                  % (len(cands), len(hit), len(want)))
            for k in want_files:
                c = cands.get(k)
                print("        %s  [file] %s" % ("✓" if c else "✗",
                                                 c["path"] if c else k))
            for k in want_dirs:
                c = cands.get(k)
                print("        %s  [dir]  %s" % ("✓" if c else "✗",
                                                 c["path"] if c else k))
            if len(hit) != len(want):
                print("      ✗ 有测试残留没被判成候选，后续无从验证")
                ok = False

            # ★ 目录候选的形态单独卡三条：判据层把日志目录**折叠成一条**，
            #   执行层搬的却是**整棵树**。「一条」↔「一棵树」之间的缝隙正是
            #   2026-12-12 挖出撤销 bug 的地方，所以 kind / files / 默认不勾
            #   一个都不能省 —— 少任何一条，界面与执行就对不上账。
            for k, (rel_dir, n_dir) in zip(want_dirs, dirs):
                c = cands.get(k)
                if not c:
                    continue
                good = (c.get("kind") == "dir"
                        and int(c.get("files") or 0) == n_dir
                        and c.get("defaultSelected") is False)
                print("        %s 形态 kind=%s files=%s 默认勾选=%s（应 dir/%d/False）"
                      % ("✓" if good else "✗", c.get("kind"), c.get("files"),
                         c.get("defaultSelected"), n_dir))
                if not good:
                    ok = False

            # 玩家已有候选：记下大小，验证「没勾的一个都不动」
            others = [c for k, c in cands.items() if k not in want]
            print("      玩家已有候选 %d 项（本次全部不勾）：" % len(others))
            for c in others[:6]:
                print("        · [%s] %s（%.1f MB）"
                      % (c.get("kind"), c["path"],
                         (c.get("bytes") or 0) / 1048576.0))
            other_stat = {}
            for c in others:
                ap = os.path.join(game, c["path"].replace("/", os.sep))
                try:
                    st = os.stat(ap)
                    other_stat[c["path"]] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    other_stat[c["path"]] = None

            if not ok:
                return 1

            print("\n[4/6] 点「对齐」，只勾自己造的测试残留 …")
            code, body = _post(port, "/api/remote/execute",
                               {"planSha256": plan["manifest"]["sha256"],
                                "delete": [cands[k]["path"] for k in want]},
                               timeout=1800)
            print("      HTTP %d" % code)
            if code != 200:
                print("      响应：%s" % body[:500])
                return 1
            rep = json.loads(body)
            rc = rep.get("counts") or {}
            print("      结果 %s | 写入 %s / 删除 %s / 配置 %s"
                  % (rep.get("result"), rc.get("write"), rc.get("delete"),
                     rc.get("config")))
            print("      txid %s" % rep.get("txid"))
            if rep.get("result") != "ok":
                ok = False
            if int(rc.get("delete") or 0) != len(want):
                print("      ✗ 删除条数 %s ≠ 勾选 %d" % (rc.get("delete"), len(want)))
                ok = False

            qroot = rep.get("quarantine") or ""
            print("\n[5/6] 验隔离区布局与内容 …")
            print("      隔离区：%s" % qroot)
            for rel, _size in mine:
                q = os.path.join(qroot, rel.replace("/", os.sep))
                src_gone = not os.path.exists(os.path.join(game, rel.replace("/", os.sep)))
                in_q = os.path.isfile(q)
                same = in_q and _sha256(q) == before[rel]
                print("        %s 原件已移走 / %s 隔离区在 / %s 内容一致  %s"
                      % ("✓" if src_gone else "✗", "✓" if in_q else "✗",
                         "✓" if same else "✗", rel))
                if not (src_gone and in_q and same):
                    ok = False

            # 目录候选：**整棵树**都要在隔离区，游戏目录里不许留空壳。
            # 这条正是 D4 挖出的缺陷现场（旧代码 isfile(目录)==False →
            # 搬走就搬不回来），所以必须逐个文件点数，而不是只看目录在不在。
            for rel_dir, n_dir in dirs:
                ap_dir = os.path.join(game, rel_dir.replace("/", os.sep))
                q_dir = os.path.join(qroot, rel_dir.replace("/", os.sep))
                gone = not os.path.exists(ap_dir)
                q_n = (sum(len(fs) for _r, _d, fs in os.walk(q_dir))
                       if os.path.isdir(q_dir) else -1)
                print("        %s 原目录已移走 / %s 隔离区整棵在（%d/%d 个文件）  %s"
                      % ("✓" if gone else "✗", "✓" if q_n == n_dir else "✗",
                         q_n, n_dir, rel_dir))
                if not (gone and q_n == n_dir):
                    ok = False
                for i in range(n_dir):
                    sub = "" if i % 2 == 0 else "sub"
                    qf = os.path.join(q_dir, sub, "__d4verify_%d.log" % i)
                    if not os.path.isfile(qf):
                        print("          ✗ 隔离区里缺 %s" % qf)
                        ok = False

            # 报告逐条可查
            rdoc = json.loads(_get(port, "/api/remote/report/%s" % rep["txid"],
                                   timeout=20))["report"]
            dels = [a for a in rdoc.get("actions") or [] if a.get("op") == "delete"]
            print("      报告里 delete 记录 %d 条（应 %d）" % (len(dels), len(want)))
            for a in dels:
                print("        · kind=%s group=%s %s" % (a.get("kind"), a.get("group"),
                                                         a.get("path")))
            kinds = sorted(str(a.get("kind")) for a in dels)
            expect = sorted(["file"] * len(want_files) + ["dir"] * len(want_dirs))
            print("      kind 分布 %s（应 %s）" % (kinds, expect))
            if len(dels) != len(want) or kinds != expect:
                ok = False

            # 「能找回」的实证①：文件从隔离区真搬回一个，再比 sha256
            print("\n[6/6] 从隔离区搬回（模拟玩家「找回」），并校验 …")
            rel0 = mine[0][0]
            q0 = os.path.join(qroot, rel0.replace("/", os.sep))
            t0 = os.path.join(game, rel0.replace("/", os.sep))
            os.makedirs(os.path.dirname(t0), exist_ok=True)
            shutil.copy2(q0, t0)
            moved_back.append(t0)
            same = _sha256(t0) == before[rel0]
            print("      %s 文件搬回后 sha256 %s" % ("✓" if same else "✗",
                                                     "一致" if same else "不一致"))
            if not same:
                ok = False

            # 「能找回」的实证②：目录要**整棵树**搬得回来（玩家照报告路径拿回）
            for rel_dir, n_dir in dirs:
                q_dir = os.path.join(qroot, rel_dir.replace("/", os.sep))
                t_dir = os.path.join(game, rel_dir.replace("/", os.sep))
                try:
                    shutil.copytree(q_dir, t_dir, dirs_exist_ok=True)
                    back_n = sum(len(fs) for _r, _d, fs in os.walk(t_dir))
                    print("      %s 目录搬回 %s（%d/%d 个文件）"
                          % ("✓" if back_n == n_dir else "✗", rel_dir,
                             back_n, n_dir))
                    if back_n != n_dir:
                        ok = False
                except OSError as e:
                    print("      ✗ 目录搬回失败：%s（%s）" % (rel_dir, e))
                    ok = False

            # 没勾的玩家候选一个都不许动
            drift = []
            for c in others:
                ap = os.path.join(game, c["path"].replace("/", os.sep))
                try:
                    st = os.stat(ap)
                    now = (st.st_size, st.st_mtime_ns)
                except OSError:
                    now = None
                if now != other_stat[c["path"]]:
                    drift.append(c["path"])
            print("      未勾选的玩家候选：%d 项，变化 %d 项"
                  % (len(others), len(drift)))
            for p in drift[:5]:
                print("        ! 不该变的变了：%s" % p)
            if drift:
                ok = False

        finally:
            _stop(proc)
            wait_ports_closed()

    finally:
        # ★ 无论成功失败异常，测试文件一律清掉（含刚搬回的那份）。
        #   「部署到运行目录不留备份文件」是长期纪律，测试残留同样不能留。
        print("\n清理测试残留 …")
        left = 0
        for ap in made + moved_back:
            try:
                if os.path.isfile(ap):
                    os.remove(ap)
            except OSError:
                left += 1
        # 目录候选：先按文件逐个删（上面已覆盖），再整枝收壳
        for ad in made_dirs:
            try:
                if os.path.isdir(ad):
                    shutil.rmtree(ad, ignore_errors=True)
                if os.path.isdir(ad):
                    left += 1
                    continue
                # 造出来的 `…/d2rloader` 空壳（原本不存在）一并收掉；
                # rmdir 在非空时失败，正好当「不该删的别删」的保险。
                os.rmdir(os.path.dirname(ad))
            except OSError:
                pass
        print("  已清理 %d 个文件%s"
              % (len(made) + len(moved_back) - left,
                 "；残留 %d 个（需手删）" % left if left else ""))
        # 隔离区**故意不删**：那是这次事务的原始证据（报告里逐条指向它），
        # 而且它在应用数据目录、不在游戏目录，不违反「运行目录不留档」。
        print("  隔离区原件保留作证据（在数据目录 state/quarantine/ 下，可随时手删）")
        if left:
            ok = False

    print("\n== %s ==" % ("D4 真机验证通过：删得掉、隔离区按原路径、找得回、未勾不动"
                          if ok else "D4 真机验证未通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
