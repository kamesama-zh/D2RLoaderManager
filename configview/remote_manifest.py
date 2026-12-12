# -*- coding: utf-8 -*-
"""改版清单（formatVersion 2）：官方基线 + 改版增量 + 禁用表。

## 这一层为什么必须存在

官方清单（`formatVersion: 1`）只回答「官方原版该长什么样」。改版在其之上做了三件事：
新增全局插件、加载部分从 mod 插件、把 5 个专属插件去掉 `.dll` 扩展名来关闭。
这三类改动官方清单都不认识，所以必须自己产出一份「改版后应该长什么样」的权威清单。
它是 T2（打包）、T5（对齐）、T6（下载）三处的共同输入。

## 三条不变式（单测逐条钉住）

1. **path 相对游戏根、用 `/`、不含 `..` 与盘符** —— 与官方清单同构，
   这样 pack 里的 zip 条目可以按 path 直接落地，不需要再换算前缀。
2. **比较键用 `casefold()`** —— Windows 大小写不敏感。官方写 `D2RCore.dll`，
   磁盘扫描可能得到 `D2RCore.DLL`；不归一会把同一个文件判成「删一条 + 加一条」，
   清单体积翻倍且对齐时反复覆盖。
3. **输出路径保留原始大小写** —— 既有文件用官方写法，新增文件用磁盘写法。
   解压时 zip 条目要与 path 逐字节对应，全部转小写会让 `modinfo.json` 这类
   被游戏按名读取的文件在 Linux/macOS 侧找不到。

## 职责边界

本模块只回答「清单应该有什么」，不回答「磁盘多了什么」。
后者属于对齐计划（`remote_plan`）：D4 决策里的「疑似多余组」由它现算，
本模块的 `deleted` 只承载发布方显式声明的删除项（弹窗里默认勾的那一组）。
"""

import hashlib
import json
import os
import re
import tempfile
import unicodedata

#: 本模块产出的清单格式版本。官方是 1，改版从 2 起（多出 deleted / disabled / stats）
MANIFEST_FORMAT = 2

#: 官方清单里被声明过的根级文件。这几个不属于任何 mod 目录，但必须随包更新
ROOT_FILES = (
    "D2RCore.dll",
    "D2RLoader.exe",
    "d2rloader.mpq",
)

#: 全局插件目录（D 决策：改动优先放全局层，官方清单这里 0 条，不受其管辖）
GLOBAL_PLUGIN_ROOT = "d2rloader/plugins"

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _utc_now():
    """UTC 时间戳（秒级、带 Z）。只用于审计，不参与任何判定。"""
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

#: 历史备份/手工副本的后缀。这些**不进清单**，在对齐计划里作为「疑似多余」候选
_RESIDUE_SUFFIXES = (".bak", ".tmp", ".orig", ".old", ".copy", ".sprite_old")
#: 文件名里出现这些片段即视为副本（本机实测形态：`xxx - 副本`、`xxx - 副本 (2)`）
_RESIDUE_MARKERS = (" - 副本", "- 副本", "副本)")
#: 带数字的备份（本机实测形态：`sizes.json.bak165`，`isalpha` 后缀判据抓不到）
_RESIDUE_BAK_NUM = re.compile(r"\.bak\d+$")

#: 运行时产物目录：父段 `d2rloader` 下的 `logs`。
#: 插件日志写 `d2rloader/logs/<plugin-id>.log`（PluginSDK 规范），
#: 改版目录里实测 `mods/<mod>/d2rloader/logs/` 有 121 个日志、75.7 MB，
#: 其中单个 `*.hits.log` 就 75.5 MB。把日志写进清单的后果是：
#: 玩家每跑一次游戏日志就变 → 每次对齐都判 hash 不一致 → 反复重写同一批文件。
_RUNTIME_DIRS = ("logs",)
_RUNTIME_PARENT = "d2rloader"

#: Unity HTTP 缓存元数据（`*.meta`）：内容是 ETag + Last-Modified 日期，
#: 由 UnityWebRequest 的缓存机制在插件拉远端资源时**自动重写**。
#: 2026-12-12 真机实测：esr-wiki-overlay 的 46 个 `.meta` 里 15 个在玩家进游戏
#: 后被 Unity 重写（远端 ETag 变了），主体文件 840 个全部原样。
#: 收进清单的后果与日志相同：对齐重写 → 下次进游戏 Unity 又重写 → 永远打架。
#: 与日志的区别：`.meta` 在插件目录**到处都是**（挨着它缓存的那个资源文件），
#: 不集中在某个子目录，所以按**后缀**判，而不是按目录判。
#: 首次安装仍要有这些文件（进游戏前 Unity 得有个初始 ETag 才不会整批重下）——
#: 所以它们照常**打包**，只是对齐时**不校验、不重写**（见 is_runtime_output）。
_RUNTIME_SUFFIXES = (".meta",)

#: 玩家可编辑的配置目录（相对 mod 目录或游戏根）。这些文件**随包发**（首次安装要有默认值），
#: 但对齐时**不覆盖已存在的文件** —— 否则玩家调过的参数每次对齐都被重置。
_CONFIG_SUBDIR = "d2rloader/config"

#: 同一个目录，带末尾斜杠 —— 用于前缀匹配（`is_global_config_non_toml`）。
#: 2026-12-13：该目录已加入 `managed_roots()`，但只收 `.toml`。
GLOBAL_CONFIG_ROOT = _CONFIG_SUBDIR + "/"


class ManifestError(RuntimeError):
    """清单层错误。带中文原因，调用方可直接展示。"""


class ManifestPathError(ManifestError):
    """清单路径不合法（绝对路径 / 含 `..` / 含盘符 / 空段）。"""


# --------------------------------------------------------------------------
# 路径归一与校验
# --------------------------------------------------------------------------

def norm_key(rel_path):
    """比较键：斜杠统一、去首尾斜杠、Unicode NFC、`casefold()`。

    为什么不是 `lower()`：`casefold()` 对德语 ß、希腊字母等也做等价折叠，
    Windows 的文件名比较走的是等价折叠语义，`lower()` 在边缘字符上会漏。
    """
    p = rel_path.replace("\\", "/").strip("/")
    return unicodedata.normalize("NFC", p).casefold()


def validate_rel(rel_path):
    """校验并返回规整后的相对路径（`/` 分隔）。不合法则抛 `ManifestPathError`。"""
    if not rel_path or not str(rel_path).strip():
        raise ManifestPathError("空路径")
    p = str(rel_path).replace("\\", "/").strip()
    if _DRIVE_RE.match(p):
        raise ManifestPathError("含盘符，不是相对游戏根的路径：%s" % rel_path)
    if p.startswith("/"):
        raise ManifestPathError("是绝对路径：%s" % rel_path)
    p = p.strip("/")
    parts = p.split("/")
    if any(x in ("", ".", "..") for x in parts):
        raise ManifestPathError("含空段或上跳段：%s" % rel_path)
    if "\x00" in p:
        raise ManifestPathError("含 NUL 字符：%r" % rel_path)
    return p


def is_residue(rel_path):
    """是否历史备份/手工副本。

    两个判据分别锚在不同层级：
    - **后缀**只看最后一段（文件名）：`a.dll.bak` 是文件级残留；
    - **副本标记**看每一段：`plugins - 副本/a.dll` 整个目录都是拷贝，
      必须整枝跳过，否则会把一整份重复文件算成「新增」。
    """
    parts = [p for p in rel_path.replace("\\", "/").strip("/").split("/") if p]
    if not parts:
        return False
    name = parts[-1].casefold()
    if name.startswith("~$"):
        return True
    if _RESIDUE_BAK_NUM.search(name):
        return True
    for suf in _RESIDUE_SUFFIXES:
        if name.endswith(suf):
            return True
    if ".bak-" in name:
        return True
    for seg in parts:
        low = seg.casefold()
        for marker in _RESIDUE_MARKERS:
            if marker.casefold() in low:
                return True
    return False


def is_runtime_log(rel_path):
    """是否插件/游戏运行时**日志**（`d2rloader` 下的 `logs` 段）。

    与 `is_runtime_output` 的区别：runtime_output 还包括 `*.meta`
    （Unity HTTP 缓存元数据），而**只有日志**该进「可选清理」候选 ——
    日志越积越大、删了无所谓；`.meta` 删了下次进游戏整批重下，
    是插件正常工作的一部分，不该被当成垃圾列出来。
    """
    parts = [p for p in rel_path.replace("\\", "/").strip("/").split("/") if p]
    for i in range(1, len(parts)):
        if parts[i].casefold() in _RUNTIME_DIRS \
                and parts[i - 1].casefold() == _RUNTIME_PARENT:
            return True
    return False


def is_runtime_output(rel_path):
    """是否游戏/插件运行时写出来的东西（日志 / Unity HTTP 缓存元数据）。

    两个判据锚点：
    - 日志锚在「`d2rloader` 下的 `logs` 段」而不是「名字里有 logs」：
      改版目录里确实存在需要随包发的东西落在别的目录，
      只按名字匹配会把正常文件误排除。
    - `*.meta` 按**后缀**判：Unity 的 WebRequest 缓存元数据挨着它缓存的
      资源文件放（`locale-zhCN-web-armors.htm` 旁边是
      `locale-zhCN-web-armors.htm.meta`），不集中在某个子目录。
      Unity 在远端 ETag 变化时自动重写它 —— 收进对齐就是永远打架
      （2026-12-12 真机实测 15 个被重写、840 个主体文件原样）。
    """
    parts = [p for p in rel_path.replace("\\", "/").strip("/").split("/") if p]
    if not parts:
        return False
    name = parts[-1].casefold()
    for suf in _RUNTIME_SUFFIXES:
        if name.endswith(suf):
            return True
    # 从下标 1 起：既命中目录本身 `…/d2rloader/logs`，也命中其下所有文件
    for i in range(1, len(parts)):
        if parts[i].casefold() in _RUNTIME_DIRS \
                and parts[i - 1].casefold() == _RUNTIME_PARENT:
            return True
    return False


def is_global_config_non_toml(rel_path):
    """`d2rloader/config/` 下**非 .toml** 的文件一律不进清单。

    为什么按扩展名卡死而不是逐个列黑名单：这个目录是插件们共用的"杂物间"，
    新插件随时会往里扔新的状态文件。实测同目录下就有：
    `debugsettings.json`、`imgui.ini`、`cabbycodes.imgui.ini`、
    `cheatsettings.json`、`d2rl-auto-organize.json`（运行时账本）、
    `d2rl-auto-organize.state.txt`、`buff-list-text.learned.txt`（已学词条）。
    它们全都会在游戏运行后被改写 —— 收进清单等于让对齐每次都判定"不一致"。
    反过来，`.toml` 是配置文件的唯一形态（18 个插件全部如此），白名单安全。
    """
    key = norm_key(rel_path)
    if not key.startswith(GLOBAL_CONFIG_ROOT):
        return False
    if key == norm_key("d2rloader/config/d2rloader.toml"):
        # 根配置也是 .toml，本来就该收 —— 这个分支只为写明"它不是例外"
        return False
    return not key.endswith(".toml")


def is_excluded(rel_path):
    """**不进清单**的路径：历史备份/副本 + 运行时日志 + 全局配置里的非 toml。

    与 `deleted` 的区别：`deleted` 是「官方有、改版故意不要」的声明，
    这里是「从来就不该被当受管文件」的排除。两者都必须排除，
    但只有前者要出现在「声明删除」候选里。
    """
    return (is_residue(rel_path) or is_runtime_output(rel_path)
            or is_global_config_non_toml(rel_path))


def config_if_missing(paths, mod_name):
    """玩家可编辑、但对齐时不覆盖的配置路径。

    发布包里带上默认配置（首次安装才有正确初值），但玩家改过的值不能被对齐冲掉。
    根级 `d2rloader/config/d2rloader.toml` **不在此列**：它承载 `default_mod`，
    必须由 `ensure` 保证，否则玩家旧配置指向别的 mod 时改版根本不会加载。
    """
    root_key = norm_key("d2rloader/config/d2rloader.toml")
    out = []
    for p in paths:
        key = norm_key(p)
        if key == root_key:
            continue
        if not key.endswith(".toml"):
            continue
        if _CONFIG_SUBDIR in key:
            out.append(p)
    out.sort(key=lambda x: x.casefold())
    return out


def ensure_keys(mod_name):
    """必须保证的配置键（不是整文件覆盖，只校准这几个键）。

    `default_mod` 决定加载哪个 mod：玩家旧配置指向别的 mod 时，
    即使文件齐了游戏也不会进改版，所以这一项不能走「文件存在就不动」。
    """
    return [{
        "path": "d2rloader/config/d2rloader.toml",
        "table": "d2rloader",
        "key": "default_mod",
        "value": mod_name,
    }]


# --------------------------------------------------------------------------
# 官方清单读取
# --------------------------------------------------------------------------

def load_official(path):
    """读官方清单，返回统一结构。

    兼容 `formatVersion: 1`（官方当前形态）与本模块产出的 2：
    两者 `files` 条目同构（`path` / `size` / `sha256`），2 只是多了几个顶层键。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except OSError as e:
        raise ManifestError("读不到清单：%s（%s）" % (path, e))
    except ValueError as e:
        raise ManifestError("清单不是合法 JSON：%s（%s）" % (path, e))
    return parse_official(doc)


def parse_official(doc):
    """把清单文档解析成 `{key: {path,size,sha256}}` + 元信息。纯函数，便于单测。"""
    if not isinstance(doc, dict):
        raise ManifestError("清单顶层不是对象")
    files = doc.get("files")
    if not isinstance(files, list):
        raise ManifestError("清单缺少 files 数组")

    out = {}
    for i, item in enumerate(files):
        if not isinstance(item, dict) or "path" not in item:
            raise ManifestError("files[%d] 缺少 path" % i)
        rel = validate_rel(item["path"])
        key = norm_key(rel)
        if key in out:
            raise ManifestError("清单里出现重复路径（按大小写不敏感比较）：%s" % rel)
        size = item.get("size")
        if not isinstance(size, int) or size < 0:
            raise ManifestError("files[%d] 的 size 非法：%r" % (i, size))
        out[key] = {
            "path": rel,
            "size": size,
            "sha256": (item.get("sha256") or "").lower(),
            "pack": item.get("pack") or "",
        }
    return {
        "formatVersion": doc.get("formatVersion", 1),
        "esrVersion": doc.get("esrVersion") or "",
        "createdUtc": doc.get("createdUtc") or "",
        "files": out,
        "configs": doc.get("configs") or [],
        "launcher": doc.get("launcher") or {},
        "notes": doc.get("notes") or [],
    }


# --------------------------------------------------------------------------
# 磁盘扫描（受管子树白名单）
# --------------------------------------------------------------------------

def managed_roots(mod_name, extra_roots=()):
    """本次清单覆盖的子树。

    **不能扫整个游戏目录**：那里有启动器自己的数据目录（`D2RLoader管理器/`，
    本机实测 2.6 GB 含 backups/versions）、`d2rloaderOD/`、`bnet_emu.ini` 等，
    全都会落进「新增」，后续对齐会把这些当受管文件反复校验甚至删除。
    """
    roots = list(ROOT_FILES)
    roots.append(GLOBAL_PLUGIN_ROOT)
    # ★ 2026-12-13：全局插件配置也要受管。
    #   之前只列了 `d2rloader/plugins`（插件本体走全局层），却没列
    #   `d2rloader/config` —— 于是磁盘上 30+ 个插件 toml（ruffneckk-mapsense、
    #   chain-hook、stash-page-grid…）一条都没进清单：玩家缺这些配置时
    #   「补齐官方文件」不会补，这些配置的改动也发不下去。
    #   该子树只收 `.toml`（见 `is_global_config_non_toml`）：同目录下的
    #   `imgui.ini`、`debugsettings.json`、`*.learned.txt` 都是运行期会变的，
    #   收进来会让每次对齐都判 hash 不符、反复重写。
    roots.append(GLOBAL_CONFIG_ROOT.rstrip("/"))
    roots.append("mods/%s" % mod_name)
    for r in extra_roots:
        roots.append(validate_rel(r))
    # 去重保序
    seen = set()
    uniq = []
    for r in roots:
        k = norm_key(r)
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    return tuple(uniq)


def _sha256(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def _rel_of(game_dir, abs_path):
    rel = os.path.relpath(abs_path, game_dir)
    return rel.replace(os.sep, "/")


def scan_roots(game_dir, roots, with_hash=True, on_progress=None,
               include_runtime=False):
    """按白名单扫磁盘，返回 `{key: {path,size,sha256}}`。

    - 残留文件（`*.bak`、`- 副本`）**不入清单**，交给对齐计划当「疑似多余」；
    - 读不到的文件（被占用 / 权限）跳过并在结果的 `errors` 里记录，
      不静默当作不存在（那会让清单少一条，对齐时被判「缺失」反复重下）。

    `include_runtime=True`（T14 强制恢复专用）：把运行时产物（日志 / `*.meta`）
    也扫进来。普通对齐**不许**开 —— 运行时产物必然被重写，收进来就是永远
    打架；但恢复原状恰恰要管它们（改坏的 `.meta` 要回清单值）。日志目录
    （`logs/`）**即使开了也整枝跳过**：那不是"被改坏的原件"，是每次运行
    必然产生的输出，恢复它没有任何意义还白算几千个 hash。
    """
    game_dir = os.path.abspath(game_dir)
    if not os.path.isdir(game_dir):
        raise ManifestError("游戏目录不存在：%s" % game_dir)

    out = {}
    errors = []
    scanned = 0

    def _want(rel):
        if is_residue(rel):
            return False                  # 备份/副本任何模式都不要
        if is_runtime_output(rel):
            # 开了 include_runtime 也只收非日志的运行时产物（即 `*.meta`）；
            # 日志（logs/）恢复它没有意义
            return include_runtime and not is_runtime_log(rel)
        return True

    def _add(abs_path, rel_hint):
        nonlocal scanned
        rel = _rel_of(game_dir, abs_path)
        try:
            st = os.stat(abs_path)
        except OSError as e:
            errors.append((rel, "stat 失败：%s" % e))
            return
        item = {"path": rel, "size": st.st_size, "sha256": ""}
        if with_hash:
            digest = _sha256(abs_path)
            if digest is None:
                errors.append((rel, "读取失败（被占用或权限不足）"))
                return
            item["sha256"] = digest
        key = norm_key(rel)
        if key in out:
            # 同一文件被两个 root 覆盖（如根级文件同时落在某个子树里），保留先到的那条
            errors.append((rel, "被多个扫描根重复命中，已按首次结果保留"))
            return
        out[key] = item
        scanned += 1
        if on_progress and scanned % 200 == 0:
            on_progress(scanned, rel)
        return

    for rel_root in roots:
        rel_root = validate_rel(rel_root)
        ap_root = os.path.join(game_dir, rel_root.replace("/", os.sep))
        if os.path.isfile(ap_root):
            if _want(rel_root):
                _add(ap_root, rel_root)
            continue
        if not os.path.isdir(ap_root):
            errors.append((rel_root, "扫描根不存在"))
            continue
        for dirpath, dirnames, filenames in os.walk(ap_root):
            # 残留目录整枝跳过；日志目录在 include_runtime 下也整枝跳过
            # （那不是"被改坏的原件"，是每次运行必然产生的输出）
            dirnames[:] = sorted(
                d for d in dirnames
                if not is_residue(_rel_of(game_dir, os.path.join(dirpath, d)) + "/")
                and not (is_runtime_log(
                    _rel_of(game_dir, os.path.join(dirpath, d)) + "/")))
            for fn in sorted(filenames):
                rel_file = _rel_of(game_dir, os.path.join(dirpath, fn))
                if not _want(rel_file):
                    continue
                _add(os.path.join(dirpath, fn), rel_file)

    return {"files": out, "errors": errors, "scanned": scanned}


# --------------------------------------------------------------------------
# 差集与禁用表
# --------------------------------------------------------------------------

def diff(base_map, disk_map, hash_aware=True):
    """四类差集。返回 `{same, changed, added, removed}`，每项都是 `{key: info}`。

    `changed` 的值是 `(基线条目, 磁盘条目)`，因为两边 size/sha256 都要留给报告用。
    `same` 的值是**磁盘条目**：清单描述的是「改版终态」，必须以磁盘实测值为准。
    若这里返回基线值，`--no-hash` 预演产出的清单会带着官方的 sha256，
    看起来完整、实际未校验，下载端据此判「已是最新」，玩家永远等不到更新。

    `hash_aware=False` 时只比 size（预演用），此时 same 桶里的 sha256 为空，
    `build_manifest` 的完整性校验会拦住这份清单，避免误发。
    """
    same, changed, added, removed = {}, {}, {}, {}
    for key, b in base_map.items():
        d = disk_map.get(key)
        if d is None:
            removed[key] = b
        elif d["size"] != b["size"]:
            changed[key] = (b, d)
        elif hash_aware and b["sha256"] and d["sha256"] and d["sha256"] != b["sha256"]:
            changed[key] = (b, d)
        else:
            same[key] = d
    for key, d in disk_map.items():
        if key not in base_map:
            added[key] = d
    return {"same": same, "changed": changed, "added": added, "removed": removed}


def detect_disabled(base_map, disk_map):
    """自动识别处于**禁用态**的插件。

    判据：官方清单声明了 `x.dll`，而磁盘上存在同名去扩展名文件 `x`。
    这正是本项目关闭插件的手法（`plugin_manager.toggle()` 重命名去掉 `.dll`），
    所以不需要维护一份手工清单 —— 手工清单一旦漏项，对齐时会把插件补回启用态。

    只认「改名」这一种形态。「文件被彻底删掉」不在此列：那与「玩家误删」无法区分，
    必须由发布方在 `deleted` 里显式声明（见 `classify_removed`）。

    返回 `[{path, dll, bothPresent}]`。
    """
    out = []
    for key, b in base_map.items():
        if not key.endswith(".dll"):
            continue
        stripped_key = key[:-4]
        d = disk_map.get(stripped_key)
        if d is None:
            continue
        out.append({
            "path": d["path"],
            "dll": b["path"],
            # 双份：磁盘上同时存在 `x` 与 `x.dll`。此时哪个生效由加载器决定，
            # 清单必须记下来，对齐时才能判断该删哪一份。
            "bothPresent": norm_key(b["path"]) in disk_map,
            "mode": "renamed",
        })
    out.sort(key=lambda x: x["path"].casefold())
    return out


def classify_removed(removed, disabled, declared_deleted):
    """把「官方声明了但磁盘上没有」的条目分成三类，决定后续怎么处理。

    - `renamed`：已被改名为禁用态文件 → 在 `disabled` 里，正常
    - `declared`：发布方显式声明删除 → 不补回，对齐时当作「不该有」
    - `unexpected`：既没改名也没声明 → **必须人工看一眼**。
      这类若直接写进 `deleted`，等于把「误删」当「故意删」永久固化；
      若不写，对齐时会被判缺失并重新下载（4.5 GB 目录里重下几 MB 不算大事，
      但玩家会看到「每次对齐都下载同一批文件」）。
    """
    disabled_keys = {norm_key(d["dll"]) for d in (disabled or [])}
    declared_keys = {norm_key(validate_rel(x["path"])) for x in (declared_deleted or [])}

    renamed, declared, unexpected = {}, {}, {}
    for key, b in removed.items():
        if key in disabled_keys:
            renamed[key] = b
        elif key in declared_keys:
            declared[key] = b
        else:
            unexpected[key] = b
    return {"renamed": renamed, "declared": declared, "unexpected": unexpected}


def suggest_deleted(removed, disabled, reason_default=""):
    """生成「声明删除」建议稿：把改名禁用之外的缺失项列出来，供人工审阅后定稿。

    不直接写进清单：这一步是发布方决定「哪些官方文件改版不需要」，
    误把一次性损坏当成有意删除，会永久掩盖安装问题。
    """
    cls = classify_removed(removed, disabled, [])
    out = []
    for key in sorted(cls["unexpected"]):
        b = cls["unexpected"][key]
        out.append({"path": b["path"], "reason": reason_default})
    return out


# --------------------------------------------------------------------------
# 组装清单
# --------------------------------------------------------------------------

def build_manifest(official, diff_result, *, mod_name, patch_version,
                   disabled=None, deleted=None, packs=None, configs=None,
                   launcher=None, extra_roots=(), allow_incomplete=False):
    """组装 `formatVersion: 2` 清单。

    `files` 只收「改版终态应该存在的文件」：
    基线里未被删的（same + changed 取磁盘侧）+ 改版新增（added）。
    `removed` 不进 `files`，也不自动进 `deleted` —— 后者只放发布方显式声明的项。

    `allow_incomplete=False` 时**拒绝**产出 sha256 为空的清单：
    下载端靠 sha256 判断「要不要重下」，空值会让每次对齐都重下同一批文件。
    """
    files = []
    skipped = 0
    # ★ 计数器必须与 `files` 同步递增（而不是事后 len(diff_result[...])）：
    #   被 is_excluded 挡掉的文件不进 files，却仍在 diff_result 里。
    #   2026-12-13 把 d2rloader/config 加进扫描根后，那里有 7 个运行期文件
    #   （imgui.ini / *.learned.txt …）被排除 → stats.total(8091) 与
    #   same+changed+added(8098) 对不上，测试报「清单自相矛盾」。
    n_same = n_changed = n_added = 0
    for key, d in list(diff_result["same"].items()):
        if is_excluded(d["path"]):
            skipped += 1
            continue
        files.append({"path": d["path"], "size": d["size"], "sha256": d["sha256"]})
        n_same += 1
    for key, (b, d) in diff_result["changed"].items():
        if is_excluded(d["path"]):
            skipped += 1
            continue
        files.append({"path": d["path"], "size": d["size"], "sha256": d["sha256"]})
        n_changed += 1
    for key, d in diff_result["added"].items():
        if is_excluded(d["path"]):
            skipped += 1
            continue
        files.append({"path": d["path"], "size": d["size"], "sha256": d["sha256"]})
        n_added += 1

    files.sort(key=lambda x: x["path"].casefold())

    if not allow_incomplete:
        no_hash = [f["path"] for f in files if not f["sha256"]]
        if no_hash:
            raise ManifestError(
                "有 %d 个文件缺 sha256，清单不完整，不能用于发布。首条：%s"
                % (len(no_hash), no_hash[0]))

    deleted_list = []
    for item in (deleted or []):
        rel = validate_rel(item["path"] if isinstance(item, dict) else item)
        reason = item.get("reason", "") if isinstance(item, dict) else ""
        deleted_list.append({"path": rel, "reason": reason})
    deleted_list.sort(key=lambda x: x["path"].casefold())

    return {
        "formatVersion": MANIFEST_FORMAT,
        "esrVersion": official.get("esrVersion") or "",
        "patchVersion": patch_version,
        "createdUtc": _utc_now(),
        "generatedBy": "tools/build_manifest.py",
        "mod": {"name": mod_name, "root": "mods/%s" % mod_name,
                "globalPluginsRoot": GLOBAL_PLUGIN_ROOT},
        "roots": list(managed_roots(mod_name, extra_roots)),
        "exclude": {
            "reason": "历史备份/副本与运行时日志不进清单：玩家机器上这两类会持续变化，"
                      "写进清单会让每次对齐都判 hash 不一致并反复重写",
            "globs": [
                "**/d2rloader/logs/**",
                "*.bak", "*.bak[0-9]*", "*.old", "*.tmp", "*.orig", "*.copy",
                "*.sprite_old", "~$*", "**/*副本*/**",
            ],
        },
        "files": files,
        "deleted": deleted_list,
        "disabled": disabled or [],
        "configs": configs if configs is not None else official.get("configs") or [],
        "configPolicy": {
            "ifMissing": config_if_missing([f["path"] for f in files], mod_name),
            "ensure": ensure_keys(mod_name),
        },
        # 相对官方基线的去向。T2 的增量包只取 changed，T5 的对齐报告按它分组，
        # 两处都要用同一份定义，所以写进清单而不是让下游各算一遍。
        # 排除项（备份/日志）不进 `files`，这里也不列，避免「delta 里有、包里没有」。
        "delta": {
            "changed": sorted(
                (d["path"] for (_b, d) in diff_result["changed"].values()
                 if not is_excluded(d["path"])), key=lambda x: x.casefold()),
            "added": sorted(
                (d["path"] for d in diff_result["added"].values()
                 if not is_excluded(d["path"])), key=lambda x: x.casefold()),
        },
        "launcher": launcher if launcher is not None else official.get("launcher") or {},
        "packs": packs or [],
        "stats": {
            "base": len(official.get("files") or {}),
            # 用上面的计数器（已扣除被排除项），否则 total 与三项之和对不上
            "same": n_same,
            "changed": n_changed,
            "added": n_added,
            "removed": len(diff_result["removed"]),
            "disabled": len(disabled or []),
            "excluded": skipped,
            "total": len(files),
        },
    }


def write_manifest(doc, dest):
    """原子写：同目录临时文件 → `os.replace`。中途断电不会留下半份清单。"""
    dest = os.path.abspath(dest)
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".manifest-", suffix=".tmp", dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return dest


def summarize(diff_result, disabled):
    """给终端看的一行摘要（脚本与测试共用，避免两处算法不一致）。"""
    return (
        "same=%(same)d changed=%(changed)d added=%(added)d removed=%(removed)d"
        % {k: len(v) for k, v in diff_result.items()}
    ) + " disabled=%d" % len(disabled or [])
