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
import functools
import hashlib
import io
import json
import os
import re
import shutil
import time
import zipfile
import tempfile
import threading

# ⚠️ 安装目标常量（TARGET_* / DATA_EXCEL_RELDIR）**定义在 plugin_manager 里**，
#    这里只是引入再用。路径常量只留一份，避免「改了存没改读」（本项目已踩过两次）。
from .plugin_manager import (DATA_EXCEL_RELDIR, DEFAULT_BACKUP_DIRNAME,
                             DEFAULT_DISABLED_DIRNAME, INSTALL_TARGETS,
                             MANUAL_TARGETS, PLUGIN_EXT, TARGET_CONFIG,
                             TARGET_DATA, TARGET_DOC, TARGET_PATCHES,
                             TARGET_PLUGINS, author_split, detect_authors,
                             is_plugin_file, normalize_name)

# 安装清单文件名前缀（放在库目录里，**不进游戏目录**——见 _manifest_path 注释）
MANIFEST_SUBDIR = "install-manifests"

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


def find_in_package(source, member_name):
    """在源包（目录 / zip / 7z）里找出一个成员。

    返回 `(文件路径, 临时目录)`；找不到返回 `(None, None)`。
    zip/7z 里的成员会**解压到临时目录**，调用方负责清理。
    """
    if not source or not os.path.exists(source):
        return None, None
    base = os.path.basename(member_name)
    if os.path.isdir(source):
        for dp, _, fn in os.walk(source):
            if base in fn:
                return os.path.join(dp, base), None
        return None, None
    tmp = tempfile.mkdtemp(prefix="assign_")
    ext = (os.path.splitext(source)[1] or "").lower()
    try:
        if ext == ".zip":
            with zipfile.ZipFile(source) as zf:
                for n in zf.namelist():
                    if os.path.basename(n) == base:
                        out = os.path.join(tmp, base)
                        with open(out, "wb") as f:
                            f.write(zf.read(n))
                        return out, tmp
        elif ext == ".7z":
            import py7zr
            with py7zr.SevenZipFile(source, "r") as z:
                for n in z.getnames():
                    if os.path.basename(n) == base:
                        out = os.path.join(tmp, base)
                        with open(out, "wb") as f:
                            f.write(z.read([n])[n])
                        return out, tmp
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return None, None
    shutil.rmtree(tmp, ignore_errors=True)
    return None, None


def _variant_same(lib, entry, path):
    """使用目录里那份与库中原版是否同内容（给 note 文案用）。"""
    try:
        orig = lib.lib_path(entry["lib_name"], entry)
        return (os.path.isfile(orig)
                and os.path.isfile(path)
                and sha256_of(path) == sha256_of(orig))
    except OSError:
        return False


#: 索引文件的写锁（按索引路径分）。★ 见 `_index_lock` 的注释：并发下必须有它。
_IDX_LOCKS = {}
_IDX_LOCKS_GUARD = threading.Lock()


def _index_lock(path):
    """取某个索引文件的写锁（模块级、按路径 —— 每个请求都会 new 一个
    `PluginLibrary` 实例，实例锁管不住跨请求的并发）。"""
    with _IDX_LOCKS_GUARD:
        lk = _IDX_LOCKS.get(path)
        if lk is None:
            lk = _IDX_LOCKS[path] = threading.RLock()
        return lk


def _serialized_on_index(method):
    """把「读-改-写索引」的方法按索引路径串行化。

    ★ 2026-10-17：为什么需要 —— `GET /api/library` 会走
      `list_entries() → sync_scope()`，那里是读-改-写（load → 改 `installed` → save）。
      **只读端点里也会落盘**，这件事看着意外，但它是有意的（用实际盘点结果回填
      「装了没有」）。以前所有端点跑在事件循环上（串行），竞态被掩盖；只读端点改到
      线程池之后，8 并发必现 `PermissionError(WinError 32)` 于 `os.replace`。
    """
    @functools.wraps(method)
    def wrapper(self, *a, **kw):
        with _index_lock(self.index_path):
            return method(self, *a, **kw)
    return wrapper


def entry_key(entry):
    """库条目的**稳定主键** = `pkg_dir`（老索引回落 `lib_name`）。

    ★ 2026-10-21：为什么需要它 —— `lib_name` 是**文件名**，同一个插件的多个版本
    在库里是多个 `pkg_dir`，`lib_name` 完全相同（实测：buff-panel 三条记录
    `d2rl-buff-panel` / `(2)` / `(3)` 的 `lib_name` 都是 `d2rl-buff-panel.dll`）。
    凡是「要精确指某一条」的地方（安装清单、启用/停用、Hub 溯源、删除）都必须用它。
    """
    e = entry or {}
    if isinstance(e, str):
        return e
    return str(e.get("pkg_dir") or "") or str(e.get("lib_name") or "")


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
        库是辅助设施，它坏了不该让整个工具打不开。

        ★ 2026-10-18：**读也要拿同一把索引锁**。为什么：Windows 上
          `os.replace(tmp, index)` 要求**目标文件没有别的句柄占着**（CPython 的
          `open()` 不带 FILE_SHARE_DELETE），所以「一个读者正开着 index.json」
          和一个「写者正在 replace」撞上就会
          `PermissionError: [WinError 5] 拒绝访问 … index.json.tmp -> index.json`
          （实测：exe 验收里 6 并发读 /api/library 出现过 1/6 的 500，
            client.log 里就是这个错）。
        索引很小（几十条），串行读的开销可以忽略。
        """
        with _index_lock(self.index_path):
            return self._load_index_unlocked()

    def _load_index_unlocked(self):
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
        # ⚠ 必须串行：临时文件固定叫 `index.json.tmp`，两个线程同时 replace 会
        #   在 Windows 上抛 WinError 32（实测 8 并发必现）。
        with _index_lock(self.index_path):
            os.makedirs(self.dir, exist_ok=True)
            tmp = self.index_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(idx, f, ensure_ascii=False, indent=2)
            # ★ 2026-10-18：`os.replace` 可能被**外部**句柄短暂挡住（杀软扫描、
            #   另一个进程/实例正好读到它）。这不是逻辑错误，重试几次就好；
            #   超过 ~0.5s 仍失败才真的抛出去（那时是权限/占用问题，需要用户处理）。
            last = None
            for _i in range(6):
                try:
                    os.replace(tmp, self.index_path)
                    return
                except PermissionError as _e:
                    last = _e
                    time.sleep(0.02 * (_i + 1))
            raise last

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
                    extras=None, hub=None, version=None,
                    version_source=""):
        """把一个插件文件收进库。返回条目 dict。

        入库后**只存在于库里**，不会自动出现在任何使用目录 —— 要用得
        显式勾选（第 3 节第 12 条）。

        `name_hint` 用于同名不同版本并存：给定时以它命名，并在冲突时
        自动加 ` (2)` 后缀。

        `hub`（2026-10-15，Hub 融合 P2）是**从 hub 来**的溯源信息（**可选**）：
        `{slug, pluginId, releaseId, version, sha256, fileName, sizeBytes,
        updatedAt, sourceUrl, fetchedAt, lastCheckedAt}`。
        **旧索引没有这个字段**，读取方一律 `.get("hub")` 后判 dict —— 向后兼容。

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

        # ★ 2026-10-21（用户反馈问题 2）：**版本**。同名多版本要靠它区分，
        #   界面也要能显示「这条是 1.1.0 还是 1.1.1」。
        #   来源优先级：显式传入（Hub 的 release 版本 / 用户手填）> Hub 记录 >
        #   dll 自己的版本资源（PE FileVersion）> 留空（界面显示「未标注」）。
        if version is None:
            _hv = (hub or {}).get("version") if isinstance(hub, dict) else None
            if _hv:
                version, version_source = str(_hv), "hub"
            else:
                try:
                    from . import versioning as _vg
                    version = _vg.read_file_version(target) or ""
                    version_source = "file" if version else ""
                except Exception:                 # noqa: BLE001
                    version, version_source = "", ""
        else:
            version_source = version_source or "manual"

        # 附属物跟着进同一个文件夹（B1 的核心：整包在一起）
        extra_manifest = self._copy_extras_into_pkg(pkg_dir, extras)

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
            # ★ 版本（同名多版本靠它区分）与来源：hub / file / manual / ""
            "version": str(version or ""),
            "version_source": version_source or "",
            "extras": extra_manifest,  # 该插件包含哪些附属文件
            "installed": {},        # {scope_key: {"state":"enabled"/"disabled"}}
            # ★ 2026-10-15（Hub 融合 P2）：来源溯源。非 hub 来源为 None；
            #   **旧索引根本没有这个键** —— 所有读取点都用 .get("hub") 判 dict。
            "hub": dict(hub) if isinstance(hub, dict) else None,
        }
        idx["entries"].append(entry)
        self.save_index(idx)
        return entry

    def set_hub_info(self, lib_name, hub, pkg_dir=None):
        """给已有条目补写 / 更新 `hub{}`（P3 安装与更新时用）。

        找不到条目返回 None（不新建条目 —— 「入库」是 `import_file` 的职责，
        这里只做溯源信息的登记）。`hub=None` 表示清空（比如改成了手工安装）。
        """
        idx = self.load_index()
        e = self.find_entry(idx, lib_name, pkg_dir)
        if not e:
            return None
        e["hub"] = dict(hub) if isinstance(hub, dict) else None
        # ★ 2026-10-21：Hub 的 release 版本要落到条目的 `version` 上 —— 否则
        #   「本地插件版本管理」对 hub 来的条目永远是空的，界面只能显示「未标注」。
        hv = (hub or {}).get("version") if isinstance(hub, dict) else None
        if hv:
            e["version"] = str(hv)
            e["version_source"] = "hub"
        self.save_index(idx)
        return e

    def find_entry(self, idx, lib_name, pkg_dir=None):
        """按 `lib_name`（文件名）找条目；给了 `pkg_dir` 就按它**精确定位**。

        ★ 2026-10-21：`lib_name` 不唯一（同名多版本），只按它找会命中**第一条**
        —— 于是「启用新版本」操作到旧条目上、Hub 溯源记到别的版本上。
        新代码请一律传 `pkg_dir`（前端从列表项的 `pkg_dir` 带回来）。
        不传时行为与以前完全一致（老调用方零影响）。
        """
        if pkg_dir:
            for e in idx["entries"]:
                if e.get("pkg_dir") == pkg_dir and \
                        (not lib_name or e.get("lib_name") == lib_name):
                    return e
            # pkg_dir 给了但对不上 → 宁可找不到，也别退化成"随便给一条"
            return None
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

    # ---------- 未归类（2026-10-11，用户点名要）----------
    #
    # 导入时认不出来的文件（CMakeLists.txt / .cpp / .rc …）以前只在弹窗里
    # 闪一下就没了 —— 用户事后想找「这个包里到底有什么没装」无从查起。
    # 现在把它们**单独记成「未归类」条目**：按来源包分组、留着名字与原因，
    # 供用户人工判断该归到哪个插件（需求 4 的「人工分配」是它的下一步）。
    #
    # ⚠️ 刻意**不放进索引的 entries**：那些条目会被当成真插件去装载/启停，
    #   而未归类文件只是「记录」，不是一个可启用的插件。
    UNCLASSIFIED_FILE = "unclassified.json"

    def _unclassified_path(self):
        return os.path.join(self.dir, self.UNCLASSIFIED_FILE)

    def list_unclassified(self):
        """读「未归类」记录：`{来源包: {"items":[{name,reason}], "at": ts}}`。"""
        p = self._unclassified_path()
        if not os.path.isfile(p):
            return {}
        try:
            with io.open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (ValueError, OSError):
            # 记录文件坏了不能连带把库搞挂 —— 读不出来就当空
            return {}

    def add_unclassified(self, source, items, reason=""):
        """记一批未识别文件。同名来源**合并**而不是覆盖（多次导入同包会累积）。"""
        if not source or not items:
            return 0
        data = self.list_unclassified()
        key = os.path.basename(source)
        cur = data.get(key) or {"items": [], "at": 0}
        seen = {i.get("name") for i in cur["items"]}
        added = 0
        for it in items:
            name = it if isinstance(it, str) else (it or {}).get("name")
            if not name or name in seen:
                continue
            seen.add(name)
            cur["items"].append({
                "name": name,
                "reason": reason or ("" if isinstance(it, str)
                                     else (it or {}).get("reason", "")),
            })
            added += 1
        cur["at"] = time.time()
        cur["source"] = source
        data[key] = cur
        try:
            os.makedirs(self.dir, exist_ok=True)
            with io.open(self._unclassified_path(), "w",
                         encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError as e:
            # 记不下来要说出来，不能闷掉（用户会以为记上了）
            return -1
        return added

    #: 未归类文件按类型小分类（2026-10-11，需求 4「按类型做小分类归集」）。
    #: 只看扩展名，**故意不深究** —— 目的是让同类的东西挨在一起，
    #: 用户扫一眼就知道「这堆是源码」「那堆是构建脚本」。
    UNCLASSIFIED_KINDS = (
        ("source", ("cpp", "cc", "c", "h", "hpp", "rc", "py", "cs", "java")),
        ("build", ("txt", "makefile", "cmake", "pro", "vcxproj", "sln", "def")),
        ("doc", ("md", "rst", "nfo", "url")),
        ("image", ("png", "jpg", "jpeg", "gif", "ico", "svg")),
    )
    _KIND_LABEL = {"source": "源码", "build": "构建", "doc": "文档",
                   "image": "图片", "other": "其他"}

    @classmethod
    def classify_unclassified(cls, name):
        """给一个未识别文件归类，返回 (类别, 中文名)。"""
        low = str(name).lower()
        ext = (os.path.splitext(low)[1] or "").lstrip(".")
        for kind, exts in cls.UNCLASSIFIED_KINDS:
            if ext in exts:
                return kind, cls._KIND_LABEL[kind]
        # 无扩展名的那一类（Makefile / CMakeLists.txt）
        if low in ("makefile", "cmakelists.txt", "license"):
            return "build", cls._KIND_LABEL["build"]
        return "other", cls._KIND_LABEL["other"]

    def unclassified_grouped(self):
        """未归类记录按「来源包 → 类型 → 文件」分组，供界面直接渲染。

        返回 `[{source, at, total, groups:[{kind, kind_label, items:[…]}]}]`；
        没有记录时返回 `[]`（界面据此把整块藏掉）。
        """
        data = self.list_unclassified()
        order = [k for k, _ in self.UNCLASSIFIED_KINDS] + ["other"]
        out = []
        for src_key, rec in sorted(data.items()):
            buckets = {}
            for it in rec.get("items", []):
                k, label = self.classify_unclassified(it.get("name"))
                buckets.setdefault(k, {"kind": k, "kind_label": label,
                                       "items": []})["items"].append(it)
            out.append({
                "source": rec.get("source") or src_key,
                "at": rec.get("at", 0),
                "total": len(rec.get("items", [])),
                "groups": [buckets[k] for k in order if k in buckets],
            })
        return out

    def assign_unclassified(self, source, name, lib_name):
        """把一个未识别文件**分配给某个已有插件**。

        分配 = 从原包里取出该文件，**复制**进那个插件的包目录（与本体同放），
        并从未归类记录里删掉这一条。
        ⚠️ 复制而非移动 —— 源可能还在 zip 里，移不动；
        ⚠️ 任何一步失败都**如实回报**，绝不「假装分配成功了」。
        """
        key = os.path.basename(source or "")
        data = self.list_unclassified()
        rec = data.get(key)
        if not rec:
            return {"ok": False,
                    "error": "找不到这个包的未归类记录：%s" % key}
        if not any(i.get("name") == name for i in rec.get("items", [])):
            return {"ok": False, "error": "记录里没有这一项：%s" % name}
        idx = self.load_index()
        entry = self.find_entry(idx, lib_name)
        if entry is None:
            return {"ok": False, "error": "库里没有这个插件：%s" % lib_name}
        pkg = self.entry_dir(entry)
        if not pkg or not os.path.isdir(pkg):
            return {"ok": False,
                    "error": "这个插件还是旧结构（没有包目录），无法追加文件"}
        src, tmpdir = find_in_package(source, name)
        if not src or not os.path.isfile(src):
            return {"ok": False,
                    "error": "原包 %s 里已经找不到 %s 了，无法自动复制；"
                             "可以手动把文件放进 %s"
                             % (key, name, pkg)}
        dst = os.path.join(pkg, os.path.basename(name))
        try:
            shutil.copy2(src, dst)
        except OSError as e:
            return {"ok": False, "error": "复制失败：%s" % e}
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)
        rec["items"] = [i for i in rec["items"] if i.get("name") != name]
        data[key] = rec
        try:
            with io.open(self._unclassified_path(), "w",
                         encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError as e:
            return {"ok": False,
                    "error": "文件已复制到 %s，但记录更新失败：%s" % (dst, e)}
        return {"ok": True, "copied_to": dst, "name": os.path.basename(name),
                "lib_name": lib_name}

    def clear_unclassified(self, source=None):
        """清掉未归类记录（`source` 给 None = 全清）。返回清掉的条目数。"""
        data = self.list_unclassified()
        if source is None:
            n = sum(len(v.get("items", [])) for v in data.values())
            data = {}
        else:
            key = os.path.basename(source)
            n = len((data.get(key) or {}).get("items", []))
            data.pop(key, None)
        try:
            with io.open(self._unclassified_path(), "w",
                         encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            return -1
        return n

    # ---------- 变体（2026-10-11，需求 3「插件卸载与配置版」）----------
    #
    # 背景：停用插件时，旧实现只把使用目录里的文件删掉（删前备份到
    # `plugins/backup/`）。用户改过的 dll 就这么随停用一起"消失"了 ——
    # 重新启用时只能拿回库里的**原版**，改过的东西没了。
    #
    # 现在**双轨**（用户 2026-10-11 拍板）：
    #   ① 原有的归档/备份**一律保留**（回退能力不动）
    #   ② 额外把停用当时的 dll 存进库里，标记为变体：
    #      `used`    —— 与库中原版**内容一致**（只是恰好在用）
    #      `modified`—— 与库中原版**不同**，即用户改过
    #   ③ 启用时可以指定用哪个变体，也可以用默认原版。
    #
    # 变体文件落 `pkgs/<stem>/variants/<变体名>`，索引里记 `variants`。

    VARIANTS_DIRNAME = "variants"

    def variants_dir(self, entry):
        """某个插件的变体目录。**没有 pkg_dir 的旧条目**返回 None（不支持）。"""
        d = self.entry_dir(entry)
        return os.path.join(d, self.VARIANTS_DIRNAME) if d else None

    def list_variants(self, entry):
        """列出某插件的变体（读索引，老索引没有该字段就当没有）。"""
        return list((entry or {}).get("variants") or [])

    def variant_path(self, entry, var):
        """某个变体的实际文件路径（变体 id 形如 `modified`、`used`）。"""
        vd = self.variants_dir(entry)
        if not vd:
            return None
        return os.path.join(vd, os.path.basename(str(var)))

    def save_variant(self, lib_name, src_path, note=None, entry=None):
        """把 `src_path` 存成该插件的变体，返回变体信息 dict。

        `kind` 由内容比对决定：
          · 与库里本体**同内容** → `used`（只是恰好在用，没必要当成"改过的"）
          · **不同**           → `modified`

        同名变体会被新内容覆盖（用户就是要"以最新的为准"），
        但**至少保留一个变体槽位**是硬要求：覆盖前若旧变体是 `modified`
        而新内容又变回与原版一致，就没必要把 `modified` 标记抹掉 ——
        所以这里只在**真的多出第三种**时才提示，不自动删除历史。
        """
        idx = self.load_index()
        # ⚠️ **必须用 idx 里的那一条**，不能用调用方传进来的 entry ——
        #   那是另一次 load_index() 得到的**另一个 dict 对象**，
        #   往它身上写 variants 再 save_index(idx) 等于什么也没存
        #   （实测：actions 里明明说「已存下变体」，索引里却查不到）。
        real = self.find_entry(idx, lib_name)
        if real is None and entry is not None:
            # 同名多版本：按 pkg_dir 认领属于自己的那一条
            want_pkg = entry.get("pkg_dir")
            for cand in idx.get("entries", []):
                if cand.get("lib_name") == lib_name and                         cand.get("pkg_dir") == want_pkg:
                    real = cand
                    break
        if real is None:
            raise FileNotFoundError("库里没有这个插件：%s" % lib_name)
        entry = real
        vd = self.variants_dir(entry)
        if not vd or not os.path.isfile(src_path):
            return None
        os.makedirs(vd, exist_ok=True)

        orig = self.lib_path(lib_name, entry)
        try:
            same = (os.path.isfile(orig)
                    and sha256_of(src_path) == sha256_of(orig))
        except OSError:
            same = False
        kind = "used" if same else "modified"
        dest = os.path.join(vd, kind)
        shutil.copy2(src_path, dest)

        vs = [v for v in self.list_variants(entry) if v.get("kind") != kind]
        vs.insert(0, {"kind": kind, "file": os.path.basename(dest),
                      "sha256": sha256_of(dest), "size": os.path.getsize(dest),
                      "mtime": os.path.getmtime(dest),
                      "note": note or ("停用时的文件（与库中原版%s）"
                                       % ("一致" if same else "不同"))})
        entry["variants"] = vs
        self.save_index(idx)
        return vs[0]

    def drop_variant(self, lib_name, kind, entry=None):
        """删掉一个变体（用户不想留"修改配置版"时用）。"""
        idx = self.load_index()
        # 同 save_variant：一定要拿 idx 里的那一条，别改外部传进来的对象
        entry = self.find_entry(idx, lib_name)
        if entry is None:
            return False
        vs = [v for v in self.list_variants(entry) if v.get("kind") != kind]
        if len(vs) == len(self.list_variants(entry)):
            return False
        entry["variants"] = vs
        self.save_index(idx)
        p = self.variant_path(entry, kind)
        if p and os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
        return True

    def entry_dir(self, entry):
        """某个插件在库里的**文件夹**路径（新结构）。"""
        pkg = (entry or {}).get("pkg_dir")
        if pkg:
            return os.path.join(self.pkgs_dir, pkg)
        return None

    def _primary_dir(self, entry, target_dirs=None, plugins_dir=None,
                     config_dir=None):
        """A3：本体该装到哪个目录 —— **看规则判的 target，不写死 plugins**。

        本体**不一定是 dll**。规则表会判：

        - `.dll`                                    → `plugins`
        - 跟着 readme 写着 `patches` 的 `.json`      → `patches`
        - 数据表 `.txt`（单文件包时也可能当本体）     → `data`

        ⚠️ 旧实现一律 `os.path.join(plugins_dir, lib_name)`，实测后果：
        `Disable Legacy Local Blood Censorship.json` 被放进 `plugins\\`，
        **内存补丁永远不会被加载** —— 而它自己的 readme 第一行就写着
        `patches`，官方 `patches\\readme.txt` 也写着
        「Patch files must use the `.json` extension」。

        返回目标目录；**该目标在本层没有配置时返回 `None`**（调用方如实报
        「未放置」，不偷偷改地方）。
        """
        td = dict(target_dirs or {})
        if plugins_dir:
            td.setdefault(TARGET_PLUGINS, plugins_dir)
        if config_dir:
            td.setdefault(TARGET_CONFIG, config_dir)
        return td.get((entry or {}).get("target") or TARGET_PLUGINS)

    # ---------- 与使用目录对齐 ----------

    @_serialized_on_index
    def sync_scope(self, plugins_dir, target_dirs=None):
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
            # ★ A3：本体不是 dll 时，它装在自己那个目标目录里，`plugins\`
            #   里压根没有 —— 只扫 plugins 的话，内存补丁类插件装好之后
            #   界面**永远显示未启用**（实测：`Disable Legacy Local Blood
            #   Censorship.json` 装进 patches\，库页仍显示没勾）。
            #   只补这一类（target ≠ plugins），dll 那套判定不动。
            if not e["installed"] and \
                    (e.get("target") or TARGET_PLUGINS) != TARGET_PLUGINS:
                d = self._primary_dir(e, target_dirs, plugins_dir)
                nm = e.get("lib_name") or ""
                if d and nm and os.path.isfile(os.path.join(d, nm)):
                    e["installed"] = {"enabled": nm}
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
                      move_extras=True, config_dir=None, target_dirs=None,
                      variant=None, pkg_dir=None):
        r"""把库里的某个插件在指定使用目录里设为启用 / 停用。

        `target_dirs` —— A1：各安装目标的真实目录，形如
        `{"plugins": ..., "config": ..., "patches": ..., "data": ...}`。
        不传就只有 `plugins`（外加 `config_dir`），其余目标会如实报
        「未放置」，**不会偷偷塞回 `plugins\`**。

        A2：启用时把「每个文件放到了哪」记进安装清单，停用时**照清单逐个
        回收**。旧实现按「文件名去掉后缀 == 插件 stem」来找要删的文件，
        而配置名常常跟插件名不同（`d2rl-gold-pet.dll` ↔ `gold-pet.toml`），
        于是永远对不上号 —— 这就是「停用后 config/ 里留一堆垃圾」的根因。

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
        if entry is not None and pkg_dir:
            # ★ 2026-10-15（Hub 融合 P3）：**同名不同版本**时，光凭 lib_name
            #   只能拿到第一条（`find_entry` 是「第一个命中就返回」）——
            #   于是「启用新版本」会操作到旧条目上（实测：更新完使用目录里
            #   还是旧版字节）。用 `pkg_dir` 消歧即可，与 `save_variant()`
            #   里「同名多版本按 pkg_dir 认领」的口径一致。
            #   不传 `pkg_dir` 时行为与以前**一字不差**（老调用方零影响）。
            for cand in idx.get("entries", []):
                if cand.get("lib_name") == lib_name and \
                        cand.get("pkg_dir") == pkg_dir:
                    entry = cand
                    break
        if entry is None:
            return {"ok": False, "error": "库里没有这个插件：%s" % lib_name,
                    "actions": []}
        stem = entry.get("stem") or os.path.splitext(lib_name)[0]
        src = self.lib_path(entry["lib_name"], entry)
        # ★ 2026-10-11（需求 3）：`variant` 让用户选择「用修改过的 dll」
        #   还是「用库里的默认版本」。不传就是默认原版（老行为不变）。
        used_variant = None
        if variant:
            vp = self.variant_path(entry, variant)
            if not (vp and os.path.isfile(vp)):
                return {"ok": False,
                        "error": "变体不存在或已被删除：%s" % variant,
                        "actions": []}
            src = vp
            used_variant = variant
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
                        # ★ 2026-11-22：停用态副本若是**热修版**（比库里新），
                        #   先备份到 backup/ 再清理 —— 不能无声丢弃用户的修复。
                        if fn.lower().endswith(PLUGIN_EXT):
                            _vd = _dll_file_version(p)
                            _vs = _dll_file_version(src)
                            if _vd and _vs and _ver_key_gt(_vd, _vs):
                                _safe = self._backup_file(p, backup_dir)
                                actions.append({
                                    "file": fn,
                                    "action": "disabled/ 里的版本 %s 比库里的 %s 新，"
                                              "已备份到 backup/%s（没有丢弃）"
                                              % (_vd, _vs, _safe or "?")})
                                continue
                        os.remove(p)
                    actions.append({"file": fn,
                                    "action": "已从 disabled/ 移除旧副本"})
                except OSError:
                    pass
            # ★★ 2026-10-21（用户反馈问题 2：「无法在加载时选择指定版本」）：
            #   同名插件的**多个版本只能有一个生效**。旧实现不做这件事 ——
            #   启用了新版本，旧版本的文件还留在使用目录里（两份 dll 同时被
            #   loader 加载，行为不可预期），而且状态上两条都是 enabled。
            #   这里先把它**显式停用**并如实报告，用户就知道「切版本」发生了什么。
            for _cand in list(idx.get("entries") or []):
                if _cand.get("pkg_dir") == entry.get("pkg_dir"):
                    continue
                if (_cand.get("stem") or "") != stem:
                    continue
                if ((_cand.get("installed") or {}).get("state")) != "enabled":
                    continue
                _r = self.set_installed(
                    _cand.get("lib_name"), False, plugins_dir,
                    move_extras=move_extras, config_dir=config_dir,
                    target_dirs=target_dirs, pkg_dir=_cand.get("pkg_dir"))
                actions.append({
                    "file": _cand.get("lib_name"),
                    "action": "已先停用同名的另一版本（%s，pkg=%s）"
                              % (_cand.get("version") or "版本未标注",
                                 _cand.get("pkg_dir") or "?")})
                actions.extend(_r.get("actions") or [])

            # ★ A3：本体**不一定进 plugins** —— 内存补丁去 patches\，
            #   数据表去 data\。写死 plugins 会让这类插件装上也不生效。
            prim_target = entry.get("target") or TARGET_PLUGINS
            # ★ 本体本身就是数据表时同样**不自动落盘**（理由同上：数据表是
            #   改表不是换表）。报清楚该放哪，让人手工放。
            if prim_target in MANUAL_TARGETS:
                _where = (target_dirs or {}).get(prim_target)
                return {"ok": False,
                        "error": "这个包的本体是 %s 类文件，不自动覆盖："
                                 "请人工核对后放到 %s"
                                 % (prim_target,
                                    _where or "（本层没找到 mpq 覆盖目录，给不出落点）"),
                        "actions": actions}
            prim_dir = self._primary_dir(entry, target_dirs, plugins_dir,
                                         config_dir)
            if not prim_dir:
                return {"ok": False,
                        "error": "本体的目标目录 %s 在本层没有配置，拒绝安装"
                                 "（装错目录等于没装）" % prim_target,
                        "actions": actions}
            try:
                os.makedirs(prim_dir, exist_ok=True)
            except OSError as ex:
                return {"ok": False,
                        "error": "目标目录 %s 建不了：%s" % (prim_target, ex),
                        "actions": actions}
            # ★★ 2026-10-21（用户反馈问题 1「文件被乱放」）：**同名 = 同一个插件**。
            #   旧实现分两种情况，都不对：
            #     · 已存在 → 「跳过」：切版本时磁盘上还是旧版字节（用户以为切了）；
            #     · 不存在 → `unique_path`：启用另一个版本会塞出 `xxx (2).dll`，
            #       loader 会**同时加载两份**，退订时也认不出来。
            #   现在：内容一致就跳过；不一致**先备份旧文件再覆盖**（可回滚）。
            dst = os.path.join(prim_dir, entry["lib_name"])
            _same = False
            if os.path.isfile(dst):
                try:
                    _same = sha256_of(dst) == sha256_of(src)
                except OSError:
                    _same = False
            # ★★ 2026-11-22（V8.2 用户反馈"插件被启动器回滚"）：启用是
            #   库 → 使用目录的 copy2（保留源 mtime），**盲目覆盖**会把
            #   用户/作者手动装到使用目录的热修版洗回库里的旧版 —— 实测
            #   bulk 1.25.2（修了空 page_rules 容错）被库里的 1.25.1 覆盖，
            #   修好 → 被还原 → 再坏。**版本感知**：使用目录的 FileVersion
            #   比库里新 → 保留不覆盖，并在 actions 里如实记录。
            if os.path.isfile(dst) and not _same:
                _v_dst = _dll_file_version(dst)
                _v_src = _dll_file_version(src)
                if _v_dst and _v_src and _ver_key_gt(_v_dst, _v_src):
                    actions.append({
                        "file": entry["lib_name"],
                        "action": "使用目录里的版本 %s 比库里的 %s 新，"
                                  "已保留不覆盖（防止把热修版回滚）"
                                  % (_v_dst, _v_src)})
                    # 跳过本体复制，但附属物/清单照常往下走
                    _skip_body = True
                else:
                    _skip_body = False
            else:
                _skip_body = False
            if _same:
                actions.append({"file": entry["lib_name"],
                                "action": "内容一致，已就位"})
            elif _skip_body:
                pass
            else:
                _bak = self._backup_file(dst, backup_dir) \
                    if os.path.isfile(dst) else None
                # 库本体是「原件」，启用是**复制**不是移动 ——
                # 移动会把库掏空，下次启用就没得复制了。
                shutil.copy2(src, dst)
                if _bak:
                    actions.append({
                        "file": entry["lib_name"],
                        "action": "已替换为库里的版本（原文件备份到 backup/%s）"
                                  % _bak})
                else:
                    actions.append({"file": entry["lib_name"],
                                    "action": "已复制到 %s\\" % prim_target})
            # 本体也要进清单，否则停用时只回收附属物、把本体漏掉。
            placed = [{"target": prim_target,
                       "name": os.path.basename(dst)}]
            # ★ B1：把库里那个**文件夹里的其余文件**按规则送到各自目标
            #   （mpq / 配置 / patches / txt 数据表）。
            a2, p2 = self._copy_pkg_extras(entry, plugins_dir, target_dirs)
            actions += a2
            placed += p2
            if move_extras:
                actions += self._move_extras(
                    stem, plugins_dir, disabled_dir, enable=True,
                    backup_dir=backup_dir)
            # 第 11 条：config/ 里没这份配置就从库里恢复一份出厂原始版。
            a = self._restore_factory_config(entry, config_dir)
            if a:
                actions.append(a)
                placed.append({"target": TARGET_CONFIG,
                               "name": a.get("file")})
            # A2：记账。停用就照这张清单回收，不再靠「名字对不对得上」猜。
            # ★ 2026-10-21：按 `pkg_dir` 记账 —— 同名多版本各有各的清单
            self._manifest_set(plugins_dir, entry, placed)
            if used_variant:
                actions.append({"file": entry["lib_name"],
                                "action": "用的是%s版本" % (
                                    "修改配置版" if used_variant == "modified"
                                    else used_variant)})
        else:
            # ★ 2026-10-11（需求 3「插件卸载与配置版」）：停用**之前**先把
            #   使用目录里那份 dll 存进库当变体 —— 它可能是用户改过的，
            #   停用后原文件就被回收了，不存就再也拿不回来。
            #   ⚠️ 只在本体确实存在于使用目录时才有东西可存；
            #   ⚠️ 存档失败**不阻断停用**（停用本身还有备份兜底），
            #   但要在 actions 里如实说出来，不能闷掉。
            saved_var = None
            try:
                _cur = os.path.join(plugins_dir, entry["lib_name"])
                if os.path.isfile(_cur):
                    saved_var = self.save_variant(
                        entry["lib_name"], _cur, entry=entry,
                        note="停用时保存（与库中原版%s）"
                             % ("一致" if _variant_same(self, entry, _cur)
                                else "不同 —— 这是改过的版本"))
            except Exception as e:      # noqa: BLE001 —— 存档失败不许挡住停用
                saved_var = {"error": str(e)}
            if saved_var:
                actions.append({
                    "file": entry["lib_name"],
                    "action": ("已把停用前的文件存进库：%s"
                               % saved_var.get("kind"))
                    if not isinstance(saved_var, dict) or "kind" in saved_var
                    else "保存变体失败：%s（不影响停用）"
                         % saved_var.get("error")})

            # A2：先照安装清单回收（能覆盖「配置名 ≠ 插件名」的情况）。
            td = dict(target_dirs or {})
            td.setdefault(TARGET_PLUGINS, plugins_dir)
            if config_dir:
                td.setdefault(TARGET_CONFIG, config_dir)
            man = self._manifest_load(plugins_dir)
            # ★ 2026-10-21：清单现在按 `pkg_dir` 记账（同名多版本不串），
            #   这里必须按同一口径取，否则**停用时找不到清单** → 只回收 plugins、
            #   把 patches\ 里的附属物留在原地（实测：A3 的补丁回收全红）。
            rec = man.get(entry_key(entry)) or man.get(lib_name)
            if rec:
                actions += self._reclaim_by_manifest(
                    rec.get("files") or [], td, backup_dir)
            if not os.path.isdir(plugins_dir):
                return {"ok": False,
                        "error": "使用目录不存在：%s" % plugins_dir,
                        "actions": []}
            # ★ B2：停用 = **删除**这个插件的所有文件（先备份到 backup/），
            #   不再是「改名成无后缀」或「移到 disabled/」。
            #   为什么必须删干净：改名/移动都会留下同名或无后缀的副本，
            #   界面就变成「同一个插件一开一关两条」（实测踩过）。
            # ★ 2026-10-21：把 target_dirs 一起传下去 —— 清单缺失时，
            #   `_remove_from_scope` 也要能扫到 patches/ 等其它目标目录。
            actions += self._remove_from_scope(entry, plugins_dir, backup_dir,
                                              target_dirs=td)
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
        # ⚠ 这里也必须按 `pkg_dir` 消歧：`find_entry()` 只按 lib_name 找，
        #   同名不同版本时会命中**第一条**——于是明明启用的是新版本，状态却记到
        #   旧条目上（P3 实测：使用目录已是新版，索引里却是旧版标着 enabled）。
        idx = self.load_index()
        entry = self.find_entry(idx, lib_name)
        if entry is not None and pkg_dir:
            for cand in idx.get("entries", []):
                if cand.get("lib_name") == lib_name and \
                        cand.get("pkg_dir") == pkg_dir:
                    entry = cand
                    break
        if entry is not None:
            entry["installed"] = {"state": "enabled" if want_enabled
                                  else "disabled"}
            self.save_index(idx)
        return {"ok": True, "actions": actions}

    # ---------- B2 的删除 / 整包复制辅助 ----------

    def find_by_sha(self, idx, sha256):
        """按内容哈希找**已有的**库条目（同一份字节不重复入库）。

        ★ 2026-10-21：实测库里 buff-panel 有两条 sha256 完全相同的记录
        （一条 hub 下载、一条「挪到插件库」收的）→ hub 溯源只挂在其中一条上，
        在线卡片状态随之飘。同一份字节只该有一条。
        """
        h = (sha256 or "").strip().lower()
        if not h:
            return None
        for e in idx.get("entries") or []:
            if (e.get("sha256") or "").strip().lower() == h:
                return e
        return None

    def merge_extras(self, entry, extras):
        """把新发现的附属物**并进**已有条目（同一份字节重复入库时用）。

        返回合并后的 extras 列表（新增的才算，已有的按 `name` 跳过）。
        """
        pkg = self.entry_dir(entry)
        if not pkg:
            return entry.get("extras") or []
        idx = self.load_index()
        real = self.find_entry(idx, entry.get("lib_name"), entry.get("pkg_dir")) \
            or entry
        have = {it.get("name") for it in (real.get("extras") or [])
                if isinstance(it, dict)}
        added = self._copy_extras_into_pkg(pkg, extras)
        changed = False
        for it in added:
            if it.get("name") and it["name"] not in have and not it.get("error"):
                real.setdefault("extras", []).append(it)
                have.add(it["name"])
                changed = True
        if changed:
            self.save_index(idx)
        return real.get("extras") or []

    def _copy_extras_into_pkg(self, pkg_dir, extras):
        """把附属物复制进 `pkg_dir`，返回登记用清单（不含"已经有"的）。"""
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
                    size_extra = sum(len(f) for _, _, f in os.walk(dst))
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
        return extra_manifest

    def collect_entry_files(self, entry, plugins_dir, target_dirs=None):
        """这个插件在**使用目录**里到底有哪些文件（按目标目录逐个列出）。

        返回 `[{"target","name","path","exists"}]`（去重）。

        三个来源取**并集**（★ 2026-10-21，用户反馈「没把相关文件全搬走」）：

          ① **安装清单**记的 —— 最权威：启用当时真把哪个文件放到哪个目录了；
          ② 条目自身：本体（`lib_name` + `target`）+ `extras`（含各自 `target`）；
          ③ 各目标目录里 **stem 同名** 的文件 —— 兜住老条目 / 清单丢失的情况。

        ⚠ `config` 目标**不参与 ③ 的同名扫描**，也不在回收范围内：配置是用户的
        调参成果，关闭/挪库都不该带走（用户 2026-10-07 拍板）。
        """
        td = dict(target_dirs or {})
        td.setdefault(TARGET_PLUGINS, plugins_dir)
        seen = {}

        def _add(tgt, name):
            if not tgt or not name:
                return
            k = (tgt, name)
            if k in seen:
                return
            d = td.get(tgt)
            p = os.path.join(d, name) if d else ""
            seen[k] = {"target": tgt, "name": name, "path": p,
                       "exists": bool(p and os.path.exists(p))}

        for it in (self.manifest_files(plugins_dir, entry) or []):
            if isinstance(it, dict):
                _add(it.get("target"), it.get("name"))
        if entry.get("lib_name"):
            _add(entry.get("target") or TARGET_PLUGINS, entry.get("lib_name"))
        for it in (entry.get("extras") or []):
            if not isinstance(it, dict):
                continue
            _t = it.get("target") or TARGET_PLUGINS
            # ★ 2026-10-21：`data` 这类**手工目标**工具从不自动落盘，
            #   所以也不能在「挪库/删除」时把它带走（实测：会删掉用户手工
            #   合并过的数据表 —— A3 的老断言当场变红）。
            if _t in MANUAL_TARGETS:
                continue
            _add(_t, it.get("name"))
        stem = entry.get("stem") or os.path.splitext(
            entry.get("lib_name") or "")[0]
        for tgt, d in td.items():
            # config（调参成果）与 MANUAL_TARGETS（数据表等「工具不自动落盘」的
            # 目标）都不参与同名扫描：工具没放过的东西，工具也不该认领/删除。
            if tgt == TARGET_CONFIG or tgt in MANUAL_TARGETS:
                continue
            for fn in self._all_scope_files(d, stem):
                _add(tgt, fn)
        return [v for v in seen.values() if v["name"]]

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

    # ---------- A2：安装清单 ----------

    def _manifest_path(self, plugins_dir):
        r"""安装清单的路径。

        ⚠️ **刻意放在库目录里，不放在使用目录里。** 放进
        `<范围>\d2rloader\` 会被本工具自己的「快照 / 版本档案」当成
        D2RLoader 文件一起打包还原，把档案弄脏（与翻译缓存不进
        `d2rloader\` 是同一个理由）。

        按使用目录的绝对路径取 sha1 前 16 位做文件名 —— 不同范围各有
        一份清单，互不串。
        """
        key = hashlib.sha1(
            os.path.normcase(os.path.abspath(plugins_dir or "")).encode("utf-8")
        ).hexdigest()[:16]
        return os.path.join(self.dir, MANIFEST_SUBDIR, key + ".json")

    def _manifest_load(self, plugins_dir):
        p = self._manifest_path(plugins_dir)
        if not os.path.isfile(p):
            return {}
        try:
            with open(p, "r", encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _manifest_save(self, plugins_dir, data):
        p = self._manifest_path(plugins_dir)
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, p)
            return True
        except OSError:
            return False

    def _manifest_set(self, plugins_dir, entry_or_key, files):
        """记下某个插件这次启用到底放了哪些文件到哪。

        `files` 形如 `[{"target": "config", "name": "gold-pet.toml"}]`。

        ★ 2026-10-21（用户反馈问题 1：状态记录不准）：**键改成 `entry_key`**
        （= `pkg_dir`）。旧实现用 `lib_name` 记账，而同名多版本的 `lib_name`
        完全一样 → 三个版本共用一条清单、互相覆盖 → 停用时照错的清单回收。
        """
        key = entry_key(entry_or_key)
        d = self._manifest_load(plugins_dir)
        rec = {"files": files, "at": int(time.time())}
        if isinstance(entry_or_key, dict):
            rec["lib_name"] = entry_or_key.get("lib_name") or ""
            rec["pkg_dir"] = entry_or_key.get("pkg_dir") or ""
            rec["version"] = entry_or_key.get("version") or ""
        d[key] = rec
        return self._manifest_save(plugins_dir, d)

    def _manifest_drop(self, plugins_dir, entry_or_key):
        """摘掉某个插件的清单记录（键或条目都行；同时兼容老的 `lib_name` 键）。"""
        key = entry_key(entry_or_key)
        names = {key}
        if isinstance(entry_or_key, dict):
            if entry_or_key.get("lib_name"):
                names.add(entry_or_key["lib_name"])
        else:
            names.add(str(entry_or_key))
        d = self._manifest_load(plugins_dir)
        hit = False
        for n in list(names):
            if n in d:
                d.pop(n, None)
                hit = True
        if hit:
            self._manifest_save(plugins_dir, d)
        return d

    def manifest_files(self, plugins_dir, entry):
        """这个条目在这个范围里**登记过**的文件（新键优先，兼容老 `lib_name` 键）。"""
        d = self._manifest_load(plugins_dir)
        for k in (entry_key(entry), (entry or {}).get("lib_name") or ""):
            rec = d.get(k) if k else None
            if isinstance(rec, dict) and isinstance(rec.get("files"), list):
                return rec["files"]
        return []

    def _manifest_drop_all(self, lib_name):
        """从**所有范围**的安装清单里摘掉某个插件（`remove()` 用）。

        库里都没这个插件了，清单里还留着它的记录的话，以后「停用」会照着
        一条指向已删除插件的清单去动使用目录 —— 一并清掉。
        返回清掉了几个范围。
        """
        d = os.path.join(self.dir, MANIFEST_SUBDIR)
        if not os.path.isdir(d):
            return 0
        n = 0
        for fn in os.listdir(d):
            if not fn.endswith(".json"):
                continue
            p = os.path.join(d, fn)
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue      # 读不动的清单不碰它，别把别的范围整份弄坏
            if not isinstance(data, dict) or lib_name not in data:
                continue
            data.pop(lib_name, None)
            try:
                tmp = p + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, p)
                n += 1
            except OSError:
                continue
        return n

    def _reclaim_by_manifest(self, files, target_dirs, backup_dir):
        r"""照安装清单把启用时放出去的文件逐个收回（A2）。

        ## 为什么必须有清单

        旧实现按 `os.path.splitext(名)[0] == stem` 找要删的文件。配置名
        常跟插件名不同（`d2rl-gold-pet.dll` ↔ `gold-pet.toml`），补丁
        `.json` 也一样 —— **永远对不上号，于是永远删不掉**，停用后使用
        目录里留一堆没人认领的文件。清单记的是「当时真放到哪了」，
        不靠名字猜。

        ## ⚠️ `config` 目标刻意**不**回收

        用户 2026-10-07 拍板（`需求确认稿-插件库.md` 9.7）：关闭插件时
        配置留在 `config\` 不动 —— 那是调参成果，「关闭」是"不加载"，
        不是"卸载并丢弃设置"。所以这里跳过 `config`；要连配置一起清，
        走删库（它会备份）。
        """
        actions = []
        for it in files or []:
            tgt = it.get("target")
            name = it.get("name")
            if not name:
                continue
            if tgt == TARGET_CONFIG:
                continue          # 见上：配置不回收
            dst_dir = (target_dirs or {}).get(tgt)
            if not dst_dir:
                actions.append({"file": name,
                                "action": "未回收：目标目录 %s 未配置" % tgt})
                continue
            p = os.path.join(dst_dir, name)
            if not os.path.exists(p):
                continue          # 已被别处清掉，不用报
            is_dir = os.path.isdir(p)
            bk = self._backup_file(p, backup_dir, is_dir=is_dir)
            try:
                if is_dir:
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            except OSError as ex:
                actions.append({"file": name, "action": "回收失败：%s" % ex})
                continue
            actions.append({"file": name,
                            "action": "已从 %s\\ 收回%s"
                                      % (tgt, "（备份到 backup/%s）" % bk
                                         if bk else "")})
        return actions

    def _remove_from_scope(self, entry, plugins_dir, backup_dir,
                           target_dirs=None, drop_manifest=True):
        """把这个插件的**所有**文件从使用目录移走（先备份）。

        ★ 2026-10-21（用户反馈问题 1）：旧实现只按 stem 扫 plugins 目录 **顶层** ——
        于是「挪到插件库」会漏掉：放在 `patches/` · `data/` 的附属物、
        名字与 stem 不同的文件、以及清单里登记过但已被改名的副本。
        现在统一走 `collect_entry_files()`（清单 + 条目 + 各目标目录同名），
        只排除 `config`（配置是用户的调参成果，不搬）。

        返回 actions 列表（逐个文件一条，供界面如实显示）。
        """
        td = dict(target_dirs or {})
        td.setdefault(TARGET_PLUGINS, plugins_dir)
        actions = []
        for it in self.collect_entry_files(entry, plugins_dir, td):
            if it.get("target") == TARGET_CONFIG or it.get("target") in MANUAL_TARGETS:
                continue
            p = it.get("path")
            if not p or not os.path.exists(p):
                continue
            is_dir = os.path.isdir(p)
            bk = self._backup_file(p, backup_dir, is_dir=is_dir)
            try:
                if is_dir:
                    shutil.rmtree(p)
                else:
                    os.remove(p)
            except OSError as ex:
                actions.append({"file": it["name"],
                                "action": "删除失败：%s" % ex})
                continue
            actions.append({
                "file": it["name"],
                "action": "已移走（%s）%s"
                          % (it.get("target") or TARGET_PLUGINS,
                             "（备份到 backup/%s）" % bk if bk else "")})
        if drop_manifest:
            self._manifest_drop(plugins_dir, entry)
        return actions

    def _copy_pkg_extras(self, entry, plugins_dir, target_dirs=None):
        r"""把库里那个**插件文件夹里的其余文件**按规则送到各自的目标目录。

        dll 由 `set_installed` 主流程复制（它要单独报告"已复制/已存在"），
        这里负责其余的：mpq（文件或目录）、配置、patches、txt 数据表。

        ## ⚠️ 2026-10-09 修掉的真实缺陷（A1）

        旧实现 `target_root = {"plugins": plugins_dir}` 只认一个目标，
        `config` / `patches` / `data` 全部静默退回 `plugins\`。后果不是
        「放错位置」这么轻：

        - 配置文件进 `plugins\` → D2RLoader 按 `config\<plugin-id>.toml`
          找配置，**永远找不到**（实测真实库 21 条条目踩这条）
        - patches 的 `.json` 进 `plugins\` → D2RLoader 只读
          `d2rloader\patches\`，**补丁根本不会加载**
        - 界面还打印「附属物已复制到 config」——**提示在说谎**

        现在：目标目录查不到就**如实报「未放置」**，绝不偷偷塞回 `plugins\`。

        ## `_doc`（README/说明）不安装

        它是给人看的。旧实现会把它复制进 `plugins\`，等于往插件目录里
        丢垃圾（实测真实库 2 条条目踩这条）。

        返回 `(actions, placed)`；`placed` 供安装清单记账（A2）。
        """
        actions = []
        placed = []
        pkg = self.entry_dir(entry)
        if not pkg or not os.path.isdir(pkg):
            return actions, placed
        dll_name = entry.get("lib_name")
        td = dict(target_dirs or {})
        td.setdefault(TARGET_PLUGINS, plugins_dir)

        for it in (entry.get("extras") or []):
            name = it.get("name")
            if not name or name == dll_name:
                continue
            src = os.path.join(pkg, name)
            if not os.path.exists(src):
                continue
            tgt_name = it.get("target") or TARGET_PLUGINS

            # 文档类：不安装。
            if tgt_name == TARGET_DOC:
                continue

            # ★ 2026-10-09 用户拍板：`data` 目标**不自动落盘**，只报「未放置」
            #   并把该放哪写清楚，交给人工处理。理由见 plugin_manager 的
            #   `MANUAL_TARGETS`（数据表是改表不是换表，盲覆盖会冲掉模组数据）。
            if tgt_name in MANUAL_TARGETS:
                where = td.get(tgt_name)
                actions.append({
                    "file": name,
                    "action": "未放置：%s 类文件不自动覆盖，需人工处理%s"
                              % (tgt_name,
                                 "，请自行放到 %s" % where if where
                                 else "（本层没找到 mpq 覆盖目录，给不出落点）")})
                continue

            dst_dir = td.get(tgt_name)
            if not dst_dir:
                actions.append({
                    "file": name,
                    "action": "未放置：目标目录 %s 未配置" % tgt_name})
                continue
            try:
                os.makedirs(dst_dir, exist_ok=True)
            except OSError as ex:
                actions.append({"file": name,
                                "action": "目标目录 %s 建不了：%s"
                                          % (tgt_name, ex)})
                continue
            dst = os.path.join(dst_dir, name)
            try:
                if os.path.isdir(src):
                    if os.path.isdir(dst):
                        actions.append({"file": name,
                                        "action": "已在 %s，跳过" % tgt_name})
                        placed.append({"target": tgt_name, "name": name})
                        continue
                    shutil.copytree(src, dst)
                else:
                    if os.path.isfile(dst):
                        actions.append({"file": name,
                                        "action": "已在 %s，跳过" % tgt_name})
                        placed.append({"target": tgt_name, "name": name})
                        continue
                    shutil.copy2(src, dst)
            except OSError as ex:
                actions.append({"file": name, "action": "复制失败：%s" % ex})
                continue
            actions.append({"file": name,
                            "action": "已复制到 %s\\" % tgt_name})
            placed.append({"target": tgt_name, "name": name})
        return actions, placed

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

    def list_entries(self, plugins_dir=None, target_dirs=None):
        """列出全部条目，并按需对齐某个使用目录的现状。

        `target_dirs` —— A3：补丁 / 数据表类插件不在 `plugins\\` 里，
        不传就扫不到它们，界面会显示「装了但没启用」。
        """
        if plugins_dir:
            idx = self.sync_scope(plugins_dir, target_dirs=target_dirs)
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

        指定 `to_backup_dir` 时先**整包**备份再删，让它可恢复。

        ## ⚠️ 2026-10-09 修掉的真实缺陷（用户报的现象）
        旧实现只删 `lib_path()` 指到的那**一个 dll 文件**，`pkgs/<stem>/`
        整个文件夹原地留着 —— 界面上删掉了，磁盘上还剩一个文件夹
        （多数时候是空的，里头的 mpq / README / 出厂配置全成孤儿）。
        现在整包目录一起删；备份也是整包备份，不是只备份一个 dll。

        ## A2 配套：顺手清安装清单
        库条目没了，清单里的记录只会让以后的「停用」去动一个已经不存在的
        插件，所以从**所有范围**的清单里一起摘掉。
        """
        idx = self.load_index()
        entry = self.find_entry(idx, lib_name)
        if entry is None:
            return {"ok": False, "error": "库里没有这个插件：%s" % lib_name}

        pkg = self.entry_dir(entry)          # 新结构：整包目录（可能为 None）
        p = self.lib_path(entry["lib_name"], entry)

        backed = None
        if to_backup_dir:
            os.makedirs(to_backup_dir, exist_ok=True)
            if pkg and os.path.isdir(pkg):
                # 整包备份：连 mpq / README / 出厂配置一起留退路
                dest = unique_path(to_backup_dir, os.path.basename(pkg))
                shutil.copytree(pkg, dest)
                backed = dest
            elif os.path.isfile(p):
                backed = os.path.join(to_backup_dir, entry["lib_name"])
                shutil.copy2(p, backed)

        removed_pkg = False
        if pkg and os.path.isdir(pkg):
            shutil.rmtree(pkg)
            removed_pkg = True
        elif os.path.isfile(p):
            os.remove(p)
        # 旧结构（没有 pkg_dir，配置跟本体一起躺在库根）才需要单独删配置；
        # 新结构下配置就在包目录里，上一步已经跟着走了。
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
        dropped = self._manifest_drop_all(entry["lib_name"])
        return {"ok": True, "removed": entry["lib_name"], "backup": backed,
                "pkg_removed": removed_pkg, "manifest_scopes": dropped}


def _dll_file_version(path):
    """读 DLL 的 FileVersion → `"1.25.1"`；读不到返回 None（纯标准库 ctypes）。"""
    try:
        import ctypes
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        val = ctypes.c_void_p()
        ln = ctypes.c_uint()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(val), ctypes.byref(ln)):
            return None
        dw = ctypes.cast(val, ctypes.POINTER(ctypes.c_uint32 * 13)).contents
        ms, ls = int(dw[2]), int(dw[3])
        return "%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16)
    except Exception:                    # noqa: BLE001
        return None


def _ver_key(v):
    """"1.25.1" → (1, 25, 1)；解析失败 → None。"""
    try:
        return tuple(int(x) for x in str(v).split("."))
    except (ValueError, TypeError):
        return None


def _ver_key_gt(a, b):
    ka, kb = _ver_key(a), _ver_key(b)
    return bool(ka and kb and ka > kb)
