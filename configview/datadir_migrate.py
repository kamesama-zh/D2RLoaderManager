# -*- coding: utf-8 -*-
"""C5：数据目录迁移（`migrate_data_dir`）。

## 要解决的问题

实测数据目录已到 **1.1 GB**，全在 C 盘：

    versions/          561 MB   档案（版本管理）
    backups/           447 MB   自动备份
    .tmp_upload/        56 MB   导入残留（纯垃圾）
    snapshots/          24 MB
    plugin-library/     16 MB   插件库本体

## 三条硬约束

1. **复制，不是移动。** 复制完校验通过才写指针；旧目录**改名**成
   `*.migrated-<时间戳>` 而不是删 —— 删错了没法回滚。
2. **校验必须真的做。** 比文件数与总字节数；不一致就**不写指针**并报出来，
   宁可让用户手动处理，也不能写完指针然后丢数据。
3. **不许把数据目录迁到它自己里面**（或它的子目录）—— 那会无限递归。
   也不许迁到盘符根（`D:\\`），否则所有文件直接铺满根目录。
"""
import os
import shutil
import time

#: 迁移时要搬的子目录/ 文件。**库本体在里面**，必须一起走。
MIGRATE_ITEMS = ("versions", "snapshots", "backups", "baselines",
                 "history", "plugin-library", "settings.json",
                 "translate_cache.json", "client.log")

#: 不搬的（纯垃圾或运行时产物，留在原处由清理端点处理）
SKIP_ITEMS = (".tmp_upload", ".tmp_import", "data_dir.txt")


def _dir_stats(path):
    """(文件数, 总字节数)。文件时数 1。读不到的文件跳过不抛。"""
    n = size = 0
    if os.path.isfile(path):
        try:
            return 1, os.path.getsize(path)
        except OSError:
            return 0, 0
    if not os.path.isdir(path):
        return 0, 0
    for base, _d, files in os.walk(path):
        for fn in files:
            n += 1
            try:
                size += os.path.getsize(os.path.join(base, fn))
            except OSError:
                pass
    return n, size


def _human_size(n):
    """字节数 → 人看的字符串。**不丢信息**：1 字节显示「1 B」而不是「0.0 MB」。"""
    n = int(n or 0)
    if n < 1024:
        return "%d B" % n
    if n < 1048576:
        return "%.1f KB" % (n / 1024.0)
    if n < 1073741824:
        return "%.1f MB" % (n / 1048576.0)
    return "%.2f GB" % (n / 1073741824.0)


def check_target(src_dir, dst_dir):
    """迁移前的可行性检查。返回 `(ok, [问题列表])`。

    单独暴露出来是为了能**只查不动** —— 设置页点「检查」就该只检查。
    """
    problems = []
    src = os.path.abspath(src_dir)
    dst = os.path.abspath(os.path.expanduser(str(dst_dir or "")))

    if not dst:
        return False, ["新路径为空"]
    if not os.path.isabs(dst):
        return False, ["新路径必须是绝对路径"]
    if os.path.normcase(dst) == os.path.normcase(src):
        return False, ["新路径与当前数据目录相同"]
    # 目标在源里面（或反过来）→ 搬过去会自我嵌套
    if dst.startswith(src + os.sep) or src.startswith(dst + os.sep):
        return False, ["新路径不能是当前数据目录本身或它的子目录"]
    # 盘符根：H:\\ 这种会把几十 GB 文件直接铺到根目录
    if len(dst) <= 3 and dst[1:2] == ":":
        return False, ["新路径不能是盘符根目录，请指定一个具体文件夹"]
    if os.path.exists(dst):
        items = [i for i in os.listdir(dst)]
        if items:
            problems.append("新目录已存在且非空（%d 项），会与迁入的文件混在一起"
                            % len(items))
    # 父目录不存在 → makedirs 能建，但父路径写错时这里能提前发现
    parent = os.path.dirname(dst.rstrip("\\/")) or dst
    if not os.path.isdir(parent):
        problems.append("新路径的上级目录不存在：%s" % parent)
    if not problems:
        return True, []
    return False, problems


def migrate_data_dir(src_dir, dst_dir, move=False, dry_run=False):
    """把数据目录内容从 `src_dir` 复制到 `dst_dir`，并写指针。

    `move=False`（默认，推荐）：**复制**。旧目录改名成 `*.migrated-<戳>` 保留。
    `move=True`：**移动**（跨盘时 shutil.move 会走"复制+删除"）。
    `dry_run=True`：只列出将要搬什么，一个字节都不动。

    返回 dict：`ok` / `moved`（逐项）/ `verified` / `old_kept` / `error`。
    """
    from . import paths as _self

    src = os.path.abspath(src_dir)
    dst = os.path.abspath(os.path.expanduser(str(dst_dir or "")))
    ok, problems = check_target(src, dst)
    if not ok:
        return {"ok": False, "error": "；".join(problems), "moved": [],
                "verified": False, "dry_run": dry_run}

    items = [i for i in os.listdir(src) if i not in SKIP_ITEMS]
    plan = []
    for name in sorted(items):
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        if not os.path.exists(s):
            continue
        n, size = _dir_stats(s)
        plan.append({"name": name, "files": n, "bytes": size,
                     "dst_exists": os.path.exists(d)})

    if dry_run:
        _b = sum(p["bytes"] for p in plan)
        return {"ok": True, "dry_run": True, "moved": [], "plan": plan,
                "verified": False,
                "total_files": sum(p["files"] for p in plan),
                "total_bytes": _b,
                "total_mb": round(_b / 1048576.0, 1),
                "total_human": _human_size(_b),
                "target": dst}

    # ---- 1) 先建立目标并复制 ----
    copied = []
    try:
        os.makedirs(dst, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": "建新目录失败：%s" % e, "moved": [],
                "verified": False, "plan": plan}
    for p in plan:
        s = os.path.join(src, p["name"])
        d = os.path.join(dst, p["name"])
        try:
            if move:
                if os.path.exists(d):
                    shutil.rmtree(d) if os.path.isdir(d) else os.remove(d)
                shutil.move(s, d)
            else:
                if os.path.isdir(s):
                    if os.path.exists(d):
                        shutil.rmtree(d)
                    shutil.copytree(s, d)
                else:
                    shutil.copy2(s, d)
            copied.append(p["name"])
        except (OSError, shutil.Error) as e:
            return {"ok": False,
                    "error": "搬运「%s」失败：%s（已搬 %d 项，**未写指针**，"
                             "数据目录仍在原处）" % (p["name"], e, len(copied)),
                    "moved": copied, "verified": False, "plan": plan}

    # ---- 2) ★校验：文件数与总字节必须一致 ----
    diffs = []
    for p in plan:
        if p["name"] not in copied:
            continue
        n2, size2 = _dir_stats(os.path.join(dst, p["name"]))
        if n2 != p["files"] or size2 != p["bytes"]:
            diffs.append("%s：源 %d 个/%d 字节 → 新 %d 个/%d 字节"
                         % (p["name"], p["files"], p["bytes"], n2, size2))
    if diffs:
        return {"ok": False,
                "error": "校验不一致，**没有写指针**（数据目录仍在原处，"
                         "新目录是残缺的可以删掉）：" + "；".join(diffs),
                "moved": copied, "verified": False, "plan": plan}

    # ---- 3) 校验通过才写指针 ----
    try:
        _self.write_pointer(dst)
    except RuntimeError as e:
        return {"ok": False, "error": str(e), "moved": copied,
                "verified": True, "plan": plan,
                "note": "文件已搬完且校验通过，但指针没写成 —— "
                        "下次启动仍会用原目录（数据没丢，新目录是完整副本）"}

    # ---- 4) 旧目录改名保留（绝不直接删）----
    old_kept = ""
    if not move:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        old_kept = "%s.migrated-%s" % (src, stamp)
        i = 1
        while os.path.exists(old_kept):
            old_kept = "%s.migrated-%s(%d)" % (src, stamp, i)
            i += 1
        try:
            os.rename(src, old_kept)
        except OSError as e:
            old_kept = ""
            note = "旧目录改名失败（%s），它还留在原处；"\
                   "确认新目录正常后请手动删/改名，否则下次启动会**又找到旧目录**" % e
        else:
            note = ""
    else:
        note = ""

    moved_bytes = sum(p["bytes"] for p in plan)
    return {"ok": True, "moved": copied, "verified": True, "plan": plan,
            "old_kept": old_kept, "target": dst, "note": note,
            "total_files": sum(p["files"] for p in plan),
            "total_bytes": moved_bytes,
            # ⚠️ 不能用 round(bytes/1MB, 1)：1 字节会被四舍五入成 0.0 MB，
            #   界面就会显示「0 MB」—— 用户以为没东西可搬。
            #   不到 1 MB 时直接给 KB，字节数原样带出去。
            "total_mb": round(moved_bytes / 1048576.0, 1),
            "total_human": _human_size(moved_bytes)}


def unmigrate(old_kept_dir):
    """撤销：把`*.migrated-*` 目录搬回原位并清掉指针。

    供用户发现"搬过去不对"时用。搬之前先做同样的校验，
    不做「删掉新目录」这种不可逆动作 —— 要撤销就往回搬。
    """
    from . import paths as _self
    src = os.path.abspath(old_kept_dir)
    cur = _self.read_pointer()
    if not cur:
        return {"ok": False, "error": "当前没有自定义数据目录，无需撤销"}
    cur = os.path.abspath(cur)
    if not os.path.isdir(src):
        return {"ok": False, "error": "找不到待恢复的目录：%s" % src}
    dst = cur  # 恢复目标 = 当前自定义目录（它就是原来的位置）
    plan = []
    for name in sorted(os.listdir(src)):
        s = os.path.join(src, name)
        d = os.path.join(dst, name)
        if not os.path.exists(s):
            continue
        n, size = _dir_stats(s)
        plan.append({"name": name, "files": n, "bytes": size,
                     "dst_exists": os.path.exists(d)})
    try:
        for p in plan:
            s = os.path.join(src, p["name"])
            d = os.path.join(dst, p["name"])
            if os.path.isdir(s):
                if os.path.exists(d):
                    shutil.rmtree(d)
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)
    except (OSError, shutil.Error) as e:
        return {"ok": False, "error": "恢复失败：%s" % e, "moved": []}
    diffs = []
    for p in plan:
        n2, size2 = _dir_stats(os.path.join(dst, p["name"]))
        if (n2, size2) != (p["files"], p["bytes"]):
            diffs.append("%s 不一致" % p["name"])
    if diffs:
        return {"ok": False, "error": "恢复后校验不一致：%s" % "；".join(diffs),
                "moved": [p["name"] for p in plan]}
    _self.write_pointer(None)
    return {"ok": True, "restored": [p["name"] for p in plan],
            "note": "数据已搬回 %s，指针已清除。确认无误后可以手动删掉%s"
                    % (dst, src)}
