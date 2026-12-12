# -*- coding: utf-8 -*-
"""数据目录迁移 · 「只拷不删」真机演练（T4 前置）。

## 为什么要这个演练

T4 要求「数据目录移到游戏目录外」，本机真实数据 **5,571 个文件 / 2.9 GB**
全在 `H:\\gamess\\Diablo3.3\\D2RLoader管理器`（游戏目录树里），
包括 `mods-src` / `backups` / `baselines` / `state`（隔离区与报告）/ `plugin-library`。
搬错了就是**真实数据丢失**。

所以先做一次演练，不改动任何真实数据：

    · 把整个数据目录**复制**一份到临时目录，当成「源」
    · 目标也放临时目录，**跨盘**（源在 C:，目标在 H:，与真实场景一致）
    · 跑真实 `migrate_data_dir(move=False)` —— 复制 + 校验 + 写指针
    · 模拟「重启」：重新读指针，确认能找到新位置、数据完整
    · 全程 `pointer_path()` 被重定向到沙箱，**不碰你真实的 data_dir.txt**

## 三条验证目标（对应 T4 验收条件）

1. **指针生效**：迁移后 `read_pointer()` 返回新目录
2. **重启后仍能找到**：新进程重新导入模块 → `data_dir()` 指向新目录且数据在
3. **旧目录保留**：`*.migrated-<戳>` 还在（`move=False` 的语义），能 `unmigrate` 回去

## 用法

    .venv/Scripts/python.exe tools/_e2e_datadir_migrate.py
    .venv/Scripts/python.exe tools/_e2e_datadir_migrate.py --real   # 用真实数据目录的**副本**（慢，2.9GB）
    .venv/Scripts/python.exe tools/_e2e_datadir_migrate.py --keep   # 保留现场
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import datadir_migrate as M     # noqa: E402
from configview import paths as P               # noqa: E402

OK, FAIL = [], []


def emit(good, msg):
    (OK if good else FAIL).append(msg)
    print("  %s %s" % ("ok  " if good else "FAIL", msg))


def stats(path):
    """(文件数, 总字节)。与 datadir_migrate._dir_stats 同口径。"""
    return M._dir_stats(path)


def build_fake_datadir(root):
    """造一份「结构像真实数据目录」的样本，含各类型的东西。

    刻意包含：
      · 大文件（模拟 versions / backups 的体量）
      · 深层嵌套目录（模拟 plugin-library 的包结构）
      · 中文目录名（`分享` —— 真实目录里就有，测编码/路径处理）
      · 空目录（copy 时容易被漏掉）
      · 只读文件属性（copy2 要保留）
      · `.tmp_upload`（SKIP 项，必须**不搬**）
    """
    made = []

    def w(rel, data):
        p = os.path.join(root, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        made.append(p)

    # versions / backups：大文件
    w("versions/v1/manifest.json", b'{"v":1}' * 5000)
    w("versions/v1/payload.bin", os.urandom(2 * 1024 * 1024))
    w("versions/v2/payload.bin", os.urandom(1024 * 1024))
    w("backups/b1/full.zip", os.urandom(1536 * 1024))
    # baselines / snapshots / history
    w("baselines/bl1/baseline.json", b'{"base":true}' * 1000)
    w("snapshots/s1/data.bin", os.urandom(256 * 1024))
    w("history/h.json", b'{"h":[]}')
    # plugin-library：深层嵌套
    w("plugin-library/pkgs/a/1.0/payload/plugin.dll", os.urandom(128 * 1024))
    w("plugin-library/pkgs/a/1.0/meta.json", b'{"name":"a"}')
    w("plugin-library/pkgs/b/2.1/deep/x/y/z/deepfile.txt", b"deep")
    w("plugin-library/index.json", b'{"pkgs":["a","b"]}')
    # settings / cache / 日志
    w("settings.json", b'{"theme":"glass"}')
    w("translate_cache.json", b'{}')
    w("client.log", b"line\n" * 3000)
    # mods-src / state（上一轮跨卷修复涉及的目录）
    w("mods-src/Foo/data/global/excel/item.txt", b"item")
    w("state/quarantine/tx1/mods/x/y.txt", b"quarantined")
    w("state/reports/tx1.json", b'{"result":"ok"}')
    # player-options / modwall
    w("player-options/po.json", b"{}")
    w("modwall.json", b"{}")
    w("mods-deploy.json", b"{}")
    w("mods-page.json", b"{}")
    w("name_overrides.json", b"{}")
    w("startup.log", b"boot\n")
    # 中文目录名（真实目录里就有 `分享`）
    w("分享/说明.txt", b"share")
    # 空目录（copy 容易漏）
    os.makedirs(os.path.join(root, "versions", "empty-dir"), exist_ok=True)
    # SKIP 项：不该被搬走
    w(".tmp_upload/leftover.tmp", b"should stay")

    # 一个只读文件（copy2 要保留属性）
    ro = os.path.join(root, "settings.json")
    try:
        os.chmod(ro, 0o444)
    except OSError:
        pass

    return made


def count_all(root):
    """整棵树的 (文件数, 字节数)，用于「复制前后一致」的总量对照。"""
    n = size = 0
    for base, _d, fs in os.walk(root):
        for fn in fs:
            n += 1
            try:
                size += os.path.getsize(os.path.join(base, fn))
            except OSError:
                pass
    return n, size


def main(argv):
    keep = "--keep" in argv
    use_real = "--real" in argv

    # ---- 沙箱：指针与默认目录全部重定向到临时位置 ----
    sandbox = tempfile.mkdtemp(prefix="d2r_mig_sandbox_")
    fake_appdata = os.path.join(sandbox, "appdata")
    os.makedirs(fake_appdata, exist_ok=True)

    # 源：C:（沙箱）；目标：H:（模拟「挪到别的盘」）
    src = os.path.join(sandbox, "old_data")
    dst_root = tempfile.mkdtemp(prefix="d2r_mig_dst_", dir="H:/gamess")
    dst = os.path.join(dst_root, "manager_data")

    d_src = os.path.splitdrive(os.path.abspath(src))[0].upper()
    d_dst = os.path.splitdrive(os.path.abspath(dst))[0].upper()

    print("== 数据目录迁移演练（只拷不删）==")
    print("  沙箱      %s" % sandbox)
    print("  源数据    %s  (%s:)" % (src, d_src))
    print("  目标      %s  (%s:)" % (dst, d_dst))
    print("  跨盘      %s" % ("是" if d_src != d_dst else "否（演练效果会打折）"))
    print("  指针位置  重定向到沙箱，不碰真实 data_dir.txt")

    # ★ 把 paths 的三个函数打到沙箱 —— 这是整个演练安全的唯一关键。
    #   不这样做的话 pointer_path() 会返回项目根 / %APPDATA% 下的真文件，
    #   演练会**真的改写你当前的数据目录指向**。
    _orig = (P.pointer_path, P.default_data_dir)
    P.pointer_path = lambda: os.path.join(fake_appdata, P.POINTER_NAME)
    P.default_data_dir = lambda: fake_appdata
    assert P.pointer_path().startswith(sandbox), "重定向失败，立即中止"
    print("  指针重定向 %s" % P.pointer_path())

    try:
        # ---- 备料 ----
        os.makedirs(src, exist_ok=True)
        if use_real:
            # 真实数据目录位置：环境变量 > 本机已知路径 > 指针文件
            real = (os.environ.get("D2R_REAL_DATA_DIR")
                    or (P.read_pointer() or "")
                    or r"H:\gamess\Diablo3.3\D2RLoader管理器")
            print("\n[备料] 从真实数据目录**复制**一份（%s）…" % real)
            if not os.path.isdir(real):
                print("  ✗ 真实数据目录不存在：%s" % real)
                return 2
            # ★ 只复制到沙箱，**绝不改动真实目录**
            for name in os.listdir(real):
                s = os.path.join(real, name)
                d = os.path.join(src, name)
                if os.path.isdir(s):
                    shutil.copytree(s, d)
                else:
                    shutil.copy2(s, d)
        else:
            print("\n[备料] 造样本数据目录（结构仿真实目录）…")
            build_fake_datadir(src)

        src_files, src_bytes = count_all(src)
        items = sorted(i for i in os.listdir(src) if i not in M.SKIP_ITEMS)
        # ★ 基线要**排除 SKIP 项**：迁移按设计不搬 `.tmp_upload` / `.tmp_import` /
        #   `data_dir.txt`，用「整棵树」当基线会永远差那几项（我第一次就踩了）。
        skip_files = skip_bytes = 0
        for name in M.SKIP_ITEMS:
            p = os.path.join(src, name)
            if os.path.exists(p):
                n, b = stats(p)
                skip_files += n
                skip_bytes += b
        exp_files, exp_bytes = src_files - skip_files, src_bytes - skip_bytes
        print("  源：%d 个文件 / %s（其中 SKIP 项 %d 个 / %s 不搬）"
              % (src_files, M._human_size(src_bytes), skip_files,
                 M._human_size(skip_bytes)))
        print("  预期搬过去：%d 个文件 / %s / %d 项"
              % (exp_files, M._human_size(exp_bytes), len(items)))
        emit(src_files > 0, "源数据非空")

        # ---- 1) dry_run 必须一个字节都不动 ----
        print("\n[1] dry_run：只列计划，不动数据")
        r0 = M.migrate_data_dir(src, dst, dry_run=True)
        emit(bool(r0.get("ok")), "dry_run 返回 ok")
        emit(not os.path.exists(dst), "dry_run 没有创建目标目录")
        emit(r0.get("total_files") == exp_files,
             "dry_run 报的文件数已排除 SKIP 项（%s，预期 %d）"
             % (r0.get("total_files"), exp_files))
        emit(bool(r0.get("space_ok")), "目标盘空间够（%s 可用 / 需 %s）"
             % (r0.get("free_human"), r0.get("total_human")))

        # ---- 2) 真跑：复制 + 校验 + 写指针 ----
        print("\n[2] 真跑 move=False（复制，不动源）")
        t0 = time.time()
        r = M.migrate_data_dir(src, dst, move=False)
        el = time.time() - t0
        print("  ok=%s verified=%s 用时 %.1fs" % (r.get("ok"), r.get("verified"), el))
        if r.get("error"):
            print("  error: %s" % r["error"])
        emit(bool(r.get("ok")), "迁移返回 ok")
        emit(bool(r.get("verified")), "校验通过（文件数 + 字节数）")

        # 源还在原处（move=False 的语义：复制，不移动）
        # 注意：成功路径会把 src **改名**成 *.migrated-<戳>，所以「原路径不存在」
        # 是正常的，但数据必须还在（在改名后的目录里）
        old_kept = r.get("old_kept") or ""
        emit(bool(old_kept), "旧目录被改名保留（%s）"
             % (os.path.basename(old_kept) if old_kept else "无 —— 可能是被占用"))
        if old_kept and os.path.isdir(old_kept):
            o_n, o_b = count_all(old_kept)
            emit(o_n == src_files, "旧目录数据完整保留（%d/%d 个文件）" % (o_n, src_files))
            emit(o_b == src_bytes, "旧目录字节数一致")

        # ---- 3) 数据完整性：逐项对比 ----
        print("\n[3] 数据完整性：逐项对比源与目标")
        bad = []
        for name in items:
            s_old = os.path.join(old_kept or src, name)
            s_new = os.path.join(dst, name)
            a, b = stats(s_old), stats(s_new)
            if a != b:
                bad.append("%s：源 %s → 新 %s" % (name, a, b))
        emit(not bad, "全部 %d 项文件数与字节数一致" % len(items))
        for x in bad[:5]:
            print("       %s" % x)

        # SKIP 项不该被搬
        emit(not os.path.exists(os.path.join(dst, ".tmp_upload")),
             "SKIP 项 .tmp_upload 没有被搬过去")

        # 中文目录名 / 深层嵌套 / 空目录
        # ★ 只在「造样本」模式下验证：`--real` 用的是真实目录，
        #   里面不一定有这几个特意造的样本（第一次在 --real 下跑就假红了）。
        if not use_real:
            emit(os.path.isfile(os.path.join(dst, "分享", "说明.txt")),
                 "中文目录名正常搬过去")
            emit(os.path.isfile(os.path.join(dst, "plugin-library", "pkgs", "b", "2.1",
                                            "deep", "x", "y", "z", "deepfile.txt")),
                 "深层嵌套（z/ 下 5 层）完整")
            emit(os.path.isdir(os.path.join(dst, "versions", "empty-dir")),
                 "空目录也搬过去了")
        else:
            # 真实目录：改验「有几项」——19 项全部到位，且每项都非空
            print("      （--real 模式：跳过专用样本检查，改为验「所有项都到位」）")
            missing = [n for n in items if not os.path.exists(os.path.join(dst, n))]
            emit(not missing, "真实目录 %d 项全部到位" % len(items))
            empty_ok = all(
                stats(os.path.join(dst, n))[0] > 0
                for n in items
                if os.path.isdir(os.path.join(dst, n))
                and stats(os.path.join(old_kept or src, n))[0] > 0)
            emit(empty_ok, "有内容的项搬过去后都不是空的")
            # 中文路径支持（真实目录里也有中文项）
            zh = [n for n in os.listdir(old_kept or src)
                  if any(ord(c) > 127 for c in n)]
            if zh:
                emit(all(os.path.exists(os.path.join(dst, n)) for n in zh),
                     "真实目录里的中文项也搬过去了（%d 项）" % len(zh))

        # ---- 4) 指针生效 ----
        print("\n[4] 指针生效")
        got = P.read_pointer()
        emit(got is not None, "read_pointer() 有值（%s）" % got)
        emit(bool(got) and os.path.normcase(os.path.abspath(got))
             == os.path.normcase(os.path.abspath(dst)), "指针指向新目录")
        emit(os.path.isfile(P.pointer_path()), "指针文件确实写出来了")
        with io.open(P.pointer_path(), encoding="utf-8") as f:
            content = f.read().strip()
        emit(content == os.path.abspath(dst), "指针文件内容就是目标路径")

        # ---- 5) 模拟重启：新进程重新导入，看能不能找到 ----
        print("\n[5] 模拟重启（新进程重新导入模块）")
        probe = os.path.join(sandbox, "_restart_probe.py")
        with io.open(probe, "w", encoding="utf-8") as f:
            f.write(
                "# -*- coding: utf-8 -*-\n"
                "import json, os, sys\n"
                "sys.path.insert(0, %r)\n"
                "from configview import paths as P\n"
                "P.pointer_path = lambda: %r\n"
                "P.default_data_dir = lambda: %r\n"
                "d = P.data_dir()\n"
                "n = size = 0\n"
                "for base, _x, fs in os.walk(d):\n"
                "    for fn in fs:\n"
                "        n += 1\n"
                "        try: size += os.path.getsize(os.path.join(base, fn))\n"
                "        except OSError: pass\n"
                "print(json.dumps({'data_dir': d, 'files': n, 'bytes': size}))\n"
                % (ROOT, P.pointer_path(), P.default_data_dir()))
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        out = subprocess.run([sys.executable, probe], capture_output=True,
                             text=True, env=env, timeout=180)
        if out.returncode != 0:
            emit(False, "重启探针失败：%s" % (out.stderr or "")[-400:])
        else:
            info = json.loads(out.stdout.strip().splitlines()[-1])
            print("  新进程 data_dir() = %s" % info["data_dir"])
            emit(os.path.normcase(os.path.abspath(info["data_dir"]))
                 == os.path.normcase(os.path.abspath(dst)),
                 "重启后 data_dir() 仍指向新目录")
            emit(info["files"] == exp_files,
                 "重启后读到的文件数一致（%d/%d）" % (info["files"], exp_files))
            emit(info["bytes"] == exp_bytes,
                 "重启后读到的字节数一致（%d/%d）" % (info["bytes"], exp_bytes))

        # ---- 6) 断链场景：目标被删 → 必须退回默认，不能启动失败 ----
        print("\n[6] 断链场景：目标目录被删（模拟移动硬盘拔掉）")
        apart = dst + "_gone"
        os.rename(dst, apart)
        try:
            got2 = P.read_pointer()
            emit(got2 is None, "目标不存在时 read_pointer() 返回 None（不抛异常）")
            d2 = P.data_dir()
            emit(os.path.normcase(os.path.abspath(d2))
                 == os.path.normcase(os.path.abspath(fake_appdata)),
                 "退回默认目录而不是崩掉")
        finally:
            os.rename(apart, dst)

        # ---- 7) 撤销：unmigrate 能搬回去 ----
        print("\n[7] 撤销（unmigrate 搬回原位）")
        if old_kept and os.path.isdir(old_kept):
            # `unmigrate(old_kept)` 的语义：把 old_kept 的内容复制回
            # **当前指针指向的目录**（= dst），然后清掉指针。
            ru = M.unmigrate(old_kept)
            print("  unmigrate ok=%s error=%s" % (ru.get("ok"), ru.get("error") or "-"))
            emit(bool(ru.get("ok")), "unmigrate 返回 ok")
            emit(P.read_pointer() is None, "撤销后指针被清除")
            # unmigrate 不做 SKIP 过滤（它按 listdir(old_kept) 全搬），
            # 而 old_kept 里本来就有 SKIP 项 —— 所以基线是整棵树
            n_back, b_back = count_all(dst)
            emit(n_back >= src_files,
                 "撤销后数据回到原位（%d 个文件，源 %d）" % (n_back, src_files))
        else:
            print("  （旧目录没保留，跳过撤销验证）")

    finally:
        P.pointer_path, P.default_data_dir = _orig
        if keep:
            print("\n  现场保留：\n    沙箱 %s\n    目标 %s" % (sandbox, dst_root))
        else:
            shutil.rmtree(sandbox, ignore_errors=True)
            shutil.rmtree(dst_root, ignore_errors=True)
            print("\n  现场已清理；真实 data_dir.txt 未被触碰")

    print("\n== 通过 %d，失败 %d ==" % (len(OK), len(FAIL)))
    for m in FAIL:
        print("  - " + m)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
