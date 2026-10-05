# -*- coding: utf-8 -*-
"""文件系统工具：哈希、带排除规则的复制/遍历/比较。

被「完整状态包」「单范围快照」「导入安装」三处共用，是它们的一致性基础。
纯文件操作，不依赖 UI。
"""
import fnmatch
import hashlib
import os
import shutil

# 运行时产物目录：任何档案 / 快照都不收录
RUNTIME_DIRS = ("data", "logs", "crashes")

# 备份与样板文件：不收录
EXCLUDE_GLOBS = ("*.bak", "*.bak-*", "*.tmp", "*.template", "*.orig")


class CopyResult(dict):
    """字典式结果：files / bytes / errors。"""


def sha256_file(path, chunk=1 << 20):
    """流式 SHA-256。读失败返回 None。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(chunk)
                if not b:
                    break
                h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def file_magic(path, n=2):
    """读前 n 字节（用于识别 PE 文件）。失败返回 b''。"""
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def is_excluded_name(name):
    for pat in EXCLUDE_GLOBS:
        if fnmatch.fnmatch(name.lower(), pat):
            return True
    return False


def iter_files(root, exclude_dirs=RUNTIME_DIRS, exclude_globs=EXCLUDE_GLOBS):
    """遍历 root 下的文件，产出 (绝对路径, 相对路径)。

    排除：exclude_dirs 中的任意层级目录、匹配 exclude_globs 的文件名。
    """
    root = os.path.abspath(root)
    ex_dirs = {d.lower() for d in exclude_dirs}
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root)
        parts = [] if rel_dir == "." else rel_dir.split(os.sep)
        # 逐层过滤：任一祖先目录命中排除名单则整枝跳过
        if any(p.lower() in ex_dirs for p in parts):
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d.lower() not in ex_dirs]
        for fn in sorted(filenames):
            if exclude_globs and is_excluded_name(fn):
                continue
            ap = os.path.join(dirpath, fn)
            rel = os.path.relpath(ap, root)
            yield ap, rel


def tree_manifest(root, exclude_dirs=RUNTIME_DIRS, exclude_globs=EXCLUDE_GLOBS,
                  with_hash=False):
    """目录清单：{相对路径: {size, sha256?}}。"""
    out = {}
    for ap, rel in iter_files(root, exclude_dirs, exclude_globs):
        try:
            size = os.path.getsize(ap)
        except OSError:
            continue
        item = {"size": size}
        if with_hash:
            item["sha256"] = sha256_file(ap)
        out[rel.replace(os.sep, "/")] = item
    return out


def tree_size(root, exclude_dirs=RUNTIME_DIRS, exclude_globs=EXCLUDE_GLOBS):
    """目录总字节数（按排除规则）。返回 (files, bytes)。"""
    n = 0
    total = 0
    for ap, _ in iter_files(root, exclude_dirs, exclude_globs):
        try:
            total += os.path.getsize(ap)
            n += 1
        except OSError:
            continue
    return n, total


def copy_tree(src, dst, exclude_dirs=RUNTIME_DIRS, exclude_globs=EXCLUDE_GLOBS,
              on_progress=None):
    """按排除规则把 src 复制到 dst（覆盖同名）。返回 CopyResult。"""
    res = CopyResult(files=0, bytes=0, errors=[])
    os.makedirs(dst, exist_ok=True)
    for ap, rel in iter_files(src, exclude_dirs, exclude_globs):
        target = os.path.join(dst, rel)
        try:
            os.makedirs(os.path.dirname(target) or dst, exist_ok=True)
            shutil.copy2(ap, target)
            res["files"] += 1
            try:
                res["bytes"] += os.path.getsize(ap)
            except OSError:
                pass
            if on_progress:
                on_progress(res["files"])
        except PermissionError:
            res["errors"].append((rel, "文件被占用（游戏运行中？）"))
        except OSError as e:
            res["errors"].append((rel, str(e)))
    return res


def remove_tree_contents(root, exclude_dirs=RUNTIME_DIRS, exclude_globs=EXCLUDE_GLOBS):
    """删除 root 下按排除规则命中的内容（保留被排除的运行时目录）。

    用于「还原」前的清理：把目标范围的内容清空，再把快照铺回去，
    这样「快照里没有的文件」不会被残留（否则会出现新旧混合）。
    返回删除的文件数。
    """
    removed = 0
    root = os.path.abspath(root)
    ex_dirs = {d.lower() for d in exclude_dirs}
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        parts = os.path.relpath(dirpath, root).split(os.sep)
        if os.path.relpath(dirpath, root) == ".":
            parts = []
        if any(p.lower() in ex_dirs for p in parts):
            continue
        for fn in filenames:
            if exclude_globs and is_excluded_name(fn):
                continue
            try:
                os.remove(os.path.join(dirpath, fn))
                removed += 1
            except OSError:
                pass
        if dirpath != root:
            try:
                os.rmdir(dirpath)   # 仅空目录成功
            except OSError:
                pass
    return removed
