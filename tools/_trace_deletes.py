# -*- coding: utf-8 -*-
"""删除溯源：谁在这次对齐里删了文件？

背景
----
`tools/_e2e_fresh_install.py` 在 8,079 个文件全部写完之后被沙盒的批量删除护栏
掐断，护栏报的目标是 **game 目录里的 .sprite** —— 而 staging 清理理论上动不到
game 目录。两种可能必须分清：

  A. 执行器真的会删 game 目录里的文件（那就是产品缺陷，必须修）；
  B. 护栏把某类「替换」算成了删除（那就是测试环境限制，绕开即可）。

猜是没用的：`os.replace` 在 Windows 上就是 `MoveFileEx(REPLACE_EXISTING)`，
它既可能被算成「删掉目标」也可能被算成「改名」。所以要看到底是哪个 API、
从哪一行调用的。

做法
----
把 `os.remove / os.unlink / os.replace / os.rename / os.rmdir / shutil.rmtree`
各包一层，**先打印再调用**（打印必须 flush：护栏到点会直接 `os._exit`，
缓冲区里的东西会全部丢掉 —— 这正是上一次只看到半截输出的原因）。
然后照常跑一次完整对齐。

结果按「调用点」聚合，一眼能看出 8,000 次删除是不是同一个循环。

用法
----
    .venv/Scripts/python.exe tools/_trace_deletes.py
    .venv/Scripts/python.exe tools/_trace_deletes.py --limit 200
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_exec as rx      # noqa: E402
from configview import remote_manifest as rm  # noqa: E402
from configview import remote_plan as rp     # noqa: E402

RELEASE = os.path.join(ROOT, "release")

# ---- 先抓住「护栏装好之后」的当前实现，后面所有包装都调它 ----
_os_remove = os.remove
_os_unlink = os.unlink
_os_replace = os.replace
_os_rename = os.rename
_os_rmdir = os.rmdir
_sh_rmtree = shutil.rmtree

calls = []            # (api, caller, path)
LIMIT = 120


def _caller(depth=2):
    try:
        f = sys._getframe(depth)
        return "%s:%d %s" % (os.path.basename(f.f_code.co_filename),
                             f.f_lineno, f.f_code.co_name)
    except Exception:
        return "?"


def _note(api, path, extra=""):
    c = _caller(3)
    calls.append((api, c, str(path), extra))
    n = len(calls)
    if n <= LIMIT or n in (50, 51):
        print("  #%-4d %-7s %-42s %s%s"
              % (n, api, c, str(path)[-70:], (" " + extra) if extra else ""),
              flush=True)


def _wrap(name, fn, has_dst=False):
    def inner(*a, **k):
        try:
            _note(name, a[0] if a else k.get("path", ""),
                  ("→ " + str(a[1])[-60:]) if (has_dst and len(a) > 1) else "")
        except Exception:
            pass
        return fn(*a, **k)
    inner.__name__ = getattr(fn, "__name__", name)
    return inner


os.remove = _wrap("remove", _os_remove)
os.unlink = _wrap("unlink", _os_unlink)
os.replace = _wrap("replace", _os_replace, True)
os.rename = _wrap("rename", _os_rename, True)
os.rmdir = _wrap("rmdir", _os_rmdir)
shutil.rmtree = _wrap("rmtree", _sh_rmtree)


def main(argv):
    limit = 120
    no_rollback = "--no-rollback" in argv
    for i, a in enumerate(argv):
        if a == "--limit" and i + 1 < len(argv):
            limit = int(argv[i + 1])
    globals()["LIMIT"] = limit

    # ★ 2026-12-12：回滚会把「本次刚写入的文件」一个个删掉，8,079 个里删到第 50 个
    #   就会被沙盒的批量删除护栏掐断 —— 原始异常因此被埋在 8,000 次删除噪声后面。
    #   这里先打印**触发回滚的那个异常**，然后抛一个自己的异常跳过回滚：
    #   现场留着半成品（本来就是要看的），也不再产生任何删除。
    if no_rollback:
        import traceback
        _orig_rb = rx.Executor._rollback

        def _rb(self):
            print("\n>>> 触发回滚的原始异常：\n%s"
                  % "".join(traceback.format_exception(*sys.exc_info())), flush=True)
            print(">>> --no-rollback：跳过回滚，现场原样保留\n", flush=True)
            raise RuntimeError("__trace_skip_rollback__")

        rx.Executor._rollback = _rb
        print("（--no-rollback：只打印原始异常，不真回滚）", flush=True)

    zip_path = os.path.join(RELEASE, "pack-modpack-1.0.0.zip")
    manifest = os.path.join(RELEASE, "manifest.json")
    pack_json = os.path.join(RELEASE, "pack.json")
    for p in (zip_path, manifest, pack_json):
        if not os.path.isfile(p):
            print("缺少发布物：%s" % p)
            return 2

    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
    base = os.path.join(ROOT, ".tmp_trace", stamp)
    game = os.path.join(base, "game")
    data = os.path.join(base, "data")
    pack_dir = os.path.join(base, "pack")
    for d in (game, data, pack_dir):
        os.makedirs(d, exist_ok=True)
    try:
        os.link(zip_path, os.path.join(pack_dir, os.path.basename(zip_path)))
    except OSError:
        shutil.copy2(zip_path, os.path.join(pack_dir, os.path.basename(zip_path)))
    shutil.copy2(pack_json, os.path.join(pack_dir, "pack.json"))
    shutil.copy2(manifest, os.path.join(pack_dir, "manifest.json"))
    mpath = os.path.join(pack_dir, "manifest.json")

    doc, sha = rp.manifest_fingerprint(mpath)
    mod = (doc.get("mod") or {}).get("name") or ""
    print("现场 %s" % base, flush=True)

    t0 = time.time()
    disk = rp.scan_disk(game, rm.managed_roots(mod), with_hash=True)
    plan = rp.build_plan(doc, disk, manifest_sha=sha, game_dir=game,
                         ignore=rp.load_ignore(rp.ignore_path(data)),
                         mode="hash", manifest_file=mpath)
    parts, _pd, why = rx.find_pack_parts(mpath)
    print("计划待写 %d 条；包 %s（%s）" % (plan["counts"]["write"], bool(parts), why),
          flush=True)

    calls.clear()
    t1 = time.time()
    ex = rx.Executor(game, plan, pack_paths=parts, data_dir=data,
                     on_progress=lambda **kw: None, manifest_sha=sha,
                     # ★ 保留 staging：先排除掉「护栏把 staging 清理算进删除」这条，
                     #   剩下的才是真·game 目录里的删除
                     keep_staging=True)
    print("txid %s；staging %s" % (ex.txid, ex.staging), flush=True)
    err = None
    try:
        rep = ex.run(selected_candidates=[])
        print("\n执行完成：%s  %s" % (rep["result"],
                                 json.dumps(rep["counts"], ensure_ascii=False)),
              flush=True)
    except BaseException as e:            # noqa: BLE001  这里就是要看任何异常
        err = e
        print("\n执行中断：%s: %s" % (type(e).__name__, e), flush=True)

    print("\n==== 删除类调用 %d 次，耗时 %.1f 秒 ====" % (len(calls), time.time() - t1),
          flush=True)
    agg = {}
    for api, c, p, _x in calls:
        agg.setdefault((api, c), []).append(p)
    for (api, c), ps in sorted(agg.items(), key=lambda kv: -len(kv[1])):
        print("  %-7s %-46s %5d 次   例：%s" % (api, c, len(ps), ps[0][-60:]),
              flush=True)
    print("\n现场保留：%s" % base, flush=True)
    return 0 if err is None else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
