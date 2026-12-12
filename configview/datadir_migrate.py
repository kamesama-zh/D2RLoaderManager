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


def _free_bytes(path):
    """目标位置的可用字节数。目标目录还不存在时，取最近一级存在的上级。

    读不到返回 -1（**未知**）—— 未知就不拦迁移，别用「查不到」当成「没有空间」。
    """
    p = os.path.abspath(path)
    while p:
        if os.path.isdir(p):
            try:
                return shutil.disk_usage(p).free
            except OSError:
                return -1
        parent = os.path.dirname(p)
        if parent == p:
            return -1
        p = parent
    return -1


def _space_enough(free, need):
    """空间够不够。留 5% + 64MB 余量（复制过程中日志/临时文件还会长）。"""
    if free is None or free < 0:
        return True                      # 未知 → 不拦
    margin = max(64 * 1024 * 1024, int(need * 0.05))
    return free >= need + margin


def _write_probe(dst):
    """在新目录里写个探针文件再删掉：把「没有写权限」提前暴露出来。

    返回空串 = 可写；否则返回错误描述。
    为什么要它：复制 800MB 之后才在第一个文件上撞权限错误，用户体验很差，
    而且那时目标目录已经建好了，状态更乱。
    """
    p = os.path.join(dst, ".d2rl_write_probe")
    try:
        with open(p, "w", encoding="utf-8") as f:
            f.write("probe")
        os.remove(p)
        return ""
    except OSError as e:
        try:
            os.remove(p)
        except OSError:
            pass
        return str(e)


def inside_game_tree(data_dir, game_dir):
    """数据目录是否在游戏目录树内（T4 引导迁移的判据）。

    迁移建议的依据：数据目录放游戏树内有两个实测过的坏处 ——
    ① 8,079 个受管文件和 2.9 GB 数据混进游戏目录，对齐/清理扫描范围互相纠缠；
    ② T7 执行链的「游戏树内清单外」残留判定会把整个数据目录当成候选。

    用 `os.path.commonpath` 判（和 api.py 白名单同款写法）：跨盘符
    commonpath 会抛 `ValueError`，统一按「不在树内」处理。
    """
    if not data_dir or not game_dir:
        return False
    try:
        return os.path.commonpath([
            os.path.normcase(os.path.abspath(data_dir)),
            os.path.normcase(os.path.abspath(game_dir)),
        ]) == os.path.normcase(os.path.abspath(game_dir))
    except (ValueError, OSError):
        return False                      # 跨盘符等：视为不在树内


def suggest_migration_target(data_dir, game_dir):
    """数据目录在树内时，给一个**同级兄弟目录**建议（T4 验收要求的引导目标）。

    规则（2026-12-12 真实迁移验证过：`D2RLoader管理器` → `H:\\D2RLoader管理器`）：
    取游戏目录的**父目录**下与数据目录**同名**的路径。已在用（= 当前）或
    已存在且非空就不建议（返回 "" 让界面自己想别的名字，不编造）。
    """
    if not data_dir or not game_dir:
        return ""
    parent = os.path.dirname(os.path.abspath(game_dir).rstrip("\\/"))
    if not parent or parent == os.path.abspath(game_dir).rstrip("\\/"):
        return ""                          # 游戏目录在盘根：没有兄弟位置
    cand = os.path.join(parent, os.path.basename(os.path.abspath(data_dir)))
    if not os.path.exists(cand):
        return cand
    if os.path.isdir(cand) and not os.listdir(cand):
        return cand                        # 空目录可以直接用
    return ""


def check_target(src_dir, dst_dir):
    """迁移前的可行性检查。返回 `(ok, [问题列表])`。    单独暴露出来是为了能**只查不动** —— 设置页点「检查」就该只检查。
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

    _need_all = sum(p["bytes"] for p in plan)
    if dry_run:
        _free = _free_bytes(dst)
        return {"ok": True, "dry_run": True, "moved": [], "plan": plan,
                "verified": False,
                "total_files": sum(p["files"] for p in plan),
                "total_bytes": _need_all,
                "total_mb": round(_need_all / 1048576.0, 1),
                "total_human": _human_size(_need_all),
                # ★ 空间检查在「只检查」阶段就要能看到，别等真搬的时候才失败
                "free_bytes": _free,
                "free_human": _human_size(_free) if _free >= 0 else "未知",
                "space_ok": _space_enough(_free, _need_all),
                "target": dst}

    # ---- 0) 先失败在便宜的地方：空间 / 建目录 / 写权限 ----
    _free = _free_bytes(dst)
    if not _space_enough(_free, _need_all):
        return {"ok": False,
                "error": "目标盘空间不足：需要 %s（含 5%%+64MB 余量），"
                         "而 %s 只剩 %s。换一个更大的位置，或先清理再说。"
                         % (_human_size(_need_all), dst,
                            _human_size(_free) if _free >= 0 else "未知"),
                "moved": [], "verified": False, "plan": plan,
                "free_bytes": _free, "space_ok": False}

    # ---- 1) 先建立目标并复制 ----
    copied = []
    try:
        os.makedirs(dst, exist_ok=True)
    except OSError as e:
        return {"ok": False, "error": "建新目录失败：%s" % e, "moved": [],
                "verified": False, "plan": plan}
    _perr = _write_probe(dst)
    if _perr:
        return {"ok": False,
                "error": "新目录不可写：%s（换个位置，或用管理员运行）" % _perr,
                "moved": [], "verified": False, "plan": plan}
    for p in plan:
        s = os.path.join(src, p["name"])
        d = os.path.join(dst, p["name"])
        try:
            if move:
                # `_remove_any` 而不是 rmtree/remove：目标里可能有只读文件，
                # 裸 rmtree 会 PermissionError（实测），把一次正常的迁移拦住。
                if os.path.exists(d):
                    _remove_any(d)
                shutil.move(s, d)
            else:
                if os.path.isdir(s):
                    if os.path.exists(d):
                        _remove_any(d)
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

    # ---- 2b) 重绑定状态文件里的绝对路径 ----
    #
    # 数据搬完了，但记录里还有「按绝对路径引用」的东西（`modwall.json`
    # 的 `from[].path` 指向 `mods-src/<名字>`，现在还在旧目录里）。
    # 不改的话：界面一片「目录不存在」，而文件其实都在 —— 2026-12-12
    # 真实事故，11 个从 mod 全部显示失效。
    #
    # 放在这个位置的理由：
    #   · 校验之后 —— 已确认目标数据完整，改写引用是安全的；
    #   · 旧目录改名之前 —— 此时旧目录还在，新位置也已就位，
    #     `rebind_paths` 能拿新位置做「存在性」校验（不存在就不改，宁可报出来）。
    rebind = {}
    try:
        rebind = rebind_paths(dst, src, dst)
    except Exception as e:                  # noqa: BLE001  重绑定失败不该毁掉迁移
        rebind = {"_error": str(e)}

    # ---- 3) 旧目录改名保留（绝不直接删）★ 必须在**写指针之前** ----
    #
    # ★★ 顺序为什么反过来了（2026-10-18 实测的血泪）：
    #   真实场景里「数据目录」**就是**默认目录 `%APPDATA%\D2RLoader管理器`，
    #   而指针 `data_dir.txt` 也存在那里（`pointer_path()` 固定在默认目录）。
    #   原来先写指针、再 `os.rename(src, ...)` —— 改名会把**刚写好的指针一起搬走**，
    #   于是重启后 `read_pointer()` 返回 None → `data_dir()` 退回默认目录
    #   （此时已被改名走，于是又新建一个**空目录**）→ 用户看到的是「迁移完数据全没了」。
    #   实测：迁移返回 ok=True/verified=True，而 `data_dir()` 指向空目录。
    #   ⇒ 先把旧目录挪开，再（在重新建出来的默认目录里）写指针。
    old_kept = ""
    note = ""
    if not move:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        cand = "%s.migrated-%s" % (src, stamp)
        i = 1
        while os.path.exists(cand):
            cand = "%s.migrated-%s(%d)" % (src, stamp, i)
            i += 1
        try:
            os.rename(src, cand)
            old_kept = cand
        except OSError as e:
            # 改名失败**不算迁移失败**：数据已复制+校验，指针照样能写好。
            # 常见原因是本程序还开着里面的某个文件（日志/索引）。
            old_kept = ""
            note = ("旧目录没能改名（%s）。文件都已复制并校验通过，指针也写好了 ——"
                    "**重启后不会再使用它**；等它不被占用时你可以手动删除 %s 腾出空间。"
                    % (e, src))
    else:
        note = ""

    # ---- 4) 写指针（最后一步），并**自检读得回来** ----
    try:
        _self.write_pointer(dst)
    except RuntimeError as e:
        return {"ok": False,
                "error": "文件已搬完且校验通过，但**指针没写成**：%s。"
                         "不改的话下次启动会用回默认目录。请手动在 %s 里建一个 %s，"
                         "内容只有一行：%s"
                         % (e, os.path.dirname(_self.pointer_path()),
                            os.path.basename(_self.pointer_path()), dst),
                "moved": copied, "verified": True, "plan": plan,
                "old_kept": old_kept, "target": dst}

    got = _self.read_pointer()
    if not got or os.path.normcase(os.path.abspath(got)) != os.path.normcase(dst):
        return {"ok": False,
                "error": "指针写入后自检失败：读到 %r，应为 %s。"
                         "数据已复制并校验通过（在 %s），但下次启动可能仍用默认目录 ——"
                         "请手动在 %s 里建 %s，内容写这一行：%s"
                         % (got, dst, dst, os.path.dirname(_self.pointer_path()),
                            os.path.basename(_self.pointer_path()), dst),
                "moved": copied, "verified": True, "plan": plan,
                "old_kept": old_kept, "target": dst}

    moved_bytes = sum(p["bytes"] for p in plan)
    return {"ok": True, "moved": copied, "verified": True, "plan": plan,
            "old_kept": old_kept, "target": dst, "note": note,
            "total_files": sum(p["files"] for p in plan),
            "total_bytes": moved_bytes,
            # ⚠️ 不能用 round(bytes/1MB, 1)：1 字节会被四舍五入成 0.0 MB，
            #   界面就会显示「0 MB」—— 用户以为没东西可搬。
            #   不到 1 MB 时直接给 KB，字节数原样带出去。
            "total_mb": round(moved_bytes / 1048576.0, 1),
            "total_human": _human_size(moved_bytes),
            # 哪些状态文件里的绝对路径被重绑定了（0 条也带上，让调用方知道查过）
            "rebound": rebind}


#: 迁移后需要**重绑定绝对路径**的状态文件（文件名 → 说明）。
#:
#: 为什么必须有这一步：有些数据不是「文件」而是「**按绝对路径引用**别的文件」。
#: 迁移只搬文件、不改这些引用 → 搬完一切都在新位置，但记录还指着老位置，
#: 界面上一片「目录不存在（可能被移走或删了）」。
#:
#: 2026-12-12 真实事故：迁移 `H:\gamess\Diablo3.3\D2RLoader管理器`
#: → `H:\D2RLoader管理器` 之后，「模组」页 11 个从 mod 全部显示
#: 「目录不存在」，但文件其实完好在新的 `mods-src/` 里 —— 只是
#: `modwall.json` 的 `from[].path` 还是旧绝对路径。
#:
#: 只重绑定**确实指向旧数据目录内**的路径。指向游戏目录的（`H:\gamess\Diablo3.3`）
#: 一个字都不许动 —— 游戏没搬家。
_REBIND_FILES = {
    "modwall.json": "从 mod 的绝对路径引用（from[].path）",
    # ★ 2026-12-12（T16-b）：第二处漏掉的状态文件。
    #   `mods-deploy.json` 的 `backup` 指向「数据目录/backups/mods-deploy/<戳>」——
    #   迁移后仍指旧位置，点「还原上一次部署」找不到备份 → **静默 restored=0**
    #   （界面照样说成功）。实测：1.4 GB 备份就在新位置，字段却指着不存在的旧路径。
    #   同一个文件里的 `target` 指向**游戏目录**（Mods/管理器合并mod），
    #   不在旧数据目录下，`_is_under` 会挡掉 —— 这正是安全边界该起的作用。
    "mods-deploy.json": "合并产物的备份目录（backup）",
    # ★ 2026-12-12（T16-b 同批）：对齐报告里的 `staging` / `quarantine` /
    #   `actions[].quarantine` 全是绝对路径，而且**直接展示给玩家**
    #   （「原件在：<路径>」）。迁移后这些绝对路径指向旧位置，玩家照着一找
    #   就是空的。用 glob 覆盖全部历史报告。
    "state/reports/*.json": "对齐报告的隔离区/暂存区绝对路径",
}


def rebind_paths(data_dir, old_dir, new_dir, *, dry_run=False):
    """把状态文件里指向 `old_dir` 的绝对路径改写成 `new_dir`。

    ## 语义边界（很重要）

    只改写**以 `old_dir` 开头**的路径。指向别处的（游戏目录、存档目录、
    别的盘）一律不动 —— 迁移搬的是数据目录，不是整台机器。

    ## 为什么放在迁移里而不是各模块自己修

    只有 `migrate_data_dir` 同时知道「旧路径」和「新路径」。让 modwall 自己
    去猜「我这条路径失效了，是不是该换成哪个」，猜错了就是把玩家指向
    不存在的地方。而且**以后再加按路径引用的状态文件，只需往
    `_REBIND_FILES` 里加一行**。

    ## 返回

    `{文件名: {"changed": n, "skipped": n, "error": ""}}`
    没有该文件时不出现在返回值里（不算错）。
    """
    import json as _json

    old_dir = os.path.abspath(old_dir)
    new_dir = os.path.abspath(new_dir)
    out = {}

    def _walk(obj, hits):
        """就地遍历 JSON 结构，收集所有以 old_dir 开头的字符串位置。"""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str):
                    if _is_under(v, old_dir):
                        hits.append((obj, k, v))
                else:
                    _walk(v, hits)
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                if isinstance(v, str):
                    if _is_under(v, old_dir):
                        hits.append((obj, i, v))
                else:
                    _walk(v, hits)

    # 展开 `_REBIND_FILES` 的键：普通文件名直接用；带 `*` 的按 glob 展开
    # （`state/reports/*.json` —— 历史报告可能有几十份，逐个枚举不现实）。
    targets = []          # [(结果键名, 绝对路径)]
    for pattern, _why in _REBIND_FILES.items():
        key = pattern.replace("\\", "/")
        if "*" in pattern:
            import glob as _glob
            for p in sorted(_glob.glob(os.path.join(data_dir, *key.split("/")))):
                if os.path.isfile(p):
                    targets.append((key.rsplit("/", 1)[0] + "/" +
                                    os.path.basename(p), p))
        else:
            p = os.path.join(data_dir, key.replace("/", os.sep))
            if os.path.isfile(p):
                targets.append((key, p))

    for name, p in targets:
        try:
            with open(p, "r", encoding="utf-8") as f:
                doc = _json.load(f)
        except (OSError, ValueError) as e:
            out[name] = {"changed": 0, "skipped": 0, "error": "读不出来：%s" % e}
            continue

        hits = []
        _walk(doc, hits)
        changed = 0
        bad = []
        for container, key, val in hits:
            tail = val[len(old_dir):]
            new_val = new_dir + tail
            # ★ 只在新位置**真的存在**时才改。否则宁可留着旧值报出来 ——
            #   改成一个同样不存在的路径只会让排查更难。
            if not os.path.exists(new_val):
                bad.append(val)
                continue
            container[key] = new_val
            changed += 1

        if dry_run:
            out[name] = {"changed": changed, "skipped": len(bad),
                         "error": "", "dryRun": True}
            continue

        if changed:
            tmp = p + ".rebind.tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    _json.dump(doc, f, ensure_ascii=False, indent=1)
                os.replace(tmp, p)
            except OSError as e:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                out[name] = {"changed": 0, "skipped": len(hits),
                             "error": "写回失败：%s" % e}
                continue

        out[name] = {"changed": changed, "skipped": len(bad),
                     "error": "",
                     "skippedExamples": bad[:3]}
    return out


def _is_under(path, root):
    """`path` 是否在 `root` 目录**之内**（不是 root 本身，也不区分大小写）。"""
    try:
        p = os.path.normcase(os.path.abspath(path))
        r = os.path.normcase(os.path.abspath(root))
    except (TypeError, ValueError):
        return False
    if p == r:
        return False
    return p.startswith(r + os.sep)


def _remove_any(path):
    """删文件或目录，**能过只读属性**。

    `shutil.rmtree` 在 Windows 上遇到只读文件会抛 `PermissionError`
    （实测：`os.remove` 删 `chmod 0444` 的文件必失败）。
    而这份数据里什么都有：玩家自己设成只读的 `settings.json`、
    同步盘标记只读的文件、从 U 盘拷进来的存档 —— 一个只读文件就足以
    让整个撤销/覆盖失败，然后停在半途。

    所以先清只读位再删。删不掉就抛（**不能静默跳过**：跳过会留下
    「新旧混在一起」的目录，比直接失败更糟）。
    """
    if not os.path.exists(path):
        return

    def _onerr(func, p, _exc):
        # rmtree 的回调：清掉只读位后重试一次
        try:
            os.chmod(p, 0o700)
            func(p)
        except OSError:
            pass                      # 真正的失败由下面重新检测

    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, onerror=_onerr)
    else:
        try:
            os.remove(path)
        except PermissionError:
            os.chmod(path, 0o700)
            os.remove(path)
    if os.path.exists(path):
        raise OSError("删不掉：%s（可能是只读或被占用）" % path)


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
    # ★ 覆盖目标前先把目标已有的同名项**挪开**（不直接删）。
    #   原来这里 `shutil.rmtree(d)` 直接删 —— 一旦复制或校验在后面失败，
    #   目标里的原件已经没了，玩家两头都不保（新位置残缺、旧位置被改名保留
    #   但目标那份是唯一的当前数据）。违反本模块自己定的「绝不直接删」。
    #   现在改成：先 rename 成 `.undo-<戳>`，全部校验通过后再随 src 一起收掉；
    #   中途失败就把它改名回去。
    stamp = time.strftime("%Y%m%d-%H%M%S")
    parked = []          # [(原路径, 挪开后的路径)]
    try:
        for p in plan:
            s = os.path.join(src, p["name"])
            d = os.path.join(dst, p["name"])
            if os.path.exists(d):
                park = "%s.undo-%s" % (d, stamp)
                i = 1
                while os.path.exists(park):
                    park = "%s.undo-%s(%d)" % (d, stamp, i)
                    i += 1
                os.rename(d, park)
                parked.append((d, park))
            if os.path.isdir(s):
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)
    except (OSError, shutil.Error) as e:
        # 回滚：把挪开的原件放回去，删掉刚复制进来的半成品
        for p in plan:
            d = os.path.join(dst, p["name"])
            s = os.path.join(src, p["name"])
            if os.path.exists(d):
                try:
                    _remove_any(d)
                except OSError:
                    pass
        for d, park in parked:
            try:
                os.rename(park, d)
            except OSError:
                pass
        return {"ok": False,
                "error": "恢复失败：%s（已把挪开的原件放回去，当前数据目录未变）" % e,
                "moved": []}
    diffs = []
    for p in plan:
        n2, size2 = _dir_stats(os.path.join(dst, p["name"]))
        if (n2, size2) != (p["files"], p["bytes"]):
            diffs.append("%s 不一致" % p["name"])
    if diffs:
        # 校验不过 → 同样把原件放回去，不让玩家停在残缺状态
        for p in plan:
            d = os.path.join(dst, p["name"])
            if os.path.exists(d):
                try:
                    _remove_any(d)
                except OSError:
                    pass
        for d, park in parked:
            try:
                os.rename(park, d)
            except OSError:
                pass
        return {"ok": False, "error": "恢复后校验不一致：%s（已放回原件）"
                % "；".join(diffs),
                "moved": [p["name"] for p in plan]}
    # 全部通过：清掉挪开的旧副本
    for _d, park in parked:
        try:
            _remove_any(park)
        except OSError:
            pass                  # 删不掉就留着，不算失败（玩家可手动清）
    # ★ 反向重绑定：数据搬回原位了，但状态文件里的绝对路径还指向
    #   迁出去的那个位置（`old_kept` 是备份，不再是"当前位置"）。
    #   不反向改的话，撤销之后「模组」页照样一片「目录不存在」。
    try:
        rebind_paths(dst, src, dst)
    except Exception:             # noqa: BLE001  重绑定失败不该毁掉撤销
        pass
    _self.write_pointer(None)
    return {"ok": True, "restored": [p["name"] for p in plan],
            "note": "数据已搬回 %s，指针已清除。确认无误后可以手动删掉%s"
                    % (dst, src)}
