# -*- coding: utf-8 -*-
"""模组源包（`mods-src/`）的扫描 + 导入。

## 2026-12-12：合并部署已下线（T16）

这个模块原来还有一整套「合并部署」：把多个源 mod 按顺序叠成一个独立产物
`<游戏目录>/Mods/管理器合并mod/`（D2RMM 那套模型）。**已确认下线**，原因：

- 那套能力（`deploy` / `build_plan` / `restore_last`）**至今零引用** ——
  没有 API 端点、没有前端调用，59 项单测全过但从未接线；
- 在用的方案是 `modwall.py` 的「从 mod 就地叠加」：不生成产物，
  直接改主 mod 自己的文件并把原件备份到 `Mods/_launcher_backups/`；
- 两套并存时，同一个包可能被两边各管一份、各自记账，玩家分不清该用哪个。

保留的部分（都还在用）：
- `scan_mods()` —— 列 `mods-src/` 里每个包的形态（data / packed / d2rloader）
- `import_upload()` + `_extract()` —— 把拖进来的 zip/7z/rar 落地成 `mods-src/<名字>/`
- `stale_keys()` / `prune_stale()` —— 清理指向已不存在源的残留记录（T16-a）
- `src_root` / `ensure_src` / `state_path` / `load_state` / `save_state`

要「多个包同时生效」请用 `modwall.py`：勾选多个从 mod → 部署 → 它按顺序叠加，
原文件全部进备份，可一键全部还原。

## 历史（保留说明，避免以后重复踩坑）

D2RLoader 一次只加载**一个** mod（`-mod <名字>`），所以「多个 mod 同时生效」
理论上需要合并成一个产物。但实测玩家真正需要的是「在现有主 mod 上改几个文件」，
`modwall` 的就地叠加已经覆盖了这个诉求，且不需要额外产物、不需要重新选 mod。
"""
import json
import os
import shutil
import time

SRC_DIRNAME = "mods-src"
STATE_NAME = "mods-page.json"
DEPLOY_NAME = "mods-deploy.json"      # 只读（旧的部署记录，供界面说明历史）
BACKUP_SUBDIR = os.path.join("backups", "mods-deploy")
DEFAULT_OUTPUT = "管理器合并mod"


# ---------------------------------------------------------------------------
# 路径与状态
# ---------------------------------------------------------------------------
def src_root(data_dir):
    return os.path.join(data_dir, SRC_DIRNAME)


def ensure_src(data_dir):
    p = src_root(data_dir)
    os.makedirs(p, exist_ok=True)
    return p


def state_path(data_dir):
    return os.path.join(data_dir, STATE_NAME)


def load_state(data_dir):
    """读页面状态。**任何损坏都退回默认值**，不让一个坏 json 把整页干掉。"""
    st = {}
    p = state_path(data_dir)
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                st = json.load(f) or {}
        except (OSError, ValueError):
            st = {}
    if not isinstance(st, dict):
        st = {}
    st.setdefault("order", [])
    st.setdefault("enabled", {})
    st.setdefault("sections", [])      # [{"id","title","before"}]（before = 插在哪个 mod 之前）
    st.setdefault("config", {})        # {mod 名: 源目录里的参数值}（C 阶段用）
    st.setdefault("output", DEFAULT_OUTPUT)
    st.setdefault("collapse", {})      # {section id: bool}
    return st


def save_state(data_dir, st):
    p = state_path(data_dir)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return True


# ---------------------------------------------------------------------------
# 扫描源 mod
# ---------------------------------------------------------------------------
def _dir_usage(path):
    n = 0
    size = 0
    for base, _d, files in os.walk(path):
        for fn in files:
            n += 1
            try:
                size += os.path.getsize(os.path.join(base, fn))
            except OSError:
                pass
    return n, size


def _find_data_root(mod_dir):
    """源 mod 的 data 树在哪。返回 (data_root 或 None, 形态说明)。

    两种合法布局（与 D2RMM 一致）：
      `<mod>/data/…`               ← 松散
      `<mod>/<任意名字>.mpq/data/…` ← 目录形式的 mpq
    """
    cand = os.path.join(mod_dir, "data")
    if os.path.isdir(cand):
        return cand, "data"
    try:
        names = sorted(os.listdir(mod_dir))
    except OSError:
        names = []
    for fn in names:
        d = os.path.join(mod_dir, fn)
        if fn.lower().endswith(".mpq") and os.path.isdir(d):
            sub = os.path.join(d, "data")
            if os.path.isdir(sub):
                return sub, fn
    return None, ""


def scan_mods(data_dir):
    """扫 `<数据目录>/mods-src/` 下的每个子文件夹 = 一个 mod。"""
    root = src_root(data_dir)
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root), key=lambda s: s.lower()):
        d = os.path.join(root, name)
        if not os.path.isdir(d):
            continue
        data_root, shape = _find_data_root(d)
        has_d2rl = os.path.isdir(os.path.join(d, "d2rloader"))
        mod_json = os.path.join(d, "mod.json")
        try:
            packed = [fn for fn in os.listdir(d)
                      if fn.lower().endswith(".mpq")
                      and os.path.isfile(os.path.join(d, fn))]
        except OSError:
            packed = []
        n, size = _dir_usage(d)
        kinds = []
        if data_root:
            kinds.append("data")
        if has_d2rl:
            kinds.append("d2rloader")
        if packed:
            kinds.append("packed")
        if os.path.isfile(mod_json):
            kinds.append("d2rmm")
        out.append({
            "name": name,
            "path": d,
            "kinds": kinds,
            "shape": shape,                  # "data" 或 "<x>.mpq"
            "data_root": data_root or "",
            "has_d2rloader": has_d2rl,
            "has_mod_json": os.path.isfile(mod_json),
            "packed": packed,                # 打包的 .mpq（v1 不解包，如实报告）
            "file_count": n,
            "size": size,
            # 版本：D2RMM 的 mod.json 里有，读不到就空（界面显示「未标注」）
            "version": _mod_json_field(mod_json, "version"),
            "author": _mod_json_field(mod_json, "author"),
        })
    return out


def _mod_json_field(path, field):
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return str(d.get(field) or "")
    except (OSError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# 状态对账（T16-a：清掉指向已不存在源的残留记录）
# ---------------------------------------------------------------------------
def order_of(state, mods):
    """有效顺序：状态里的顺序 → 补上新出现的（放最后）→ 去掉已不存在的。"""
    names = [m["name"] for m in mods]
    order = [n for n in (state.get("order") or []) if n in names]
    order += [n for n in names if n not in order]
    return order


def stale_keys(state, mods):
    """状态里指向**已不存在**的源的键（T16-a）。

    真实数据（2026-12-12）：`mods-page.json` 的 `enabled` 有 9 项，
    **没有一个**还在 `mods-src` 里 —— 旧包整套换成了新的 11 个，名字全不同。
    这类残留记录本身不致命（`order_of` 会把它们过滤掉，部署不会崩），但：

    1. 界面上会一直显示一堆「目录不存在」的噪音，玩家以为坏了；
    2. 其中若有一条恰好叫**主 mod 名**（如 `Eastern_Sun_Resurrected`），
       一旦该名字真的出现在 `mods-src`，链路 B 会把它当源包叠进产物 ——
       产物里会多一份主 mod 的完整数据（几千文件、几 GB）；
    3. 玩家勾了也部署不出东西，只能靠手动改 json 清掉。

    返回 `{"enabled": [...], "order": [...]}`（各自里的事已不存在的名字）。
    """
    names = {m["name"] for m in mods}
    return {
        "enabled": sorted(n for n in (state.get("enabled") or {})
                          if n not in names),
        "order": [n for n in (state.get("order") or []) if n not in names],
    }


def prune_stale(state, mods):
    """把 `stale_keys` 指出的残留记录清掉（只改状态，不碰磁盘）。返回清掉的条数。"""
    sk = stale_keys(state, mods)
    n = 0
    for name in sk["enabled"]:
        (state.get("enabled") or {}).pop(name, None)
        n += 1
    if sk["order"]:
        state["order"] = [x for x in (state.get("order") or [])
                          if x not in sk["order"]]
        n += len(sk["order"])
    # sections / collapse 里也可能留着同名 key（界面分节），一并清
    for key in ("collapse",):
        d = state.get(key)
        if isinstance(d, dict):
            for name in sk["enabled"]:
                d.pop(name, None)
    return n


# 拖拽导入（2026-10-25）
# ---------------------------------------------------------------------------
#: 我们能解的压缩包。`.rar` 靠**外部** 7-Zip / WinRAR（纯 Python 没有可靠实现）。
ARCHIVE_EXT = (".zip", ".7z", ".rar")
#: 「看起来是压缩包」的扩展名（含我们不支持的）—— 这种单文件要**明确说解不开**，
#: 而不是当散文件塞进一个叫「导入的模组」的目录里（那会让人以为导成功了）。
ARCHIVE_LIKE = (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".cab")
#: 顶层就叫这些名字时，说明用户拖的是「mod 的**内容**」而不是「mod 文件夹」
_CONTENT_TOP = ("data", "d2rloader", "mod.json", "mod.js", "mod.ts")


def _unique_dir(root, name):
    """在 `root` 下要一个不冲突的目录名（同名已存在就加 ` (2)`）。

    **绝不覆盖**已有的源 mod —— 用户可能是拖了个新版本，覆盖会把旧的吃掉
    （我们又没有"源 mod 备份"这一层）。宁可他看到两条、自己删一条。
    """
    name = (name or "导入的模组").strip().strip(".")
    safe = "".join(c for c in name if c not in r'\/:*?"<>|').strip() or "导入的模组"
    p = os.path.join(root, safe)
    if not os.path.exists(p):
        return p, safe
    i = 2
    while True:
        cand = "%s (%d)" % (safe, i)
        p = os.path.join(root, cand)
        if not os.path.exists(p):
            return p, cand
        i += 1


_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def find_extractor():
    """找能解 .rar 的外壳工具。返回 `(kind, exe_path)`；找不到返回 `(None, "")`。

    为什么必须用外部程序：`.rar` 没有可用的纯 Python 实现（`rarfile` 底下也要
    `unrar` 二进制；RAR5 更是如此）。本机实测 **7-Zip 解中文名的 rar 是正确的**
    （Windows 自带的 bsdtar 也能读、但中文名会变成乱码，所以只把它当最后手段之外的说明）。
    """
    names = ("7z.exe",)
    cands = []
    for env in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            cands += [os.path.join(base, "7-Zip", n) for n in names]
    cands += [r"C:\Program Files-Zipz.exe",
              r"C:\Program Files (x86)-Zipz.exe"]
    for p in cands:
        if os.path.isfile(p):
            return "7z", p
    for n in ("7z", "7za"):
        p = shutil.which(n)
        if p:
            return "7z", p
    for env in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if not base:
            continue
        q = os.path.join(base, "WinRAR", "UnRAR.exe")
        if os.path.isfile(q):
            return "unrar", q
        q = os.path.join(base, "WinRAR", "WinRAR.exe")
        if os.path.isfile(q):
            return "winrar", q
    return None, ""


def find_bsdtar():
    """Windows 自带的 `tar.exe`（bsdtar/libarchive）。**能读 rar**，但中文名会乱码。

    2026-10-25 实测：本机 `C:/Windows/System32/tar.exe` 能列出并解开 rar，
    只是文件名按 UTF-8 解释 cp936 的字节 → 变成 `U+FFFD` 乱码（**内容完好**，
    D2R 的那些 `data/global/...` 路径都是 ASCII，所以功能不受影响）。
    因此把它当**没装 7-Zip 时的兜底**，并在导入时用压缩包名兜住乱码的顶层目录名。
    """
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    p = os.path.join(root, "System32", "tar.exe")
    return p if os.path.isfile(p) else ""


def _extract_bsdtar(path, dest):
    import subprocess
    exe = find_bsdtar()
    if not exe:
        return False, "系统没有 tar.exe"
    try:
        r = subprocess.run([exe, "-xf", path, "-C", dest],
                           capture_output=True, timeout=300,
                           creationflags=_NO_WINDOW)
    except OSError as ex:
        return False, "调用 tar.exe 失败：%s" % ex
    except subprocess.TimeoutExpired:
        return False, "解压超时（超过 5 分钟）"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        tail = tail.splitlines()[-1] if tail else ("退出码 %d" % r.returncode)
        return False, "解压失败：%s" % tail
    return True, ""


def _extract_external(path, dest):
    """用外部工具解到 dest。返回 `(ok, note)`。"""
    import subprocess
    kind, exe = find_extractor()
    if not kind:
        # ★ 兜底：Windows 自带 bsdtar（能解 rar，中文名会乱 → 由调用方用包名兜住）
        ok, why = _extract_bsdtar(path, dest)
        if ok:
            return True, ""
        return False, ("没找到 7-Zip / WinRAR，系统自带 tar.exe 也没解开（%s）。"
                       "装一个 7-Zip（免费）后重试，或先解压成文件夹再拖" % why)
    if kind == "7z":
        cmd = [exe, "x", "-y", "-o" + dest, "--", path]
    elif kind == "unrar":
        cmd = [exe, "x", "-y", path, dest + os.sep]
    else:
        cmd = [exe, "x", "-ibck", "-y", path, dest + os.sep]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=300,
                           creationflags=_NO_WINDOW)
    except OSError as ex:
        return False, "调用 %s 失败：%s" % (os.path.basename(exe), ex)
    except subprocess.TimeoutExpired:
        return False, "解压超时（超过 5 分钟）"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        tail = tail.splitlines()[-1] if tail else ("退出码 %d" % r.returncode)
        return False, "解压失败：%s" % tail
    return True, ""


def _extract(path, dest):
    """解 .zip / .7z / .rar 到 dest。返回 True=成功；不支持的类型返回 False。"""
    low = path.lower()
    if low.endswith(".zip"):
        try:
            import zipfile
            with zipfile.ZipFile(path) as zf:
                base = os.path.realpath(dest)
                for m in zf.infolist():
                    # ★ zip-slip 防护：任何成员落点必须仍在 dest 里
                    tgt = os.path.realpath(os.path.join(dest, m.filename))
                    if not (tgt == base or tgt.startswith(base + os.sep)):
                        raise ValueError("压缩包里有非法路径：%s" % m.filename)
                zf.extractall(dest)
            return True, ""
        except ValueError as ex:
            return False, str(ex)
        except Exception:                 # noqa: BLE001  坏包/加密 → 交给外部工具再试
            return _extract_external(path, dest)
    if low.endswith(".7z"):
        try:
            import py7zr
            with py7zr.SevenZipFile(path, "r") as zf:
                zf.extractall(dest)
            return True, ""
        except Exception:                 # noqa: BLE001  py7zr 版本差异/坏包 → 外部工具
            return _extract_external(path, dest)
    if low.endswith(".rar"):
        return _extract_external(path, dest)
    return False, "不支持的压缩格式（当前支持 .zip / .7z / .rar）"


def import_upload(data_dir, base, saved, rel, name_hint=""):
    """把**一次拖拽上传**落地成 `mods-src/<名字>/`。

    `base` / `saved` / `rel` 来自 `api._save_uploads()` + `_parse_rel_paths()`：
    `base` 是本次请求专属的临时目录，`rel` 是每个文件要落的相对路径。

    三种形态都接：
      ① 拖**文件夹**（rel 带 `/`）→ 顶层目录名当 mod 名，整棵树搬进 `mods-src/<名>/`；
      ② 拖**单个压缩包**（.zip/.7z）→ 解开后若只有一个顶层目录就用它，否则用包名；
      ③ 拖**若干散文件** → 用 `name_hint`（或「导入的模组」）建一个目录收进去。

    **同名不覆盖**：已存在就叫 `<名> (2)`，并在返回值里如实说明。
    """
    import tempfile
    rel = rel or []
    norm = [str(p).replace("\\", "/") for p in rel if p]
    name_hint = (name_hint or "").strip()
    tmp = ""
    note = ""
    try:
        tops = [p.split("/")[0] for p in norm if "/" in p]
        tree = bool(tops) and tops[0].lower() not in _CONTENT_TOP
        if tree:
            # ① 目录树：顶层目录 = mod 名
            root = os.path.join(base, tops[0])
            name = name_hint or tops[0]
        elif norm and tops and tops[0].lower() in _CONTENT_TOP:
            # 用户拖的是 mod 的**内容**（data/… 直接在顶层）→ 包一层新目录
            root = base
            name = name_hint or "导入的模组"
            note = "拖入的是 mod 的内容（顶层就是 data/ 等），已新建目录收进去"
        elif len(saved) == 1 and saved[0].lower().endswith(ARCHIVE_EXT):
            # ② 压缩包
            tmp = tempfile.mkdtemp(prefix="modimp-")
            try:
                ok, why = _extract(saved[0], tmp)
            except Exception as ex:              # noqa: BLE001
                return {"ok": False,
                        "error": "解压失败：%s: %s" % (type(ex).__name__, ex)}
            if not ok:
                return {"ok": False,
                        "error": "这个压缩包解不开：%s" % (why or "未知原因")}
            ents = [x for x in os.listdir(tmp) if not x.startswith(".")]
            if len(ents) == 1 and os.path.isdir(os.path.join(tmp, ents[0])):
                root = os.path.join(tmp, ents[0])
                top = ents[0]
                if "�" in top:
                    # ★ 没装 7-Zip、用系统 tar.exe 解的：中文名会变成 U+FFFD。
                    #   内容没坏（游戏路径都是 ASCII），但目录名难看且不可预测 →
                    #   用**压缩包名**给它命名（这个我们手上是准确的）。
                    name = name_hint or os.path.splitext(
                        os.path.basename(saved[0]))[0]
                    note = ("系统自带解压器会把中文名解成乱码，已按压缩包名命名为「%s」"
                            "（内容不受影响）" % name)
                else:
                    name = name_hint or top
            else:
                root = tmp
                name = name_hint or os.path.splitext(
                    os.path.basename(saved[0]))[0]
        elif len(saved) == 1 and saved[0].lower().endswith(ARCHIVE_LIKE):
            # ②b 看起来是压缩包但我们解不开（.rar/.tar/…）→ 明确拒绝
            return {"ok": False,
                    "error": "这个压缩包解不开（当前支持 .zip / .7z；"
                             "%s 请先解压成文件夹再拖）"
                             % os.path.splitext(saved[0])[1].lower()}
        else:
            # ③ 散文件
            root = base
            name = name_hint or "导入的模组"
            note = "拖入的是散文件，已新建目录收进去"

        if not os.path.isdir(root):
            return {"ok": False, "error": "没读到可导入的内容"}
        src = ensure_src(data_dir)
        dest, final_name = _unique_dir(src, name)
        if os.path.realpath(root) == os.path.realpath(dest):
            return {"ok": False, "error": "源与目标同一个目录，已取消"}
        shutil.copytree(root, dest)
        if final_name != name:
            note = ((note + "；") if note else "") + \
                "同名已存在，本次存为「%s」" % final_name
        data_root, shape = _find_data_root(dest)
        kinds = []
        if data_root:
            kinds.append("data")
        if os.path.isdir(os.path.join(dest, "d2rloader")):
            kinds.append("d2rloader")
        if os.path.isfile(os.path.join(dest, "mod.json")):
            kinds.append("d2rmm")
        n, size = _dir_usage(dest)
        return {"ok": True, "name": final_name, "path": dest,
                "files": n, "size": size, "kinds": kinds, "note": note,
                "shape": shape}
    except OSError as ex:
        return {"ok": False, "error": "写入失败：%s" % ex}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
