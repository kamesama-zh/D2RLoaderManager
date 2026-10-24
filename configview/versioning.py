# -*- coding: utf-8 -*-
"""版本识别与比较（A1 / A6）。

## 为什么要两个来源

**历史上**实测这两个来源**互相矛盾**（2026-09-23 那套三件套）：

- 文件版本资源（`D2RLoader.exe` / `D2RCore.dll`）：`1.3.1-beta`
- 运行时日志自报（`d2rloader/logs/*.log`）：`D2RLoader v1.2.0-beta started.`

当时三件套 mtime（2026-09-23）早于最新日志 mtime（2026-10-03）→ 跑的确实是那套文件，
它自报 1.2.0-beta；文件资源里的 1.3.1-beta 是**构建时未更新**。

**裁定：以运行时自报为准**（那是真正在跑的东西），文件资源作为交叉检查，
两者不一致时界面高亮提示。绝不只读文件版本资源——否则会把实际在跑的版本显示错。

**裁定仍然有效，但矛盾本身已经消失。** 2026-10-05 12:08 换过一套三件套之后，
三来源重新一致：

- `D2RLoader.exe` 文件版本资源 = `1.3.1-beta`
- `D2RCore.dll` 文件版本资源 = `1.3.1-beta`
- 运行时日志自报（2026-10-05 12:10:37 那次启动）= `D2RLoader v1.3.1-beta`
- `detect_version()` → `{'effective': '1.3.1-beta', 'file': '1.3.1-beta',
  'runtime': '1.3.1-beta', 'consistent': True}`

历史日志里 `D2RLoader v*` **只出现过 1.3.1-beta**，从来没有 1.2.0-beta ——
说明上面记的那次矛盾来自**换掉之前**的那一套文件（ctime = 2026-10-05 12:08:25），
不是当前状态。**注释不要断言「现在仍在矛盾」** —— 矛盾会随换 loader 出现或消失，
下面的代码必须两种情况都能正确处理（不一致时高亮、以运行时为准）。

## 版本比较

`1.3.1-beta` 与 `1.3.1` 是**不同**的（预发布版小于正式版）。我们自己实现，
不照搬 d2rmm 的三段比较（它忽略 `-beta` 后缀，会把两者判成同一版本 → 静默漏报）。
"""
import os
import re

VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)(?:[-+]?([0-9A-Za-z.\-]+))?")

# 日志行样本（注意版本号与 started/loaded 之间还有 (Release, Release) 之类的尾巴）。
# 下面是**历史**样本（1.2.0-beta 那套旧 loader）；当前日志是 1.3.1-beta。
# 两种形态都要能匹配，所以正则不写死具体版本号：
#   [2026-10-03 11:07:06.914] [INFO] D2RLoader v1.2.0-beta (Release, Release) started.
#   [2026-09-24 01:38:23.225] [INFO] D2RCore v1.2.0-beta (Release) loaded into the D2R process.
#   [2026-10-05 12:10:37.000] [INFO] D2RLoader v1.3.1-beta (Release, Release) started.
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

# PE 版本资源里的不可见/不可打印字符。实测 `D2RLoader.exe` 的 FileVersion
# 返回值尾部带了一个 NUL（`'1.3.1-beta\x00'`）——version.dll 的字符串资源是
# 以 NUL 结尾的定长缓冲区，取长度不准就会把结尾的 NUL 一起读出来。
# 不洗掉的话：`detect_version()['file']` 会原样经 API 返回给前端，界面上
# 可能显示成一个不可见字符；与 `effective` 做字符串比较也会莫名其妙不相等。
_INVISIBLE_RE = re.compile(r"[\x00-\x1f\x7f]")


def _clean_version_text(s):
    """清洗版本字符串：去掉首尾空白 + 全部不可见控制字符。

    只删**不可见**字符（NUL / C0 控制符 / DEL），不碰任何可打印字符 ——
    版本号里可能有 `-beta`、`+build`、`.` 这些有意义的内容，绝不能被洗掉。
    洗完为空则返回 None（让上层按「读不到」处理，而不是把空串当版本号）。
    """
    if s is None:
        return None
    cleaned = _INVISIBLE_RE.sub("", str(s)).strip()
    return cleaned or None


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
                    return _clean_version_text(
                        ctypes.wstring_at(val_ptr, val_len.value))
        return None
    except Exception:
        return None


# ---------- 来源二：运行时日志自报 ----------

#: 单个日志文件最多扫多少字节（**只看头部**）。
#: 依据（2026-10-17 实测）：loader 自己的 `d2rloader.log` 里，版本自报行在**偏移 0.0KB**；
#: 而 logs/ 里还混着**模组自己的日志**，实测有一个 **210.65MB**（里面当然没有 loader 的
#: 启动横幅）。旧实现把每个文件**整读**再正则，白读几百 MB → `/api/version` 要 3.4s。
_LOG_SCAN_HEAD = 4 * 1024 * 1024
_LOG_CHUNK = 256 * 1024
_LOG_OVERLAP = 8192            # 分块搜索的重叠，保证跨块命中不被漏掉
#: (path, mtime_ns, size) -> 该文件的命中结果（None = 没有命中）
_RT_CACHE = {}


def _scan_log_for_version(path):
    """在单个日志文件里找**第一个**版本自报行（`(m, c)`），命中即停。

    与「`f.read()` 后 `re.search`」的结果**等价**：返回的都是第一个命中；
    区别只是不再为了「文件后半段可能还有」而把几十上百 MB 读完
    （第一个命中之后就 return，后面有没有都不影响答案）。
    """
    try:
        st = os.stat(path)
    except OSError:
        return (None, None)
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _RT_CACHE:
        return _RT_CACHE[key]

    res = (None, None)
    head_limit = _LOG_SCAN_HEAD
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            carry = ""
            read = 0
            while read < head_limit:
                chunk = f.read(_LOG_CHUNK)
                if not chunk:
                    break
                read += len(chunk)
                buf = carry + chunk
                m = LOG_STARTED_RE.search(buf)
                c = LOG_CORE_RE.search(buf)
                if m or c:
                    res = (m, c)
                    break
                # 保留尾巴做重叠：跨块的命中才不会漏（块内已命中就提前 return 了）
                carry = buf[-_LOG_OVERLAP:]
    except OSError:
        return (None, None)

    if len(_RT_CACHE) > 512:            # 简单限长：日志改来改去也不让它无限涨
        _RT_CACHE.clear()
    _RT_CACHE[key] = res
    return res


def read_runtime_version(scope_root, max_files=40):
    """在 `<范围>/logs/*.log` 里找运行时自报版本。

    返回 dict：{version, core_version, source, mtime, evidence}
    找不到返回 {"version": None, ...}。

    ⚠ 性能（2026-10-17）：**不整读日志**。见 `_scan_log_for_version` 的三条说明 ——
      分块命中即停 + 单文件只扫头部 + 按 (path, mtime, size) 记忆化。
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
        m, c = _scan_log_for_version(path)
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
