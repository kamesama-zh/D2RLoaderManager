# -*- coding: utf-8 -*-
"""档案引擎：完整状态包（A 节）与单范围快照（E 节）的打包 / 校验 / 还原。

## 两者共用同一套引擎，只差范围选择

- **完整状态包**（`versions/`）：三件套 ＋ **全部范围**的配置层。
  用于「换 loader 版本」——你本次补充要求切换时**带着插件一起走**
  （插件与 loader 版本强耦合，第一章有 `plugin refused` 日志实证）。
- **单范围快照**（`snapshots/<范围>/<时间戳>/`）：只动**某一个范围**的配置层，
  用于「我改坏了一个模组，单独回退它」。

## 收录与排除

收录：三件套、`config/`、`patches/`、`plugins/`、`metadata.json`
排除：`data/`（编译器缓存与 state.json）、`logs/`、`crashes/`（运行时产物）、
      `*.bak*`、`*.tmp`、`*.template`（备份与样板）

## 目录布局（全部在工具数据目录下）

    %APPDATA%\\D2RLoader管理器\\
      versions\\<目录名>\\          完整状态包
        manifest.json
        loader\\                     三件套
        scopes\\<scope_key>\\         各范围配置层
      snapshots\\<scope_key>\\<时间戳>\\
        manifest.json
        content\\                    该范围配置层
      backups\\{versions,configs,plugins,mods}\\
      baselines\\<scope_key>\\       出厂 / 首次导入基线（A4/A5）
      history.json                 切换历史（A3/A13）
"""
import datetime
import json
import os
import re
import shutil

from . import fsutil, scopes as scopes_mod, versioning

SCHEMA = 1
MANIFEST_NAME = "manifest.json"

# 档案名称（label）校验用到的常量（H8）
LABEL_MAX_LEN = 64
# Windows 目录/文件名非法字符
_LABEL_INVALID_CHARS = '<>:"/\\|?*'
# 控制字符（含 DEL）
_LABEL_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
# 零宽 / 行分隔 / BOM 等不可见字符
_LABEL_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u2028\u2029\ufeff]")

KIND_STATE = "state"        # 完整状态包（手动建档）
KIND_AUTO = "auto"          # 切换前自动存档（A13）
KIND_SNAPSHOT = "snapshot"  # 单范围快照
KIND_LOADER = "loader"      # 仅三件套档案（I4：由官方包导入，不抓配置层）


# ---------- 数据目录布局 ----------

def versions_dir(data_dir):
    return os.path.join(data_dir, "versions")


def snapshots_dir(data_dir, scope_key=None):
    base = os.path.join(data_dir, "snapshots")
    return os.path.join(base, scope_key) if scope_key else base


def backups_dir(data_dir, kind=None):
    base = os.path.join(data_dir, "backups")
    return os.path.join(base, kind) if kind else base


def baselines_dir(data_dir, scope_key=None):
    base = os.path.join(data_dir, "baselines")
    return os.path.join(base, scope_key) if scope_key else base


def history_path(data_dir):
    return os.path.join(data_dir, "history.json")


def _stamp():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _iso():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe(name):
    """目录名安全化（去掉路径分隔符与非法字符）。

    **注意**：本函数只做「目录名安全化」，不做输入校验（保持既有行为不变）。
    输入是否合法由 `validate_label()` 独立负责——两者职责分开，
    避免改动 `_safe()` 影响到所有历史调用点。
    """
    bad = '<>:"/\\|?*'
    out = "".join("_" if c in bad else c for c in str(name)).strip()
    return out or "unnamed"


def validate_label(label):
    """校验档案名称（label）。返回 `(ok, reason)`；合法时 reason 为 ""。

    H8：以前建档对 label 不做任何校验，粘贴进来的 U+FFFD 替换字符被直接
    固化成目录名（用户机器上真实存在 `versions\\1.2.0-beta\\ufffd`）。
    这里在**建目录之前**把不可用名称挡下来，并给出可读中文原因。
    """
    if label is None:
        return False, "名称不能为空"
    s = str(label)
    if not s.strip():
        return False, "名称不能为空"
    if _LABEL_CONTROL_RE.search(s):
        return False, "名称不能包含控制字符"
    if "\ufffd" in s:
        return False, "名称包含无法识别的替换字符（U+FFFD），请重新输入"
    if _LABEL_INVISIBLE_RE.search(s):
        return False, "名称包含不可见字符"
    if any(c in _LABEL_INVALID_CHARS for c in s):
        return False, '名称不能包含 \\ / : * ? " < > |'
    if s != s.strip():
        return False, "名称首尾不能有空格"
    if s.startswith(".") or s.endswith("."):
        return False, "名称首尾不能有点号"
    if len(s) > LABEL_MAX_LEN:
        return False, f"名称长度不能超过 {LABEL_MAX_LEN} 个字符"
    return True, ""


def rename_pack(pack_dir, new_label):
    """给一份档案改名（目录名 + manifest）。

    - 先 `validate_label`，不合法抛 `ValueError(reason)`；
    - 新目录已存在抛 `ValueError("同名档案已存在")`；
    - `os.rename` 后更新 `manifest.json` 的 `label`（有 `dir_name` 就一起更新）。

    返回 `{"ok": True, "old_path", "path", "dir_name", "manifest"}`。
    """
    ok, reason = validate_label(new_label)
    if not ok:
        raise ValueError(reason)
    if not os.path.isdir(pack_dir):
        raise ValueError("档案目录不存在")

    old_path = os.path.abspath(pack_dir)
    parent = os.path.dirname(old_path)
    new_dir_name = _safe(new_label)
    new_path = os.path.join(parent, new_dir_name)

    if os.path.abspath(new_path) == old_path:
        # 目录名没变（例如只把 label 规范化）→ 原地更新 manifest 即可
        path = old_path
    else:
        if os.path.exists(new_path):
            raise ValueError("同名档案已存在")
        os.rename(old_path, new_path)
        path = new_path

    m = read_manifest(path) or {}
    m["label"] = new_label
    m["dir_name"] = new_dir_name
    _write_manifest(path, m)
    return {"ok": True, "old_path": old_path, "path": path,
            "dir_name": new_dir_name, "manifest": m}


def set_label_only(pack_dir, new_label):
    """只改 `manifest.label`，**不动目录名**（2026-10-31，为合并端点 `/api/packs/meta`）。

    为什么需要它，而不是直接用 `rename_pack()`：

      · 完整档案的目录名**就是** label（`versions/<label>/`），改名连目录一起改才对；
      · **单范围快照的目录名是时间戳**（`_stamp()`，如 `20261031-181500`），
        `rename_pack()` 会 `os.rename` 把目录也改名 —— 那会破坏「按时间戳唯一 + 可排序」，
        而且 `list_snapshots()` 是按 `snapshots/<scope>/<时间戳>/` 逐层遍历的。
        快照的用户可见名只是 `manifest.label`，改它一个字段就够。
    """
    ok, reason = validate_label(new_label)
    if not ok:
        raise ValueError(reason)
    if not os.path.isdir(pack_dir):
        raise ValueError("档案目录不存在")
    m = read_manifest(pack_dir)
    if not m:
        raise ValueError("不是有效的档案（缺少 manifest.json）")
    m["label"] = new_label
    _write_manifest(pack_dir, m)
    return {"ok": True, "path": pack_dir, "label": new_label,
            "dir_name": m.get("dir_name") or os.path.basename(pack_dir),
            "manifest": m}


def set_note(pack_dir, note):
    """改一份档案的备注（独立于 label）。空 = 清除。

    - 非空：复用 `validate_label` 的**长度/字符规则**（上限 64、允许字集与 label
      一致）；先 `.strip()` 再校验（避免首尾空格触发 label 的「首尾不能有空格」）。
    - 空 / None：把 `manifest.note` 写为 `""`（卡片随即不再显示那一行）。
    - 校验发生在**写盘之前**：非法时抛 `ValueError(reason)`，磁盘上的 manifest
      一个字节都不会动（不会留下半个状态）。

    返回 `{"ok": True, "path", "note", "manifest"}`；非法抛 `ValueError(reason)`。
    """
    if not os.path.isdir(pack_dir):
        raise ValueError("档案目录不存在")
    m = read_manifest(pack_dir)
    if not m:
        raise ValueError("不是有效的档案（缺少 manifest.json）")
    text = "" if note is None else str(note)
    text = text.strip()
    if text:
        ok, reason = validate_label(text)
        if not ok:
            raise ValueError(reason)
    m["note"] = text
    _write_manifest(pack_dir, m)
    return {"ok": True, "path": pack_dir, "note": text, "manifest": m}


def _game_dir_of(scope):
    """从范围路径反推游戏目录。

    - 全局：`<game>\\d2rloader`            → 上一层
    - 模组：`<game>\\Mods\\<模组>\\d2rloader` → 上三层
    """
    p = scope.path
    if scope.is_global:
        return os.path.dirname(p)
    return os.path.dirname(os.path.dirname(os.path.dirname(p)))


# ---------- 打包 ----------

def scope_entry(scope):
    """收集一个范围的内容清单（含可选哈希）。"""
    from .plugin_manager import PluginManager
    pm = PluginManager(scope.path)
    plugins = pm.scan()
    enabled = sum(1 for p in plugins if p.enabled)
    manifest = fsutil.tree_manifest(scope.path, with_hash=True)
    n = len(manifest)
    total = sum(v["size"] for v in manifest.values())
    return {
        "label": scope.label,
        "path": scope.path,
        "is_global": scope.is_global,
        "mod_name": scope.mod_name,
        "files": n,
        "bytes": total,
        "plugin_total": len(plugins),
        "plugin_enabled": enabled,
        "plugin_disabled": len(plugins) - enabled,
        "manifest": manifest,
    }


def _copy_scope(scope, dest, on_progress=None):
    return fsutil.copy_tree(scope.path, dest, on_progress=on_progress)


def create_state_pack(data_dir, game_dir, scopes, label=None, kind=KIND_STATE,
                      loader_dir=None, on_progress=None, note=None):
    """建一份完整状态包。返回 manifest dict。

    `scopes` 为 scope 对象列表（通常全部范围）。`loader_dir` 默认 = game_dir。
    """
    loader_dir = loader_dir or game_dir
    ver = versioning.detect_version(game_dir, loader_dir=loader_dir)
    label = label or ver.get("effective") or "unknown"

    # H8：建目录之前先校验 label（不合法就抛，不再静默造目录）
    ok, reason = validate_label(label)
    if not ok:
        raise ValueError(reason)

    existing = os.listdir(versions_dir(data_dir)) if os.path.isdir(versions_dir(data_dir)) else []
    # KIND_LOADER（仅三件套）也按 label 命名（I4）；只有自动存档走 auto- 前缀。
    dir_name = _safe(label) if kind in (KIND_STATE, KIND_LOADER) else f"auto-{_stamp()}"
    if dir_name in existing:
        dir_name = f"{dir_name}-{_stamp()}"
    pack_dir = os.path.join(versions_dir(data_dir), dir_name)
    os.makedirs(pack_dir, exist_ok=True)

    # 1) 三件套
    loader_dest = os.path.join(pack_dir, "loader")
    os.makedirs(loader_dest, exist_ok=True)
    loader_files = {}
    loader_missing = []
    for fn in versioning.LOADER_FILES:
        src = os.path.join(loader_dir, fn)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(loader_dest, fn))
            loader_files[fn] = {"size": os.path.getsize(src),
                                "sha256": fsutil.sha256_file(src)}
        else:
            loader_missing.append(fn)

    # 2) 各范围配置层
    scope_entries = {}
    scope_errors = []
    for s in scopes:
        dest = os.path.join(pack_dir, "scopes", _safe(s.key))
        res = _copy_scope(s, dest, on_progress)
        entry = scope_entry(s)
        entry["copied_files"] = res["files"]
        entry["path"] = s.path          # 记住来源（还原时提示）
        scope_entries[s.key] = entry
        for rel, msg in res["errors"]:
            scope_errors.append({"scope": s.key, "file": rel, "error": msg})

    totals = {
        "files": sum(e["files"] for e in scope_entries.values()) + len(loader_files),
        "bytes": sum(e["bytes"] for e in scope_entries.values())
        + sum(f["size"] for f in loader_files.values()),
    }

    manifest = {
        "schema": SCHEMA,
        "kind": kind,
        "label": label,
        "dir_name": dir_name,
        "note": note or "",
        "created_at": _iso(),
        "game_dir": game_dir,
        "loader_dir": loader_dir,
        "version": {
            "effective": ver.get("effective"),
            "runtime": ver.get("runtime"),
            "file": ver.get("file"),
            "consistent": ver.get("consistent"),
            "runtime_stale": ver.get("runtime_stale"),
        },
        "loader": {"files": loader_files, "missing": loader_missing},
        "scopes": scope_entries,
        "totals": totals,
        "errors": scope_errors,
    }
    _write_manifest(pack_dir, manifest)
    return manifest


def create_snapshot(data_dir, scope, label=None, kind=KIND_SNAPSHOT,
                    on_progress=None, note=None):
    """建一份单范围快照。返回 manifest dict。

    还原前自动存档（E3）也用这个函数，只是 kind=KIND_AUTO 并带 note。
    """
    stamp = _stamp()
    base = snapshots_dir(data_dir, _safe(scope.key))
    dir_name = stamp
    n = 0
    while os.path.exists(os.path.join(base, dir_name)):
        n += 1
        dir_name = f"{stamp}-{n}"
    pack_dir = os.path.join(base, dir_name)
    content = os.path.join(pack_dir, "content")
    os.makedirs(content, exist_ok=True)

    res = fsutil.copy_tree(scope.path, content, on_progress=on_progress)
    entry = scope_entry(scope)
    entry["copied_files"] = res["files"]

    manifest = {
        "schema": SCHEMA,
        "kind": kind,
        "label": label or scope.label,
        "dir_name": dir_name,
        "note": note or "",
        "created_at": _iso(),
        "game_dir": _game_dir_of(scope),
        "scope": entry,
        "scope_key": scope.key,
        "scope_path": scope.path,
        "totals": {"files": entry["files"], "bytes": entry["bytes"]},
        "errors": [{"file": rel, "error": msg} for rel, msg in res["errors"]],
    }
    _write_manifest(pack_dir, manifest)
    return manifest


# ---------- 读写与列举 ----------

def _write_manifest(pack_dir, manifest):
    with open(os.path.join(pack_dir, MANIFEST_NAME), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)


def read_manifest(pack_dir):
    try:
        with open(os.path.join(pack_dir, MANIFEST_NAME), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _iter_pack_dirs(base):
    if not os.path.isdir(base):
        return
    for name in sorted(os.listdir(base), reverse=True):
        d = os.path.join(base, name)
        m = read_manifest(d)
        if m:
            yield d, m


def list_state_packs(data_dir):
    """列出完整状态包（含自动存档），按建档时间倒序。"""
    out = []
    for d, m in _iter_pack_dirs(versions_dir(data_dir)):
        out.append(_pack_summary(d, m, "state"))
    return out


def list_snapshots(data_dir, scope_key=None):
    """列出快照；给了 scope_key 就只列该范围。"""
    out = []
    if scope_key:
        bases = [snapshots_dir(data_dir, _safe(scope_key))]
    else:
        bases = []
        root = snapshots_dir(data_dir)
        if os.path.isdir(root):
            bases = [os.path.join(root, n) for n in sorted(os.listdir(root))]
    for base in bases:
        for d, m in _iter_pack_dirs(base):
            out.append(_pack_summary(d, m, "snapshot"))
    out.sort(key=lambda x: x["created_at"], reverse=True)
    return out


def _pack_summary(path, m, kind):
    return {
        "kind": m.get("kind", kind),
        "path": path,
        "dir_name": m.get("dir_name", os.path.basename(path)),
        "label": m.get("label"),
        "note": m.get("note", ""),
        "created_at": m.get("created_at"),
        "version": m.get("version", {}),
        "totals": m.get("totals", {}),
        "scope_key": m.get("scope_key"),
        "scope_path": m.get("scope_path"),
        "plugin_total": (m.get("scope", {}) or {}).get("plugin_total")
        if kind == "snapshot" else _sum_plugins(m),
        "plugin_enabled": (m.get("scope", {}) or {}).get("plugin_enabled")
        if kind == "snapshot" else _sum_plugins(m, "plugin_enabled"),
        "scope_count": len(m.get("scopes", {})),
        "errors": m.get("errors", []),
    }


def _sum_plugins(m, field="plugin_total"):
    return sum((e.get(field) or 0) for e in (m.get("scopes") or {}).values())


# ---------- 校验 ----------

def verify_pack(pack_dir, check_hash=True):
    """校验档案内容与 manifest 是否一致。

    返回 {"ok": bool, "missing": [...], "size_mismatch": [...],
           "hash_mismatch": [...], "extra": [...]}
    """
    m = read_manifest(pack_dir)
    out = {"ok": False, "missing": [], "size_mismatch": [],
           "hash_mismatch": [], "extra": [], "error": None}
    if not m:
        out["error"] = "读取 manifest 失败"
        return out

    expected = {}
    for fn, meta in (m.get("loader", {}).get("files") or {}).items():
        expected[os.path.join("loader", fn)] = meta
    for key, entry in (m.get("scopes") or {}).items():
        for rel, meta in (entry.get("manifest") or {}).items():
            expected[os.path.join("scopes", _safe(key), rel)] = meta
    if m.get("kind") == KIND_SNAPSHOT:
        for rel, meta in ((m.get("scope") or {}).get("manifest") or {}).items():
            expected[os.path.join("content", rel)] = meta

    for rel, meta in expected.items():
        ap = os.path.join(pack_dir, rel.replace("/", os.sep))
        if not os.path.isfile(ap):
            out["missing"].append(rel)
            continue
        if os.path.getsize(ap) != meta.get("size"):
            out["size_mismatch"].append(rel)
        elif check_hash and meta.get("sha256"):
            if fsutil.sha256_file(ap) != meta["sha256"]:
                out["hash_mismatch"].append(rel)

    # 档案里多出来的文件（不该发生，如实列出）
    if m.get("kind") != KIND_SNAPSHOT:
        base = os.path.join(pack_dir, "scopes")
        if os.path.isdir(base):
            for ap, rel in fsutil.iter_files(base, exclude_dirs=(), exclude_globs=()):
                r = os.path.join("scopes", rel.replace(os.sep, "/"))
                if r not in expected:
                    out["extra"].append(r)

    out["ok"] = not (out["missing"] or out["size_mismatch"] or out["hash_mismatch"])
    return out


# ---------- 差异清单（A11） ----------

def diff_pack(game_dir, scopes, pack_dir):
    """算出「若切到该档案，会新增什么 / 移除什么 / 哪些内容会变」。

    返回 {"loader": {...}, "scopes": {key: {added, removed, changed, ...}},
          "totals": {...}}
    """
    m = read_manifest(pack_dir)
    if not m:
        return {"error": "读取 manifest 失败"}

    out = {"loader": {"added": [], "removed": [], "changed": []},
           "scopes": {}, "totals": {"added": 0, "removed": 0, "changed": 0,
                                    "bytes_in": 0, "bytes_out": 0}}
    cur_scopes = {s.key: s for s in scopes}

    # loader 三件套
    pack_loader = m.get("loader", {}).get("files") or {}
    for fn, meta in pack_loader.items():
        cur = os.path.join(game_dir, fn)
        if not os.path.isfile(cur):
            out["loader"]["added"].append(fn)
            out["totals"]["bytes_in"] += meta.get("size", 0)
        elif fsutil.sha256_file(cur) != meta.get("sha256"):
            out["loader"]["changed"].append(fn)
    for fn in (m.get("loader", {}).get("missing") or []):
        if os.path.isfile(os.path.join(game_dir, fn)):
            out["loader"]["removed"].append(fn)
    for fn in versioning.LOADER_FILES:
        if fn not in pack_loader and os.path.isfile(os.path.join(game_dir, fn)):
            if fn not in out["loader"]["removed"]:
                out["loader"]["removed"].append(fn)

    # 各范围
    for key, entry in (m.get("scopes") or {}).items():
        s = cur_scopes.get(key)
        want = entry.get("manifest") or {}
        item = {"label": entry.get("label"), "path": entry.get("path"),
                "present": bool(s), "added": [], "removed": [], "changed": [],
                "plugin_total": entry.get("plugin_total"),
                "plugin_enabled": entry.get("plugin_enabled"),
                "plugin_disabled": entry.get("plugin_disabled")}
        if s is None:
            item["added"] = sorted(want)
            out["scopes"][key] = item
            out["totals"]["added"] += len(want)
            out["totals"]["bytes_in"] += sum(v.get("size", 0) for v in want.values())
            continue
        have = fsutil.tree_manifest(s.path)
        for rel, meta in want.items():
            if rel not in have:
                item["added"].append(rel)
                out["totals"]["bytes_in"] += meta.get("size", 0)
            elif have[rel]["size"] != meta.get("size") or \
                    _hash(os.path.join(s.path, rel.replace("/", os.sep))) != meta.get("sha256"):
                item["changed"].append(rel)
        for rel in have:
            if rel not in want:
                item["removed"].append(rel)
                out["totals"]["bytes_out"] += have[rel]["size"]
        out["totals"]["added"] += len(item["added"])
        out["totals"]["removed"] += len(item["removed"])
        out["totals"]["changed"] += len(item["changed"])
        out["scopes"][key] = item
    return out


def _hash(path):
    return fsutil.sha256_file(path)


# ---------- 还原 ----------

def restore_scope(content_dir, scope_path, backup_to=None, on_progress=None):
    """把一个范围的内容还回到 scope_path。

    步骤：① 备份当前内容（可选）→ ② 清空当前内容（保留 data/logs/crashes）
    → ③ 铺回档案内容 → ④ 回读校验。

    返回 {"ok", "restored", "removed", "backup", "errors", "verified"}。
    """
    out = {"ok": False, "restored": 0, "removed": 0, "backup": None,
           "errors": [], "verified": None}
    if not os.path.isdir(content_dir):
        out["errors"].append(("", "档案内容目录不存在"))
        return out
    os.makedirs(scope_path, exist_ok=True)

    if backup_to:
        try:
            res = fsutil.copy_tree(scope_path, backup_to)
            out["backup"] = backup_to
            for rel, msg in res["errors"]:
                out["errors"].append((rel, "备份失败：" + msg))
        except OSError as e:
            out["errors"].append(("", f"备份失败：{e}"))
            return out

    out["removed"] = fsutil.remove_tree_contents(scope_path)
    res = fsutil.copy_tree(content_dir, scope_path, on_progress=on_progress)
    out["restored"] = res["files"]
    for rel, msg in res["errors"]:
        out["errors"].append((rel, msg))

    # 回读校验：档案里的每个文件都要在目标里字节一致
    mismatch = []
    for ap, rel in fsutil.iter_files(content_dir):
        dst = os.path.join(scope_path, rel)
        if not os.path.isfile(dst) or fsutil.sha256_file(ap) != fsutil.sha256_file(dst):
            mismatch.append(rel)
    out["verified"] = not mismatch
    if mismatch:
        out["errors"].append(("", f"还原后校验失败 {len(mismatch)} 个文件"))
    out["ok"] = not out["errors"] and out["verified"]
    return out


def restore_loader(pack_loader_dir, loader_dir, backup_to=None):
    """把三件套还回游戏目录。返回 {"ok","restored","backup","errors"}。

    I4② 修复「空 loader/ 静默假成功」：**动手之前**先把三件套的存在性一次性判完。
    - 一个都没有 → `ok=False` + 可读中文 errors，**不放行、不备份、不写**；
    - 只找到一部分 → 同样 `ok=False` + errors 说明「不完整」，且**不许**先替换掉
      已存在的文件（拒绝要拒绝得干净，不留半个状态）。
    """
    out = {"ok": False, "restored": [], "backup": None, "errors": []}
    if not os.path.isdir(pack_loader_dir):
        out["errors"].append("档案里没有 loader 目录")
        return out
    present = [fn for fn in versioning.LOADER_FILES
               if os.path.isfile(os.path.join(pack_loader_dir, fn))]
    missing = [fn for fn in versioning.LOADER_FILES if fn not in present]
    if not present:
        out["errors"].append(
            "档案的 loader/ 目录里没有任何三件套文件，无法切换（已阻止误报成功）")
        return out                                   # 不放行、不备份、不写
    if missing:
        out["errors"].append(
            "三件套不完整：档案里只有 " + "、".join(present)
            + "，缺少 " + "、".join(missing)
            + "。拒绝切换以免出现新旧错配的 loader")
        return out                                   # 拒绝得干净：目标目录不动
    if backup_to:
        os.makedirs(backup_to, exist_ok=True)
        for fn in versioning.LOADER_FILES:
            src = os.path.join(loader_dir, fn)
            if os.path.isfile(src):
                try:
                    shutil.copy2(src, os.path.join(backup_to, fn))
                except OSError as e:
                    out["errors"].append(f"备份 {fn} 失败：{e}")
        out["backup"] = backup_to
    for fn in present:
        src = os.path.join(pack_loader_dir, fn)
        try:
            shutil.copy2(src, os.path.join(loader_dir, fn))
            out["restored"].append(fn)
        except PermissionError:
            out["errors"].append(f"{fn} 被占用（游戏运行中？）")
        except OSError as e:
            out["errors"].append(f"{fn}: {e}")
    out["ok"] = not out["errors"]
    return out


def restore_pack(data_dir, pack_dir, game_dir, scopes, restore_loader_files=True,
                 scope_keys=None, on_progress=None):
    """把一份档案落地（完整状态包或快照）。

    - 完整状态包：三件套 ＋ 全部（或 scope_keys 指定的）范围
    - 快照：只有 `content/`，还原到 manifest 里记录的 scope_key

    `scope_keys`：None = 全部范围；`[]` = 一个范围都不动
    （用于 A3 的高级选项「只换三件套、不换插件」）。

    落地前统一把现状备份到 `backups/versions/<stamp>/` 与
    `backups/configs/<stamp>/<scope>/`。
    """
    m = read_manifest(pack_dir)
    if not m:
        return {"ok": False, "error": "读取 manifest 失败", "steps": []}
    stamp = _stamp()
    steps = []
    errors = []
    cur_scopes = {s.key: s for s in scopes}

    if m.get("kind") == KIND_SNAPSHOT:
        key = m.get("scope_key")
        s = cur_scopes.get(key)
        if s is None:
            return {"ok": False,
                    "error": f"当前游戏目录里没有范围「{key}」，无法还原",
                    "steps": []}
        # 还原前自动把现状另存为一份快照（E3：现状不会丢）
        auto = create_snapshot(data_dir, s, kind=KIND_AUTO,
                              note="还原前自动存档", label=s.label)
        steps.append({"step": "auto-backup", "manifest": auto["dir_name"],
                      "path": os.path.join(snapshots_dir(data_dir, _safe(key)),
                                           auto["dir_name"])})
        res = restore_scope(os.path.join(pack_dir, "content"), s.path,
                            backup_to=os.path.join(backups_dir(data_dir, "configs"),
                                                   stamp, _safe(key)),
                            on_progress=on_progress)
        steps.append({"step": "restore-scope", "scope": key,
                      "restored": res["restored"], "removed": res["removed"],
                      "verified": res["verified"]})
        if not res["ok"]:
            errors.append(f"范围 {key} 还原失败")
        _append_history(data_dir, {
            "at": _iso(), "action": "restore-snapshot", "scope": key,
            "pack": m.get("dir_name"), "ok": not errors})
        return {"ok": not errors, "steps": steps, "errors": errors,
                "restored": res}

    # 完整状态包
    # A13 安全网：切换前把**当前整套**先自动存为一份档案（标记「自动·切换前」），
    # 否则一旦切过去就回不来了。这一步必须在任何写操作之前完成。
    auto = None
    try:
        auto = create_state_pack(data_dir, game_dir, scopes, kind=KIND_AUTO,
                                 label="自动·切换前", loader_dir=game_dir,
                                 note=f"切换到 {m.get('label')} 之前的自动存档")
        steps.append({"step": "auto-backup",
                      "path": os.path.join(versions_dir(data_dir), auto["dir_name"]),
                      "dir_name": auto["dir_name"], "label": auto["label"]})
    except Exception as e:                       # 自动存档失败不能静默继续
        errors.append(f"切换前的自动存档失败：{e}；已中止，未改动任何文件。")
        return {"ok": False, "steps": steps, "errors": errors,
                "aborted": True}

    backup_root = os.path.join(backups_dir(data_dir, "versions"), stamp)
    if restore_loader_files:
        res = restore_loader(os.path.join(pack_dir, "loader"), game_dir,
                             backup_to=backup_root)
        steps.append({"step": "restore-loader", "restored": res["restored"],
                      "backup": res["backup"], "errors": res["errors"]})
        errors.extend(res["errors"])

    # scope_keys 的语义必须区分 None 与 []：
    #   None → 全部范围（默认，成套切换）
    #   []   → 一个范围都不动（高级选项「只换 exe，不换插件」）
    keys = list((m.get("scopes") or {}).keys()) if scope_keys is None \
        else list(scope_keys)
    for key in keys:
        entry = (m.get("scopes") or {}).get(key)
        if not entry:
            errors.append(f"档案里没有范围 {key}")
            continue
        s = cur_scopes.get(key)
        if s is None:
            steps.append({"step": "skip-scope", "scope": key,
                          "reason": "当前游戏目录里没有该范围（模组已移除？）"})
            continue
        res = restore_scope(os.path.join(pack_dir, "scopes", _safe(key)), s.path,
                            backup_to=os.path.join(backups_dir(data_dir, "configs"),
                                                   stamp, _safe(key)),
                            on_progress=on_progress)
        steps.append({"step": "restore-scope", "scope": key,
                      "restored": res["restored"], "removed": res["removed"],
                      "verified": res["verified"], "errors": res["errors"]})
        if not res["ok"]:
            errors.append(f"范围 {key} 还原失败")

    _append_history(data_dir, {
        "at": _iso(), "action": "switch-version", "pack": m.get("dir_name"),
        "label": m.get("label"), "scopes": keys, "ok": not errors})
    return {"ok": not errors, "steps": steps, "errors": errors,
            "backup_root": backup_root}


# ---------- 悬空引用检测（A12） ----------

def dangling_refs(scope_path, present_ids):
    """检查切换后哪些引用指向了不存在的插件。

    `present_ids`：该范围内**当前存在**的 plugin id 集合。
    检查对象：
    - `d2rloader.toml` 的 `[d2rloader.plugins] load_order`
    - `input-bindings.toml` 的 `bindings."<plugin-id>/<action>"`

    返回 {"load_order": {"set": [...], "dangling": [...]},
          "bindings": {"total": n, "dangling": [键], "plugin_ids": [...]},
          "missing_format": bool}
    """
    from .plugin_manager import PluginManager
    pm = PluginManager(scope_path)
    out = {"load_order": {"set": None, "dangling": []},
           "bindings": {"total": 0, "dangling": [], "plugin_ids": []}}

    order, _, _ = pm.read_load_order()
    if order is not None:
        out["load_order"]["set"] = order
        for pid in order:
            if pid == "*":
                continue
            if pid not in present_ids:
                out["load_order"]["dangling"].append(pid)

    b = pm.read_bindings()
    out["bindings"]["total"] = len(b["bindings"])
    out["bindings"]["plugin_ids"] = b["plugin_ids"]
    for key in b["bindings"]:
        pid = key.split("/", 1)[0]
        if pid not in present_ids:
            out["bindings"]["dangling"].append(key)
    return out


# ---------- 基线（A4/A5） ----------

def save_baseline(data_dir, scope, force=False):
    """把某个范围的 **config/ ＋ patches/** 存为基线（不含 plugins）。

    默认只在不存在时创建（「首次导入时的配置 = 你的基线」）。
    返回 (created: bool, path)。
    """
    dst = baselines_dir(data_dir, _safe(scope.key))
    if os.path.isdir(dst) and not force:
        return False, dst
    if force and os.path.isdir(dst):
        shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst, exist_ok=True)
    for sub in ("config", "patches"):
        src = os.path.join(scope.path, sub)
        if os.path.isdir(src):
            fsutil.copy_tree(src, os.path.join(dst, sub),
                             exclude_dirs=(), exclude_globs=fsutil.EXCLUDE_GLOBS)
    meta = {"scope_key": scope.key, "label": scope.label,
            "path": scope.path, "created_at": _iso()}
    with open(os.path.join(dst, "baseline.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    return True, dst


def baseline_values(data_dir, scope_key, filename):
    """读基线里某个配置文件的键值表，供「改动标记」比对。

    支持 .toml（走 config_model 解析）与 .json（走 jsonconf 解析）。
    返回 {key: 值的字符串}；无基线返回 None。
    """
    base = baselines_dir(data_dir, _safe(scope_key))
    for sub in ("config", "patches"):
        p = os.path.join(base, sub, filename)
        if os.path.isfile(p):
            return _values_of(p)
    return None


def _values_of(path):
    low = path.lower()
    try:
        if low.endswith(".json"):
            from . import jsonconf
            text = open(path, "r", encoding="utf-8").read()
            doc = jsonconf.parse(text, path)
            out = {}
            for g in jsonconf.to_editor(doc)["groups"]:
                for e in g["entries"]:
                    out[".".join(str(x) for x in e["path"])] = e["value"]
            return out
        from . import config_model as cm
        text = open(path, "r", encoding="utf-8").read()
        lines, _ = cm.parse(text)
        out = {}
        for ln in lines:
            if ln.kind == "entry":
                out[ln.key] = ln.value
        return out
    except Exception:
        return None


# ---------- 切换历史 ----------

def _append_history(data_dir, item):
    p = history_path(data_dir)
    data = []
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            data = []
    except Exception:
        data = []
    data.append(item)
    if len(data) > 200:
        data = data[-200:]
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def read_history(data_dir, limit=50):
    try:
        with open(history_path(data_dir), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    return list(reversed(data))[:limit]


# ---------- 删除档案 ----------

def delete_pack(pack_dir):
    """删除一份档案（含目录）。返回 (ok, 释放字节数)。"""
    m = read_manifest(pack_dir)
    freed = 0
    for _, rel in fsutil.iter_files(pack_dir, exclude_dirs=(), exclude_globs=()):
        try:
            freed += os.path.getsize(os.path.join(pack_dir, rel))
        except OSError:
            pass
    try:
        shutil.rmtree(pack_dir)
        return True, freed
    except OSError:
        return False, 0


# ---------- 已装版本识别（哈希比对） ----------

def identify_installed(data_dir, game_dir):
    """把当前三件套与各档案里的三件套做哈希比对，认出「当前装的是哪个档案」。

    返回 {"matched": [档案摘要], "current": {文件名: sha256}}
    """
    cur = {}
    for fn in versioning.LOADER_FILES:
        p = os.path.join(game_dir or "", fn)
        if os.path.isfile(p):
            cur[fn] = fsutil.sha256_file(p)
    matched = []
    if not cur:
        return {"matched": [], "current": cur}
    for d, m in _iter_pack_dirs(versions_dir(data_dir)):
        files = (m.get("loader", {}) or {}).get("files") or {}
        if not files:
            continue
        same = all(cur.get(fn) == meta.get("sha256") for fn, meta in files.items()) \
            and set(cur) == set(files)
        if same:
            matched.append(_pack_summary(d, m, "state"))
    # 同内容档案可能多个，取最新
    return {"matched": matched, "current": cur}
