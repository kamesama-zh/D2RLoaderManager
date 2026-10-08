# -*- coding: utf-8 -*-
"""插件库：把「使用目录里的插件副本」与「库里本体」彻底分开。

## 为什么要有库

现在启停靠「给文件名加/去 `.dll` 后缀」，插件本体就躺在
`<范围>\\d2rloader\\plugins\\` 里。这样做有两个问题：

1. **本体和副本是同一个东西** —— 没有任何「原件」，一旦误操作就没了
2. **停用状态藏在文件名里** —— 用户看不出哪些是停用的，也没法批量管理

库的做法：

```
%APPDATA%\\D2RLoader管理器\\plugin-library\\     ← 库（本体，永远不动）
    d2rl-auto-organize.dll
    d2rl-item-quality-backgrounds.dll
    index.json                                ← 元数据（标签/状态/版本维度）
    configs/                                  ← 出厂原始配置

<范围>\\d2rloader\\plugins\\                    ← 使用目录（只有副本）
    d2rl-auto-organize.dll                ← 启用：副本在顶层
    disabled\\d2rl-auto-organize.dll      ← 停用：副本移到 disabled/
```

**启停只动使用目录，永远不动库本体。** 这是整个设计的核心不变量。

## 停用目录为什么是 plugins\\disabled\\

实测结论（见 `需求确认稿-插件库.md` 第 0.8 节）：D2RLoader 用
`FindFirstFileW` **单层**枚举 `plugins\\`，**不下钻子目录**。往
`plugins\\disabled\\` 放一个故意做坏的哑DLL，跑一次游戏，日志里：

- 探针名出现 **0** 次
- 插件数 69 → 69，零差异
- 没有 `Disabled plugins:` / `Problem plugins:` 段
- 没有 `Could not check disabled plugins` 类报错

即**完全不被提及**：既不加载、也不进失败列表、不污染日志。
另外「没有报错」本身证明目录名猜对了 —— 若名字不对，
`FindFirstFileW` 会返回 `ERROR_PATH_NOT_FOUND` 并必然打出那条错误日志。

## 三态适配状态

实测证明**无法自动可靠判断**插件适不适配（同一插件换模组就能从「接受」
变「拒绝」，而插件从不声明自己适配哪个版本）。所以只记录「上次跑的时候
发生了什么」，三态：

- `works`能用 —— 最后一条日志是接受
- `broken`不能用 —— 最后一条是拒绝
- `unknown` 还不知道 —— **没有日志记录**

注意`unknown` 是默认值，且必须严格区别于 `broken`：
把「没测过」显示成「不能用」会让用户误删插件，是不可逆的破坏。
"""
import errno
import json
import os
import re
import shutil

from .plugin_manager import (DEFAULT_BACKUP_DIRNAME,
                             DEFAULT_DISABLED_DIRNAME, PLUGIN_EXT,
                             author_split, detect_authors, is_plugin_file,
                             normalize_name)

# 适配状态三态
ST_WORKS = "works"
ST_BROKEN = "broken"
ST_UNKNOWN = "unknown"
STATES = (ST_WORKS, ST_BROKEN, ST_UNKNOWN)

STATE_LABELS = {
    ST_WORKS: "能用",
    ST_BROKEN: "不能用",
    ST_UNKNOWN: "还不知道",
}

# 预置标签（第 3 节第 7 条要求的 8 个）
# ★ 2026-10-07：这 8 个标签从「写死的常量」改为**首次默认值**。
#   用户反馈「标签搜索做成自定义增删」—— 标签是使用者自己的分类习惯，
#   写死意味着他永远只能在别人规定的 8 个筐里放东西。现在：
#   - 没设置过（索引里没有 `tags` 字段）→ 返回这份默认，**不写盘**
#   - 一旦用户增删过 → 以索引里的为准（**空列表也是合法值**，用户可以全删光）
PRESET_TAGS = [
    "技能触发", "物品/仓库", "界面/显示", "地图",
    "战斗数值", "修复/兼容", "模组专属", "其他",
]

INDEX_NAME = "index.json"
CONFIGS_DIRNAME = "configs"
#: 附属物目录（mpq / txt 等，随本体一起入库，勾选时同进同出）。
#: 单独一个目录的原因：dll 本体是平铺在库根下的，附属物不能混进去 ——
#: 混进去 `list_entries()` 会把 mpq 当成独立条目。
EXTRAS_DIRNAME = "extras"
#: **每个插件一个文件夹**（2026-10-07 新增，B1）。`pkgs/<stem>/` 里放该插件的
#: 全部文件（dll / mpq / README / 出厂配置）。
#: 旧结构是「dll 平铺在库根+ mpq 另放 extras/<stem>/」，一个插件的文件要跨两处
#: 才看得全，开关时也容易漏掉某一部分 —— 实测残留过一次关不干净的 dll 副本。
PKGS_DIRNAME = "pkgs"
LIB_BASENAME = "plugin-library"

# 库本体统一存成带 .dll 后缀的形态（第 5 节默认值 2）
LIB_SUFFIX = PLUGIN_EXT


def library_dir(data_dir):
    """库根目录 = 工具数据目录下的 plugin-library/。

    **刻意放在工具数据目录、不放游戏目录里**：D2RLoader 完全不认识这个
    路径，零风险；而 `d2rloader/` 下的子目录名都被固定名字占用了。
    """
    return os.path.join(data_dir, LIB_BASENAME)


def _norm(p):
    """路径归一化，用于比较同一个目录（Windows 下大小写不敏感）。"""
    try:
        return os.path.normcase(os.path.abspath(p))
    except (ValueError, OSError, TypeError):
        return str(p).lower()


def unique_path(directory, filename):
    """在 `directory` 里给 `filename` 找一个不冲突的路径。

    同名不同版本用 `名字 (2).dll` / `名字 (3).dll` 区分 —— 这是本项目
    `toggle()` 冲突处理一直在用的做法，不另造一套规则。

    纯函数：不创建任何文件，只算路径。便于单测直接断言。
    """
    base, ext = os.path.splitext(filename)
    cand = os.path.join(directory, filename)
    if not os.path.exists(cand):
        return cand
    i = 2
    while True:
        cand = os.path.join(directory, "%s (%d)%s" % (base, i, ext))
        if not os.path.exists(cand):
            return cand
        i += 1


def sha256_of(path):
    """文件 SHA256。用于迁移前后比对「一个字节都没丢」。

    **文件不存在时返回 None，不抛 `FileNotFoundError`。**

    这不是偷懒，是被实测坑出来的：测试里用
    `sha256_of(lib.lib_path(x)) == before` 来断言「库本体没被删」，一旦实现
    真把文件删了，`open()` 会抛异常、测试带着 traceback 崩掉、**跑不到
    汇总行** —— 表现成「输出里一个 FAIL 都没有」，看起来像通过了。
    实际是把「明确失败」变成了「无法判读」。返回 None 让断言正常报红。
    """
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


class PluginLibrary:
    """插件库。一个库对应多个使用目录（scope），库本体与 scope 无关。

    库本体路径与使用目录路径**完全分离**，这是设计不变量。
    """

    def __init__(self, lib_dir):
        self.dir = lib_dir
        self.index_path = os.path.join(lib_dir, INDEX_NAME)
        self.configs_dir = os.path.join(lib_dir, CONFIGS_DIRNAME)
        # 附属物（mpq / txt 等）按 stem 分目录存，见 EXTRAS_DIRNAME 说明
        self.extras_dir = os.path.join(lib_dir, EXTRAS_DIRNAME)
        # B1：每个插件一个文件夹。**新结构**。
        self.pkgs_dir = os.path.join(lib_dir, PKGS_DIRNAME)
        # 旧结构（dll 平铺在库根下）。**只读兜底**，供迁移用 —— 新写入一律进 pkgs/
        self.payload_dir = lib_dir

    # ---------- 索引 ----------

    def load_index(self):
        """读索引。任何损坏都退回空索引而不是抛错 ——
        库是辅助设施，它坏了不该让整个工具打不开。"""
        if not os.path.isfile(self.index_path):
            return {"version": 1, "entries": []}
        try:
            with open(self.index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {"version": 1, "entries": []}
        if not isinstance(data, dict):
            return {"version": 1, "entries": []}
        data.setdefault("version", 1)
        data.setdefault("entries", [])
        if not isinstance(data["entries"], list):
            data["entries"] = []
        return data

    def save_index(self, idx):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.index_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(idx, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.index_path)

    def ensure_dirs(self):
        os.makedirs(self.dir, exist_ok=True)
        os.makedirs(self.configs_dir, exist_ok=True)
        os.makedirs(self.extras_dir, exist_ok=True)
        os.makedirs(self.pkgs_dir, exist_ok=True)

    # ---------- 标签（自定义增删，2026-10-07）----------

    def get_tags(self):
        """库的标签列表（有序、去重）。

        **没设置过时返回内置默认**（`PRESET_TAGS`），但**不写盘** ——
        写盘会把"默认值"变成"用户确实编辑过"，之后就再也回不到默认了。
        损坏 / 非列表一律退回默认，不抛（库是辅助设施，不该让人打不开）。
        """
        idx = self.load_index()
        t = idx.get("tags")
        if t is None:
            return list(PRESET_TAGS)
        if not isinstance(t, list):
            return list(PRESET_TAGS)
        return [str(x) for x in t if str(x).strip()]

    def set_tags(self, tags):
        """整表替换。返回清洗后的列表。

        **空列表是合法值**：用户可以故意清空全部标签（此时不该退回默认，
        否则"删光"这个动作永远做不成）。去重保序、去首尾空白。
        """
        clean, seen = [], set()
        for t in (tags or []):
            t = str(t).strip()
            if t and t not in seen:
                seen.add(t)
                clean.append(t)
        idx = self.load_index()
        idx["tags"] = clean
        self.save_index(idx)
        return clean

    # ---------- 每个插件一个文件夹（B1）----------
    #
    # 旧结构：dll 平铺在库根目录，mpq 另放 `extras/<stem>/`。
    # 问题：一个插件包含哪些文件要跨两个地方拼才看得全，而且开关时
    # 要分别处理 dll 与 mpq —— 漏一处就出现「关不干净」（实测：
    # `plugins/` 下残留无后缀的 dll 副本，界面显示一开一关两条）。
    #
    # 新结构：`pkgs/<stem>/` 里放该插件的**全部**文件（dll / mpq / README /
    # 出厂配置），一个插件一个文件夹，一眼看得全，开关时整目录搬/删。

    def pkg_dir(self, stem):
        """某个插件在库里的文件夹路径。"""
        return os.path.join(self.pkgs_dir, stem)

    def ensure_pkg_dir(self, stem):
        d = self.pkg_dir(stem)
        os.makedirs(d, exist_ok=True)
        return d

    def pkg_files(self, stem):
        """列出某个插件文件夹里的文件（相对路径，排序）。

        找不到文件夹返回空列表 —— **不猜、不报错**，
        让调用方决定这是「还没导入」还是「库本体丢了」。
        """
        d = self.pkg_dir(stem)
        out = []
        if not os.path.isdir(d):
            return out
        for dp, dn, fn in os.walk(d):
            for f in fn:
                full = os.path.join(dp, f)
                out.append(os.path.relpath(full, d).replace(os.sep, "/"))
        out.sort(key=lambda s: (s.count("/"), s.lower()))
        return out

    # ---------- 入库 ----------

    def import_file(self, src_path, name_hint=None, tags=None,
                    plugin_id=None, author=None, state=ST_UNKNOWN,
                    mod_scope="", game_build="", loader_version="",
                    extras=None):
        """把一个插件文件收进库。返回条目 dict。

        入库后**只存在于库里**，不会自动出现在任何使用目录 —— 要用得
        显式勾选（第 3 节第 12 条）。

        `name_hint` 用于同名不同版本并存：给定时以它命名，并在冲突时
        自动加 ` (2)` 后缀。

        `extras` 是随包一起入库的附属文件清单（**可选**）：每项
        `{name, path, shape, target}`，`shape` 为 `file` / `dir`。
        **整个包（dll + mpq + README）落到同一个 `pkgs/<stem>/` 文件夹里**（B1），
        这样"这个插件包含哪些文件"一眼看得全，开关时整目录搬/删。
        """
        self.ensure_dirs()
        if not os.path.isfile(src_path):
            raise FileNotFoundError(src_path)
        base = name_hint or os.path.basename(src_path)
        stem, _ext = os.path.splitext(base)
        # 同名不同版本：目录名加 ` (2)` 后缀，不覆盖已有插件
        pkg_dir = unique_path(self.pkgs_dir, stem)
        pkg_dir = self.ensure_pkg_dir(os.path.basename(pkg_dir))
        dll_name = os.path.basename(src_path)
        target = os.path.join(pkg_dir, dll_name)
        shutil.copy2(src_path, target)
        digest = sha256_of(target)
        size = os.path.getsize(target)
        mtime = int(os.path.getmtime(target))

        # 附属物跟着进同一个文件夹（B1 的核心：整包在一起）
        extra_manifest = []
        for it in (extras or []):
            src = it.get("path")
            name = it.get("name")
            if not src or not name:
                continue
            dst = os.path.join(pkg_dir, name)
            try:
                if it.get("shape") == "dir" or os.path.isdir(src):
                    if os.path.isdir(dst):
                        shutil.rmtree(dst, ignore_errors=True)
                    shutil.copytree(src, dst)
                    n = sum(len(f) for _, _, f in os.walk(dst))
                    size_extra = n
                else:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    size_extra = os.path.getsize(dst)
                extra_manifest.append({
                    "name": name, "shape": "dir" if os.path.isdir(dst) else "file",
                    "target": it.get("target"), "role": it.get("role"),
                    "size": size_extra})
            except OSError as ex:
                extra_manifest.append({
                    "name": name, "role": it.get("role"),
                    "target": it.get("target"), "error": str(ex)})

        idx = self.load_index()
        entry = {
            "lib_name": dll_name,       # 文件夹里的文件名（不再含目录）
            "pkg_dir": os.path.basename(pkg_dir),  # pkgs/ 下的文件夹名
            "stem": stem,
            "sha256": digest,
            "size": size,
            "mtime": mtime,
            "tags": list(tags or []),
            "plugin_id": plugin_id,
            "author": author,
            "state": state if state in STATES else ST_UNKNOWN,
            "mod_scope": mod_scope,
            "game_build": game_build,
            "loader_version": loader_version,
            "manual_state": None,   # 手动填的状态，优先于日志判定
            "config_name": None,
            "config_basename": None,  # 出厂配置在 config/ 下的真实文件名
            "extras": extra_manifest,  # 该插件包含哪些附属文件
            "installed": {},        # {scope_key: {"state":"enabled"/"disabled"}}
        }
        idx["entries"].append(entry)
        self.save_index(idx)
        return entry

    def find_entry(self, idx, lib_name):
        for e in idx["entries"]:
            if e.get("lib_name") == lib_name:
                return e
        return None

    def lib_path(self, lib_name, entry=None):
        """库里某个插件本体的路径。

        新结构：`pkgs/<文件夹>/<lib_name>`；旧结构（无 `pkg_dir` 字段的条目）
        回退到库根目录找 ——**这样迁移前的索引也能用**，不必强制立刻迁移。

        ⚠️ **同名不同版本共存时，`entry` 必须传对**（2026-10-08 修）。
        两个包可以叫同一个 `lib_name`（靠 `pkgs/<名> (2)/` 区分），此时
        「用 `splitext(lib_name)[0]` 猜文件夹」会**永远命中第一个包**——
        `remove()` / `list_entries()` 因此会对着另一个包的 dll 下手。
        所以这里不再自己猜：`entry` 没给就从索引里按 `lib_name` 找一条，
        调用方（`remove()` / `list_entries()`）则直接把手上那条传进来。
        """
        if entry is None:
            entry = self.find_entry(self.load_index(), lib_name)
        if entry is not None and entry.get("pkg_dir"):
            return os.path.join(self.pkgs_dir, entry["pkg_dir"], lib_name)
        # 旧结构兜底：先在新目录找，再回库根找
        cand = os.path.join(self.pkgs_dir, os.path.splitext(lib_name)[0],
                            lib_name)
        if os.path.isfile(cand):
            return cand
        return os.path.join(self.payload_dir, lib_name)

    def entry_dir(self, entry):
        """某个插件在库里的**文件夹**路径（新结构）。"""
        pkg = (entry or {}).get("pkg_dir")
        if pkg:
            return os.path.join(self.pkgs_dir, pkg)
        return None

    # ---------- 与使用目录对齐 ----------

    def sync_scope(self, plugins_dir):
        """把某个使用目录的现状回写到索引（`installed` 字段）。

        只观察、不移动任何文件。用户手工改过目录后调一下，界面就对得上
        真实情况了。

        ⚠️ **顶层出现的文件不等于「已启用」**（2026-10-07 实测修的缺陷）。
        D2RLoader 停用插件的方式是**去掉文件名末尾的 `.dll`**，
        所以顶层那个 `AttackSpeedUncap`（无后缀、`MZ` 头）其实是**停用态**。
        旧实现按「在哪个目录」打标、不看文件名 → 停用态被标成
        `{"enabled": ...}`，库页显示为已启用，而它实际根本没被加载。

        现在改成与 `plugin_manager.scan()` 同一把尺子（`is_plugin_file`
        + `.dll` 后缀）判定启用态：
        - 顶层且**带 `.dll` 后缀** → `enabled`（真启用）
        - 顶层但**无后缀、且 `MZ` 头** → `disabled`（D2RLoader 的停用表示法）
        - `disabled/` 目录下的 → `disabled`
        """
        disabled_dir = os.path.join(plugins_dir, DEFAULT_DISABLED_DIRNAME)
        present = {}
        for base, tag in ((plugins_dir, "enabled"), (disabled_dir, "disabled")):
            if not os.path.isdir(base):
                continue
            for fn in os.listdir(base):
                p = os.path.join(base, fn)
                if not os.path.isfile(p):
                    continue
                stem = os.path.splitext(fn)[0]
                # 顶层里无 `.dll` 后缀的 dll 是「停用态」，不能算启用。
                # 判不出来（非插件文件）的按所在目录原样记，不硬猜。
                use_tag = tag
                if tag == "enabled" and not fn.lower().endswith(PLUGIN_EXT):
                    use_tag = "disabled" if is_plugin_file(p) else tag
                slot = present.setdefault(stem, {})
                # 同一 stem 下 `enabled` 优先（顶层在用），别被停用态覆盖。
                if use_tag == "enabled" or slot.get("enabled") is None:
                    slot[use_tag] = fn
        idx = self.load_index()
        for e in idx["entries"]:
            stem = e.get("stem")
            e["installed"] = present.get(stem, {})
        self.save_index(idx)
        return idx

    # ---------- 启停：唯一会动使用目录的代码 ----------

    def _move(self, src, dst):
        """移动文件，同分区用 rename，跨分区回退 copy+delete。

        返回 'rename' / 'copy'，让调用方能如实记录。
        """
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        try:
            os.replace(src, dst)
            return "rename"
        except OSError as e:
            if e.errno != errno.EXDEV:
                raise
        shutil.copy2(src, dst)
        os.remove(src)
        return "copy"

    def set_installed(self, lib_name, want_enabled, plugins_dir,
                      move_extras=True, config_dir=None):
        """把库里的某个插件在指定使用目录里设为启用 / 停用。

        ## B2（2026-10-07）：语义从「改名」改成「复制 / 删除」

        - **启用 = 从库复制到 `plugins/` 顶层**（库本体永远不动）
        - **停用 = 从使用目录删除这个插件的所有文件**（dll + mpq），
          **删除前先备份到 `plugins/backup/`**。

        旧实现是「加/去 `.dll` 后缀」+「移到 `disabled/`」，实测会留下一个
        无后缀的 dll 副本 —— 界面显示成**同一个插件一开一关两条**
        （用户 2026-10-07 截图报的问题）。改成删除后不存在这种残留。

        `move_extras=True` 时附属文件（`.mpq` 等）跟着一起处理。
        mpq 有**文件与目录两种形态**（实测两个都存在），两者都要处理。

        传了 `config_dir` 时启用会顺带做第 11 条：**使用目录里没这份配置
        就从库恢复一份出厂原始版**。只在「缺失」时恢复，**绝不覆盖已存在
        的文件** —— 覆盖等于把用户的修改无声抹掉。

        ⚠️ **配置不删**（用户 2026-10-07 拍板选 B）：停用只删 dll 与 mpq，
        `config/` 里的配置留着不动 —— 那是用户的调参成果，关个插件不该丢。
        「停用」的语义是"不加载"，不是"卸载并丢弃设置"。

        返回 dict，含 `ok` 与 `actions`（逐个文件的动作，供界面显示）。
        """
        idx = self.load_index()
        entry = self.find_entry(idx, lib_name)
        if entry is None:
            return {"ok": False, "error": "库里没有这个插件：%s" % lib_name,
                    "actions": []}
        stem = entry.get("stem") or os.path.splitext(lib_name)[0]
        src = self.lib_path(entry["lib_name"], entry)
        if not os.path.isfile(src):
            return {"ok": False,
                    "error": "库本体文件缺失：%s" % src, "actions": []}

        disabled_dir = os.path.join(plugins_dir, DEFAULT_DISABLED_DIRNAME)
        backup_dir = os.path.join(plugins_dir, DEFAULT_BACKUP_DIRNAME)
        actions = []

        if want_enabled:
            os.makedirs(plugins_dir, exist_ok=True)
            # 先把 disabled/ 里同 stem 的旧副本清掉，再放新的。
            # 少了这一步，「停用→启用」会在两个目录里各留一份，
            # 反复切换就堆出重复文件。
            for fn in self._all_scope_files(disabled_dir, stem):
                p = os.path.join(disabled_dir, fn)
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p)
                    else:
                        os.remove(p)
                    actions.append({"file": fn,
                                    "action": "已从 disabled/ 移除旧副本"})
                except OSError:
                    pass
            dst = os.path.join(plugins_dir, entry["lib_name"])
            if os.path.isfile(dst):
                actions.append({"file": entry["lib_name"],
                                "action": "已存在，跳过"})
            else:
                dst = unique_path(plugins_dir, entry["lib_name"])
                # 库本体是「原件」，启用是**复制**不是移动 ——
                # 移动会把库掏空，下次启用就没得复制了。
                shutil.copy2(src, dst)
                actions.append({"file": os.path.basename(dst),
                                "action": "已复制到使用目录"})
            # ★ B1：把库里那个**文件夹里的全部文件**一起复制过去
            #   （dll 之外还有 mpq / README / 出厂配置）。
            actions += self._copy_pkg_extras(entry, plugins_dir)
            if move_extras:
                actions += self._move_extras(
                    stem, plugins_dir, disabled_dir, enable=True,
                    backup_dir=backup_dir)
            # 第 11 条：config/ 里没这份配置就从库里恢复一份出厂原始版。
            a = self._restore_factory_config(entry, config_dir)
            if a:
                actions.append(a)
        else:
            if not os.path.isdir(plugins_dir):
                return {"ok": False,
                        "error": "使用目录不存在：%s" % plugins_dir,
                        "actions": []}
            # ★ B2：停用 = **删除**这个插件的所有文件（先备份到 backup/），
            #   不再是「改名成无后缀」或「移到 disabled/」。
            #   为什么必须删干净：改名/移动都会留下同名或无后缀的副本，
            #   界面就变成「同一个插件一开一关两条」（实测踩过）。
            actions += self._remove_from_scope(entry, plugins_dir, backup_dir)
            if move_extras:
                actions += self._move_extras(
                    stem, plugins_dir, disabled_dir, enable=False,
                    backup_dir=backup_dir, disable_means_delete=True)
            # 顺带清掉 disabled/ 里的历史残留副本（旧实现留下的）。
            for fn in self._all_scope_files(disabled_dir, stem):
                p = os.path.join(disabled_dir, fn)
                bk = self._backup_file(p, backup_dir,
                                       is_dir=os.path.isdir(p))
                try:
                    if os.path.isdir(p):
                        shutil.rmtree(p)
                    else:
                        os.remove(p)
                    actions.append({
                        "file": fn, "action": "已清理 disabled/ 里的旧副本"
                        + ("（备份到 backup/%s）" % bk if bk else "")})
                except OSError:
                    pass

        # 记录状态
        idx = self.load_index()
        entry = self.find_entry(idx, lib_name)
        if entry is not None:
            entry["installed"] = {"state": "enabled" if want_enabled
                                  else "disabled"}
            self.save_index(idx)
        return {"ok": True, "actions": actions}

    # ---------- B2 的删除 / 整包复制辅助 ----------

    def _all_scope_files(self, directory, stem):
        """某目录下属于这个 stem 的所有文件/目录名。

        判据：`os.path.splitext(名)` 去后缀后等于 stem。
        mpq 目录也按名匹配。**不递归下钻 mpq 内部** —— 那是资源，不是插件文件。
        目录不存在返回空列表（不抛）。
        """
        out = []
        if not os.path.isdir(directory):
            return out
        for fn in os.listdir(directory):
            if os.path.splitext(fn)[0] != stem:
                continue
            out.append(fn)
        return out

    def _backup_file(self, path, backup_dir, is_dir=False):
        """把要删的文件备份到 backup/，返回备份后的文件名；失败返回 None。

        **先备份再删** —— 删除不可逆，得给用户留退路。
        同名已存在就加 ` (n)` 序号，不覆盖既有备份。
        """
        if not backup_dir:
            return None
        try:
            os.makedirs(backup_dir, exist_ok=True)
            name = os.path.basename(path)
            dst = os.path.join(backup_dir, name)
            n = 1
            while os.path.exists(dst):
                base, ext = os.path.splitext(name)
                dst = os.path.join(backup_dir, "%s (%d)%s" % (base, n, ext))
                n += 1
            if is_dir or os.path.isdir(path):
                shutil.copytree(path, dst)
            else:
                shutil.copy2(path, dst)
            return os.path.basename(dst)
        except OSError:
            return None

    def _remove_from_scope(self, entry, plugins_dir, backup_dir):
        """从使用目录删除这个插件的所有文件（dll + 同名 mpq + 无后缀副本）。

        返回 actions 列表（逐个文件一条，供界面如实显示）。
        """
        stem = entry.get("stem") or ""
        actions = []
        for fn in self._all_scope_files(plugins_dir, stem):
            p = os.path.join(plugins_dir, fn)
            is_dir = os.path.isdir(p)
            bk = self._backup_file(p, backup_dir, is_dir=is_dir)
            try:
                if is_dir:
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            except OSError as ex:
                actions.append({"file": fn, "action": "删除失败：%s" % ex})
                continue
            actions.append({
                "file": fn,
                "action": "已删除%s"
                          % ("（备份到 backup/%s）" % bk if bk else "")})
        return actions

    def _copy_pkg_extras(self, entry, plugins_dir):
        """把库里那个**插件文件夹里的其余文件**一起复制到使用目录（B1）。

        dll 由`set_installed` 主流程复制（它要单独报告"已复制/已存在"），
        这里负责其余的：mpq（文件或目录）、README 等。

        目标目录按条目里记的 `target` 决定（plugins / config / patches / data），
        **没有就退回 `plugins/`**（D2RLoader 只扫这一层）。
        """
        actions = []
        pkg = self.entry_dir(entry)
        if not pkg or not os.path.isdir(pkg):
            return actions
        dll_name = entry.get("lib_name")
        target_root = {"plugins": plugins_dir}
        for it in (entry.get("extras") or []):
            name = it.get("name")
            if not name or name == dll_name:
                continue
            src = os.path.join(pkg, name)
            if not os.path.exists(src):
                continue
            tgt_name = it.get("target") or "plugins"
            dst_dir = target_root.get(tgt_name) or plugins_dir
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, name)
            try:
                if os.path.isdir(src):
                    if os.path.isdir(dst):
                        continue          # 已在，新旧一致，不动
                    shutil.copytree(src, dst)
                else:
                    if os.path.isfile(dst):
                        continue          # 已在，新旧一致，不动
                    shutil.copy2(src, dst)
                actions.append({"file": name,
                                "action": "附属物已复制到 %s" % tgt_name})
            except OSError as ex:
                actions.append({"file": name, "action": "复制失败：%s" % ex})
        return actions

    def _restore_factory_config(self, entry, config_dir):
        """使用目录缺这份配置时，从库恢复一份出厂原始版（第 11 条）。

        **只在「目标文件不存在」时才写。** 已存在一律不碰 —— 那可能是用户
        改过的配置，覆盖等于无声抹掉修改，是不可逆的破坏。

        返回一条 action dict；没做任何事返回 None。
        """
        if not config_dir:
            return None
        src = self.factory_config_path(entry)
        if not src:
            return None          # 库里本来就没存出厂配置，无从恢复
        # 用 `factory_config_name()`（源配置真实名），**不是**
        # `os.path.basename(src)` —— 库里那份可能因同名被加过 ` (2)`。
        name = self.factory_config_name(entry)
        if not name:
            return None
        dst = os.path.join(config_dir, name)
        if os.path.exists(dst):
            return None          # **已有配置，不覆盖**
        try:
            os.makedirs(config_dir, exist_ok=True)
            shutil.copy2(src, dst)
        except OSError as e:
            return {"file": name, "action": "出厂配置恢复失败：%s" % e}
        return {"file": name, "action": "已从库恢复出厂配置"}

    def _find_by_stem(self, plugins_dir, stem):
        for fn in sorted(os.listdir(plugins_dir)):
            if os.path.splitext(fn)[0] == stem:
                p = os.path.join(plugins_dir, fn)
                if os.path.isfile(p) and is_plugin_file(p):
                    return p
        return None

    def _companions(self, stem, directory):
        """列出 `directory` 下与 `stem` 同名的附属文件（.mpq 等）。

        mpq 可能是文件也可能是目录，两种都要返回。
        """
        out = []
        if not os.path.isdir(directory):
            return out
        for fn in sorted(os.listdir(directory)):
            if os.path.splitext(fn)[0] != stem:
                continue
            p = os.path.join(directory, fn)
            if os.path.isfile(p) and is_plugin_file(p):
                continue      # dll 本体不在这批里
            if os.path.isfile(p) or os.path.isdir(p):
                out.append(p)
        return out

    def _move_extras(self, stem, plugins_dir, disabled_dir, enable,
                      backup_dir=None, disable_means_delete=False):
        """把附属文件（mpq 等）跟着 dll 一起动。

        ## B2（2026-10-07）
        `disable_means_delete=True` 时**停用 = 删除**（先备份到
        `backup_dir`），不再移到 `disabled/`。原因见 `set_installed` 的说明：
        改名/移动会留下副本，界面就变成「同一个插件一开一关两条」。

        启用方向不变：从 `disabled/`（或顶层）复制/移动到顶层。
        """
        actions = []
        if disable_means_delete and not enable:
            # 停用：删掉顶层与 disabled/ 里这个 stem 的所有附属物
            for d in (plugins_dir, disabled_dir):
                for fn in self._all_scope_files(d, stem):
                    p = os.path.join(d, fn)
                    # dll 由主流程删，这里只处理附属物
                    if fn.lower().endswith(PLUGIN_EXT):
                        continue
                    is_dir = os.path.isdir(p)
                    bk = self._backup_file(p, backup_dir, is_dir=is_dir)
                    try:
                        if is_dir:
                            shutil.rmtree(p)
                        else:
                            os.remove(p)
                    except OSError as ex:
                        actions.append({"file": fn,
                                        "action": "删除失败：%s" % ex})
                        continue
                    actions.append({
                        "file": fn,
                        "action": "已删除%s"
                                  % ("（备份到 backup/%s）" % bk if bk else "")})
            return actions

        src_dir, dst_dir = (disabled_dir, plugins_dir) if enable \
            else (plugins_dir, disabled_dir)
        verb = "启用" if enable else "停用"
        for p in self._companions(stem, src_dir):
            name = os.path.basename(p)
            dst = os.path.join(dst_dir, name)
            if os.path.exists(dst):
                actions.append({"file": name, "action": "目标已存在，跳过"})
                continue
            kind = "目录" if os.path.isdir(p) else "文件"
            how = self._move(p, dst)
            actions.append({"file": name,
                            "action": "%s随本体%s（%s，%s）"
                                      % (verb, "移回" if enable else "移入",
                                         kind, how)})
        return actions

    # ---------- 出厂配置 ----------

    def store_factory_config(self, lib_name, src_config):
        """把出厂原始配置存进库。返回库内相对路径或 None。

        **库内文件名可能被加 ` (2)` 后缀**（`configs/` 下已有同名时），
        所以条目里额外记 `config_basename` = 源配置的真实文件名。恢复时
        要用的是它 —— 否则恢复出来的会叫 `xxx (2).toml`，而 D2RLoader 是
        按 `plugin-id` 找配置文件的，叫错了等于没恢复（实测踩过：第 11 条
        的断言「配置自动出现」就是这样红的，配置跑到了错的名字上）。
        """
        self.ensure_dirs()
        if not src_config or not os.path.isfile(src_config):
            return None
        name = os.path.basename(src_config)
        dst = unique_path(self.configs_dir, name)
        shutil.copy2(src_config, dst)
        rel = "%s/%s" % (CONFIGS_DIRNAME, os.path.basename(dst))
        idx = self.load_index()
        e = self.find_entry(idx, lib_name)
        if e is not None:
            e["config_name"] = rel
            e["config_basename"] = name
            self.save_index(idx)
        return rel

    def factory_config_name(self, entry):
        """这条插件在`config/` 下该叫什么文件名（**源配置的真实名**）。

        优先用 `config_basename`（源配置的真实名）；老条目没有这个字段时
        退回库内存储的文件名 —— 后者可能带` (2)` 后缀，所以只作兜底。

        ⚠️ `config_name` 有两种形态（2026-10-08 统一处理）：
        - `configs/foo.toml`：`store_factory_config()` 写的**库内相对路径**
        - `foo.toml`：导入整包时 `_pick_config_name()` 记的**纯文件名**
        所以取 basename 前先把两种分隔符都归一，只认最后一个路径段。
        """
        base = (entry.get("config_basename") or "").strip()
        if base:
            return base
        rel = (entry.get("config_name") or "").replace("\\", "/").strip()
        if not rel:
            return ""
        return rel.rsplit("/", 1)[-1]

    def factory_config_candidates(self, entry):
        """出厂配置在**库内**可能的落点，按优先级从高到低排列。

        ## 为什么要有候选列表（2026-10-08 修的真实缺陷）

        `config_name` 这个字段有三种历史形态，而旧实现只按第 1 种拼路径：

        | `config_name` 的值 | 文件实际在哪 | 谁写的 |
        |---|---|---|
        | `configs/foo.toml` | `<库根>/configs/foo.toml` | `store_factory_config()`（用户点「存入当前配置」）|
        | `foo.toml` | `<库根>/pkgs/<stem>/foo.toml` | 导入整包（`_pick_config_name()`）|
        | `foo.toml` | `<库根>/extras/<stem>/foo.toml` | 更早的附属物布局 |

        D2 把附属物从 `extras/<stem>/` 迁到 `pkgs/<stem>/` 之后，第2 种成了
        主流，而旧实现把 `foo.toml` 拼成 `<库根>/foo.toml` —— 永远不存在，
        于是列表里恒为「库里没存出厂配置」（用户 2026-10-07 截图反馈），
        且连带「从库恢复」「存入当前配置」一起失效。

        **不做数据迁移**：三种布局在用户库里都真实存在，逐个试候选、
        命中即返回，是唯一不会把任何一份现存配置判成「丢失」的做法。

        ## 顺序：显式路径 > 按布局猜

        同一份配置可能**同时**存在两处（导入时落 `pkgs/`，用户又点过
        「存入当前配置」落 `configs/`）。这时必须以**用户最后一次保存的那份**
        为准，否则「存入当前配置」会静默无效——恢复出来还是导入时的旧内容。

        判据是**「`config_name` 自带目录」**：那是索引里对落点的**显式声明**
        （只有 `store_factory_config()` 会写成 `configs/...`），比任何猜测都可靠。
        `config_basename` 只作补充信号（老条目可能只有它）。
        """
        rel = (entry.get("config_name") or "").replace("\\", "/").strip()
        if not rel:
            return []
        name = rel.rsplit("/", 1)[-1]
        stem = entry.get("stem") or ""
        pkg = entry.get("pkg_dir") or stem
        in_configs = os.path.join(self.configs_dir, name)
        out = []
        # ① 显式声明的落点：`config_name` 形如 "configs/foo.toml"。
        #    这是索引作者亲手写下的位置，优先于下面所有猜测。
        if "/" in rel:
            out.append(os.path.join(self.dir, *rel.split("/")))
        # ② 老条目只有 `config_basename`（记着源配置真名）→ `configs/` 那份最新
        elif (entry.get("config_basename") or "").strip():
            out.append(in_configs)
        # ③ 新布局：与本体同文件夹 `pkgs/<pkg_dir>/`（pkg_dir 可能带 " (2)"）
        if pkg:
            out.append(os.path.join(self.pkgs_dir, pkg, name))
        # ④ 同一份配置按 stem 找（索引里没写 pkg_dir 的老条目）
        if stem and stem != pkg:
            out.append(os.path.join(self.pkgs_dir, stem, name))
        # ⑤ `store_factory_config()` 的落点：库根下 `configs/`
        out.append(in_configs)
        # ⑥ 更早的附属物布局：`extras/<stem>/`
        if stem:
            out.append(os.path.join(self.extras_dir, stem, name))
        # 去重（① 与 ⑤ 可能是同一条），保持优先级顺序
        seen, uniq = set(), []
        for p in out:
            k = os.path.normcase(os.path.abspath(p))
            if k not in seen:
                seen.add(k)
                uniq.append(p)
        return uniq

    def factory_config_path(self, entry):
        """出厂配置在库里的**真实路径**；找不到返回 `None`。

        逐个试 `factory_config_candidates()` 的候选，命中即返回。
        **找不到时返回 None 而不是抛异常** —— 库里没存配置是正常状态
        （界面据此显示「存入当前配置」入口），不是错误。
        """
        for p in self.factory_config_candidates(entry):
            if os.path.isfile(p):
                return p
        return None

    # ---------- 列表 ----------

    def list_entries(self, plugins_dir=None):
        """列出全部条目，并按需对齐某个使用目录的现状。"""
        if plugins_dir:
            idx = self.sync_scope(plugins_dir)
        else:
            idx = self.load_index()
        out = []
        for e in idx["entries"]:
            item = dict(e)
            item["state_label"] = STATE_LABELS.get(
                item.get("state") or ST_UNKNOWN, STATE_LABELS[ST_UNKNOWN])
            # 条目手上就有 → 直接传进去。同名不同版本共存时（靠 `pkgs/<名> (2)/`
            # 区分），不传就会命中**另一个包**的 dll，`lib_exists` 恒为真。
            item["lib_exists"] = os.path.isfile(
                self.lib_path(item.get("lib_name") or "", item))
            cfg = self.factory_config_path(item)
            item["factory_config"] = cfg
            item["factory_config_exists"] = bool(cfg)
            # 出厂配置在 `config/` 下的真实文件名（界面比对改动时要用）
            item["config_basename"] = self.factory_config_name(item)
            out.append(item)
        out.sort(key=lambda x: (x.get("stem") or "").lower())
        return out

    def group_by_author(self, entries):
        """按作者分组。

        入库时 `author` 为空的，用既有的 `detect_authors()` + `author_split()`
        推断——这两个是`plugin_manager` 里已有的能力，不重写识别逻辑。

        注意 `detect_authors()` 返回的是**作者名集合**（不是映射），要配合
        `author_split()` 才能把 stem 拆成 `(作者, 名字)`。作者无法推断的归到
        「未知作者」，不丢条目。
        """
        stems = [(e.get("stem") or "") for e in entries]
        authors = detect_authors(stems)
        groups = {}
        for e in entries:
            stem = e.get("stem") or ""
            a = e.get("author") or author_split(stem, authors)[0] \
                or "未知作者"
            groups.setdefault(a, []).append(e)
        return dict(sorted(groups.items(), key=lambda kv: kv[0].lower()))

    def remove(self, lib_name, to_backup_dir=None):
        """从库里删除一个插件。**唯一不可逆的操作**。

        指定 `to_backup_dir` 时先备份再删，让它可恢复。
        """
        idx = self.load_index()
        entry = self.find_entry(idx, lib_name)
        if entry is None:
            return {"ok": False, "error": "库里没有这个插件：%s" % lib_name}
        p = self.lib_path(entry["lib_name"], entry)
        backed = None
        if to_backup_dir and os.path.isfile(p):
            os.makedirs(to_backup_dir, exist_ok=True)
            backed = os.path.join(to_backup_dir, entry["lib_name"])
            shutil.copy2(p, backed)
        if os.path.isfile(p):
            os.remove(p)
        cfg = self.factory_config_path(entry)
        if cfg and os.path.isfile(cfg):
            os.remove(cfg)
        # ⚠️ 同名不同版本共存（`pkgs/<名>/` 与 `pkgs/<名> (2)/`）时，
        #   `entries` 里可能有**多条** `lib_name` 相同的条目。只删第一条的话，
        #   库里剩下的那条会因为本体已被误删而变成一条僵尸记录。
        #   按 `pkg_dir` 精确删：两个包各自只删自己那一条。
        pkg_dir = entry.get("pkg_dir")

        def _same(e):
            if pkg_dir and e.get("pkg_dir"):
                return e.get("pkg_dir") == pkg_dir
            return e.get("lib_name") == lib_name

        idx["entries"] = [e for e in idx["entries"] if not _same(e)]
        self.save_index(idx)
        return {"ok": True, "removed": entry["lib_name"], "backup": backed}
