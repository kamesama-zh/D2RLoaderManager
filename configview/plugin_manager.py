# -*- coding: utf-8 -*-
"""插件层：扫描/启停/添加/包解析/配置关联。纯文件操作，不依赖 UI。

## 启停机制（实测钉死，勿凭直觉改）

D2RLoader 只加载 `plugins/` 下的 `.dll` 文件。禁用插件**不是**把它移到
`plugins/disabled/`（实测该目录为空），而是**去掉文件名的 `.dll` 后缀**：

    启用：`d2rl-ruffneckk-floating-damage.dll`
    禁用：`d2rl-ruffneckk-floating-damage`

实测佐证：`d2rl-ruffneckk-floating-damage`（无后缀）与
`d2rl-ruffneckk-floating-damage.dll` 的 MD5 完全相同。全局范围实测
「启用 24 / 禁用 13」，与 `ls` 计数一致。

## 插件识别规则

- `*.dll`                     → 已启用插件
- 无扩展名且文件头为 `MZ`      → 已禁用插件（DLL 去掉后缀的形态）
- 其余（`.mpq` / `.exe` / `.txt` / `README`）→ 资源或工具文件，原样保留、不列为插件

## 配置文件识别规则

可编辑范围＝ `config/*.toml` ＋ `config/*.json` ＋ `patches/*.json`；
`*.bak*`、`*.template`、`*.tmp` 一律排除（备份与样板不参与编辑）。
"""
import os
import re
import shutil
import zipfile

from . import fsutil

RESOURCE_EXTS = {".dll", ".mpq"}       # 添加/提取时认可的扩展名
PLUGIN_EXT = ".dll"
CONFIG_EXTS = (".toml", ".json")
PATCH_EXTS = (".json",)
DEFAULT_DISABLED_DIRNAME = "disabled"

# 不参与编辑的固定文件名（小写比较）
NON_EDITABLE = {"imgui.ini", "state.json", "manifest.json"}


class PluginLockedError(RuntimeError):
    """dll 被占用（通常是游戏运行中）。"""


class PluginConflictError(RuntimeError):
    """启用/禁用时目标文件名已被占用且内容不同，需要用户裁决。"""


def is_reserved_id(pid):
    """`d2rloader` 与 `d2rloader.*` 是 D2RLoader 保留 id（官方 README 明示），
    不是插件，不应参与「插件 ↔ 配置」关联或悬空引用判定。"""
    if not pid:
        return True
    low = pid.lower()
    return low == "d2rloader" or low.startswith("d2rloader.")


def normalize_name(s):
    """去 d2rl- 前缀、仅保留小写字母数字，用于插件名与配置名匹配。

    注意：这条规则**不万能**（实测 `d2rl-plugin-automap-blob` ↔ `automap-blob.toml`
    就对不上），所以匹配失败时不要猜，交给手工关联。
    """
    s = s.lower().strip()
    if s.startswith("d2rl-"):
        s = s[len("d2rl-"):]
    return re.sub(r"[^a-z0-9]", "", s)


def is_plugin_file(path):
    """判断 plugins/ 下的一个文件是不是插件本体。

    - `*.dll` → 已启用
    - 无扩展名且头两字节为 `MZ` → 已禁用（DLL 去后缀）
    - 其他 → 不是插件
    """
    name = os.path.basename(path)
    if name.startswith("."):
        return False
    if name.lower().endswith(PLUGIN_EXT):
        return True
    if "." in name:
        return False
    return fsutil.file_magic(path, 2) == b"MZ"


def is_editable_config(name):
    """配置文件是否可编辑（.toml / .json，排除备份与样板）。"""
    low = name.lower()
    if low in NON_EDITABLE:
        return False
    if fsutil.is_excluded_name(low):
        return False
    return low.endswith(CONFIG_EXTS)


class Plugin:
    __slots__ = ("name", "stem", "path", "enabled", "size", "mtime",
                 "config_path", "plugin_id", "plugin_id_source")

    def __init__(self, name, path, enabled, size, mtime, config_path=None,
                 plugin_id=None, plugin_id_source=None):
        self.name = name
        self.stem = os.path.splitext(name)[0]
        self.path = path
        self.enabled = enabled
        self.size = size
        self.mtime = mtime
        self.config_path = config_path
        self.plugin_id = plugin_id
        self.plugin_id_source = plugin_id_source

    def to_dict(self):
        return {
            "name": self.name, "stem": self.stem, "enabled": self.enabled,
            "size": self.size, "mtime": self.mtime,
            "config_path": self.config_path,
            "config_name": os.path.basename(self.config_path) if self.config_path else None,
            "plugin_id": self.plugin_id,
            "plugin_id_source": self.plugin_id_source,
        }


class PluginManager:
    """一个作用范围的插件/配置管理器。root = `<...>\\d2rloader`（范围目录本身）。"""

    def __init__(self, root, manual_map=None):
        self.root = root
        self.plugins_dir = os.path.join(root, "plugins")
        self.config_dir = os.path.join(root, "config")
        self.patches_dir = os.path.join(root, "patches")
        self.disabled_dir = os.path.join(self.plugins_dir, DEFAULT_DISABLED_DIRNAME)
        self.manual_map = dict(manual_map or {})

    @staticmethod
    def validate_root(root):
        """校验范围目录。返回 (ok, 缺失列表)。

        `config/` 必需；`plugins/` 允许缺失（官方 README：「*can* contain …」）。
        """
        missing = []
        if not os.path.isdir(os.path.join(root, "config")):
            missing.append("config")
        return not missing, missing

    # ---------- 插件扫描 ----------

    def scan(self):
        """列出该范围的全部插件（启用 + 禁用）。

        `plugins/disabled/` 与 `plugins/backup/` 等子目录一律不下钻。
        """
        plugins = []
        if not os.path.isdir(self.plugins_dir):
            return plugins
        try:
            names = sorted(os.listdir(self.plugins_dir), key=lambda s: s.lower())
        except OSError:
            return plugins
        for fn in names:
            p = os.path.join(self.plugins_dir, fn)
            if not os.path.isfile(p) or not is_plugin_file(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            stem = os.path.splitext(fn)[0]
            cfg = self._match_config(stem)
            pid, src = self.infer_plugin_id(stem)
            plugins.append(Plugin(fn, p, fn.lower().endswith(PLUGIN_EXT),
                                  st.st_size, int(st.st_mtime), cfg, pid, src))
        plugins.sort(key=lambda pl: (not pl.enabled, pl.name.lower()))
        return plugins

    def scan_extra_files(self):
        """plugins/ 下既不是插件也不是子目录的文件（如 .mpq / .exe / README）。

        这些文件**原样保留**，但要如实列出来，避免「看起来插件数对不上」。
        """
        out = []
        if not os.path.isdir(self.plugins_dir):
            return out
        try:
            names = sorted(os.listdir(self.plugins_dir), key=lambda s: s.lower())
        except OSError:
            return out
        for fn in names:
            p = os.path.join(self.plugins_dir, fn)
            if not os.path.isfile(p) or is_plugin_file(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"name": fn, "size": st.st_size, "mtime": int(st.st_mtime)})
        return out

    # ---------- 插件 id 推断（只用可信来源，不猜） ----------

    def infer_plugin_id(self, stem):
        """从可信来源推断 plugin id。返回 (id, source) 或 (None, None)。

        可信来源（按优先级）：
        1. `logs/<plugin-id>.log`（文件名即 plugin id，实测命名一致）
        2. `config/<plugin-id>.toml`（插件配置文件名即 plugin id）
        3. `input-bindings.toml` 的 `bindings."<plugin-id>/<action>"`
        **不做** dll 内省（不解析 PE 导出表）。
        """
        want = normalize_name(stem)
        if not want:
            return None, None

        logs_dir = os.path.join(self.root, "logs")
        if os.path.isdir(logs_dir):
            best = None
            for fn in os.listdir(logs_dir):
                if not fn.lower().endswith(".log"):
                    continue
                base = os.path.splitext(fn)[0]
                if normalize_name(base) == want:
                    if best is None or len(base) < len(best):
                        best = base
            if best:
                return best, "logs/<id>.log"

        if os.path.isdir(self.config_dir):
            best = None
            for fn in os.listdir(self.config_dir):
                if not fn.lower().endswith(".toml"):
                    continue
                base = os.path.splitext(fn)[0]
                if normalize_name(base) == want:
                    if best is None or len(base) < len(best):
                        best = base
            if best:
                return best, "config/<id>.toml"

        for pid in self.read_bindings().get("plugin_ids", []):
            if normalize_name(pid) == want:
                return pid, 'input-bindings.toml "bindings.<id>/…"'
        return None, None

    # ---------- 配置关联 ----------

    def _config_candidates(self):
        if not os.path.isdir(self.config_dir):
            return []
        return [fn for fn in sorted(os.listdir(self.config_dir))
                if is_editable_config(fn)]

    def _match_config(self, stem):
        # 手动关联优先
        manual = self.manual_map.get(stem) or self.manual_map.get(stem + PLUGIN_EXT)
        if manual:
            for candidate in (manual,
                              os.path.join(self.config_dir, manual),
                              os.path.join(self.config_dir, manual + ".toml"),
                              os.path.join(self.config_dir, manual + ".json")):
                if os.path.isfile(candidate):
                    return candidate
        want = normalize_name(stem)
        if not want:
            return None
        best = None
        for fn in self._config_candidates():
            if fn.lower() == "d2rloader.toml":
                continue          # D2RLoader 自身设置，不属于任何插件
            if normalize_name(os.path.splitext(fn)[0]) == want:
                if best is None or len(fn) < len(best):
                    best = fn          # 多个匹配取最短名
        return os.path.join(self.config_dir, best) if best else None

    def available_configs(self):
        """config/ 下可编辑的配置文件（.toml ＋ .json）。"""
        return self._config_candidates()

    def available_patches(self):
        """patches/ 下可编辑的补丁定义（.json）。"""
        if not os.path.isdir(self.patches_dir):
            return []
        return [fn for fn in sorted(os.listdir(self.patches_dir))
                if fn.lower().endswith(PATCH_EXTS)
                and is_editable_config(fn)]

    def available_files(self):
        """该范围下全部可编辑文件，供编辑器使用。"""
        out = []
        for fn in self.available_configs():
            out.append({"name": fn, "kind": "config",
                        "path": os.path.join(self.config_dir, fn)})
        for fn in self.available_patches():
            out.append({"name": fn, "kind": "patch",
                        "path": os.path.join(self.patches_dir, fn)})
        return out

    # ---------- d2rloader.toml 相关（A7 / A12） ----------

    def d2rloader_toml(self):
        p = os.path.join(self.config_dir, "d2rloader.toml")
        return p if os.path.isfile(p) else None

    def read_default_mod(self):
        """读 `default_mod`（当前声明生效的模组名）。读不到返回 None。"""
        p = self.d2rloader_toml()
        if not p:
            return None
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                for ln in f:
                    s = ln.strip()
                    if s.startswith("#") or "=" not in s:
                        continue
                    k, _, v = s.partition("=")
                    if k.strip() == "default_mod":
                        return v.strip().strip('"').strip("'") or None
        except OSError:
            return None
        return None

    def read_load_order(self):
        r"""读 `[d2rloader.plugins] load_order = [...]`。

        返回 (values, path, error)；**未设置时 values 为 None**（与「设置为空列表」
        区分开——实测你机器上该行是注释掉的默认示例，即未启用）。

        注释行会被跳过：`^\s*load_order` 不会匹配 `# load_order = …`。
        """
        p = self.d2rloader_toml()
        if not p:
            return None, None, "未找到 d2rloader.toml"
        try:
            text = open(p, "r", encoding="utf-8", errors="replace").read()
        except OSError as e:
            return None, p, str(e)
        m = re.search(r"^\s*load_order\s*=\s*\[(.*?)\]", text, re.S | re.M)
        if not m:
            return None, p, None
        items = re.findall(r'"([^"]*)"|\'([^\']*)\'', m.group(1))
        return [a or b for a, b in items], p, None

    def read_bindings(self):
        """读 `input-bindings.toml` 的 `bindings."<plugin-id>/<action>"`。

        返回 {"bindings": [完整键], "plugin_ids": [id]}；文件不存在时为空。
        保留 id（`d2rloader`、`d2rloader.*`，官方 README 明示保留）会被过滤掉
        ——它们不是插件，不能算作「悬空引用」。
        """
        out = {"bindings": [], "plugin_ids": []}
        p = os.path.join(self.config_dir, "input-bindings.toml")
        if not os.path.isfile(p):
            return out
        try:
            text = open(p, "r", encoding="utf-8", errors="replace").read()
        except OSError:
            return out
        keys = []
        for m in re.finditer(r'bindings\s*\.\s*"([^"]+)"', text):
            keys.append(m.group(1))
        for m in re.finditer(r'^\s*"([^"/]+/[^"]+)"\s*=', text, re.M):
            keys.append(m.group(1))
        for key in keys:
            pid = key.split("/", 1)[0]
            if is_reserved_id(pid):
                continue
            if key not in out["bindings"]:
                out["bindings"].append(key)
            if pid and pid not in out["plugin_ids"]:
                out["plugin_ids"].append(pid)
        return out

    # ---------- 启停 ----------

    def _pair(self, stem):
        """找出该 stem 在 plugins/ 下的启用 / 禁用两份文件。

        返回 {"enabled": 文件名|None, "disabled": 文件名|None}。

        **为什么不只返回一个**：`X` 与 `X.dll` 可能同时存在（手工放进去、
        或去重前的中转态）。只挑一个的话，挑到哪个取决于 `os.listdir` 的
        顺序（在 Windows 上不稳定）→ 切换结果不可复现。所以两份都取，
        由调用方按「目标状态」决定动哪一个、哪一个算重复。
        """
        out = {"enabled": None, "disabled": None}
        if not os.path.isdir(self.plugins_dir):
            return out
        try:
            names = sorted(os.listdir(self.plugins_dir))
        except OSError:
            return out
        for fn in names:
            if os.path.splitext(fn)[0] != stem:
                continue
            p = os.path.join(self.plugins_dir, fn)
            if not os.path.isfile(p) or not is_plugin_file(p):
                continue
            out["enabled" if fn.lower().endswith(PLUGIN_EXT) else "disabled"] = fn
        return out

    def _find_by_stem(self, stem, want_enabled=None):
        """返回该 stem 当前在 plugins/ 下的实际文件名（含启用与禁用形态）。

        两份同时存在时，`want_enabled` 给出目标状态 → 优先返回**不在**目标
        状态的那份（切换才有意义）；不传则按名字排序取第一个（确定性）。
        """
        pair = self._pair(stem)
        cands = [x for x in (pair["enabled"], pair["disabled"]) if x]
        if not cands:
            return None
        if want_enabled is not None:
            for fn in cands:
                if fn.lower().endswith(PLUGIN_EXT) != bool(want_enabled):
                    return fn
        return sorted(cands)[0]

    def toggle(self, name, enable, backup_dir=None, on_conflict="ask"):
        """启用 / 禁用插件（重命名加减 `.dll` 后缀）。

        返回 dict：{action, from, to, removed_duplicate?}

        - 目标名不存在          → 直接重命名
        - 目标名已存在且字节相同 → 视为「已是目标状态」，把多余的那份移入备份目录
        - 目标名已存在且内容不同 → on_conflict="ask" 抛 PluginConflictError；
                                   ="overwrite" 覆盖；="rename" 保留两者（加序号）
        """
        if not name:
            raise FileNotFoundError(name)
        stem = os.path.splitext(name)[0]
        pair = self._pair(stem)
        if not pair["enabled"] and not pair["disabled"]:
            raise FileNotFoundError(name)

        want_ext = PLUGIN_EXT if enable else ""
        src_name = pair["disabled"] if enable else pair["enabled"]
        dup_name = pair["enabled"] if enable else pair["disabled"]

        if src_name is None:
            # 已经处于目标状态，没有可切换的那一份
            return {"action": "noop", "from": dup_name, "to": dup_name}

        target_name = stem + want_ext
        src = os.path.join(self.plugins_dir, src_name)
        dst = os.path.join(self.plugins_dir, target_name)
        removed_dup = None

        if dup_name and os.path.exists(dst):
            same = fsutil.sha256_file(src) == fsutil.sha256_file(dst)
            if same:
                # 内容一致 → 目标状态已达成，把多余的这份移走（不删，可逆）
                removed_dup = self._retire(src, backup_dir)
            elif on_conflict == "ask":
                raise PluginConflictError(
                    f"{target_name} 已存在且内容不同，需要选择：覆盖 / 保留两者 / 取消")
            elif on_conflict == "rename":
                base, ext = os.path.splitext(target_name)
                n = 1
                while os.path.exists(os.path.join(self.plugins_dir, f"{base} ({n}){ext}")):
                    n += 1
                target_name = f"{base} ({n}){ext}"
                dst = os.path.join(self.plugins_dir, target_name)
            else:  # overwrite
                removed_dup = self._retire(dst, backup_dir)

        if removed_dup is not None and not os.path.exists(src):
            return {"action": "dedup", "from": src_name, "to": target_name,
                    "removed_duplicate": removed_dup}

        try:
            os.rename(src, dst)
        except PermissionError:
            raise PluginLockedError("文件被占用，请先关闭游戏后重试")
        except FileExistsError:
            raise PluginConflictError(f"{target_name} 已存在")
        return {"action": "toggle", "from": src_name, "to": target_name,
                "removed_duplicate": removed_dup}

    def _retire(self, path, backup_dir):
        """把冗余文件移入备份目录（不删除）。返回备份文件名或 None。"""
        name = os.path.basename(path)
        if not backup_dir:
            return None
        try:
            os.makedirs(backup_dir, exist_ok=True)
            dst = os.path.join(backup_dir, name)
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(backup_dir, f"{name} ({n})")
                n += 1
            shutil.move(path, dst)
            return os.path.basename(dst)
        except OSError:
            return None

    def enable_all(self, backup_dir=None):
        """启用全部已禁用插件。返回被处理的文件名列表。"""
        results = []
        for p in self.scan():
            if p.enabled:
                continue
            try:
                r = self.toggle(p.name, True, backup_dir, on_conflict="ask")
                results.append(r["to"])
            except (PluginLockedError, PluginConflictError, FileNotFoundError):
                continue
        return results

    # ---------- 添加 / 包解析 ----------

    def stage_files(self, paths):
        """把待添加文件（含 zip / 7z 解包）整理为 {目标名: 临时源路径}。

        包内多层文件夹会被拍平：`A/B/plugin.dll` → `plugin.dll`。
        """
        staged = {}
        for p in paths:
            if not os.path.isfile(p):
                continue
            low = p.lower()
            if low.endswith(".zip"):
                for base, member in _zip_members(p):
                    staged.setdefault(base, ("zip", p, member))
            elif low.endswith(".7z"):
                for base, member in _7z_members(p):
                    staged.setdefault(base, ("7z", p, member))
            else:
                staged.setdefault(os.path.basename(p), ("file", p, None))
        return staged

    def add_files(self, paths, conflict_resolver=None):
        """添加插件文件。conflict_resolver(dest_name) -> overwrite|skip|rename。

        返回 {'added','skipped','renamed','errors'}。
        """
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
            try:
                data = _read_member(kind, src, member)
                if data is None:
                    shutil.copy2(src, target)
                else:
                    with open(target, "wb") as f:
                        f.write(data)
                result["added"].append(dest)
            except PermissionError:
                result["errors"].append((dest, "目标文件被占用（游戏运行中？）"))
            except Exception as e:
                result["errors"].append((dest, str(e)))
        return result


# ---------- 包内成员读取 ----------

def _zip_members(path):
    """产出 (basename, member) —— 只取认可扩展名的成员。"""
    out = []
    try:
        with zipfile.ZipFile(path) as zf:
            for member in zf.namelist():
                if member.endswith("/"):
                    continue
                base = os.path.basename(member)
                if not base:
                    continue
                if os.path.splitext(base)[1].lower() in RESOURCE_EXTS:
                    out.append((base, member))
    except Exception:
        return []
    return out


def _7z_members(path):
    """用 py7zr（若已安装）列出 7z 成员。未安装则返回空。"""
    try:
        import py7zr
    except Exception:
        return []
    out = []
    try:
        with py7zr.SevenZipFile(path, "r") as zf:
            for name in zf.getnames():
                base = os.path.basename(name)
                if not base:
                    continue
                if os.path.splitext(base)[1].lower() in RESOURCE_EXTS:
                    out.append((base, name))
    except Exception:
        return []
    return out


def _read_member(kind, src, member):
    """读取包内成员字节；非包返回 None（调用方走 copy2）。"""
    if kind == "zip":
        with zipfile.ZipFile(src) as zf:
            return zf.read(member)
    if kind == "7z":
        import py7zr
        with py7zr.SevenZipFile(src, "r") as zf:
            data = zf.read([member])
        return data.get(member)
    return None
