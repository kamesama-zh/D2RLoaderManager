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
import json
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
#: 删除前把文件备份到这儿（停用插件时用，B2）。删除不可逆，得留退路。
DEFAULT_BACKUP_DIRNAME = "backup"

# 不参与编辑的固定文件名（小写比较）
NON_EDITABLE = {"imgui.ini", "state.json", "manifest.json"}

# ---------------------------------------------------------------------------
# 安装目标（A1）：导入规则给每个文件判了「该去哪」，这里负责把它送到真实的目录
#
# 证据（本机实测 2026-10-09 + 官方 README）：
#   * `plugins/` —— README：「`plugins/` can contain D2RLoader plugin DLLs」
#   * `config/`  —— 范围目录下 `config\*.toml`（PluginSDK `EnsureConfig` 落点）
#   * `patches/` —— README：「`patches/` can contain memory patch files.」
#   * `data/`    —— ⚠️ **不在 `d2rloader\` 里面**。README：
#       「Copy only the resources you want to override into your mod's `.mpq` folder.」
#       「Keep this folder next to the mod's `.mpq` folder when sharing the mod.」
#       ⇒ `d2rloader\` 与 `<mod>.mpq\` 是**同级并列**，data 覆盖文件放进
#         `<mod>.mpq\data\global\excel\`。
#       实测：`H:\gamess\Diablo3.3\Mods\Eastern_Sun_Resurrected\
#              Eastern_Sun_Resurrected.mpq\data\global\excel\` 存在，53 个 txt。
#   * `_doc`     —— 说明文件（README 等），**不安装**，只留在库里给人看。
# ---------------------------------------------------------------------------
TARGET_PLUGINS = "plugins"
TARGET_CONFIG = "config"
TARGET_PATCHES = "patches"
TARGET_DATA = "data"
TARGET_DOC = "_doc"

#: 真正会被安装到游戏目录的目标（`_doc` 不在里面）
INSTALL_TARGETS = (TARGET_PLUGINS, TARGET_CONFIG, TARGET_PATCHES, TARGET_DATA)

#: `data` 目标在 mpq 覆盖目录下的相对子路径
DATA_EXCEL_RELDIR = os.path.join("data", "global", "excel")

#: **不自动安装**、只报「未放置」让人手工处理的目标（2026-10-09 用户拍板）
#:
#: 为什么 `data` 不能自动放（有实测依据，不是保守）：
#: 这类 `.txt` 是**游戏数据表覆盖文件**，直接复制过去会**整表覆盖**模组
#: 已有的同名表。而真实插件要求的是**改表不是换表** —— 实测
#: `LvlPrestDifficultyFiles/readme.txt` 原文：
#:     「you need to insert columns in lvlprest.txt
#:       `File1<TAB>File1(N)<TAB>File1(H)`
#:       attached TXT file is based on the 3.3casc retail file with added columns.」
#: 也就是要**往现有表里插列**。工具盲覆盖会把模组自己的 `lvlprest.txt`
#: （ESR 的 mpq 覆盖目录里本来就有，52 个 txt）整个换成零售版，
#: 后果是模组数据被冲掉 —— 比不放更糟。
#:
#: 所以：`data` 目标照旧解析出路径（好告诉用户该放哪），但**不落盘**。
MANUAL_TARGETS = (TARGET_DATA,)


def find_mpq_dir(layer_dir):
    """在该层目录里找 mpq 覆盖目录（名字以 `.mpq` 结尾的**目录**）。

    返回绝对路径，找不到/有歧义则返回 `None`。

    ⚠️ 2026-10-09 实测教训：**不能拿「模组文件夹名 + .mpq」硬拼**。
    `H:\\gamess\\Diablo3.3\\Mods\\Eastern_Sun_Resurrected - 副本\\` 里的覆盖
    目录叫 `Eastern_Sun_Resurrected.mpq` —— 跟文件夹名不一样（它是从别的
    文件夹复制过来的）。所以只能在这一层里**找**：

    1. 有跟本层同名的 `<层名>.mpq` → 用它（官方约定形态）
    2. 否则若**恰好只有一个** `*.mpq` 目录 → 用它（复制改名过的模组）
    3. 多个且没有同名 → 不猜，返回 `None`（宁可报「未放置」，也不放错层）
    """
    if not layer_dir:
        return None
    try:
        names = os.listdir(layer_dir)
    except OSError:
        return None
    cands = [n for n in names
             if n.lower().endswith(".mpq")
             and os.path.isdir(os.path.join(layer_dir, n))]
    if not cands:
        return None
    mine = (os.path.basename(layer_dir) + ".mpq").lower()
    for n in cands:
        if n.lower() == mine:
            return os.path.join(layer_dir, n)
    if len(cands) == 1:
        return os.path.join(layer_dir, cands[0])
    return None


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


# ---------- 插件名解析：剥作者名 + 人工覆盖表（H3） ----------
# 覆盖表落盘结构：{ "<插件 stem>": "<自定义文本>" }。
# ⚠️ 键必须用 **stem（去扩展名）**，不能用文件名全名——启停会加/去 `.dll` 后缀，
#    用全名键会让「禁用后覆盖失效」。

def _strip_d2rl_prefix(stem):
    """去掉插件的 `d2rl-` / `d2rl_` 前缀。"""
    low = stem.lower()
    for pre in ("d2rl-", "d2rl_"):
        if low.startswith(pre):
            return stem[len(pre):]
    return stem


def _name_segments(stem):
    """把 stem 去掉前缀后按 `-` / `_` 切分为非空段。"""
    s = _strip_d2rl_prefix(stem or "")
    return [p for p in re.split(r"[-_]", s) if p]


def detect_authors(stems):
    """从一批插件 stem 里识别「作者名」。

    规则：每个 stem 去 `d2rl-` 前缀后按 `-` / `_` 切分，取**首段**为候选；
    候选在整批语料里**出现 ≥ 2 次**才认定为作者名（单次出现视作名字的一部分，
    例如 `d2rl-onceonly-c` 的 `onceonly` 不会被误判）。

    返回作者名集合。
    """
    counts = {}
    for st in stems or []:
        segs = _name_segments(st)
        if not segs:
            continue
        first = segs[0]
        counts[first] = counts.get(first, 0) + 1
    return {name for name, n in counts.items() if n >= 2}


def author_split(stem, authors=None):
    """把 stem 拆成 `(作者 | None, 名字部分文本)`。

    命中作者（首段在 `authors` 里）→ `(作者, 剩余段用空格连接)`；
    否则 `(None, 全名段用空格连接)`。
    """
    segs = _name_segments(stem)
    if not segs:
        return None, ""
    if authors and segs[0] in authors:
        return segs[0], " ".join(segs[1:])
    return None, " ".join(segs)


def load_overrides(path):
    """读人工覆盖表。缺省容错：文件不存在 / 损坏 / 非 dict → 返回 `{}`（绝不抛）。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        if isinstance(v, str):
            out[str(k)] = v
    return out


def save_overrides(path, mapping):
    """写人工覆盖表。返回是否成功。"""
    try:
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(mapping or {}, f, ensure_ascii=False, indent=1)
        return True
    except Exception:
        return False


# ---------- 全局 default_mod：模块级读 / 写（I5） ----------
# `set_default_mod` **必须**走 `config_model` 行级改值：`tomllib` 整体重写会把
# 注释与键序冲掉（项目硬约定 2）。定位必须**精确匹配** `[d2rloader]` 段
# （`[d2rloader.plugins]` 是另一个段）。

def read_default_mod(toml_path):
    """读全局 `d2rloader.toml` 的 `[d2rloader].default_mod`。读不到返回 None。

    与原类方法保持**完全一致**的宽松行为：逐行 strip，跳过注释行与无 `=` 的行，
    键名 == `default_mod` → 去引号。空值（`""`）返回 None。
    """
    if not toml_path:
        return None
    try:
        with open(toml_path, "r", encoding="utf-8", errors="replace") as f:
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


def set_default_mod(toml_path, mod_name):
    """行级改写全局 `d2rloader.toml` 的 `[d2rloader]` 段 `default_mod`。

    - 该键存在：只改**该行的值**（注释/空行/键序一字不动）。
      `mod_name` 为空 → 把值写成 `""`（保留那一行与它的注释）
      ——「不启用模组」= 清空不改删。
    - 该键不存在（首次）：在 `[d2rloader]` 段首插一行（仅此一次会新增行）。
    - 无 `[d2rloader]` 段：抛 `ValueError`（不臆造结构）。

    返回 `{"ok": True, "path", "old", "new", "created"}`；找不到 toml / 无段抛 ValueError。
    """
    from . import config_model as cm
    if not toml_path or not os.path.isfile(toml_path):
        raise ValueError("找不到全局 d2rloader.toml")
    text = open(toml_path, "r", encoding="utf-8", errors="replace").read()
    lines, meta = cm.parse(text, "toml")
    section, target, sec = "", None, None
    for i, ln in enumerate(lines):
        if ln.kind == "section":
            section = ln.raw.strip()
            if section == "[d2rloader]" and sec is None:
                sec = i
        elif ln.kind == "entry" and section == "[d2rloader]" \
                and ln.key == "default_mod":
            target = i
            break
    new_name = "" if mod_name is None else str(mod_name)
    created = False
    if target is not None:
        old = lines[target].value
        lines[target].value = new_name
        # 保证写成**带引号字符串**（含空串 ""）——vtype 也归一到 string，
        # 否则遇到非字符串 vtype 时 `_value_token` 会漏掉引号。
        lines[target].vtype = "string"
        if not lines[target].quote:
            lines[target].quote = '"'
    else:
        if sec is None:
            raise ValueError("d2rloader.toml 里没有 [d2rloader] 段，无法写入 default_mod")
        old = None
        created = True
        cm.insert_entry(lines, sec + 1, "default_mod", '"%s"' % new_name, "toml", None)
    with open(toml_path, "w", encoding="utf-8", newline="") as f:
        f.write(cm.serialize(lines, meta.get("newline", "\n"),
                             meta.get("trailing_newline", True)))
    return {"ok": True, "path": toml_path, "old": old, "new": new_name,
            "created": created}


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

    def target_dirs(self):
        r"""A1：本范围各安装目标的真实目录。

        返回 `{"plugins": …, "config": …, "patches": …, "data": …}`。

        ⚠️ **查不到的目标不出现在结果里** —— 调用方（`plugin_library`）
        会如实报「未放置」，绝不偷偷把文件塞回 `plugins\`。
        全局层（vanilla）本机没有 mpq 覆盖目录 ⇒ 没有 `data` 目标。
        """
        root = os.path.abspath(self.root or "")
        out = {
            TARGET_PLUGINS: os.path.join(root, "plugins"),
            TARGET_CONFIG: os.path.join(root, "config"),
            TARGET_PATCHES: os.path.join(root, "patches"),
        }
        mpq = find_mpq_dir(os.path.dirname(root))
        if mpq:
            out[TARGET_DATA] = os.path.join(mpq, DATA_EXCEL_RELDIR)
        return out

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

    def match_config(self, stem):
        """按 stem 找出 `config/` 下对应的配置文件，返回**完整路径**；找不到 None。

        公开别名。`_match_config` 本身是内部方法，但插件库要按 stem 定位
        「出厂原始配置」的来源（`api.py` 的 `/api/library/store-config`），
        跨模块调下划线私有名不合适。自己重新实现一遍匹配规则更糟——
        归一化、手动关联、跳过 `d2rloader.toml` 这些规则都在 `_match_config` 里，
        复制一份必然随时间走偏。
        """
        return self._match_config(stem)

    def available_configs(self):
        """config/ 下可编辑的配置文件（.toml ＋ .json）。**返回文件名**不是路径。"""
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
        """读 `default_mod`（当前声明生效的模组名）。读不到返回 None。

        改为委托**模块级** `read_default_mod`（I5）——保持既有调用点
        （`api.py` 的 `/api/plugins`）行为不变。
        """
        return read_default_mod(self.d2rloader_toml())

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

    # ---------- 失效引用的修复（问题 3，2026-10-11）----------

    def remove_dangling(self, kind, name, backup_dir=None):
        """把一条**失效引用**从配置里去掉。

        `kind`:
          · ``"order"``   —— `name` 是 load_order 里的一个插件名
          · ``"binding"`` —— `name` 是 `input-bindings.toml` 里的完整键
            （形如 ``<plugin-id>/<action>``）

        返回 `{"ok", "backed_up", "path", "error"}`。
        ⚠️ **只删用户点名的那一条**，不做「一键全清」—— 全清是不可逆的
           批量操作，万一名单算错用户没法挽回。
        """
        if kind == "order":
            return self._remove_from_load_order(name, backup_dir)
        if kind == "binding":
            return self._remove_binding(name, backup_dir)
        return {"ok": False, "error": "未知的失效引用类型：%s" % kind}

    def _backup_file(self, path, backup_dir):
        """复制一份到 backup_dir。**失败要抛出来**（不能让调用方以为有备份）。"""
        if not backup_dir:
            return None
        os.makedirs(backup_dir, exist_ok=True)
        dst = os.path.join(backup_dir, os.path.basename(path))
        n = 1
        while os.path.exists(dst):
            base, ext = os.path.splitext(os.path.basename(path))
            dst = os.path.join(backup_dir, "%s (%d)%s" % (base, n, ext))
            n += 1
        shutil.copy2(path, dst)
        return dst

    def _remove_from_load_order(self, name, backup_dir):
        values, path, err = self.read_load_order()
        if err:
            return {"ok": False, "error": err}
        if values is None:
            return {"ok": False,
                    "error": "d2rloader.toml 里没有 load_order 这一行，无需处理"}
        if name not in values:
            return {"ok": False, "error": "load_order 里已经没有 %s 了" % name}
        try:
            text = open(path, "r", encoding="utf-8", errors="replace").read()
        except OSError as e:
            return {"ok": False, "error": "读取失败：%s" % e}

        m = re.search(r"^(\s*load_order\s*=\s*\[)(.*?)(\])",
                      text, re.S | re.M)
        if not m:
            return {"ok": False, "error": "在文件里找不到 load_order 这一行"}
        inner = m.group(2)
        # 只删**恰好等于**目标名的那一项（引号成对），不做子串替换 ——
        # 子串匹配会把 "ModA" 里的 ModA2 一起改掉。
        new_inner, n = re.subn(
            r'["\']%s["\']\s*,?\s*' % re.escape(name), "", inner, count=1)
        if n == 0:
            return {"ok": False,
                    "error": "没能定位到 %s 这一项（文件格式可能不是数组）" % name}

        backup = None
        try:
            backup = self._backup_file(path, backup_dir)
        except OSError as e:
            return {"ok": False,
                    "error": "备份失败，已放弃修改：%s" % e}
        new_text = text[:m.start(2)] + new_inner + text[m.end(2):]
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new_text)
        except OSError as e:
            return {"ok": False, "error": "写入失败：%s" % e}
        return {"ok": True, "path": path, "backed_up": backup,
                "removed": name}

    def _remove_binding(self, key, backup_dir):
        p = os.path.join(self.config_dir, "input-bindings.toml")
        if not os.path.isfile(p):
            return {"ok": False, "error": "没有 input-bindings.toml，无需处理"}
        try:
            text = open(p, "r", encoding="utf-8", errors="replace").read()
        except OSError as e:
            return {"ok": False, "error": "读取失败：%s" % e}
        # 两种写法都认：`bindings."<key>" = …`（点号形式）与 `"<key>" = …`（表内形式）
        pat = re.compile(
            r'^[ \t]*(?:bindings\s*\.\s*)?"%s"[ \t]*=.*$' % re.escape(key),
            re.M)
        if not pat.search(text):
            return {"ok": False, "error": "input-bindings.toml 里已经没有 %s 了" % key}
        backup = None
        try:
            backup = self._backup_file(p, backup_dir)
        except OSError as e:
            return {"ok": False,
                    "error": "备份失败，已放弃修改：%s" % e}
        new_text, n = pat.subn("", text)
        if n == 0:
            return {"ok": False, "error": "没有删掉任何行，请检查文件格式"}
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(new_text)
        except OSError as e:
            return {"ok": False, "error": "写入失败：%s" % e}
        return {"ok": True, "path": p, "backed_up": backup, "removed": key}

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

    def disable_all(self, backup_dir=None):
        """禁用全部已启用插件（镜像 `enable_all`）。返回被处理的文件名列表。

        与 `enable_all` 对称：逐个对当前 `enabled` 的插件走启停流程，
        原文件经 `_retire()` 归档到备份目录（不直接删除）。
        """
        results = []
        for p in self.scan():
            if not p.enabled:
                continue
            try:
                r = self.toggle(p.name, False, backup_dir, on_conflict="ask")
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
