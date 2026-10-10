# -*- coding: utf-8 -*-
"""导入与升级（B 节）：包内容解析、插件↔配置配对、冲突裁决、配置继承。

## 真实包长什么样（设计依据）

插件作者发布的包通常是这样（多层文件夹 + 一个包里多个插件）：

    RuffnecKk-All-Plugins-v1.3.1.zip
      RuffnecKk/
        plugins/
          d2rl-ruffneckk-mapsense.dll
          d2rl-ruffneckk-floating-damage.dll
        config/
          ruffneckk-mapsense.toml
          ruffneckk-floating-damage.toml
        patches/
          ruffneckk-level-100-plus.json

所以解析必须：**递归下钻、按目录名判目标位置、按名字配对 dll 与配置**。

## 配置继承（B5，也是「改过的值不能丢」的实现）

升级时不是「新配置覆盖旧配置」，而是按键名合并：

- 旧文件里有的键 → **保留你改过的值**
- 新文件里新增的键 → 用新默认值
- 新文件里已删除的键 → 旧值**归档留痕**（不静默消失）

依据：需求确认稿「导入/升级插件时，继承旧配置里你已经改过的值」。
"""
import json
import os
import shutil
import tempfile
import zipfile

from . import config_model as cm
from . import fsutil, jsonconf

CONFIG_DIRNAME = "config"
PATCH_DIRNAME = "patches"
PLUGIN_DIRNAME = "plugins"
MODS_DIRNAME = "mods"

# D2RLoader 官方发行包里必须存在的三件套
RELEASE_FILES = ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq")

# 已知官方发行包的 SHA-256（官网公布值）。用于「拖入官方包 → 校验后建档」。
KNOWN_OFFICIAL = {
    "9286c6b5bff7f1043658411dbea305faa9698b6a455e6441668fc6d02c22aad7": "1.3.1-beta",
}


def detect_kind(path):
    """粗判拖进来的东西是什么。返回 'zip' | '7z' | 'dll' | 'toml' | 'json' | 'file'。"""
    low = (path or "").lower()
    if low.endswith(".zip"):
        return "zip"
    if low.endswith(".7z"):
        return "7z"
    if low.endswith(".dll"):
        return "dll"
    if low.endswith(".toml"):
        return "toml"
    if low.endswith(".json"):
        return "json"
    return "file"


class PackageError(RuntimeError):
    pass


def _safe_member_path(base_dir, member):
    """把包内成员名解析成 base_dir 下的安全路径；越界（..\\ / 绝对路径 / 盘符）返回 None。

    防「zip-slip」：包内成员名可以带 `../`，若不校验就能写到游戏目录之外。
    """
    name = (member or "").replace("\\", "/").lstrip("/")
    if not name or name.startswith("../") or "/../" in name or name.endswith("/.."):
        return None
    if len(name) > 1 and name[1] == ":":          # C:/... 之类
        return None
    base = os.path.normpath(base_dir)
    target = os.path.normpath(os.path.join(base, name))
    if target != base and not target.startswith(base + os.sep):
        return None
    return target


def is_suspicious_member(member):
    """成员名里带 `..` / 绝对路径 / 盘符 → 可疑（路径穿越），一律不安装。"""
    name = (member or "").replace("\\", "/")
    if name.startswith("/"):
        return True
    if len(name) > 1 and name[1] == ":":
        return True
    parts = [p for p in name.split("/") if p not in ("", ".")]
    return any(p == ".." for p in parts)


def _7z_read(path, wanted):
    """从 7z 里读出指定成员的字节。

    py7zr 1.x **移除了** `read()`/`readall()`（出于大包内存考虑），所以只能
    解到临时目录再读回。`wanted=None` 表示全要。
    """
    import py7zr
    import tempfile
    out = {}
    tmp = tempfile.mkdtemp(prefix="d2rl_7z_")
    try:
        with py7zr.SevenZipFile(path, "r") as zf:
            all_names = [n for n in zf.getnames() if not n.endswith("/")]
            targets = [n for n in all_names
                       if wanted is None or n in set(wanted)]
            safe = [n for n in targets if _safe_member_path(tmp, n)]
            if safe:
                zf.extract(path=tmp, targets=safe)
        for n in targets:
            p = _safe_member_path(tmp, n)
            if p and os.path.isfile(p):
                with open(p, "rb") as f:
                    out[n] = f.read()
        return out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _members(path):
    """列出一个包的全部成员。返回 [(member, size)]；非包抛 PackageError。"""
    kind = detect_kind(path)
    if kind == "zip":
        try:
            with zipfile.ZipFile(path) as zf:
                return [(i.filename, i.file_size) for i in zf.infolist()
                        if not i.is_dir()]
        except zipfile.BadZipFile as e:
            raise PackageError(f"不是有效的 zip：{e}")
    if kind == "7z":
        try:
            import py7zr
        except ImportError:
            raise PackageError(
                "缺少 7z 解压组件（py7zr 未安装）。请改用 zip 包，或安装 py7zr 后重试。")
        try:
            with py7zr.SevenZipFile(path, "r") as zf:
                try:
                    return [(fi.filename, getattr(fi, "uncompressed", 0) or 0)
                            for fi in zf.list()
                            if not getattr(fi, "is_directory", False)]
                except Exception:
                    return [(n, 0) for n in zf.getnames() if not n.endswith("/")]
        except Exception as e:
            raise PackageError(f"不是有效的 7z：{e}")
    raise PackageError("不是压缩包")


def read_member(path, member):
    """读包内单个成员的字节。"""
    kind = detect_kind(path)
    if kind == "zip":
        with zipfile.ZipFile(path) as zf:
            return zf.read(member)
    if kind == "7z":
        return _7z_read(path, [member]).get(member)
    raise PackageError("不是压缩包")


def read_all(path, wanted):
    """一次性读多个成员（7z 需要一次解完，避免反复打开）。"""
    kind = detect_kind(path)
    if kind == "zip":
        with zipfile.ZipFile(path) as zf:
            return {m: zf.read(m) for m in wanted if m in set(zf.namelist())}
    if kind == "7z":
        return _7z_read(path, wanted)
    return {}


# plugins/ 目录里除 .dll 外允许**原样带走**的资源类文件（数据包 / 表 / 二进制资源）。
# 白名单之外的东西（.exe 工具、说明文档、图片……）一律不擅自安装，只报告给用户看。
PLUGIN_RESOURCE_EXTS = (".mpq", ".bin", ".dat", ".tbl")

# 包自身的元信息 / 文档（这些是「包关于自己」的信息，不是要安装的内容）
_META_NAMES = ("metadata.json", "manifest.json")
_DOC_NAMES = ("readme", "readme.txt", "readme.md", "license", "license.txt",
              "changelog.md", "changelog.txt")


def _classify_member(member):
    """按包内**目录线索**判断成员该落到哪个子目录。

    返回 'plugins'|'config'|'patches'|'mods'|None。
    只看目录；没有目录线索时按扩展名兜底。名字类识别（metadata/README）
    由 `_member_kind` 先做，避免 metadata.json 被当成 patch。
    """
    parts = [p.lower() for p in member.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    dirs = parts[:-1]
    if PLUGIN_DIRNAME in dirs:
        return PLUGIN_DIRNAME
    if PATCH_DIRNAME in dirs:
        return PATCH_DIRNAME
    if CONFIG_DIRNAME in dirs:
        return CONFIG_DIRNAME
    if MODS_DIRNAME in dirs:
        return MODS_DIRNAME
    # 没有目录线索时按扩展名判断
    ext = os.path.splitext(parts[-1])[1].lower()
    if ext == ".dll":
        return PLUGIN_DIRNAME
    if ext == ".toml":
        return CONFIG_DIRNAME
    # ★ mpq 内部的 `.json` 是 mpq 数据的一部分（UI 布局本来就是 json），
    #   不是补丁。见 `_inside_mpq`。
    if ext == ".json":
        return PLUGIN_DIRNAME if _inside_mpq(member) else PATCH_DIRNAME
    return None


def _inside_mpq(member):
    """这个成员是不是位于某个 `.mpq` 目录里面。

    ★ 2026-10-07 实测修的缺陷：`BUFF显示.zip` 里的
      `d2rl-buff-panel.mpq/data/global/ui/layouts/buff-panel/BuffHudhd.json`
      被判成「补丁」。根因：`_classify_member` 拿不到目录线索就按扩展名兜底，
      而 D2R 的 **UI 布局文件本来就是 `.json`** —— 于是 mpq 里的布局文件
      全被当成 patches，mpq 本身反而被跳过。

    mpq 目录是**整目录收下**的，它的内部文件不该单独分类 ——
    它们不是独立的补丁，而是 mpq 数据的一部分。
    """
    parts = [p.lower() for p in member.replace("\\", "/").split("/") if p]
    return any(p.endswith(".mpq") for p in parts[:-1])


def _member_kind(member):
    """把单个成员判成一个明确类别。返回 (kind, is_resource)。

    kind ∈ 'plugin' | 'config' | 'patch' | 'metadata' | 'doc' | 'unknown'

    **判定顺序就是优先级**：先按名字认元信息/文档，再按目录，最后按扩展名。
    （曾经的坑：metadata.json 走扩展名分支被归成 patch，导致包元信息读不到。）
    """
    base = os.path.basename(member).lower()
    ext = os.path.splitext(base)[1].lower()
    if base in _META_NAMES:
        return "metadata", False
    if base in _DOC_NAMES or base.startswith("readme") or base.startswith("license"):
        return "doc", False
    # ★ mpq 内部的文件不是独立补丁（见 `_inside_mpq` 的说明）。
    if _inside_mpq(member):
        return "plugin", True

    target = _classify_member(member)
    if target == PLUGIN_DIRNAME or ext == ".dll":
        if ext == ".dll":
            return "plugin", False
        if ext in PLUGIN_RESOURCE_EXTS:
            return "plugin", True      # 与插件同目录的数据资源，原样带走
        return "unknown", False        # plugins/ 里的 .exe 等工具：不擅自安装
    if target == PATCH_DIRNAME:
        return ("patch", False) if ext == ".json" else ("unknown", False)
    if target == CONFIG_DIRNAME:
        return ("config", False) if ext in (".toml", ".json") else ("unknown", False)
    if ext == ".toml":
        return "config", False
    if ext == ".json":
        return "patch", False          # 无目录线索的 json → 按 patch 处理
    return "unknown", False


def analyze(path, scope=None):
    """解析拖进来的文件/包，给出「识别到什么、准备装到哪」。

    返回 plan dict：
    {
      "source": path, "kind": ..., "is_release": bool, "release": {...},
      "plugins": [...], "configs": [...], "patches": [...],
      "metadata": {...} | None, "docs": [...], "unrecognized": [...],
      "warnings": [...]
    }
    """
    kind = detect_kind(path)
    if not os.path.isfile(path):
        raise PackageError(f"文件不存在：{os.path.basename(path) or path}")
    warnings = []
    plan = {"source": path, "kind": kind, "is_release": False, "release": None,
            "plugins": [], "configs": [], "patches": [], "metadata": None,
            "docs": [], "unrecognized": [], "warnings": warnings, "size": 0}

    if kind in ("zip", "7z"):
        members = _members(path)
        plan["size"] = os.path.getsize(path)
        names = [m for m, _ in members]
    elif kind in ("dll", "toml", "json"):
        members = [(os.path.basename(path), os.path.getsize(path))]
        names = [os.path.basename(path)]
    else:
        raise PackageError(f"不支持的文件类型：{os.path.basename(path)}")

    # 官方发行包识别
    low_names = {os.path.basename(n).lower(): n for n in names}
    if all(f.lower() in low_names for f in RELEASE_FILES):
        plan["is_release"] = True
        exe = low_names["d2rloader.exe"]
        plan["release"] = {
            "version_hint": None,
            "exe_member": exe,
            "files": {f: low_names[f.lower()] for f in RELEASE_FILES
                      if f.lower() in low_names},
        }
        sha = fsutil.sha256_file(path)
        plan["release"]["sha256"] = sha
        plan["release"]["known_as"] = KNOWN_OFFICIAL.get(sha)
        if KNOWN_OFFICIAL.get(sha):
            warnings.append(f"官方包校验通过：SHA-256 与官网公布值一致（{KNOWN_OFFICIAL[sha]}）。")
        else:
            warnings.append(
                "该包的 SHA-256 不在已知官方列表中。若来自官网可忽略；"
                "否则请自行确认来源可信。")

    # 逐个成员归类（用 _member_kind 统一判定，顺序即优先级）
    suspicious = []
    for member, size in members:
        base = os.path.basename(member)
        if not base or base.startswith("."):
            continue
        if is_suspicious_member(member):
            suspicious.append(member)
            plan["unrecognized"].append(member)
            continue
        mkind, resource = _member_kind(member)
        if mkind == "metadata":
            plan["metadata_member"] = member
        elif mkind == "doc":
            plan["docs"].append(member)
        elif mkind == "plugin":
            item = {"member": member, "name": base, "size": size}
            if resource:
                item["resource"] = True
            plan["plugins"].append(item)
        elif mkind == "config":
            plan["configs"].append({"member": member, "name": base, "size": size})
        elif mkind == "patch":
            plan["patches"].append({"member": member, "name": base, "size": size})
        else:
            plan["unrecognized"].append(member)

    if suspicious:
        warnings.append(
            f"包内有 {len(suspicious)} 个成员的路径试图跳出目标目录（如 "
            f"{suspicious[0]}），已拒绝安装：{suspicious}")

    # 读 metadata.json
    mm = plan.pop("metadata_member", None)
    if mm:
        try:
            if kind in ("zip", "7z"):
                raw = read_member(path, mm)
            else:
                raw = open(path, "rb").read()
            plan["metadata"] = json.loads(raw.decode("utf-8-sig", "replace"))
        except Exception as e:
            warnings.append(f"metadata.json 解析失败：{e}")

    # 插件 ↔ 配置配对
    plugin_stems = {}
    for p in plan["plugins"]:
        if p.get("resource"):
            continue
        plugin_stems[_norm(os.path.splitext(p["name"])[0])] = p["name"]
    for c in plan["configs"]:
        stem = _norm(os.path.splitext(c["name"])[0])
        c["paired_plugin"] = plugin_stems.get(stem)

    # 冲突预判（需要 scope）
    if scope is not None:
        _mark_conflicts(plan, scope)
    return plan


def _norm(s):
    from .plugin_manager import normalize_name
    return normalize_name(s)


def _mark_conflicts(plan, scope):
    plugins_dir = os.path.join(scope.path, PLUGIN_DIRNAME)
    config_dir = os.path.join(scope.path, CONFIG_DIRNAME)
    patches_dir = os.path.join(scope.path, PATCH_DIRNAME)
    for p in plan["plugins"]:
        p["conflict"] = os.path.exists(os.path.join(plugins_dir, p["name"]))
    for c in plan["configs"]:
        c["conflict"] = os.path.exists(os.path.join(config_dir, c["name"]))
    for p in plan["patches"]:
        p["conflict"] = os.path.exists(os.path.join(patches_dir, p["name"]))
    plan["conflicts"] = sorted(
        [x["name"] for x in plan["plugins"] + plan["configs"] + plan["patches"]
         if x.get("conflict")])


# ---------- 安装 ----------

def install(plan, scope, data_dir, mode="skip", inherit_config=True,
            on_progress=None, only=None):
    """按 plan 落地到一个作用范围。

    mode: 'skip' | 'overwrite' | 'rename'
    inherit_config: 覆盖已有配置文件时，按键名继承旧值（B5）
    only: **只安装这些**（2026-10-11，导入勾选）。元素是包内成员名 `member`
          （或等于 `name`，两者都接受，单文件导入时只有 name）。
          为 None 表示全选 —— **保持旧行为**，老调用方不受影响。

    返回 {"ok", "plugins", "configs", "patches", "skipped", "renamed",
          "inherited", "archived", "errors"}
    """
    out = {"ok": False, "plugins": [], "configs": [], "patches": [],
           "skipped": [], "renamed": {}, "inherited": [], "archived": [],
           "errors": []}
    # ★ 导入勾选：先把三个清单按勾选过滤。
    #   ⚠️ 用 member / name **两个键都认** —— 单文件导入（dll/toml 直接拖进来）
    #      的 plan 里 member 可能为空，而前端传的可能是 name。
    picked = None
    if only is not None:
        picked = {str(x) for x in only}
        for key in ("plugins", "configs", "patches"):
            plan[key] = [it for it in plan[key]
                         if it.get("member") in picked or it.get("name") in picked]
        out["filtered_out"] = picked
    src = plan["source"]
    kind = detect_kind(src)
    is_pkg = kind in ("zip", "7z")

    # 一次性读入需要的成员，避免反复打开包
    wanted = [x["member"] for x in plan["plugins"] + plan["configs"] + plan["patches"]]
    if is_pkg:
        blobs = read_all(src, wanted)
    else:
        blobs = {os.path.basename(src): open(src, "rb").read()}

    def _dest(sub, name):
        d = os.path.join(scope.path, sub)
        os.makedirs(d, exist_ok=True)
        return d, os.path.join(d, name)

    def _blob(item):
        if is_pkg:
            return blobs.get(item["member"])
        return blobs.get(os.path.basename(src))

    total = len(plan["plugins"]) + len(plan["configs"]) + len(plan["patches"])
    done = 0

    def _tick():
        nonlocal done
        done += 1
        if on_progress:
            on_progress(done, total)

    stamp = _stamp()

    # 1) 插件本体
    for p in plan["plugins"]:
        data = _blob(p)
        if data is None:
            out["errors"].append((p["name"], "包内读取失败"))
            _tick()
            continue
        dest_dir, target = _dest(PLUGIN_DIRNAME, p["name"])
        name = p["name"]
        if os.path.exists(target):
            if mode == "skip":
                out["skipped"].append(name)
                _tick()
                continue
            if mode == "rename":
                name = _unique_name(dest_dir, name)
                target = os.path.join(dest_dir, name)
                out["renamed"][p["name"]] = name
            else:
                arch = _archive(data_dir, "plugins", target)
                if isinstance(arch, dict):
                    out["errors"].append((name, arch["error"]))
                elif arch:
                    # ⚠️ 必须用 dict：`archived` 里既有元素是 {"name","keys"}，
                    #   下游按 a["name"] 取 —— 塞裸字符串会把遍历打崩。
                    out["archived"].append({"name": name, "path": arch,
                                            "kind": "backup"})
        try:
            with open(target, "wb") as f:
                f.write(data)
            out["plugins"].append(name)
        except OSError as e:
            out["errors"].append((name, str(e)))
        _tick()

    # 2) 配置文件（含继承）
    for c in plan["configs"]:
        data = _blob(c)
        if data is None:
            out["errors"].append((c["name"], "包内读取失败"))
            _tick()
            continue
        dest_dir, target = _dest(CONFIG_DIRNAME, c["name"])
        name = c["name"]
        exists = os.path.isfile(target)
        if exists and mode == "skip":
            out["skipped"].append(name)
            _tick()
            continue
        if exists and mode == "rename":
            name = _unique_name(dest_dir, name)
            target = os.path.join(dest_dir, name)
            out["renamed"][c["name"]] = name

        payload = data
        if exists and inherit_config and mode != "rename":
            new_bytes, report = inherit(target, data)
            payload = new_bytes
            out["inherited"].append({"name": c["name"], **report})
            if report.get("removed"):
                arch = _archive(data_dir, "configs", target)
                if isinstance(arch, dict):
                    out["errors"].append((name, arch["error"]))
                elif arch:
                    # ⚠️ 必须用 dict：`archived` 里既有元素是 {"name","keys"}，
                    #   下游按 a["name"] 取 —— 塞裸字符串会把遍历打崩。
                    out["archived"].append({"name": name, "path": arch,
                                            "kind": "backup"})
                out["archived"].append({"name": c["name"],
                                        "keys": report["removed"]})
        try:
            with open(target, "wb") as f:
                f.write(payload)
            out["configs"].append(name)
        except OSError as e:
            out["errors"].append((name, str(e)))
        _tick()

    # 3) patches
    for p in plan["patches"]:
        data = _blob(p)
        if data is None:
            out["errors"].append((p["name"], "包内读取失败"))
            _tick()
            continue
        dest_dir, target = _dest(PATCH_DIRNAME, p["name"])
        name = p["name"]
        if os.path.exists(target):
            if mode == "skip":
                out["skipped"].append(name)
                _tick()
                continue
            if mode == "rename":
                name = _unique_name(dest_dir, name)
                target = os.path.join(dest_dir, name)
                out["renamed"][p["name"]] = name
            else:
                arch = _archive(data_dir, "patches", target)
                if isinstance(arch, dict):
                    out["errors"].append((name, arch["error"]))
                elif arch:
                    # ⚠️ 必须用 dict：`archived` 里既有元素是 {"name","keys"}，
                    #   下游按 a["name"] 取 —— 塞裸字符串会把遍历打崩。
                    out["archived"].append({"name": name, "path": arch,
                                            "kind": "backup"})
        try:
            with open(target, "wb") as f:
                f.write(data)
            out["patches"].append(name)
        except OSError as e:
            out["errors"].append((name, str(e)))
        _tick()

    out["ok"] = not out["errors"]
    return out


def _unique_name(dest_dir, name):
    base, ext = os.path.splitext(name)
    n = 1
    while os.path.exists(os.path.join(dest_dir, f"{base} ({n}){ext}")):
        n += 1
    return f"{base} ({n}){ext}"


def _stamp():
    import datetime
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _archive(data_dir, sub, target):
    """把将被覆盖的文件归档到 `backups/<sub>/<时间戳>/`（不删除）。

    ★ 2026-10-11：原来这里 `except OSError: pass`，**返回值也被丢弃** ——
    ① 界面没法告诉用户「旧文件存到哪了」，而冲突弹窗明明承诺了会归档；
    ② 磁盘满/权限不足时备份根本没成功，用户却以为有备份，等于没有退路。
    现在返回归档路径（失败返回 None），由调用方写进 `out["archived"]` 或
    `out["errors"]` —— **备份失败必须让用户看见**。
    """
    dst_dir = os.path.join(data_dir, "backups", sub, _stamp())
    try:
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, os.path.basename(target))
        shutil.copy2(target, dst)
        return dst
    except OSError as e:
        return {"error": "%s（覆盖前备份失败：%s）" % (os.path.basename(target), e)}


# ---------- 配置继承（B5） ----------

def inherit(old_path, new_bytes):
    """把新配置的**结构**与你旧配置里**改过的值**合并。

    返回 (新文件字节, 报告 dict)。报告含：
    - inherited: [键]  被继承（保留旧值）的键
    - added: [键]      新配置里新增的键
    - removed: [键]    新配置里已删除、但旧配置里有的键（值会被归档）
    - changed_default: [键]  你没改过（旧值 == 新默认），无需继承的键

    策略：以**新文件**为骨架（保留其注释与结构），只把旧值写回去。
    """
    report = {"inherited": [], "added": [], "removed": [],
              "changed_default": [], "unchanged": [], "format": None}
    try:
        old_text = open(old_path, "r", encoding="utf-8", errors="replace").read()
    except OSError:
        return new_bytes, report
    new_text = new_bytes.decode("utf-8-sig", "replace")
    is_json = old_path.lower().endswith(".json")

    if is_json:
        return _inherit_json(old_text, new_text, new_bytes, report)
    return _inherit_toml(old_text, new_text, new_bytes, report)


def _inherit_toml(old_text, new_text, new_bytes, report):
    report["format"] = "toml"
    old_lines, _ = cm.parse(old_text)
    new_lines, meta = cm.parse(new_text)
    old_vals = {}
    for ln in old_lines:
        if ln.kind == "entry":
            old_vals[ln.key] = ln
    new_keys = set()
    for ln in new_lines:
        if ln.kind != "entry":
            continue
        new_keys.add(ln.key)
        prev = old_vals.get(ln.key)
        if prev is None:
            report["added"].append(ln.key)
            continue
        if prev.vtype == ln.vtype or prev.vtype == "string":
            same = (str(prev.value) == str(ln.value)
                    and list(prev.items) == list(ln.items))
            if same:
                report["unchanged"].append(ln.key)
            else:
                report["inherited"].append(ln.key)
            ln.value = prev.value
            ln.items = list(prev.items)
        else:
            report["changed_default"].append(ln.key)
    report["removed"] = sorted(set(old_vals) - new_keys)
    text = cm.serialize(new_lines, meta.get("newline", "\n"),
                        meta.get("trailing_newline", True))
    return text.encode("utf-8"), report


def _inherit_json(old_text, new_text, new_bytes, report):
    report["format"] = "json"
    try:
        old_doc = jsonconf.parse(old_text)
        new_doc = jsonconf.parse(new_text)
    except jsonconf.JsonParseError:
        return new_bytes, report

    def flat(doc, node=None, prefix=()):
        node = doc.root if node is None else node
        out = {}
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    out.update(flat(doc, v, prefix + (k,)))
                else:
                    out[prefix + (k,)] = v
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    out.update(flat(doc, v, prefix + (i,)))
                else:
                    out[prefix + (i,)] = v
        return out

    old_flat = flat(old_doc)
    new_flat = flat(new_doc)
    text = new_text
    doc = new_doc
    for path, new_val in new_flat.items():
        if path not in old_flat:
            report["added"].append(".".join(str(x) for x in path))
            continue
        old_val = old_flat[path]
        if type(old_val) is type(new_val) and old_val != new_val:
            try:
                text = jsonconf.set_scalar(doc, path, old_val)
                doc = jsonconf.parse(text)     # 区间变了，重新解析保持 span 正确
                report["inherited"].append(".".join(str(x) for x in path))
            except (KeyError, ValueError):
                report["changed_default"].append(".".join(str(x) for x in path))
        else:
            report["changed_default"].append(".".join(str(x) for x in path))
    for path in old_flat:
        if path not in new_flat:
            report["removed"].append(".".join(str(x) for x in path))
    return text.encode("utf-8"), report


# ---------- 官方发行包 → 建档（默认值第 1 条） ----------

def import_release(data_dir, zip_path, target_scope, scopes_list=None,
                   game_dir=None, label=None):
    """把拖进来的官方发行包导入为一份**仅含三件套**的版本档案（A2）。

    I4① 修正「取源错」：以前 `create_state_pack(...)` **没传 `loader_dir`**，
    于是取了**游戏目录里现成的三件套** → 三份档案三件套哈希全相同 →
    「切换」＝把文件换成它自己（版本不变）。现在改为：

    - 依据 `analyze()` 给的 `plan["release"]["files"]`（`{规范名: 包内成员名}`），
      把**包内三件套**写入临时目录（文件名 = 规范名），再把该临时目录作为
      `loader_dir` 交给 `create_state_pack`（它按目录里的文件名 `copy2`）；
    - `scopes=[]` → 只建三件套档案，**不抓当前插件与配置**，档案不含 `scopes/`；
    - `kind=KIND_LOADER` → 目录名走 label（不走 `auto-`）。
    - `tempfile.mkdtemp()` 创建后由 `try/finally` 保证**无论成功失败都清理**。

    `scopes_list` 形参保留但**不再使用**（保持 `api.py` 调用点不动）。
    """
    from . import statepack
    from .versioning import read_file_version
    plan = analyze(zip_path)
    if not plan.get("is_release"):
        raise PackageError("这不是 D2RLoader 官方发行包（包内缺少三件套）")
    if target_scope is None:
        raise PackageError("请先配置游戏目录，才能导入版本包")
    game_dir = game_dir or target_scope.path

    release_files = plan["release"]["files"]        # {规范名: 包内成员名}
    tmp = tempfile.mkdtemp(prefix="d2rl_release_")  # 三件套落地用的临时目录
    try:
        blobs = read_all(zip_path, list(release_files.values()))
        for canonical, member in release_files.items():
            data = blobs.get(member)
            if data is None:
                raise PackageError(f"包内三件套读取失败：{canonical}")
            with open(os.path.join(tmp, canonical), "wb") as f:
                f.write(data)
        # 版本号优先用包内 exe 的文件版本资源（不再往 data_dir 写临时文件）
        ver = label or read_file_version(os.path.join(tmp, "D2RLoader.exe"))
        ver = ver or "unknown"
        manifest = statepack.create_state_pack(
            data_dir, game_dir,
            scopes=[],                              # ★ 只建三件套，不抓配置层
            label=ver, kind=statepack.KIND_LOADER,
            loader_dir=tmp,                         # ★ 从包内临时目录取三件套
            note=f"由官方包导入（{os.path.basename(zip_path)}）；仅含三件套")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)       # ★ 无论成功/失败都清理

    # 官方包里的默认 d2rloader.toml 作为「出厂默认」基线（A4）
    baseline_note = None
    try:
        toml_member = None
        for m, _ in _members(zip_path):
            if m.replace("\\", "/").endswith("d2rloader/config/d2rloader.toml"):
                toml_member = m
                break
        if toml_member:
            base = os.path.join(statepack.baselines_dir(data_dir, "global"),
                                "config")
            os.makedirs(base, exist_ok=True)
            with open(os.path.join(base, "d2rloader.toml"), "wb") as f:
                f.write(read_member(zip_path, toml_member))
            baseline_note = "已把官方包内的默认 d2rloader.toml 存为出厂基线"
    except Exception as e:
        baseline_note = f"出厂基线保存失败：{e}"

    return {"manifest": manifest, "version": ver, "baseline_note": baseline_note,
            "sha256": plan["release"].get("sha256"),
            "known_as": plan["release"].get("known_as"),
            "warnings": plan["warnings"]}
