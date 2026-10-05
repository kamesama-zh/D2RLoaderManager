# -*- coding: utf-8 -*-
"""版本识别与比较（A1 / A6）。

## 为什么要两个来源

实测你机器上两者**互相矛盾**：

- 文件版本资源（`D2RLoader.exe` / `D2RCore.dll`）：`1.3.1-beta`
- 运行时日志自报（`d2rloader/logs/*.log`）：`D2RLoader v1.2.0-beta started.`

三件套 mtime（2026-09-23）早于最新日志 mtime（2026-10-03）→ 跑的确实是这套文件，
它自报 1.2.0-beta；文件资源里的 1.3.1-beta 是**构建时未更新**。

**裁定：以运行时自报为准**（那是真正在跑的东西），文件资源作为交叉检查，
两者不一致时界面高亮提示。绝不只读文件版本资源——否则会把你现在这套显示成 1.3.1-beta。

## 版本比较

`1.3.1-beta` 与 `1.3.1` 是**不同**的（预发布版小于正式版）。我们自己实现，
不照搬 d2rmm 的三段比较（它忽略 `-beta` 后缀，会把两者判成同一版本 → 静默漏报）。
"""
import os
import re

VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)(?:[-+]?([0-9A-Za-z.\-]+))?")

# 实测日志原文（注意版本号与 started/loaded 之间还有 (Release, Release) 之类的尾巴）：
#   [2026-10-03 11:07:06.914] [INFO] D2RLoader v1.2.0-beta (Release, Release) started.
#   [2026-09-24 01:38:23.225] [INFO] D2RCore v1.2.0-beta (Release) loaded into the D2R process.
LOG_STARTED_RE = re.compile(
    r"D2RLoader\s+v?([0-9][0-9A-Za-z.\-]*)[^\r\n]{0,80}?started", re.I)
LOG_CORE_RE = re.compile(
    r"D2RCore\s+v?([0-9][0-9A-Za-z.\-]*)[^\r\n]{0,80}?loaded", re.I)


def parse_version(s):
    """拆成 (数字段 tuple, 预发布后缀 or None)。无法解析返回 ((), None)。"""
    if not s:
        return (), None
    m = VERSION_RE.search(str(s).strip())
    if not m:
        return (), None
    nums = tuple(int(x) for x in m.group(1).split("."))
    pre = m.group(2) or None
    return nums, pre


def compare_versions(a, b):
    """返回 -1 / 0 / 1。规则：先比数字段，数字相同则**正式版大于预发布版**。"""
    na, pa = parse_version(a)
    nb, pb = parse_version(b)
    for i in range(max(len(na), len(nb))):
        va = na[i] if i < len(na) else 0
        vb = nb[i] if i < len(nb) else 0
        if va != vb:
            return -1 if va < vb else 1
    if pa is None and pb is None:
        return 0
    if pa is None:
        return 1          # 1.3.1 > 1.3.1-beta
    if pb is None:
        return -1
    return 0 if pa == pb else (-1 if pa < pb else 1)


def versions_match(declared, running):
    """A6 的匹配判定：**只比数字段，忽略预发布后缀**。

    依据需求确认稿：`NewWang` 声明 1.2.0、实装运行 1.2.0-beta → 判为**匹配**。
    返回 (bool, 说明文字)。
    """
    if not declared:
        return None, "未声明所需版本"
    if not running:
        return None, "无法确定运行版本"
    nd, _ = parse_version(declared)
    nr, _ = parse_version(running)
    if not nd or not nr:
        return None, "版本号无法解析"
    if nd == nr:
        return True, f"声明 {declared}，运行 {running} → 匹配"
    return False, f"声明 {declared}，运行 {running} → 不一致"


# ---------- 来源一：文件版本资源 ----------

def read_file_version(path):
    """读 PE 的 FileVersion 字符串资源。失败返回 None。

    用 Win32 version.dll（ctypes），不依赖 PowerShell，毫秒级。
    """
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return None
    if not path or not os.path.isfile(path):
        return None
    try:
        ver = ctypes.WinDLL("version")
    except Exception:
        return None
    try:
        size = ver.GetFileVersionInfoSizeW(ctypes.c_wchar_p(path), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(ctypes.c_wchar_p(path), 0, size, buf):
            return None
        # 取翻译表拿到语言/代码页
        trans_ptr = ctypes.c_void_p()
        trans_len = wintypes.UINT()
        if not ver.VerQueryValueW(buf, ctypes.c_wchar_p("\\VarFileInfo\\Translation"),
                                  ctypes.byref(trans_ptr), ctypes.byref(trans_len)):
            return None
        if trans_len.value < 4:
            return None
        lang = ctypes.cast(trans_ptr, ctypes.POINTER(wintypes.WORD))[0]
        codepage = ctypes.cast(trans_ptr, ctypes.POINTER(wintypes.WORD))[1]
        for key in ("FileVersion", "ProductVersion"):
            sub = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\{key}"
            val_ptr = ctypes.c_void_p()
            val_len = wintypes.UINT()
            if ver.VerQueryValueW(buf, ctypes.c_wchar_p(sub),
                                  ctypes.byref(val_ptr), ctypes.byref(val_len)):
                if val_len.value:
                    return ctypes.wstring_at(val_ptr, val_len.value).strip()
        return None
    except Exception:
        return None


# ---------- 来源二：运行时日志自报 ----------

def read_runtime_version(scope_root, max_files=40):
    """在 `<范围>/logs/*.log` 里找运行时自报版本。

    返回 dict：{version, core_version, source, mtime, evidence}
    找不到返回 {"version": None, ...}。
    """
    out = {"version": None, "core_version": None, "source": None,
           "mtime": None, "evidence": None}
    logs_dir = os.path.join(scope_root, "logs")
    if not os.path.isdir(logs_dir):
        return out
    try:
        names = os.listdir(logs_dir)
    except OSError:
        return out
    logs = [os.path.join(logs_dir, n) for n in names if n.lower().endswith(".log")]
    if not logs:
        return out
    # 最新的日志优先（运行时自报以最后一次运行为准）
    def _mt(p):
        try:
            return os.path.getmtime(p)
        except OSError:
            return 0
    logs.sort(key=_mt, reverse=True)

    for path in logs[:max_files]:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        m = LOG_STARTED_RE.search(text)
        c = LOG_CORE_RE.search(text)
        if m or c:
            out["version"] = m.group(1) if m else None
            out["core_version"] = c.group(1) if c else None
            out["source"] = path
            out["mtime"] = int(_mt(path))
            out["evidence"] = (m.group(0) if m else c.group(0)).strip()
            return out
    return out


# ---------- 合成（A1） ----------

LOADER_FILES = ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq")


def loader_placed_at(game_dir):
    """当前三件套「落地时间」= 各文件 Windows 创建时间(st_ctime)的最大值。

    **为什么不用 mtime**：解压官方 zip 会保留包内 mtime。实测你机器上三件套
    mtime = 2026-09-23 02:56（那是 1.3.1-beta 发行包里的时间），
    而 ctime = 2026-10-04 22:51（真正的落地时刻）。用 mtime 会得出
    「文件比 10-03 的日志还旧 → 跑的就是这套」的错误结论。

    返回 int 时间戳；三件套都不存在时返回 None。
    """
    times = []
    for fn in LOADER_FILES:
        p = os.path.join(game_dir or "", fn)
        if os.path.isfile(p):
            try:
                times.append(os.stat(p).st_ctime)
            except OSError:
                pass
    return int(max(times)) if times else None


def detect_version(game_dir, scope_root=None, loader_dir=None):
    """双源读取当前 loader 版本，并判定运行时自报是否**过期**。

    返回：
    {
      "runtime": "1.2.0-beta" | None,      # 运行时自报
      "core_runtime": ...,
      "file": "1.3.1-beta" | None,         # 文件版本资源
      "core_file": ...,
      "effective": ... ,                   # 采用值
      "consistent": True/False/None,       # 两源数字段是否一致
      "runtime_stale": True/False/None,    # 运行时自报是否早于当前文件
      "loader_placed_at": int|None,
      "runtime_log_at": int|None,
      "sources": {...},
      "warnings": [...]
    }

    采用规则（按优先级）：
    1. 运行时自报，**且不早于**三件套落地时间 → 采用运行时值
    2. 运行时自报已过期（日志早于文件）→ 采用**文件版本资源**，并明确提示
    3. 只有一个来源 → 用那一个
    4. 都没有 → None，界面显示「未知」
    """
    game_dir = game_dir or ""
    scope_root = scope_root or os.path.join(game_dir, "d2rloader")
    loader_dir = loader_dir or game_dir

    exe = os.path.join(loader_dir, "D2RLoader.exe")
    dll = os.path.join(loader_dir, "D2RCore.dll")

    file_exe = read_file_version(exe)
    file_dll = read_file_version(dll)
    rt = read_runtime_version(scope_root)

    warnings = []
    file_ver = file_exe or file_dll
    runtime_ver = rt["version"] or rt["core_version"]
    placed = loader_placed_at(loader_dir)
    log_at = rt["mtime"]

    stale = None
    if runtime_ver and placed and log_at:
        stale = log_at < placed

    if runtime_ver and file_ver:
        consistent = (parse_version(runtime_ver)[0] == parse_version(file_ver)[0])
    else:
        consistent = None

    if stale:
        effective = file_ver
        warnings.append(
            f"运行时日志里的版本 **{runtime_ver} 已过期**：日志时间"
            f"（{_fmt(log_at)}）早于当前三件套的落地时间（{_fmt(placed)}），"
            f"它反映的是升级前的运行。当前采用**文件版本资源 "
            f"{file_ver}**。")
    elif runtime_ver:
        effective = runtime_ver
        if file_ver and not consistent:
            warnings.append(
                f"版本号两个来源不一致：文件版本资源标注 {file_ver}，"
                f"运行时自报 {runtime_ver}。**以运行时为准**"
                f"（那是真正在跑的东西）。")
    else:
        effective = file_ver
        if not file_ver:
            warnings.append("无法确定版本：文件版本资源与运行时日志都没有可用信息。")
        else:
            warnings.append(
                "未能从 d2rloader/logs 读到运行时自报版本"
                + ("（日志目录不存在）" if not os.path.isdir(os.path.join(scope_root, "logs"))
                   else "（日志里没有启动记录，可能从未用该范围运行过）")
                + f"，暂以文件版本资源 {file_ver} 为准。")
    if not file_ver:
        warnings.append("未能从 D2RLoader.exe / D2RCore.dll 读到文件版本资源。")

    return {
        "runtime": runtime_ver,
        "core_runtime": rt["core_version"],
        "file": file_ver,
        "core_file": file_dll,
        "file_exe": file_exe,
        "effective": effective,
        "consistent": consistent,
        "runtime_stale": stale,
        "loader_placed_at": placed,
        "runtime_log_at": log_at,
        "sources": {
            "runtime_log": rt["source"],
            "runtime_log_mtime": rt["mtime"],
            "runtime_evidence": rt["evidence"],
            "exe": exe if os.path.isfile(exe) else None,
            "dll": dll if os.path.isfile(dll) else None,
        },
        "warnings": warnings,
    }


def _fmt(ts):
    if not ts:
        return "未知"
    import datetime
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def loader_files_present(game_dir):
    """三件套是否齐全。返回 (ok, 缺失列表, 各文件大小)。"""
    sizes = {}
    missing = []
    for fn in LOADER_FILES:
        p = os.path.join(game_dir or "", fn)
        if os.path.isfile(p):
            try:
                sizes[fn] = os.path.getsize(p)
            except OSError:
                sizes[fn] = 0
        else:
            missing.append(fn)
    return (not missing), missing, sizes
