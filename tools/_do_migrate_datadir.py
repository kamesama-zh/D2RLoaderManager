# -*- coding: utf-8 -*-
"""真实迁移数据目录：`H:\\gamess\\Diablo3.3\\D2RLoader管理器` → `H:\\D2RLoader管理器`。

## 为什么必须模拟「打包态」

`paths.pointer_path()` = `default_data_dir()/data_dir.txt`，而
`default_data_dir()` 分两种：

    打包态（exe）  → %APPDATA%\\D2RLoader管理器        ← 真实运行场景
    源码态（本脚本）→ 项目根 F:\\AI\\wkbud\\ConifigStingX  ← 我们现在

如果直接跑，指针会写到**项目根**，而 exe 启动时读的是 `%APPDATA%` 的那份
—— 迁移完看起来 ok，实际 exe 还去旧位置，等于白做（而且项目根多出一个
莫名其妙的 `data_dir.txt`）。

所以这里显式把 `default_data_dir` 打到 `%APPDATA%\\D2RLoader管理器`，
与打包态完全一致。

## 安全设计

`migrate_data_dir(move=False)` 的语义（已读源码确认，并在演练中验证）：

    复制 → 逐项校验文件数+字节数 → **校验通过才写指针** → 旧目录改名保留

也就是说：**任何一步失败都不写指针，旧目录原封不动**。真正不可逆的只有
「旧目录改名」，而改名后仍完整保留（可以 unmigrate 搬回）。

## 用法

    :: 先看计划，一个字节都不动
    .venv/Scripts/python.exe tools/_do_migrate_datadir.py --dry-run

    :: 真做
    .venv/Scripts/python.exe tools/_do_migrate_datadir.py
"""
from __future__ import annotations

import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import datadir_migrate as M     # noqa: E402
from configview import paths as P               # noqa: E402

# 源：游戏目录树内的当前数据目录（从指针读，不硬编码）
# 目标：H: 盘根下，**在游戏目录树之外**
TARGET = "H:" + os.sep + "D2RLoader管理器"


def packing_default_dir():
    """模拟打包态的默认数据目录（exe 的真实行为）。"""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, P.APP_NAME)


def main(argv):
    dry = "--dry-run" in argv

    # ★ 关键：把「默认目录」打到 %APPDATA%，与打包态一致。
    #   不做这一步，指针会写进项目根，exe 根本读不到。
    real_default = packing_default_dir()
    P.default_data_dir = lambda: real_default
    assert os.path.normcase(P.pointer_path()).startswith(
        os.path.normcase(real_default)), "指针位置模拟失败，中止"

    src = P.read_pointer() or os.path.join(
        "H:" + os.sep, "gamess", "Diablo3.3", P.APP_NAME)

    print("== 真实迁移数据目录 ==")
    print("  当前指针      %s" % P.pointer_path())
    print("  指针指向(源)  %s" % src)
    print("  目标          %s" % TARGET)
    d_src = os.path.splitdrive(os.path.abspath(src))[0].upper()
    d_dst = os.path.splitdrive(os.path.abspath(TARGET))[0].upper()
    print("  同盘          %s（%s: → %s:）"
          % ("是 —— 复制会很快，但会占双份空间" if d_src == d_dst else "否",
             d_src, d_dst))

    # 前置：源必须存在、目标不能在源里面（check_target 会查，这里先给人看）
    if not os.path.isdir(src):
        print("\n  ✗ 源目录不存在：%s" % src)
        return 2
    n0, b0 = M._dir_stats(src)
    print("  源规模        %d 个文件 / %s"
          % (n0, M._human_size(b0)))

    # ---- 先跑 dry_run（内部会做 check_target + 空间计算）----
    print("\n[检查] dry_run（不动任何文件）")
    r0 = M.migrate_data_dir(src, TARGET, dry_run=True)
    if not r0.get("ok"):
        print("  ✗ 不能迁移：%s" % r0.get("error"))
        return 1
    print("  将搬 %d 项 / %d 个文件 / %s"
          % (len(r0.get("plan") or []), r0.get("total_files"),
             r0.get("total_human")))
    print("  目标盘可用 %s，需要 %s → 空间%s"
          % (r0.get("free_human"), r0.get("total_human"),
             "够" if r0.get("space_ok") else "**不够**"))
    for p in (r0.get("plan") or []):
        print("    %-38s %6d 个 / %10s"
              % (p["name"], p["files"], M._human_size(p["bytes"])))

    if not r0.get("space_ok"):
        print("\n  ✗ 空间不足，先清理 H: 盘再试")
        return 1

    if dry:
        print("\n（--dry-run，到此为止，一个字节都没动）")
        return 0

    # ---- 真跑 ----
    print("\n[执行] 复制 → 校验 → 写指针 → 旧目录改名保留")
    t0 = time.time()
    r = M.migrate_data_dir(src, TARGET, move=False)
    el = time.time() - t0

    print("  用时          %.1f 秒" % el)
    print("  ok            %s" % r.get("ok"))
    print("  verified      %s" % r.get("verified"))
    if r.get("error"):
        print("  error         %s" % r["error"])
    if r.get("note"):
        print("  note          %s" % r["note"])
    print("  旧目录保留    %s" % (r.get("old_kept") or "（未改名，见 note）"))

    if not r.get("ok"):
        print("\n✗ 迁移失败。按设计**指针没有被写**，数据目录仍在原处。")
        return 1

    # ---- 事后自检（不相信返回值，重新读一遍磁盘）----
    print("\n[自检] 不信返回值，重新查一遍")
    got = P.read_pointer()
    print("  read_pointer  %s" % got)
    ok_ptr = bool(got) and os.path.normcase(os.path.abspath(got)) == \
        os.path.normcase(os.path.abspath(TARGET))
    print("  指向新位置    %s" % ok_ptr)

    n1, b1 = M._dir_stats(TARGET)
    print("  新位置规模    %d 个文件 / %s（源 %d / %s）"
          % (n1, M._human_size(b1), n0, M._human_size(b0)))
    ok_data = (n1 == n0 and b1 == b0)
    print("  内容一致      %s" % ok_data)

    # 模拟重启：新进程重新导入
    print("\n[自检] 模拟重启（新进程）")
    probe = os.path.join(os.environ.get("TEMP") or ".", "_mig_restart_probe.py")
    with io.open(probe, "w", encoding="utf-8") as f:
        f.write(
            "# -*- coding: utf-8 -*-\n"
            "import json, os, sys\n"
            "sys.path.insert(0, %r)\n"
            "from configview import paths as P\n"
            "P.default_data_dir = lambda: %r\n"
            "d = P.data_dir()\n"
            "n = s = 0\n"
            "for base, _x, fs in os.walk(d):\n"
            "    for fn in fs:\n"
            "        n += 1\n"
            "        try: s += os.path.getsize(os.path.join(base, fn))\n"
            "        except OSError: pass\n"
            "print(json.dumps({'d': d, 'n': n, 's': s}))\n"
            % (ROOT, real_default))
    import subprocess
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    out = subprocess.run([sys.executable, probe], capture_output=True,
                         text=True, env=env, timeout=300)
    ok_restart = False
    if out.returncode == 0 and out.stdout.strip():
        info = json.loads(out.stdout.strip().splitlines()[-1])
        print("  data_dir()    %s" % info["d"])
        print("  读到          %d 个文件 / %s"
              % (info["n"], M._human_size(info["s"])))
        ok_restart = (os.path.normcase(os.path.abspath(info["d"]))
                      == os.path.normcase(os.path.abspath(TARGET))
                      and info["n"] == n0 and info["s"] == b0)
    else:
        print("  探针失败：%s" % (out.stderr or "")[-300:])
    print("  重启后一致    %s" % ok_restart)
    try:
        os.remove(probe)
    except OSError:
        pass

    print("\n== 结论 ==")
    allok = ok_ptr and ok_data and ok_restart
    if allok:
        print("迁移成功：指针指向新位置、数据逐项一致、重启后能找到。")
        print("旧目录：%s" % (r.get("old_kept") or "（未改名）"))
        print("确认没问题后，旧目录可以手动删除腾出空间。")
    else:
        print("有检查没过，**先别删旧目录**：%s"
              % ", ".join(k for k, v in (("指针", ok_ptr), ("数据", ok_data),
                                         ("重启", ok_restart)) if not v))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
