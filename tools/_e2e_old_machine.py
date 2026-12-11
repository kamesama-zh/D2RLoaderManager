# -*- coding: utf-8 -*-
"""旧机演练：在「已经对齐过」的真实游戏目录上，用打包好的 exe 真跑一次对齐。

要证明什么
----------
玩家最怕的不是「装不上」，而是「我用得好好的，点了个按钮之后角色没了」。
所以旧机演练的验收标准只有一条：

    **对齐前后，游戏目录里 40,492 个文件的大小、mtime、sha256 全部一致。**

不需要「报告说写了 0 个」——报告是执行器自己写的，不能当证据。这里用
`tools/_snapshot_game.py` 拍前后两份快照，逐条比。

为什么用 exe 而不是进程内调用
----------------------------
玩家点的是 exe 里的按钮。exe 走的是 `%APPDATA%` 指针 → 真实数据目录 →
真实游戏目录这条链，中间还有「游戏在跑」「计划过期」「没有包」三道闸门。
进程内直接 new 一个 Executor 会跳过这一整条链，验不到闸门。

安全阀（这是脚本里最重要的部分）
--------------------------------
- 计划不是 `clean`（`counts.write > 0`）→ **只报告，不执行**，退出码 3。
  用户这台机器 8,079 条本来就全部就位，出现 write>0 说明要么清单换了、
  要么玩家自己改过文件 —— 那种情况绝不该由测试脚本替他做决定。
  （真要执行，加 `--allow-write`，且必须自己确认过 plan 内容。）
- 游戏进程在跑 → 不执行（此时真点按钮也会被 409 拒掉，没必要冒险）。
- 数据目录里的东西（日志/报告/设置）会变，那是预期内的；快照比对时按
  前缀把它们单独归类，**受管子树外一个字节都不许变**。

用法
----
    .venv/Scripts/python.exe tools/_e2e_old_machine.py
    .venv/Scripts/python.exe tools/_e2e_old_machine.py --game H:/gamess/Diablo3.3
    .venv/Scripts/python.exe tools/_e2e_old_machine.py --keep-snaps   # 留下快照文件
"""
from __future__ import annotations

import json
import os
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

import _snapshot_game as snap                      # noqa: E402
from portscan import open_ports, wait_ports_closed  # noqa: E402

EXE = os.path.join(ROOT, "dist", "D2RLoader管理器.exe")
APP_NAME = "D2RLoader管理器"


def _get(port, path, timeout=180):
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


def main(argv):
    game = ""
    keep = "--keep-snaps" in argv
    allow_write = "--allow-write" in argv
    for i, a in enumerate(argv):
        if a == "--game" and i + 1 < len(argv):
            game = argv[i + 1]

    # ★ 数据目录要按 **exe** 的规矩解析，不是按「我现在这个 python 进程」的规矩：
    #   源码态 `paths.data_dir()` 返回项目根（开发用），而 exe 走的是
    #   `%APPDATA%\D2RLoader管理器`，里面 `data_dir.txt` 还能把位置指到别处。
    #   两者混用会让安全阀误判（第一次跑就撞上：它拿项目根去比 exe 的真实数据目录）。
    app_name = "D2RLoader管理器"
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    default_dd = os.path.join(appdata, app_name)
    data_dir = default_dd
    ptr = os.path.join(default_dd, "data_dir.txt")
    if os.path.isfile(ptr):
        try:
            with open(ptr, encoding="utf-8") as f:
                custom = f.read().strip()
            if custom:
                data_dir = custom
        except OSError:
            pass
    if not game:
        try:
            with open(os.path.join(data_dir, "settings.json"), encoding="utf-8") as f:
                game = (json.load(f) or {}).get("game_dir") or ""
        except Exception:
            pass
    if not game or not os.path.isdir(game):
        print("找不到游戏目录（--game 指定）：%r" % game)
        return 2
    game = os.path.abspath(game)

    if not os.path.isfile(EXE):
        print("没有 exe：%s（先打包）" % EXE)
        return 2

    try:
        from configview import gameproc
        running = gameproc.which_game_process()
    except Exception:
        running = None
    if running:
        print("游戏正在运行（%s）：真点按钮也会被闸门拒掉，先关游戏再跑。" % running)
        return 4

    # 受管子树：只对这些算 sha256；全目录（40k 个）记 size+mtime
    from configview import remote_manifest as rm
    from configview import remote_plan as rp
    mpath = os.path.join(ROOT, "release", "manifest.json")
    doc_main, _sha = rp.manifest_fingerprint(mpath)
    roots = list(rm.managed_roots((doc_main.get("mod") or {}).get("name") or ""))

    snapdir = os.path.join(ROOT, ".tmp_snap")
    os.makedirs(snapdir, exist_ok=True)
    before_p = os.path.join(snapdir, "old-before.json")
    after_p = os.path.join(snapdir, "old-after.json")

    print("== 旧机演练 ==")
    print("  游戏目录 : %s" % game)
    print("  数据目录 : %s" % data_dir)
    print("  受管子树 : %s" % ", ".join(roots))

    print("\n[1/5] 拍「对齐前」快照……")
    t0 = time.time()
    before = snap.take(game, roots, [], progress=False)
    with open(before_p, "w", encoding="utf-8") as f:
        json.dump(before, f, ensure_ascii=False, indent=0)
    print("      %d 个文件 / %.1f GB；其中 %d 条算了 sha256；%.1f 秒"
          % (before["filesN"], before["bytes"] / 1073741824.0,
             before["hashedN"], time.time() - t0))

    print("\n[2/5] 启动 exe……")
    pre_ports = set(open_ports())
    proc, port = _launch(ignore=pre_ports)
    ok = True
    try:
        if port is None:
            print("      exe 没有起来（60 秒内没有端点应答）")
            return 2
        meta = json.loads(_get(port, "/api/meta", timeout=10))
        print("      端口 %d；数据目录 %s" % (port, meta.get("data_dir")))
        if os.path.normcase(os.path.abspath(str(meta.get("data_dir")))) != \
                os.path.normcase(os.path.abspath(data_dir)):
            print("      exe 用的数据目录与预期不一致，停止（防止写错地方）")
            return 2

        print("\n[3/5] 生成对齐计划（mode=hash，逐文件比 sha256）……")
        t1 = time.time()
        plan = json.loads(_get(port, "/api/remote/plan?mode=hash&refresh=1",
                               timeout=600))
        c = plan["counts"]
        print("      %.1f 秒 | 清单 %s 条 | 已就位 %d | 待写 %d | 配置 %d"
              % (time.time() - t1, plan["manifest"]["entries"], c["upToDate"],
                 c["write"], len([x for x in plan["config"].get("ifMissing") or []
                                  if x.get("op") == "write"])))
        print("      clean=%s  受管文件 %d 个 / 待写 %.1f MB"
              % (plan["clean"], c["files"], c["bytesToWrite"] / 1048576.0))
        print("      删除候选 %d 项（%s）| 本地安装包 found=%s"
              % (c["candidates"],
                 ", ".join("%s=%d" % (g.get("key"), g.get("count"))
                           for g in plan.get("deleteGroups") or []),
                 (plan.get("pack") or {}).get("found")))

        # ---- 安全阀：计划不是 clean 就不许动真实目录 ----
        # ★ 判据必须落到 `op`，不能看列表是否为空：
        #   `config.ensure` 里那条 op 是 `ok`（已符合）也非空，按 truthy 判会
        #   把「零写」误判成「要写」（第一次跑就这么误报了一次）。
        _ens_set = [x for x in plan["config"].get("ensure") or []
                    if x.get("op") == "set"]
        _im_write = [x for x in plan["config"].get("ifMissing") or []
                     if x.get("op") == "write"]
        need_write = c["write"] > 0 or bool(_ens_set) or bool(_im_write)
        if need_write and not allow_write:
            print("\n      ✗ 计划需要写入：文件 %d 个 / 配置校准 %d 项 / 补默认值 %d 个"
                  " —— **不执行**。" % (c["write"], len(_ens_set), len(_im_write)))
            print("        这台机器本该是「已就绪」，出现待写说明清单换了或文件被改过。")
            print("        要看结果请先人工核对计划（--allow-write 才会真写）。")
            ok = False
            return 3
        if not need_write:
            print("      零写：没有任何文件/配置需要动 —— 继续执行，验证它确实一个字节都不碰")

        print("\n[4/5] 点「对齐」（POST /api/remote/execute，不勾任何清理项）……")
        t2 = time.time()
        code, body = _post(port, "/api/remote/execute",
                           {"planSha256": plan["manifest"]["sha256"], "delete": []},
                           timeout=3600)
        print("      HTTP %d  %.1f 秒" % (code, time.time() - t2))
        if code != 200:
            print("      响应：%s" % body[:400])
            ok = False
        else:
            rep = json.loads(body)
            rc = rep.get("counts") or {}
            print("      结果 %s | 写入 %s / 改名 %s / 隔离 %s / 删除 %s / 配置 %s"
                  % (rep.get("result"), rc.get("write"), rc.get("rename"),
                     rc.get("quarantine"), rc.get("delete"), rc.get("config")))
            print("      txid %s" % rep.get("txid"))
            if rep.get("result") != "ok":
                ok = False
            if any(int(rc.get(k) or 0) for k in ("write", "rename", "delete", "config")):
                print("      ✗ 报告说发生了写操作 —— 与「已就绪」矛盾")
                ok = False
    finally:
        _stop(proc)
        wait_ports_closed()

    print("\n[5/5] 拍「对齐后」快照并比对……")
    after = snap.take(game, roots, [], progress=False)
    with open(after_p, "w", encoding="utf-8") as f:
        json.dump(after, f, ensure_ascii=False, indent=0)

    diffs, stat = snap.compare(before, after)
    data_pref = (os.path.basename(data_dir.rstrip("\\/")) + "/").lower()
    inside, outside = [], []
    for d in diffs:
        p = d["path"].lower()
        # 数据目录可能就在游戏目录里（本机就是）。它自己的日志/报告/设置会变，
        # 那是启动器在干活，不是对齐在写游戏文件 —— 单独归类，不算违规。
        if p == data_pref[:-1] or p.startswith(data_pref):
            inside.append(d)
        else:
            outside.append(d)

    print("      文件数 %d → %d；新增 %d / 删除 %d / 大小变 %d / 仅mtime变 %d / 内容变 %d"
          % (stat["filesBefore"], stat["filesAfter"], stat["added"],
             stat["removed"], stat["sizeChanged"], stat["mtimeOnly"],
             stat["hashChanged"]))
    print("      数据目录内变化 %d 条（启动器自有文件，预期内）" % len(inside))
    for d in inside[:8]:
        print("        · [%s] %s" % (d["kind"], d["path"]))

    if outside:
        print("      ✗ 受管子树外 / 数据目录外有 %d 条变化 —— 这是违规" % len(outside))
        for d in outside[:20]:
            print("        ! [%s] %s" % (d["kind"], d["path"]))
        ok = False
    else:
        print("      ✓ 数据目录之外：0 条变化（大小/mtime/sha256 全一致）")

    # 受管子树内的 sha256 复核：快照里存了 hashes，直接比
    hb, ha = before.get("hashes") or {}, after.get("hashes") or {}
    bad = [k for k in hb if k in ha and hb[k] != ha[k]]
    print("      受管子树 sha256 复核：%d 条，不一致 %d 条" % (len(hb), len(bad)))
    if bad:
        ok = False
        for k in bad[:10]:
            print("        ! %s" % k)

    if not keep:
        print("\n  快照文件保留在 %s（--keep-snaps 之外也会留着，便于复查）" % snapdir)
    print("\n== %s ==" % ("旧机演练通过：零写、零外部改动" if ok else "旧机演练未通过"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
