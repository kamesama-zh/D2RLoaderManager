# -*- coding: utf-8 -*-
"""插件库健康检查（A4，2026-10-09）。

## 两条硬边界

1. **扫描只读**：`scan()` 一个字节都不写，只把问题列出来。
2. **清理 = 移走，不是删除**（用户 2026-10-09 拍板）：`clean()` 把东西移到
   `<数据目录>\\backups\\library-cleanup\\<时间戳>\\`，保留原目录结构，随时能
   原样搬回来。与库里既有的 `backups\\library-removed`、`backups\\plugins`
   是同一套习惯。

## 五类问题（＋一类只报告）

| 类型 | 判据 | 可清理 |
|---|---|---|
| `zombie` 僵尸条目 | 索引有记录，`pkgs/<名>/` 里本体文件没了 | 是（只摘索引） |
| `duplicate` 真重复 | 两份 **sha256 完全相同** | 是 |
| `legacy` 旧结构残留 | 散在**库根**的旧结构插件文件（新结构应在 `pkgs/<名>/`） | 是 |
| `empty_dir` 空文件夹 | `pkgs/<名>/` 里一个文件都没有 | 是 |
| `orphan` 孤儿文件夹 | `pkgs/` 里有文件，但索引里没对应条目 | **否**，只报告 |
| `multi_version` 同名多版本 | 同名但 sha256 不同 | **否**，合法共存 |

⚠️ **同名 ≠ 重复**。用户要的就是同名不同版本共存（`pkgs/<名>/` 与
`pkgs/<名> (2)/`），所以只有 sha256 相同才算真重复；sha256 不同的一律只提示、
不给清理按钮 —— 否则等于把用户特意留着的旧版本删掉。

⚠️ 与 `/api/tmp/clean`（清 `.tmp_upload` 等临时目录）**不重叠**，别重复造轮子。
"""
import json
import os
import shutil
import time

from .plugin_manager import is_plugin_file
from .plugin_library import unique_path

#: 可以动手的类型。其余（orphan / multi_version）一律只报告。
CLEANABLE = ("zombie", "duplicate", "legacy", "empty_dir")

#: 清理落点在备份目录下的子目录名
CLEANUP_DIRNAME = "library-cleanup"

#: 库根下这些后缀不是"残留"，是索引 / 清单 / 说明，别误判
_ROOT_KEEP_EXTS = (".json", ".md", ".txt", ".toml", ".ini", ".log")


def _item(kind, key, name, pkg_dir, path, reason):
    return {
        "type": kind,
        "key": key,               # 清理时的定位键（条目的 lib_name，或目录/文件名）
        "name": name,             # 显示名
        "pkg_dir": pkg_dir or "",
        "path": path,             # 磁盘上的真实路径（**给证据用**）
        "reason": reason,         # 凭什么说它是问题
        "cleanable": kind in CLEANABLE,
    }


def scan(lib):
    """扫一遍库，**只读**。返回 `{"issues": [...], "notes": [...], "ok": True}`。

    `issues` 里每一项都带 `path` 与 `reason` —— 界面上要能逐条核对，
    不能只给一个名字让用户自己猜是哪个。
    """
    idx = lib.load_index()
    entries = [e for e in (idx.get("entries") or []) if isinstance(e, dict)]
    issues = []
    notes = []

    # 旧结构条目（没有 pkg_dir）引用的库根文件 —— 这些**不是**残留
    rooted = set()
    for e in entries:
        if not e.get("pkg_dir"):
            n = e.get("lib_name")
            if n:
                rooted.add(n)

    # ---- 1. 僵尸条目：索引有、文件没了 ----
    for e in entries:
        name = e.get("lib_name") or ""
        p = lib.lib_path(name, e)
        if not os.path.isfile(p):
            issues.append(_item(
                "zombie", name, name, e.get("pkg_dir") or "", p,
                "索引里有这条记录，但本体文件不在了（%s）" % p))

    # ---- 2. 真重复：sha256 完全相同 ----
    by_sha = {}
    for e in entries:
        s = e.get("sha256")
        if s:
            by_sha.setdefault(s, []).append(e)
    for sha, group in by_sha.items():
        if len(group) < 2:
            continue
        # 保留最早入库的那份（mtime 最小），其余判重复
        keep = min(group, key=lambda x: (x.get("mtime") or 0,
                                         x.get("lib_name") or ""))
        for e in group:
            if e is keep:
                continue
            d = lib.entry_dir(e) or ""
            issues.append(_item(
                "duplicate", e.get("lib_name") or "", e.get("lib_name") or "",
                e.get("pkg_dir") or "", d,
                "内容与保留的那份**完全相同**（sha256 前 12 位 %s），纯占地方"
                % sha[:12]))

    # ---- 3. 同名多版本：合法共存，只提示 ----
    by_stem = {}
    for e in entries:
        st = (e.get("stem") or "").lower()
        if st:
            by_stem.setdefault(st, []).append(e)
    for st, group in by_stem.items():
        if len(group) > 1 and len({x.get("sha256") for x in group}) > 1:
            notes.append(
                "「%s」有 %d 个不同版本（内容不一样，是你特意留的，不建议清理）"
                % (group[0].get("stem") or st, len(group)))

    # ---- 4. 旧结构残留：散在库根的插件文件 ----
    try:
        root_names = sorted(os.listdir(lib.payload_dir))
    except OSError:
        root_names = []
    for n in root_names:
        p = os.path.join(lib.payload_dir, n)
        if not os.path.isfile(p):
            continue
        if n in rooted or n.lower().endswith(_ROOT_KEEP_EXTS):
            continue
        if not is_plugin_file(p):
            continue          # 判不出是插件文件的别动
        issues.append(_item(
            "legacy", n, n, "", p,
            "散在库根的旧结构插件文件（新结构应放在 pkgs\\<名>\\ 里）"))

    # ---- 5. 空文件夹 / 6. 孤儿文件夹 ----
    pkgs = lib.pkgs_dir
    used = {e.get("pkg_dir") for e in entries if e.get("pkg_dir")}
    try:
        dirs = sorted(d for d in os.listdir(pkgs)
                      if os.path.isdir(os.path.join(pkgs, d)))
    except OSError:
        dirs = []
    for d in dirs:
        full = os.path.join(pkgs, d)
        n_files = sum(len(f) for _, _, f in os.walk(full))
        if n_files == 0:
            issues.append(_item(
                "empty_dir", d, d, d, full, "文件夹里一个文件都没有"))
        elif d not in used:
            issues.append(_item(
                "orphan", d, d, d, full,
                "pkgs\\ 里有 %d 个文件，但索引里没有对应条目"
                "（可能有你手工放的东西，只报告、不清理）" % n_files))

    issues.sort(key=lambda x: (not x["cleanable"], x["type"], x["name"].lower()))
    return {"ok": True, "issues": issues, "notes": notes,
            "cleanable_count": sum(1 for i in issues if i["cleanable"])}


def _move_to_backup(src, dest_root, rel):
    """把 `src` 移到备份目录下（**不删**）。返回落点路径。"""
    dst = os.path.join(dest_root, rel.replace("/", os.sep))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        dst = unique_path(os.path.dirname(dst), os.path.basename(dst))
    shutil.move(src, dst)
    return dst


def clean(lib, picks, backup_root):
    """把选中的问题项**移到备份目录**，不删除。

    `picks` 形如 `[{"type": "empty_dir", "key": "foo"}]`。

    ⚠️ **不信任调用方给的清单**：先重新扫一遍，只认当前**确实存在且可清理**
    的项。这样界面上显示的是旧的、或者有人手改过目录，都不会误伤。
    返回 `{"ok", "done", "failed", "backup_dir"}`；同时把一份 `report.json`
    写进备份目录，记着移了什么、从哪移的。
    """
    cur = scan(lib)
    allowed = {}
    for i in cur["issues"]:
        if i["cleanable"]:
            allowed[(i["type"], i["key"])] = i

    ts = time.strftime("%Y%m%d-%H%M%S")
    dest_root = os.path.join(backup_root, CLEANUP_DIRNAME, ts)
    done, failed, drop = [], [], []

    for pick in picks or []:
        kind = pick.get("type")
        key = pick.get("key")
        it = allowed.get((kind, key))
        if it is None:
            failed.append({"type": kind, "key": key,
                           "error": "不在当前可清理清单里"
                                    "（列表可能已刷新，或这个类型只报告不清）"})
            continue
        try:
            if kind == "zombie":
                # 文件本来就不在了，只摘索引。
                act = "已从索引摘除"
                d = (os.path.join(lib.pkgs_dir, it["pkg_dir"])
                     if it["pkg_dir"] else "")
                # ★ 摘完索引后，它那个包目录多半已经空了 —— 顺手一并移走，
                #   否则下一轮扫描又会把它报成「空文件夹」（实测踩到）。
                #   ⚠️ 目录里还有东西（mpq / 配置）就**不动**，留着当
                #   「孤儿」报给人看，别把可能是手工放的文件搬走。
                if d and os.path.isdir(d) and \
                        sum(len(f) for _, _, f in os.walk(d)) == 0:
                    where = _move_to_backup(d, dest_root,
                                            os.path.join("pkgs", it["pkg_dir"]))
                    act += "；空掉的包目录一并移到备份：%s" % where
                drop.append((it["name"], it["pkg_dir"]))
                done.append({"type": kind, "key": key, "action": act})
            elif kind == "duplicate":
                d = it["path"]
                if d and os.path.isdir(d):
                    where = _move_to_backup(d, dest_root,
                                            os.path.join("pkgs", it["pkg_dir"]))
                    act = "整包已移到备份：%s" % where
                else:
                    act = "包目录已不在，只摘索引"
                drop.append((it["name"], it["pkg_dir"]))
                done.append({"type": kind, "key": key, "action": act})
            elif kind == "legacy":
                where = _move_to_backup(it["path"], dest_root, it["name"])
                done.append({"type": kind, "key": key,
                             "action": "已移到备份：%s" % where})
            elif kind == "empty_dir":
                where = _move_to_backup(it["path"], dest_root,
                                        os.path.join("pkgs", it["pkg_dir"]))
                done.append({"type": kind, "key": key,
                             "action": "空目录已移到备份：%s" % where})
        except OSError as ex:
            failed.append({"type": kind, "key": key,
                           "error": "%s: %s" % (type(ex).__name__, ex)})

    if drop:
        idx = lib.load_index()

        def _hit(e):
            for ln, pd in drop:
                # ⚠️ 同名不同版本共存时 lib_name 会重复，必须连 pkg_dir 一起比
                if e.get("lib_name") == ln and (e.get("pkg_dir") or "") == pd:
                    return True
            return False

        idx["entries"] = [e for e in idx["entries"] if not _hit(e)]
        lib.save_index(idx)

    if done:
        os.makedirs(dest_root, exist_ok=True)
        with open(os.path.join(dest_root, "report.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"time": ts, "done": done, "failed": failed},
                      f, ensure_ascii=False, indent=2)

    return {"ok": not failed, "done": done, "failed": failed,
            "backup_dir": dest_root if done else ""}
