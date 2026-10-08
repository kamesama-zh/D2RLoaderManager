# -*- coding: utf-8 -*-
"""作用范围（Scope）发现层。

D2RLoader 的配置天生分两层（官方 README 原文）：

- 全局：`<游戏目录>\\d2rloader\\`，所有模组共用
- 模组层：`<游戏目录>\\Mods\\<模组名>\\d2rloader\\`，该模组激活时**覆盖**全局设置、
  其 `plugins/` 里的 dll **仅该模组使用**

本模块把这两层统一抽象成「作用范围」，供插件页 / 配置页 / 快照共用。
纯文件系统操作，不依赖 UI。
"""
import os

GLOBAL_KEY = "global"
GLOBAL_LABEL = "全局"
SCOPE_DIRNAME = "d2rloader"
MODS_DIRNAME = "Mods"


class Scope:
    """一个作用范围。"""

    __slots__ = ("key", "label", "path", "mod_name", "is_global")

    def __init__(self, key, label, path, mod_name=None, is_global=False):
        self.key = key
        self.label = label
        self.path = path
        self.mod_name = mod_name
        self.is_global = is_global

    def to_dict(self):
        return {
            "key": self.key,
            "label": self.label,
            "path": self.path,
            "mod_name": self.mod_name,
            "is_global": self.is_global,
            "plugins_dir": os.path.join(self.path, "plugins"),
            "config_dir": os.path.join(self.path, "config"),
            "patches_dir": os.path.join(self.path, "patches"),
            "metadata_path": os.path.join(self.path, "metadata.json"),
        }

    def __repr__(self):
        return f"<Scope {self.key} {self.path}>"


def normalize_game_dir(path):
    """把用户填的路径统一成「游戏目录」。

    兼容三种历史填法：
    - `H:\\gamess\\D2r3.29777`                      → 原样
    - `H:\\gamess\\D2r3.29777\\d2rloader`           → 去掉尾部的 d2rloader
    - `H:\\gamess\\D2r3.29777\\Mods\\X\\d2rloader`  → 上溯到游戏目录

    返回去尾斜杠的绝对路径；空输入返回 ""。

    注意第三种的判定是「**祖父**目录名为 Mods」：曾经写成只看父目录，于是
    `Mods\\NewWang\\d2rloader` 只被上溯到 `Mods\\NewWang`，接着 `discover()` 会把
    `Mods\\NewWang\\d2rloader` 当成「全局」范围列出来 —— 模组被误认为全局，
    真正的全局与其余模组全部消失（实测踩到）。
    """
    if not path:
        return ""
    p = os.path.abspath(os.path.expandvars(os.path.expanduser(str(path).strip().strip('"'))))
    p = p.rstrip("\\/")
    # 注意两侧都要 lower()：MODS_DIRNAME 是 "Mods"，只把路径 lower 掉会永远判不相等
    if os.path.basename(p).lower() == SCOPE_DIRNAME.lower():
        p = os.path.dirname(p)
        if os.path.basename(os.path.dirname(p)).lower() == MODS_DIRNAME.lower():
            p = os.path.dirname(os.path.dirname(p))
    return p.rstrip("\\/")


def validate_scope(path):
    """校验一个范围目录是否可用。返回 (ok, missing, warnings)。

    规则与实现依据（实测 + 官方 README）：
    - `config/` 必须存在（否则不是 D2RLoader 范围）
    - `plugins/` **允许缺失** —— README 原文是「*can* contain D2RLoader plugin DLLs
      used only by this mod」，即可以没有独立插件，不算错误
    """
    missing, warnings = [], []
    if not os.path.isdir(path):
        return False, ["目录不存在"], warnings
    if not os.path.isdir(os.path.join(path, "config")):
        missing.append("config")
    if not os.path.isdir(os.path.join(path, "plugins")):
        warnings.append("plugins")
    return not missing, missing, warnings


def discover(game_dir):
    """发现全部作用范围。返回 [Scope]，全局永远排第一。

    - 全局：`<game>\\d2rloader`（存在才列出）
    - 模组：`<game>\\Mods\\*\\d2rloader`（存在才列出，按名称排序）
    """
    if not game_dir:
        return []
    game_dir = normalize_game_dir(game_dir)
    scopes = []

    gpath = os.path.join(game_dir, SCOPE_DIRNAME)
    if os.path.isdir(gpath):
        scopes.append(Scope(GLOBAL_KEY, GLOBAL_LABEL, gpath, None, True))

    mods_dir = os.path.join(game_dir, MODS_DIRNAME)
    if os.path.isdir(mods_dir):
        try:
            names = sorted(os.listdir(mods_dir), key=lambda s: s.lower())
        except OSError:
            names = []
        for name in names:
            if name.startswith("."):
                continue
            mpath = os.path.join(mods_dir, name, SCOPE_DIRNAME)
            if os.path.isdir(mpath):
                scopes.append(Scope(name, name, mpath, name, False))
    return scopes


def find_scope(game_dir, key):
    """按 key 找范围；不存在返回 None。"""
    if not key:
        return None
    for s in discover(game_dir):
        if s.key == key:
            return s
    return None


def dedupe_scopes(scopes):
    """按 `path` 去重，**保留首次出现的那一个**。

    为什么按path 而不是按 key：同名 key 指向不同目录才是真正的歧义
    （`global` 既可能是新游戏目录的全局层，也可能是旧设置 `d2r_root`
    指的另一个游戏的全局层）。按 key 去重会「碰巧」保留第一个，
    而第一个不保证是当前游戏目录的那个。

    纯函数：入参出参都不改，顺序稳定，便于单测断言。
    """
    seen = set()
    out = []
    for s in scopes or []:
        try:
            k = os.path.normcase(os.path.abspath(s.path))
        except Exception:
            k = s.path
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
    return out


def duplicate_keys(scopes):
    """返回出现重复的 key 集合（诊断用；正常应为空集）。

    去重后仍重复的 key 意味着**同名但不同目录**——上层按 key 查找会歧义，
    调用方应先消歧（消不掉就要报错，不能静默取第一个）。
    """
    from collections import Counter
    c = Counter(s.key for s in scopes or [])
    return {k for k, n in c.items() if n > 1}

