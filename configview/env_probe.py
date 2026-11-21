# -*- coding: utf-8 -*-
"""首次启动自动识别游戏目录 + 读版本号（2026-11-01，改进项 2）。

## 为什么单独成模块

用户要的是「全新环境里什么都不用填，直接能用」：程序放在游戏目录里
（或游戏目录的子文件夹里）就能自己认出来，并读出游戏 / loader / mod 的版本号。
这件事全是**纯路径推理 + 读文件头**，与 HTTP 无关，单独成模块才好单测
（`tests/test_env_probe.py` 直接在临时目录里造几种布局验证，不需要起服务）。

## 判定口径（实测依据）

- 游戏目录的判据：**(有 D2R.exe 或 D2RLoader.exe) 且 (有 Mods 或 d2rloader)**。
  只按 exe 判会把「随便一个放了 D2R.exe 备份的文件夹」当成游戏目录。
- 本机实测两种真实布局都要支持：
  1. exe 与游戏同目录（`H:\\gamess\\Diablo3.3\\D2R.exe`）；
  2. exe 在游戏目录的**子文件夹**里（`H:\\gamess\\Diablo3.3\\D2RLoader管理器\\`）。
  ⇒ 候选必须包含「exe 目录」「父目录」「exe 目录的子目录（一层）」。
- 多个候选都命中时按分数取最高，**不做模糊猜测**：分一样就按候选顺序取第一个，
  并把完整候选清单回传，界面上可以说明「为什么选它」。
"""
import json
import os
import sys

#: 认为「这是游戏」的可执行文件名（任一存在即算）
GAME_EXES = ("D2R.exe", "D2RLoader.exe")
#: 辅助标记（有其一说明这是 D2R 的安装/加载器目录）
MARKERS = ("Mods", "d2rloader")
#: 子目录扫描上限（防止在某个人盘根目录下扫几千个文件夹）
MAX_CHILD_SCAN = 60


def _norm(p):
    try:
        return os.path.normcase(os.path.abspath(p))
    except (ValueError, OSError, TypeError):
        return ""


def exec_dir():
    """程序自身所在目录（打包态 = exe 目录；源码态 = python 解释器目录）。"""
    try:
        return os.path.dirname(os.path.abspath(sys.executable))
    except (AttributeError, ValueError, OSError):
        return ""


def candidates(exe_path=None, cwd=None):
    """候选游戏目录（去重、保序）。

    顺序＝优先级：exe 目录 → 父目录 → exe 目录的子目录（一层）→ 工作目录。
    """
    base = os.path.dirname(os.path.abspath(exe_path)) if exe_path else exec_dir()
    out, seen = [], set()

    def add(p):
        if not p:
            return
        try:
            if not os.path.isdir(p):
                return
        except OSError:
            return
        k = _norm(p)
        if not k or k in seen:
            return
        seen.add(k)
        out.append(os.path.abspath(p))

    add(base)
    add(os.path.dirname(base))
    try:
        names = sorted(os.listdir(base))[:MAX_CHILD_SCAN] if base else []
    except OSError:
        names = []
    for name in names:
        add(os.path.join(base, name))
    add(cwd or os.getcwd())
    return out


def has_game_exe(path):
    return any(os.path.isfile(os.path.join(path, f)) for f in GAME_EXES)


def is_game_dir(path):
    """(有游戏 exe) 且 (有 Mods 或 d2rloader) —— 两个条件都要。"""
    if not path or not os.path.isdir(path):
        return False
    if not has_game_exe(path):
        return False
    return any(os.path.isdir(os.path.join(path, m)) for m in MARKERS)


def score(path):
    """命中分（越高越像完整安装）。只用于**排序**，不参与「是不是游戏」的判定。"""
    if not is_game_dir(path):
        return 0
    s = 0
    if os.path.isfile(os.path.join(path, "D2R.exe")):
        s += 4
    if os.path.isfile(os.path.join(path, "D2RLoader.exe")):
        s += 3
    if os.path.isdir(os.path.join(path, "Mods")):
        s += 2
    if os.path.isdir(os.path.join(path, "d2rloader")):
        s += 1
    # 有「目录形式的 mpq」的 mod 才算真在玩（本机 Eastern_Sun 就是）
    mods = os.path.join(path, "Mods")
    try:
        for name in sorted(os.listdir(mods))[:MAX_CHILD_SCAN]:
            d = os.path.join(mods, name)
            if not os.path.isdir(d):
                continue
            try:
                if any(fn.lower().endswith(".mpq") and
                       os.path.isdir(os.path.join(d, fn))
                       for fn in os.listdir(d)):
                    s += 2
                    break
            except OSError:
                continue
    except OSError:
        pass
    return s


def detect(exe_path=None, cwd=None):
    """探测游戏目录。

    返回 `{"ok", "path", "score", "candidates": [{"path","score","why"}]}`；
    找不到时 `ok=False` 且 `path=""`（调用方保留「未配置」引导，不猜）。
    """
    cands = candidates(exe_path, cwd)
    rows = []
    best, best_score = "", 0
    for p in cands:
        sc = score(p)
        why = []
        if sc:
            if os.path.isfile(os.path.join(p, "D2R.exe")):
                why.append("D2R.exe")
            if os.path.isfile(os.path.join(p, "D2RLoader.exe")):
                why.append("D2RLoader.exe")
            if os.path.isdir(os.path.join(p, "Mods")):
                why.append("Mods")
            if os.path.isdir(os.path.join(p, "d2rloader")):
                why.append("d2rloader")
        rows.append({"path": p, "score": sc, "why": why})
        if sc > best_score:
            best, best_score = p, sc
    return {"ok": bool(best), "path": best, "score": best_score,
            "candidates": rows}


# ---------------------------------------------------------------------------
# 版本号
# ---------------------------------------------------------------------------
def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def mod_info_path(game_dir, mod_name):
    """找某个 mod 的 modinfo.json。

    两种布局都认（实测两种都存在）：
      `<Mods>\\<mod>\\<任意>.mpq\\modinfo.json`   ← 本机 Eastern_Sun / D2RMM 都是这种
      `<Mods>\\<mod>\\modinfo.json`
    """
    if not game_dir or not mod_name:
        return ""
    base = os.path.join(game_dir, "Mods", mod_name)
    if not os.path.isdir(base):
        return ""
    try:
        for name in sorted(os.listdir(base)):
            d = os.path.join(base, name)
            if name.lower().endswith(".mpq") and os.path.isdir(d):
                p = os.path.join(d, "modinfo.json")
                if os.path.isfile(p):
                    return p
    except OSError:
        pass
    p = os.path.join(base, "modinfo.json")
    return p if os.path.isfile(p) else ""


def mod_save_path(game_dir, mod_name):
    r"""modinfo.json 的 ``savepath`` → 存档目录绝对路径；没有则 ""。

    路径规则（D2R 官方）：存档在
    ``%USERPROFILE%\Saved Games\Diablo II Resurrected\mods\<savepath>\``，
    savepath 与版本号写在同一个 modinfo.json（如 Eastern_Sun："Eastern_Sun_Resurrected/"）。

    防御：savepath 是 mod 作者写的，规范化后**必须仍在 ...\mods 目录内**
    （拒绝 `..\..\` 越界写法），否则返回 ""。
    """
    p = mod_info_path(game_dir, mod_name)
    if not p:
        return ""
    d = _read_json(p)
    sp = str(d.get("savepath") or "").strip().strip("/\\")
    if not sp:
        return ""
    base = os.path.join(os.path.expanduser("~"), "Saved Games",
                        "Diablo II Resurrected", "mods")
    target = os.path.normpath(os.path.join(base, sp))
    if not target.lower().startswith(base.lower() + os.sep):
        return ""
    return target


def mod_version(game_dir, mod_name):
    """读 mod 版本。

    返回 `{"name","found","version","source","path"}`。
    `found=False` 有两种情况要区分：**没有 modinfo.json** 与 **有但没 version 字段**
    （实测 D2RMM 就是后者）—— 界面分别显示「未标注」与「未找到」。
    """
    out = {"name": mod_name or "", "found": False, "version": "",
           "source": "", "path": ""}
    p = mod_info_path(game_dir, mod_name)
    if not p:
        return out
    out["path"] = p
    d = _read_json(p)
    v = d.get("version")
    if v in (None, ""):
        out["source"] = "modinfo.json（无 version 字段）"
        return out
    out["found"] = True
    out["version"] = str(v)
    out["source"] = "modinfo.json"
    return out


def file_version(path):
    """读可执行文件的产品版本号（复用 versioning；读不到返回 ""）。"""
    if not path or not os.path.isfile(path):
        return ""
    try:
        from configview import versioning
        return versioning.read_file_version(path) or ""
    except Exception:
        return ""


def env_summary(game_dir, mod_name=None):
    """一次性汇总「游戏 / loader / mod」三段版本号（供 `/api/player/env` 用）。"""
    g = game_dir or ""
    d2r = os.path.join(g, "D2R.exe") if g else ""
    ldr = os.path.join(g, "D2RLoader.exe") if g else ""
    mod = mod_version(g, mod_name or "")
    return {
        "game_dir": g,
        "configured": bool(g and os.path.isdir(g)),
        "d2r_exe": d2r if d2r and os.path.isfile(d2r) else "",
        "loader_exe": ldr if ldr and os.path.isfile(ldr) else "",
        "d2r_version": file_version(d2r),
        "loader_version": file_version(ldr),
        "mod": mod,
    }
