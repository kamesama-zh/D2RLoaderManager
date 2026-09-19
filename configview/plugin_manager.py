# -*- coding: utf-8 -*-
"""插件层：扫描/启停/添加/zip 提取/配置关联。纯文件操作，不依赖 UI。"""
import os
import re
import shutil
import zipfile

RESOURCE_EXTS = {".dll", ".mpq"}       # 添加/提取时认可的扩展名
PLUGIN_EXT = ".dll"
DEFAULT_DISABLED_DIRNAME = "disabled"


class PluginLockedError(RuntimeError):
    """dll 被占用（通常是游戏运行中）。"""


class Plugin:
    __slots__ = ("name", "stem", "path", "enabled", "size", "mtime", "config_path")

    def __init__(self, name, path, enabled, size, mtime, config_path=None):
        self.name = name
        self.stem = os.path.splitext(name)[0]
        self.path = path
        self.enabled = enabled
        self.size = size
        self.mtime = mtime
        self.config_path = config_path


def normalize_name(s):
    """去 d2rl- 前缀、仅保留字母数字，用于插件名与配置名匹配。"""
    s = s.lower().strip()
    if s.startswith("d2rl-"):
        s = s[len("d2rl-"):]
    return re.sub(r"[^a-z0-9]", "", s)


class PluginManager:
    def __init__(self, root, manual_map=None):
        self.root = root
        self.plugins_dir = os.path.join(root, "plugins")
        self.config_dir = os.path.join(root, "config")
        self.disabled_dir = os.path.join(self.plugins_dir, DEFAULT_DISABLED_DIRNAME)
        self.manual_map = dict(manual_map or {})

    @staticmethod
    def validate_root(root):
        """校验根目录下 plugins/ 与 config/ 是否存在。返回 (ok, 缺失列表)。"""
        missing = [d for d in ("plugins", "config")
                   if not os.path.isdir(os.path.join(root, d))]
        return not missing, missing

    def _disabled_enabled_dirs(self):
        return ((self.plugins_dir, True), (self.disabled_dir, False))

    def _match_config(self, stem):
        # 手动关联优先
        manual = self.manual_map.get(stem) or self.manual_map.get(stem + PLUGIN_EXT)
        if manual:
            for candidate in (manual,
                              os.path.join(self.config_dir, manual),
                              os.path.join(self.config_dir, manual + ".toml")):
                if os.path.isfile(candidate):
                    return candidate
        if not os.path.isdir(self.config_dir):
            return None
        want = normalize_name(stem)
        if not want:
            return None
        best = None
        for fn in os.listdir(self.config_dir):
            if not fn.lower().endswith(".toml"):
                continue
            if normalize_name(os.path.splitext(fn)[0]) == want:
                if best is None or len(fn) < len(best):
                    best = fn  # 多个匹配取最短名
        return os.path.join(self.config_dir, best) if best else None

    def scan(self):
        plugins = []
        for d, enabled in self._disabled_enabled_dirs():
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if not fn.lower().endswith(PLUGIN_EXT):
                    continue
                p = os.path.join(d, fn)
                if not os.path.isfile(p):
                    continue
                try:
                    st = os.stat(p)
                    plugins.append(Plugin(fn, p, enabled, st.st_size,
                                          int(st.st_mtime), self._match_config(
                                              os.path.splitext(fn)[0])))
                except OSError:
                    continue
        plugins.sort(key=lambda pl: (not pl.enabled, pl.name.lower()))
        return plugins

    def toggle(self, name, enable):
        """启用/禁用。移动 dll 及同名（同 stem）资源文件。返回移动文件列表。"""
        src_dir, dst_dir = (self.disabled_dir, self.plugins_dir) if enable \
            else (self.plugins_dir, self.disabled_dir)
        if not os.path.isdir(src_dir):
            return []
        stem = os.path.splitext(name)[0]
        targets = [fn for fn in os.listdir(src_dir)
                   if os.path.splitext(fn)[0] == stem]
        if name not in targets:
            raise FileNotFoundError(name)
        os.makedirs(dst_dir, exist_ok=True)
        moved = []
        try:
            for fn in targets:
                shutil.move(os.path.join(src_dir, fn), os.path.join(dst_dir, fn))
                moved.append(fn)
        except PermissionError:
            # 已移动的部分回滚，保持原子性
            for fn in moved:
                try:
                    shutil.move(os.path.join(dst_dir, fn), os.path.join(src_dir, fn))
                except Exception:
                    pass
            raise PluginLockedError(
                "文件被占用，请先关闭游戏后重试")
        return moved

    def enable_all(self):
        results = []
        if not os.path.isdir(self.disabled_dir):
            return results
        for fn in list(os.listdir(self.disabled_dir)):
            if fn.lower().endswith(PLUGIN_EXT):
                try:
                    results.extend(self.toggle(fn, True))
                except PluginLockedError:
                    continue
        return results

    def stage_files(self, paths):
        """把待添加文件（含 zip 解包）整理为 {目标名: 临时源路径}。
        zip 递归提取 .dll/.mpq，忽略其他文件。"""
        staged = {}
        for p in paths:
            if not os.path.isfile(p):
                continue
            if p.lower().endswith(".zip"):
                with zipfile.ZipFile(p) as zf:
                    for member in zf.namelist():
                        base = os.path.basename(member)
                        ext = os.path.splitext(base)[1].lower()
                        if ext in RESOURCE_EXTS and base:
                            staged.setdefault(base, ("zip", p, member))
            else:
                staged.setdefault(os.path.basename(p), ("file", p, None))
        return staged

    def add_files(self, paths, conflict_resolver=None):
        """添加插件文件。conflict_resolver(dest_name) -> 'overwrite'|'skip'|'rename'。
        返回 {'added': [名], 'skipped': [名], 'renamed': {原名: 新名}, 'errors': [(名, 信息)]}。"""
        result = {"added": [], "skipped": [], "renamed": {}, "errors": []}
        staged = self.stage_files(paths)
        os.makedirs(self.plugins_dir, exist_ok=True)
        for dest, (kind, src, member) in staged.items():
            target = os.path.join(self.plugins_dir, dest)
            if os.path.exists(target):
                mode = conflict_resolver(dest) if conflict_resolver else "skip"
                if mode == "skip":
                    result["skipped"].append(dest)
                    continue
                if mode == "rename":
                    base, ext = os.path.splitext(dest)
                    n = 1
                    while os.path.exists(os.path.join(
                            self.plugins_dir, f"{base} ({n}){ext}")):
                        n += 1
                    dest = f"{base} ({n}){ext}"
                    target = os.path.join(self.plugins_dir, dest)
                    result["renamed"][member or src] = dest
                # overwrite 落到这里
            try:
                if kind == "zip":
                    with zipfile.ZipFile(src) as zf:
                        data = zf.read(member)
                    with open(target, "wb") as f:
                        f.write(data)
                else:
                    shutil.copy2(src, target)
                result["added"].append(dest)
            except PermissionError:
                result["errors"].append((dest, "目标文件被占用（游戏运行中？）"))
            except Exception as e:
                result["errors"].append((dest, str(e)))
        return result

    def available_configs(self):
        if not os.path.isdir(self.config_dir):
            return []
        return sorted(fn for fn in os.listdir(self.config_dir)
                       if fn.lower().endswith(".toml"))
