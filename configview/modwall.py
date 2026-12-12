# -*- coding: utf-8 -*-
"""主 mod + 从 mod 的「就地叠加」（2026-11-01，改进项 3 · 用户拍板 Q1=B 全面替换）。

## 为什么换模型

旧模型是把 `数据目录\\mods-src\\*` **合并成一个新产物 mod**
（`Mods\\管理器合并mod`），再让启动链路 `-mod 管理器合并mod`。问题：
- 多出一个和真实 mod 平级的产物，玩家分不清哪个是"我的 mod"；
- 每次改动都要整体重新叠一遍，4GB 级的包非常慢；
- 出问题要回滚只能整包回滚。

新模型：**主 mod 就是 `Mods\\<名字>` 那个真实 mod**（路径引用，不复制），
从 mod 的 `data\\**` 按顺序**就地叠加**进主 mod 的 data 根。

```
<Mods>\\Eastern_Sun_Resurrected\\          ← 主 mod（真实 mod，启动时 -mod 它）
    Eastern_Sun_Resurrected.mpq\\
        data\\**                          ← data 落点
         modinfo.json                     ← 版本来源
    d2rloader\\{config,plugins,patches}\\  ← 本期不叠加（见 §不做）
```

## 可精确撤销的关键：账本 + 基线备份

不能靠「反向执行上一次部署」（顺序一乱就还原错）。这里维护
**「文件 → 来源层栈」**的账本 `modwall.json`：

```jsonc
{
  "main": "Eastern_Sun_Resurrected",
  "from": [{"name": "汉化", "path": "...", "enabled": true, "order": 1}, ...],
  // ★ 2026-11-08：账本**按主 mod 分开存**。换主 mod 不再共用一份记录，
  //   否则换过去之后永远显示"已经是最新状态"（详见「状态（账本）」一节）。
  "mains": {
    "Eastern_Sun_Resurrected": {
      "last_deploy": "20261101-0110",
      "files": {
        "data/local/lng/strings/bnet.json": {"chain": ["汉化"], "base": "20261101-0110"},
        "data/hd/.../head_lod0.model":      {"chain": ["法师变2B"], "base": null}
      }
    }
  },
  "files": { ... }        // = mains[main].files 的镜像（只为兼容旧的读写方）
}
```

- `chain` = 这个相对路径当前被哪些从 mod 覆盖（按顺序，最后一个赢）。
- `base` = 首次覆盖前把**主 mod 原文件**搬进备份目录的那一批时间戳；
  `null` 表示主 mod 本来没有这个文件（撤销 = 删除）。

部署 = 算目标态 → 与账本求差集 → **只动差异文件** → 写清单 → 更新账本。
所以同一组勾选再点一次部署是 **0 个动作**（幂等）。

## 备份（用户要求：在 mods 目录下生成对应备份文件夹 + 说明文件）

```
<Mods>\\_launcher_backups\\<主mod>\\<时间戳>\\
    files\\<相对路径>     ← 被替换的原文件（同盘 rename 搬进来：瞬时、零额外空间）
    manifest.json        ← 机器可读：每个文件的动作/来源
    说明.txt              ← 人可读：替换 N 个、新增 M 个、删除 K 个 + 逐条清单
```

⚠️ **必须用 rename 而不是 copy**：主 mod 实测 4050MB、8 个从 mod 合计 1.7GB，
复制式备份会多占几 GB 且耗时几分钟；同盘 `os.replace` 是瞬时的。
"""
import json
import os
import re
import shutil
import time

STATE_NAME = "modwall.json"
BACKUP_DIRNAME = "_launcher_backups"
BACKUP_FILES = "files"
MANIFEST_NAME = "manifest.json"
NOTE_NAME = "说明.txt"

#: ★ 2026-11-08：账本按主 mod 分开存（`mains.<名字>`）。
#: 见下面「状态（账本）」一节的长注释：全局一份账本换主 mod 后会永久卡在
#: 「已经是最新状态」，玩家再怎么点部署都不会真的写文件。
MAINS_KEY = "mains"

#: mtime 比较容差（纳秒）。FAT/exFAT 的时间戳粒度是 2 秒，
#: 严格相等会让「部署→再部署」永远判成不一致（每次白拷一遍几 GB）。
MTIME_TOLERANCE_NS = 2_000_000_000

#: 从 mod 里要叠加的子树（只做 data；d2rloader 的 config/plugins 覆盖风险太大，见模块头）
DATA_DIRNAME = "data"


# ---------------------------------------------------------------------------
# 路径工具
# ---------------------------------------------------------------------------
def _norm(p):
    try:
        return os.path.normcase(os.path.abspath(p))
    except (ValueError, OSError, TypeError):
        return ""


def is_under(path, root):
    """`path` 是否在 `root` 之内（含自身）。用 commonpath，跨盘符返回 False。"""
    if not path or not root:
        return False
    try:
        a = os.path.abspath(path)
        b = os.path.abspath(root)
        return os.path.normcase(os.path.commonpath([a, b])) == os.path.normcase(b)
    except (ValueError, OSError):
        return False


def mods_root(game_dir):
    return os.path.join(game_dir, "Mods") if game_dir else ""


def main_mod_dir(game_dir, name):
    return os.path.join(mods_root(game_dir), name) if (game_dir and name) else ""


def backup_root(game_dir, main_name):
    return os.path.join(mods_root(game_dir), BACKUP_DIRNAME, main_name) \
        if (game_dir and main_name) else ""


def data_root_of(mod_dir):
    """一个 mod 目录的 data 根（两种布局都认，与 `mods_page` 同一口径）。

    返回 (data_root, shape)；找不到返回 ("", "")。
    """
    if not mod_dir or not os.path.isdir(mod_dir):
        return "", ""
    cand = os.path.join(mod_dir, DATA_DIRNAME)
    if os.path.isdir(cand):
        return cand, "data"
    try:
        names = sorted(os.listdir(mod_dir))
    except OSError:
        names = []
    for fn in names:
        d = os.path.join(mod_dir, fn)
        if fn.lower().endswith(".mpq") and os.path.isdir(d):
            sub = os.path.join(d, DATA_DIRNAME)
            if os.path.isdir(sub):
                return sub, fn
    return "", ""


def direct_targets(mod_dir, main_name, main_dir=None):
    """直写包的文件落点，**带安全校验**。返回 `(files, errors)`。

    `files = [{rel, src}]`，`rel` 相对**游戏目录**（`Mods/<主mod>/…`）。

    ## 为什么必须校验，而不只是拼路径

    直写包能写到 `Mods/<任意名字>/…`。如果包里写的是**另一个 mod** 的名字
    （或玩家改过目录名导致对不上），不校验就会把文件写进别的 mod ——
    那是别人的数据，改坏了没法解释。三条硬规则：

    1. `Mods/` 之后的第一段必须 **== 当前主 mod 名**（大小写不敏感）；
    2. 落点必须真的在主 mod 目录**之内**（`commonpath` 判，防 `..` 逃逸）；
    3. 目标目录必须已存在（不替玩家凭空造一个 mod 目录 —— 那多半是包做错了）。
    """
    rel_root, target = direct_root_of(mod_dir)
    if not target:
        return [], [{"why": "不是直写包（顶层没有唯一的 Mods/<mod>/ 目录）"}]
    if main_name and target.casefold() != str(main_name).casefold():
        return [], [{"why": "包的目标 mod 是「%s」，与当前主 mod「%s」不一致，"
                            "不写（避免改到别的 mod）" % (target, main_name)}]
    if main_dir and not os.path.isdir(main_dir):
        return [], [{"why": "主 mod 目录不存在：%s" % main_dir}]

    root_norm = os.path.normcase(os.path.abspath(main_dir)) if main_dir else ""
    out, errors = [], []
    for rel, full in direct_files(mod_dir, rel_root):
        if not root_norm:
            break
        # rel 形如 `Mods/<mod>/...` —— 去掉前两段后应落在主 mod 目录内
        parts = rel.split("/")
        if len(parts) < 3:
            errors.append({"rel": rel, "why": "包内路径层级异常"})
            continue
        dest = os.path.join(main_dir, *parts[2:])
        try:
            if os.path.commonpath([root_norm,
                                   os.path.normcase(os.path.abspath(dest))]) \
                    != root_norm:
                errors.append({"rel": rel, "why": "落点逃出了主 mod 目录"})
                continue
        except ValueError:
            errors.append({"rel": rel, "why": "落点与主 mod 不在同一盘符"})
            continue
        out.append({"rel": rel, "src": full, "dest": dest})
    return out, errors


def count_files(root):
    n = 0
    for _base, _dirs, files in os.walk(root):
        n += len(files)
    return n


# ---------------------------------------------------------------------------
# T17：直写包（直接替换主 mod 里插件自己的文件）
# ---------------------------------------------------------------------------
#: 直写包的顶层目录名。包内结构 `Mods/<主mod>/<任意层级>` →
#: 原样映射到 `<游戏目录>/Mods/<主mod>/<任意层级>`。
DIRECT_TOP = "Mods"


def direct_root_of(mod_dir):
    """识别「直写包」：顶层是 `Mods\\<某mod>\\` 的包。返回 (相对根, 目标 mod 名)。

    ## 这是哪一类包（2026-12-12 用户提出）

    此前是**手动**把 `d2rloader\\plugins\\<插件>\\` 下的图标拷进主 mod —— 不改 `data\\`，
    而是直接替换**插件自己的文件**（wiki 插件 700 张 png）。这类包既没有 `data\\`
    也没有 `<名字>.mpq\\data\\`，所以 `data_root_of()` 认不出、链路 A 与 B 都看不见它。

    ## 返回语义

    - `(rel_root, target_mod)`：`rel_root` 是「`Mods\\<target_mod>\\` 之后」的相对前缀
      （包内若就是 `Mods\\<mod>\\` 本身则返回 `""`）；`target_mod` 是目标 mod 名。
    - `("", "")`：不是直写包。

    ⚠ 只认**恰好一层** `Mods\\<名字>\\`：更深（`Mods\\A\\B\\`）不猜 —— 那更可能是
    玩家多套了一层目录，猜错就会把文件写到莫名其妙的地方。
    """
    if not mod_dir or not os.path.isdir(mod_dir):
        return "", ""
    top = os.path.join(mod_dir, DIRECT_TOP)
    if not os.path.isdir(top):
        return "", ""
    try:
        names = [n for n in sorted(os.listdir(top))
                 if os.path.isdir(os.path.join(top, n)) and not n.startswith(".")]
    except OSError:
        return "", ""
    if len(names) != 1:
        return "", ""           # 0 个或多个 mod → 不知道写谁，不猜
    return "", names[0]


def direct_files(mod_dir, rel_prefix=""):
    """直写包要写的文件：`(包内相对路径, 绝对路径)`，相对路径**已含 `Mods/<mod>/`**。

    返回的相对路径就是目标相对 `<游戏目录>` 的路径，例如：
    `Mods/Eastern_Sun_Resurrected/d2rloader/plugins/esr-wiki-overlay/images/x.png`

    这样落点统一为 `os.path.join(game_dir, rel)`，与链路 A 的「相对主 mod data 根」
    不同 —— 直写包可能写 `d2rloader/` 之外的任何位置（虽然实际只写插件目录），
    所以这里给的是**相对游戏目录**的完整路径，由调用方做安全校验。
    """
    _rel, target = direct_root_of(mod_dir)
    if not target:
        return []
    base = os.path.join(mod_dir, DIRECT_TOP, target)
    if rel_prefix:
        base = os.path.join(base, rel_prefix.replace("/", os.sep))
    if not os.path.isdir(base):
        return []
    out = []
    for r, _ds, fs in os.walk(base):
        for fn in fs:
            full = os.path.join(r, fn)
            # ★ 相对 **包根**（不是 `包根/Mods`）——必须带 `Mods/` 这一段，
            #   否则落点会变成 `<游戏>/<主mod>/d2rloader/…`（少一层，写错位置）。
            rel_in_mod = os.path.relpath(full, mod_dir).replace(os.sep, "/")
            out.append((rel_in_mod, full))
    return out


def iter_tree(root):
    """产出 (相对路径, 绝对路径)，相对路径统一用 `/`。"""
    for base, _dirs, files in os.walk(root):
        for fn in files:
            full = os.path.join(base, fn)
            yield os.path.relpath(full, root).replace("\\", "/"), full


# ---------------------------------------------------------------------------
# 状态（账本）
# ---------------------------------------------------------------------------
# ★ 2026-11-08 用户报「部署从 mod 后更换新的主 mod，部署状态不更新，依旧停在
#   『已部署』，于是点部署什么也不做，文件再也没真的部署进去」。
#
# 旧实现是**全局一份** `files`，它只对「当时那个主 mod」成立。于是有两种触发：
#   1. 换主 mod（换目录 / 装了新版本的同名 mod / 被别的入口改掉 main）：
#      账本还是旧的，`plan()` 拿账本一比 → 0 个动作 → 界面「已经是最新状态」，
#      部署按钮直接变灰，**永远**不会再写文件；
#   2. 主 mod 被同名新版本整体替换：账本里的文件在磁盘上早没了，症状一模一样。
#
# 两条一起修：
#   1. 账本按主 mod 分开存（`mains.<名字>.files`），换主 mod 各用各的账本；
#      顶层 `files`/`last_deploy` 保留为「当前主 mod 的镜像」（旧的读写方不用改）。
#   2. `plan()` 不再只信账本，**逐个文件跟磁盘对账**（尺寸 + mtime）：
#      磁盘上的文件不在、或不是上次部署的那一份 → 重新部署，而不是报"没事可做"。
# ---------------------------------------------------------------------------
def state_path(data_dir):
    return os.path.join(data_dir, STATE_NAME)


def _mains(st):
    m = st.get(MAINS_KEY)
    if not isinstance(m, dict):
        m = {}
        st[MAINS_KEY] = m
    return m


def _clean_entry(ent):
    if not isinstance(ent, dict):
        ent = {}
    if not isinstance(ent.get("files"), dict):
        ent["files"] = {}
    if not isinstance(ent.get("last_deploy"), str):
        ent["last_deploy"] = ""
    return ent


def peek_ledger(st, main=None):
    """只读取某个主 mod 的账本条目（不存在时给一份空条目，**不改 state**）。"""
    name = (st.get("main") or "") if main is None else (main or "")
    ent = _mains(st).get(name)
    return _clean_entry(dict(ent)) if isinstance(ent, dict) else \
        {"files": {}, "last_deploy": ""}


def ledger_of(st, main=None):
    """取（必要时**在内存里**建）某个主 mod 的账本条目。

    读路径（`/api/modwall`）也会调它 —— 只有 `save_state()` 会落盘，
    所以读一次不会把状态文件写脏。
    """
    name = (st.get("main") or "") if main is None else (main or "")
    ent = _clean_entry(_mains(st).get(name))
    _mains(st)[name] = ent
    return ent


def ledger_files(st, main=None):
    return ledger_of(st, main)["files"]


def _sync_top(st):
    """顶层 `files`/`last_deploy` = 当前主 mod 的账本（兼容旧读法/旧数据）。"""
    ent = peek_ledger(st)
    st["files"] = ent["files"]
    st["last_deploy"] = ent["last_deploy"]
    return st


def set_main(st, name):
    """换主 mod。**只改状态**：各主 mod 的账本与备份目录本来就按名字分开。"""
    st["main"] = (name or "").strip()
    _sync_top(st)
    return st["main"]


def load_state(data_dir):
    """读账本。**任何损坏都退回空账本**（不让坏 json 把整页干掉）。"""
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
    st.setdefault("main", "")
    st.setdefault("from", [])
    st.setdefault("files", {})
    st.setdefault("last_deploy", "")
    if not isinstance(st["from"], list):
        st["from"] = []
    if not isinstance(st["files"], dict):
        st["files"] = {}
    if not isinstance(st["main"], str):
        st["main"] = ""
    # 老版本账本（只有全局 files）迁移：那份记录只属于当时那个主 mod
    mains = _mains(st)
    if st["files"] and not mains:
        mains[st["main"]] = {"files": dict(st["files"]),
                             "last_deploy": st.get("last_deploy") or ""}
    _sync_top(st)
    return st


def ledger_status(state, game_dir=None, main=None):
    """账本 ↔ 磁盘对账（给界面用）：`{tracked, missing}`。

    「已叠加 N 个文件」不能只数账本 —— 主 mod 被同名新版本替换后账本还在，
    界面就会一直显示「已叠加 N」，而磁盘上其实一个都不剩（2026-11-08 报的坑）。
    """
    name = (state.get("main") or "") if main is None else (main or "")
    files = peek_ledger(state, name)["files"]
    mroot = data_root_of(main_mod_dir(game_dir, name))[0] if (game_dir and name) else ""
    missing = 0
    if mroot:
        for rel in files:
            if not os.path.isfile(os.path.join(mroot, rel.replace("/", os.sep))):
                missing += 1
    return {"tracked": len(files), "missing": missing}


def save_state(data_dir, st):
    p = state_path(data_dir)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    _sync_top(st)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return True


# ---------------------------------------------------------------------------
# 从 mod 列表
# ---------------------------------------------------------------------------
def enrich(entry):
    """给一条从 mod 记录补上「现在还在不在 / 有多少文件 / data 根在哪」。

    ★ 2026-12-12（T17）：新增 `direct` 形态 —— 顶层 `Mods\\<某mod>\\` 的包，
    直接替换主 mod 里插件自己的文件（此前靠手动拷贝）。它没有 `data\\`，
    以前 `ok` 一定是 False（"这个目录里没有 data\\"），现在识别为可用。
    """
    out = dict(entry)
    path = out.get("path") or ""
    dr, shape = data_root_of(path)
    d_target = ""
    if not dr:
        _r, d_target = direct_root_of(path)
    out["exists"] = bool(path and os.path.isdir(path))
    out["data_root"] = dr
    out["shape"] = shape
    out["direct"] = bool(d_target)
    out["direct_target"] = d_target
    if d_target:
        # 直写包：文件数按包内实际要写的算
        out["file_count"] = len(direct_files(path))
        out["ok"] = True
        out["shape"] = "direct"
        return out
    out["file_count"] = count_files(dr) if dr else 0
    out["ok"] = bool(dr)
    if not out["ok"] and out["exists"]:
        out["why"] = ("这个目录里没有 data\\（也不是 <名字>.mpq\\data\\ 形态），"
                      "顶层也不是 Mods\\<mod>\\ 的直写包")
    elif not out["ok"]:
        out["why"] = "目录不存在（可能被移走或删了）"
    return out


def ordered_from(state):
    lst = [dict(x) for x in (state.get("from") or [])]
    lst.sort(key=lambda x: (x.get("order", 0), x.get("name", "")))
    return lst


def add_from(state, path, name=None):
    """登记一个从 mod（按路径引用，**不复制文件**）。返回 (ok, 记录或错误文案)。

    ★ 2026-12-12（T17）：两种形态都收 ——
      · `data/` 或 `<名>.mpq/data/` 的数据覆盖包（原来只收这种）
      · 顶层 `Mods\\<某mod>\\` 的**直写包**（替换主 mod 里插件自己的文件）
    """
    p = os.path.abspath(path or "")
    if not os.path.isdir(p):
        return False, "目录不存在：%s" % path
    dr, _shape = data_root_of(p)
    if not dr:
        _r, d_target = direct_root_of(p)
        if not d_target:
            return False, ("这个目录里没有 data\\（也不是 <名字>.mpq\\data\\ 形态），"
                           "顶层也不是 Mods\\<mod>\\ 的直写包")
    nm = (name or os.path.basename(p.rstrip("\\/")) or "").strip()
    if not nm:
        return False, "无法确定 mod 名字"
    for x in state.get("from") or []:
        if _norm(x.get("path")) == _norm(p) or x.get("name") == nm:
            return False, "已经添加过：%s" % nm
    order = max([int(x.get("order", 0)) for x in state.get("from") or []] or [0]) + 1
    rec = {"name": nm, "path": p, "enabled": False, "order": order}
    state.setdefault("from", []).append(rec)
    return True, rec


def remove_from(state, name):
    """移除登记（**不动任何文件**；已部署的要先取消部署，由调用方把关）。"""
    before = len(state.get("from") or [])
    state["from"] = [x for x in (state.get("from") or []) if x.get("name") != name]
    return len(state["from"]) != before


# ---------------------------------------------------------------------------
# 计划（纯计算，可单测；不碰磁盘）
# ---------------------------------------------------------------------------
def target_map(state):
    """按顺序叠加所有 enabled 的从 mod，得到 {相对路径: [来源名...]}。

    两类来源的 `rel` 语义不同（见 `_src_roots`）：
      · 数据包 → `rel` 相对主 mod 的 data 根（如 `global/excel/x.txt`）
      · 直写包 → `rel` 相对**游戏目录**，自带 `Mods/<mod>/` 前缀
    用前缀区分，`plan()` / `deploy()` 据此选落点。
    """
    chain = {}
    for rec in ordered_from(state):
        if not rec.get("enabled"):
            continue
        info = enrich(rec)
        if not info["ok"]:
            continue
        if info.get("direct"):
            # 直写包：rel 已经是「相对游戏目录」的完整路径
            for rel, _full in direct_files(info["path"]):
                chain.setdefault(rel, []).append(info["name"])
            continue
        for rel, _full in iter_tree(info["data_root"]):
            chain.setdefault(rel, []).append(info["name"])
    return chain



def conflicts(state):
    """统计从 mod 之间的**重名文件**（不看勾选状态）。

    为什么要看未勾选的那些：玩家在勾之前就该知道「这份东西和那份撞了」，
    等部署完再发现覆盖错了已经晚了。所以这里算全部已登记项，用
    ``active`` 区分配对双方是否都勾着（真冲突 vs 潜在重叠）。

    返回 ``{total, active, by_mod, items}``：
    - ``items[i] = {rel, sources:[名...], winner, active}``，winner 按列表顺序后者
    - ``by_mod`` = 每个从 mod 涉及多少个冲突文件（前端打徽标用）
    """
    chain = {}
    for rec in ordered_from(state):
        info = enrich(rec)
        if not info["ok"]:
            continue
        for rel, _full in iter_tree(info["data_root"]):
            chain.setdefault(rel, []).append((info["name"], bool(rec.get("enabled"))))
    items, by_mod = [], {}
    for rel, srcs in chain.items():
        if len(srcs) < 2:
            continue
        names = [n for n, _e in srcs]
        active = all(e for _n, e in srcs)
        items.append({"rel": rel.replace("\\", "/"),
                      "sources": names,
                      "winner": names[-1],
                      "active": active})
        for n in names:
            by_mod[n] = by_mod.get(n, 0) + 1
    items.sort(key=lambda x: (not x["active"], x["rel"]))
    return {"total": len(items),
            "active": sum(1 for x in items if x["active"]),
            "by_mod": by_mod,
            "items": items}


def _src_roots(state):
    """{从 mod 名: (kind, 根目录)}；kind 是 `"data"` 或 `"direct"`。

    - `data`：`rel` 相对 **data 根**，落点 `<主mod data 根>/<rel>`
    - `direct`：`rel` 相对 **包根**，且自带 `Mods/<某mod>/` 前缀，
      落点 `<游戏目录>/<rel>`（T17 直写包）

    为什么两者用不同的相对基准：数据包只能写主 mod 的 data 树，而直写包
    要写主 mod 的 `d2rloader/plugins/…`（不在 data 树里）。用「rel 是否以
    `Mods/` 开头」区分这两类：data 树里的相对路径不会以 `Mods/` 开头
    （它们是 `global/…`、`hd/…`、`local/…`）。
    """
    out = {}
    for rec in ordered_from(state):
        if not rec.get("enabled"):
            continue
        info = enrich(rec)
        if not info["ok"]:
            continue
        if info.get("direct"):
            out[info.get("name")] = ("direct", info.get("path") or "")
        else:
            out[info.get("name")] = ("data", info["data_root"] or "")
    return out


def _src_dirs(state):
    """{从 mod 名: data 根}，只算一次。

    ⚠ 别在按文件循环里调 `enrich()` —— 它会 `count_files()` 把整棵树 walk 一遍，
    1500 个文件就是 1500 次全树遍历（用户主 mod 4GB，会卡到以为死机）。
    """
    out = {}
    for name, (kind, root) in _src_roots(state).items():
        out[name] = root if kind == "data" else ""
    return out


def _src_path_of(src_roots, mod_name, rel):
    """按 `rel` 的形态求源文件绝对路径。`rel` 以 `Mods/` 开头 → 直写包。"""
    kind, root = src_roots.get(mod_name) or ("data", "")
    if not root:
        return ""
    if kind == "direct":
        return os.path.join(root, rel.replace("/", os.sep))
    if "Mods/" in rel[:6]:            # 数据包不该出现这种 rel，防御性拒绝
        return ""
    return os.path.join(root, rel.replace("/", os.sep))


def is_direct_rel(rel):
    """这条相对路径是不是「相对游戏目录」的直写包路径。"""
    return rel.replace("\\", "/").startswith("Mods/")


def _same_file(src, dest):
    """`dest` 现在是不是就是 `src` 的那一份（尺寸相同 + mtime 在容差内）。

    `deploy()` 用 `shutil.copy2`（保留 mtime），所以「部署过」= 两者一致；
    主 mod 被同名新版本整体替换、或玩家手动改过 → 不一致 → 重新部署。
    """
    if not (src and dest):
        return False
    try:
        a = os.stat(src)
        b = os.stat(dest)
    except OSError:
        return False
    if not os.path.isfile(dest) or a.st_size != b.st_size:
        return False
    return abs(a.st_mtime_ns - b.st_mtime_ns) <= MTIME_TOLERANCE_NS


def plan(state, game_dir=None, main_name=None):
    """算出这次部署要做什么。返回 dict（供 `/api/modwall/plan` 与部署共用）。

    `actions` 的 `type`：
      - `create`  主 mod 里没有这个文件，直接从无到有
      - `replace` 主 mod 有同名文件（且这路径从没被叠加过），先搬进备份再写
      - `switch`  这条路径本来就是我们放的（原文件已在备份里 / 是我们新增的）
                  → 直接换内容，不再备份一次
      - `restore` 取消覆盖：把备份搬回原位
      - `delete`  取消覆盖且主 mod 原本没有 → 删掉
      - `clean`   账本里有记录、磁盘上早没了且没有备份 → 只清记录，不动文件

    ★ 关键：`covered`（账本说这个文件已由 `want` 覆盖）**必须再跟磁盘核对**。
      只信账本 = 主 mod 被换掉之后永远判成「已经是最新状态」，见本文件前面那段长注释。
    """
    main = main_name or state.get("main") or ""
    ledger = peek_ledger(state, main)["files"]
    target = target_map(state)
    mroot = data_root_of(main_mod_dir(game_dir, main))[0] if (game_dir and main) else ""
    src_roots = _src_roots(state)
    actions = []
    warnings = []

    # 哪些 enabled 的从 mod **当前不可用**（目录被移走/拔盘/删了）。
    # ⚠ 这一类必须特殊对待：如果按「目标里没有它」直接删文件，那么
    #   外接盘没插时点一次部署，就会把上次部署进去的内容全清掉 ——
    #   那不是"取消加载"，是"数据丢失"。所以这类 mod 覆盖的文件**保持不动**，
    #   只报一条 warning 让玩家知道。
    missing_names = set()
    for rec in ordered_from(state):
        if rec.get("enabled") and not enrich(rec)["ok"]:
            missing_names.add(rec.get("name"))
            warnings.append({"mod": rec.get("name"),
                             "why": "该 mod 的目录当前不可用，已部署的文件先保持原样"})

    def _dest(rel):
        """落点。直写包的 rel 相对**游戏目录**（自带 `Mods/<mod>/`）；数据包相对 data 根。"""
        if not game_dir:
            return ""
        if is_direct_rel(rel):
            return os.path.join(game_dir, rel.replace("/", os.sep))
        return os.path.join(mroot, rel.replace("/", os.sep)) if mroot else ""

    drifted_base = 0
    for rel in sorted(target):
        want_chain = target[rel]
        want = want_chain[-1]
        cur = ledger.get(rel) or {}
        cur_chain = cur.get("chain") or []
        src = _src_path_of(src_roots, want, rel)
        dest = _dest(rel)
        exists = bool(dest) and os.path.isfile(dest)
        covered = cur_chain[-1:] == [want]
        same = exists and covered and _same_file(src, dest)
        if same:
            continue                      # 真的已经是最新 → 不做任何动作（幂等）
        # 账本说「这个文件已由 want 叠过」，磁盘上却不是那份 → 主 mod 被整体换过
        # 版本（或被别的工具写过）。这时 dest 是**新版本自己的文件**，要重新立基线。
        drifted = bool(exists and covered and cur.get("base"))
        if not exists:
            actions.append({"rel": rel, "type": "create", "backup": False,
                            "mod": want, "chain": want_chain,
                            "why": "主 mod 里没有这个文件"})
        elif cur.get("base") or (cur and cur_chain):
            if drifted:
                drifted_base += 1
            actions.append({"rel": rel, "type": "switch",
                            "backup": bool(drifted),
                            "mod": want, "chain": want_chain,
                            "from_mod": cur_chain[-1] if cur_chain else None,
                            "why": ("主 mod 里的文件已不是上次部署的那份，重新写入"
                                    + ("（当前那份记为新的还原基线）" if drifted else "")
                                    if covered else "换成这个来源")})
        else:
            actions.append({"rel": rel, "type": "replace", "backup": True,
                            "mod": want, "chain": want_chain,
                            "why": "主 mod 有同名文件，先备份再覆盖"})
    if drifted_base:
        warnings.append({"mod": "",
                         "why": ("有 %d 个文件已不是上次叠加的那份（多半换过主 mod 或"
                                 "解压了新版本）。点部署会重新写进去，并把主 mod 现在的那份"
                                 "记为新的还原基线" % drifted_base)})

    for rel, cur in sorted(ledger.items()):
        cur = cur or {}
        if rel in target:
            continue
        # 提供这个文件的 mod 现在不可用 → 保留现状（见上面 missing_names 的说明）
        if missing_names & set(cur.get("chain") or []):
            continue
        dest = _dest(rel)
        gone = bool(mroot) and not os.path.isfile(dest)
        if gone and not cur.get("base"):
            actions.append({"rel": rel, "type": "clean",
                            "why": "文件已不在主 mod 里，清掉这条过期记录"})
        elif cur.get("base"):
            actions.append({"rel": rel, "type": "restore", "base": cur["base"]})
        else:
            actions.append({"rel": rel, "type": "delete"})

    # 源文件缺失要如实报，不能静默跳过（否则「部署成功」但内容没变）
    for rec in ordered_from(state):
        if not rec.get("enabled"):
            continue
        info = enrich(rec)
        if not info["ok"]:
            warnings.append({"mod": info.get("name"), "why": info.get("why")})

    counts = {}
    for a in actions:
        counts[a["type"]] = counts.get(a["type"], 0) + 1
    return {
        "main": main,
        "actions": actions,
        "counts": counts,
        "total": len(actions),
        "target_files": len(target),
        "warnings": warnings,
        "enabled_mods": [r["name"] for r in ordered_from(state) if r.get("enabled")],
    }


def dest_path(game_dir, main_name, rel):
    """相对 `rel` → 目标绝对路径。两类来源的 `rel` 语义不同（T17）。"""
    if not game_dir:
        return ""
    if is_direct_rel(rel):
        return os.path.join(game_dir, rel.replace("/", os.sep))
    dr, _shape = data_root_of(main_mod_dir(game_dir, main_name))
    return os.path.join(dr, rel.replace("/", os.sep)) if dr else ""


def _dest_path(game_dir, main_name, rel):
    return dest_path(game_dir, main_name, rel)


def _dest_exists(game_dir, main_name, rel):
    p = _dest_path(game_dir, main_name, rel)
    return bool(p and os.path.isfile(p))


def _src_path(rec, rel):
    info = enrich(rec)
    if not info["ok"]:
        return ""
    root = info.get("path") if info.get("direct") else info["data_root"]
    if not root:
        return ""
    p = os.path.join(root, rel.replace("/", os.sep))
    return p if os.path.isfile(p) else ""


# ---------------------------------------------------------------------------
# 部署 / 还原
# ---------------------------------------------------------------------------
def _ts():
    return time.strftime("%Y%m%d-%H%M%S")


def _unique_dir(root):
    os.makedirs(root, exist_ok=True)
    for i in range(1, 500):
        d = os.path.join(root, _ts() if i == 1 else "%s-%d" % (_ts(), i))
        if not os.path.isdir(d):
            return d
    return os.path.join(root, "%s-%d" % (_ts(), int(time.time() * 1000) % 1000))


def _write_note(path, report):
    """人可读的说明文件（用户要求「生成一份说明文件记录被替换和新增的文件列表」）。"""
    L = []
    L.append("D2R 启动器 · 模组部署说明")
    L.append("时间：%s" % report.get("time", ""))
    L.append("主 mod：%s" % report.get("main", ""))
    L.append("主 mod 目录：%s" % report.get("main_dir", ""))
    L.append("生效的从 mod（按顺序，后面的覆盖前面的）：")
    for n in report.get("enabled_mods") or []:
        L.append("  - %s" % n)
    c = report.get("counts") or {}
    L.append("")
    L.append("本次动作：替换 %d 个、新增 %d 个、换来源 %d 个、还原 %d 个、删除 %d 个"
             % (c.get("replace", 0), c.get("create", 0), c.get("switch", 0),
                c.get("restore", 0), c.get("delete", 0)))
    L.append("")
    L.append("== 被替换/换来源的文件（原文件已备份在 files\\ 下，路径相同）==")
    for a in report.get("actions") or []:
        if a.get("type") in ("replace", "switch"):
            L.append("  [%s] %s  ← %s" % (a["type"], a["rel"], a.get("mod", "")))
    L.append("")
    L.append("== 本次新增的文件（原主 mod 没有，取消加载时会删掉）==")
    for a in report.get("actions") or []:
        if a.get("type") == "create":
            L.append("  [create] %s  ← %s" % (a["rel"], a.get("mod", "")))
    L.append("")
    L.append("== 本次还原/删除的文件（取消覆盖）==")
    for a in report.get("actions") or []:
        if a.get("type") in ("restore", "delete"):
            L.append("  [%s] %s" % (a["type"], a["rel"]))
    if report.get("cleaned"):
        L.append("")
        L.append("== 顺带清掉的过期记录 %d 条（磁盘上本来就没有这些文件）=="
                 % report["cleaned"])
    if report.get("failed"):
        L.append("")
        L.append("== 失败 %d 条 ==" % len(report["failed"]))
        for f in report["failed"]:
            L.append("  [fail] %s  —— %s" % (f.get("rel", ""), f.get("why", "")))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(L) + "\n")
    except OSError:
        pass


def deploy(data_dir, game_dir, dry_run=False, main_name=None):
    """执行部署。返回报告（`dry_run=True` 时只算不写）。

    写盘顺序很重要：**先备份再覆盖**；账本最后写（中途失败也不会丢原文件）。
    """
    st = load_state(data_dir)
    main = main_name or st.get("main") or ""
    report = {"ok": False, "dry_run": bool(dry_run), "main": main,
              "time": time.strftime("%Y-%m-%d %H:%M:%S"), "actions": [],
              "counts": {}, "error": ""}
    if not main:
        report["error"] = "还没有选择主 mod"
        return report
    mdir = main_mod_dir(game_dir, main)
    mroot, _shape = data_root_of(mdir)
    # ★ T17：直写包只写主 mod 的 `d2rloader/plugins/…`，不需要 data 根。
    #   有直写包要写时，只要主 mod 目录存在即可（`plan()` 会逐条判 data 包的落点）。
    if not mroot and not any(
            enrich(r).get("direct") for r in ordered_from(st)
            if r.get("enabled")):
        report["error"] = "主 mod 目录不可用（找不到 data 根）：%s" % mdir
        return report
    report["main_dir"] = mdir

    p = plan(st, game_dir, main)
    report["warnings"] = p["warnings"]
    report["enabled_mods"] = p["enabled_mods"]
    report["actions"] = [a for a in p["actions"] if a["type"] != "clean"]
    report["counts"] = {}
    for a in report["actions"]:
        report["counts"][a["type"]] = report["counts"].get(a["type"], 0) + 1
    cleans = [a for a in p["actions"] if a["type"] == "clean"]
    if not p["actions"]:
        report["ok"] = True
        report["note"] = "没有需要变更的文件（已经是最新状态）"
        # ★ 2026-11-23：即使没有要变更的文件，过期的备份目录也要清 ——
        #   只在有动作的路径末尾清的话，"点一次部署"（已是最新状态）永远
        #   不会触发清理（实测踩到：伪造的过期目录一直留着）。
        report["pruned_stale"] = prune_stale_backups(data_dir, game_dir, main)
        return report
    if dry_run:
        report["ok"] = True
        return report

    ts = _ts()
    # 只有真的要动/备份文件时才建时间戳目录（纯清账本不该留下空备份目录）
    need_backup = bool(report["actions"])
    bdir = _unique_dir(backup_root(game_dir, main)) if need_backup else ""
    bfiles = os.path.join(bdir, BACKUP_FILES) if bdir else ""
    if bfiles:
        os.makedirs(bfiles, exist_ok=True)
    src_roots = _src_roots(st)
    done = []
    failed = []
    ent = ledger_of(st, main)
    ledger = dict(ent["files"])

    for a in p["actions"]:
        rel = a["rel"]
        if a["type"] == "clean":
            ledger.pop(rel, None)
            continue
        # 落点：直写包的 rel 相对游戏目录（自带 `Mods/<mod>/`），数据包相对 data 根
        dest = (os.path.join(game_dir, rel.replace("/", os.sep))
                if is_direct_rel(rel)
                else os.path.join(mroot, rel.replace("/", os.sep)))
        base = (ledger.get(rel) or {}).get("base")
        try:
            if a["type"] in ("replace", "create", "switch"):
                src = _src_path_of(src_roots, a.get("mod"), rel)
                if not (src and os.path.isfile(src)):
                    failed.append({"rel": rel, "why": "源文件缺失（%s）" % a.get("mod")})
                    continue
                cur = ledger.get(rel)
                take_bak = bool(a.get("backup"))
                # 计划之后这里才冒出来的原文件 → 也要备份，不能直接覆盖掉
                if not take_bak and cur is None and os.path.isfile(dest):
                    take_bak = True
                if take_bak and os.path.isfile(dest):
                    # 主 mod 原文件 → 备份（同盘 rename，零拷贝）
                    bak = os.path.join(bfiles, rel.replace("/", os.sep))
                    os.makedirs(os.path.dirname(bak), exist_ok=True)
                    if os.path.exists(bak):
                        os.remove(bak)
                    os.replace(dest, bak)
                    base = ts
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if os.path.exists(dest):
                    os.remove(dest)
                shutil.copy2(src, dest)
                ledger[rel] = {"chain": a.get("chain") or [a["mod"]], "base": base}
                done.append(a)
            elif a["type"] in ("restore", "delete"):
                if base:
                    bak = os.path.join(backup_root(game_dir, main), base,
                                       BACKUP_FILES, rel.replace("/", os.sep))
                    if os.path.isfile(bak):
                        os.makedirs(os.path.dirname(dest), exist_ok=True)
                        if os.path.exists(dest):
                            os.remove(dest)
                        os.replace(bak, dest)
                        done.append(a)
                    else:
                        failed.append({"rel": rel,
                                       "why": "备份文件丢失：%s" % bak})
                        continue
                else:
                    if os.path.isfile(dest):
                        os.remove(dest)
                    done.append(a)
                ledger.pop(rel, None)
        except OSError as e:
            # 原文件已经被搬进备份了就必须记进账本 —— 否则这条备份再也没人认领，
            # 「全部还原」也找不回来（玩家数据等于永久丢失）。
            if base and os.path.isfile(os.path.join(
                    backup_root(game_dir, main), base,
                    BACKUP_FILES, rel.replace("/", os.sep))):
                prev = ledger.get(rel) or {}
                ledger[rel] = {"chain": prev.get("chain") or [], "base": base}
            failed.append({"rel": rel, "why": str(e)})

    report["actions"] = done
    report["failed"] = failed
    report["ok"] = not failed
    report["counts"] = {}
    for a in done:
        report["counts"][a["type"]] = report["counts"].get(a["type"], 0) + 1
    report["cleaned"] = len(cleans)
    report["backup_dir"] = bdir
    if not done and not failed:
        report["note"] = ("只清理了 %d 条过期记录（磁盘上本来就没有这些文件）"
                          % len(cleans))

    if bdir:
        manifest = {"time": report["time"], "main": main, "main_dir": mdir,
                    "backup_dir": bdir, "enabled_mods": report["enabled_mods"],
                    "actions": done, "failed": failed, "counts": report["counts"],
                    "cleaned": report["cleaned"]}
        try:
            with open(os.path.join(bdir, MANIFEST_NAME), "w", encoding="utf-8") as f:
                json.dump(manifest, f, ensure_ascii=False, indent=1)
            _write_note(os.path.join(bdir, NOTE_NAME), report)
        except OSError:
            pass

    ent["files"] = ledger
    if need_backup:
        ent["last_deploy"] = ts
    _mains(st)[main] = ent
    save_state(data_dir, st)
    # ★ 2026-11-23：按账本引用清理**过期**的时间戳备份目录（不在用的整目录
    #   删掉），再清掉本次还原搬空后剩下的空壳 —— 只留账本还引用的备份。
    report["pruned_stale"] = prune_stale_backups(data_dir, game_dir, main)
    if any(a.get("type") in ("restore", "delete") for a in done):
        report["pruned_dirs"] = prune_empty_backups(game_dir, main, data_dir)
    return report


def prune_stale_backups(data_dir, game_dir, main_name=None):
    """★ 2026-11-23（用户要求"过期的不在用的文件夹就删了"）：按账本引用清理
    过期的**时间戳备份目录**。

    在用 = 账本 `files` 里引用的 `base` 时间戳（还原时要从那里搬回原文件）
    ∪ `{last_deploy}`（本次部署的时间戳，防止纯新增部署的清单目录被误删）。
    备份根下其余的时间戳目录都是历史遗留 —— 账本早就不引用了，还原永远
    用不到，直接整目录删除；根级的 `manifest.json` / `说明.txt` 保留（那是
    部署历史的索引，用户要求按 manifest 管理的就是它）。
    返回删掉的目录数。"""
    if not main_name:
        st = load_state(data_dir)
        main_name = st.get("main") or ""
    if not main_name or not game_dir:
        return 0
    root = backup_root(game_dir, main_name)
    if not os.path.isdir(root):
        return 0
    ent = ledger_of(load_state(data_dir), main_name)
    keep = {str(x.get("base")) for x in (ent.get("files") or {}).values()
            if x.get("base")}
    if ent.get("last_deploy"):
        keep.add(str(ent["last_deploy"]))
    removed = 0
    for name in os.listdir(root):
        d = os.path.join(root, name)
        if not os.path.isdir(d) or name in keep:
            continue
        if name in (MANIFEST_NAME, NOTE_NAME) or "." in name:
            continue                    # 根级 manifest/说明.txt 等文件不动
        shutil.rmtree(d, ignore_errors=True)
        removed += 1
    return removed


def prune_empty_backups(game_dir, main_name=None, data_dir=None):
    """★ 2026-11-22（用户要求：部署/还原后不留垃圾）：把备份根目录下**已经空了**
    的时间戳目录删掉 —— 还原/取消部署时备份文件是 `os.replace` **搬回**主 mod
    的（不是复制），搬走之后留下的只有一层层空目录。自底向上尝试 `os.rmdir`，
    非空目录自动失败忽略 —— 只删真正空的，绝不碰有文件的备份。

    `data_dir`：不传 `main_name` 时用它读账本拿当前主 mod。**必须传**，
    否则会 `NameError`（2026-12-12 修：原来这里裸用 `data_dir` 但签名里没有，
    不传 main_name 的调用一律抛 NameError）。
    """
    if not main_name:
        if not data_dir:
            return 0                  # 既没主 mod 也没数据目录 → 无从判断，不动
        st = load_state(data_dir)
        main_name = st.get("main") or ""
    if not main_name or not game_dir:
        return 0
    root = backup_root(game_dir, main_name)
    if not os.path.isdir(root):
        return 0
    removed = 0
    for dirpath, _dirs, _files in os.walk(root, topdown=False):
        try:
            os.rmdir(dirpath)          # 只有空目录才会成功
            removed += 1
        except OSError:
            pass
    return removed


def _prune_empty_deploy_dirs(game_dir, main_name, remaining_files, data_dir=None):
    """T16-d：还原删文件后，向上回溯清掉因此变空的目录。

    **安全前提（规格原文，必须满足）**：只删「账本里没有任何同前缀记录」
    的目录。口径：`remaining_files` 的**值**决定这个 rel 在还原后的命运 ——
    - 有 `base`：文件会从备份搬回原位，它的父目录链**受保护**（keep）；
    - 无 `base`：文件已删除，它的父链**不受自己保护**（否则"它自己的父
      目录永远在保护名单里"，回溯第一步就 break —— 第一版正是这么错的，
      prune 恒返回 0，探针抓到）。只有**其它** rel 的父链能保护到它。

    只向上尝试 `os.rmdir`（只删真正空的），且**绝不越过 data 根** ——
    就算 data 根本身空了也不删（主 mod 结构）。
    """
    if not (remaining_files or {}) or not game_dir:
        return 0
    main_dir = main_mod_dir(game_dir, main_name)
    dr, _shape = data_root_of(main_dir) if os.path.isdir(main_dir) else ("", "")
    # keep：只保护「还原后仍有文件存在」的目录链（有 base 的 rel）
    keep = set()
    for rel, cur in (remaining_files or {}).items():
        if not (cur or {}).get("base"):
            continue                    # 被删除的文件不保护自己的父链
        dest = dest_path(game_dir, main_name, rel)
        if not dest:
            continue
        d = os.path.dirname(dest)
        while d and (not dr or d.startswith(dr)):
            keep.add(os.path.normcase(d))
            nd = os.path.dirname(d)
            if nd == d:
                break
            d = nd
    removed = 0
    seen = set()
    for rel, cur in (remaining_files or {}).items():
        if (cur or {}).get("base"):
            continue                    # 有 base 的文件会回来，无目录可清
        dest = dest_path(game_dir, main_name, rel)
        if not dest:
            continue
        d = os.path.dirname(dest)
        # 向上回溯：非空自动失败忽略；越过 data 根就停
        while d and d not in seen:
            seen.add(d)
            if dr and not d.startswith(dr):
                break                     # 越过 data 根 → 停（主 mod 结构不碰）
            try:
                if not os.path.isdir(d) or os.listdir(d):
                    break                 # 不是空目录（或不存在）→ 停
                if os.path.normcase(d) in keep:
                    break                 # 其它"会回来"的文件在用这个目录
                os.rmdir(d)
                removed += 1
            except OSError:
                break
            d = os.path.dirname(d)
    return removed


def restore_all(data_dir, game_dir, main_name=None):
    """全部还原到基线：所有被覆盖的原文件搬回、所有新增的删掉，账本清空。

    只还原**当前主 mod** —— 其它主 mod 的账本和备份各归各的（见「状态（账本）」）。
    """
    st = load_state(data_dir)
    main = main_name or st.get("main") or ""
    out = {"ok": False, "main": main, "restored": 0, "deleted": 0, "failed": []}
    if not main:
        out["error"] = "还没有选择主 mod"
        return out
    mdir = main_mod_dir(game_dir, main)
    mroot, _shape = data_root_of(mdir)
    # ★ T17：主 mod 没有 data 根但只装了直写包时也要能还原 ——
    #   前置检查改成「主 mod 目录本身得在」，而不是「data 根得在」。
    if not os.path.isdir(mdir):
        out["error"] = "主 mod 目录不可用：%s" % mdir
        return out
    ent = ledger_of(st, main)
    for rel, cur in list(ent["files"].items()):
        # 落点：直写包相对游戏目录，数据包相对 data 根（与 deploy/plan 同口径）
        dest = dest_path(game_dir, main, rel)
        base = (cur or {}).get("base")
        try:
            if base:
                bak = os.path.join(backup_root(game_dir, main), base,
                                   BACKUP_FILES, rel.replace("/", os.sep))
                if os.path.isfile(bak):
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    if os.path.exists(dest):
                        os.remove(dest)
                    os.replace(bak, dest)
                    out["restored"] += 1
                else:
                    out["failed"].append({"rel": rel, "why": "备份丢失"})
            else:
                if os.path.isfile(dest):
                    os.remove(dest)
                    out["deleted"] += 1
        except OSError as e:
            out["failed"].append({"rel": rel, "why": str(e)})

    # ★ T16-d（2026-12-13）：「新增文件」删掉后，它所在的目录可能整个变空 ——
    #   从 mod 的 `data/xxx/yyy/` 结构整棵搬进来时，还原只删文件不清目录，
    #   主 mod 树里就留下一串空壳（`data/xxx/yyy/` 里一个文件都没有，
    #   玩家在文件管理器里看到的是"这个 mod 怎么有一堆空目录"）。
    #   `prune_empty_backups` 只扫**备份根**，够不着这里。
    #   清理前提（规格原文）：**账本里没有任何同前缀记录** —— 否则会误删
    #   主 mod 本来就有、只是当前为空的目录（比如插件约定的占位目录）。
    out["pruned_empty_dirs"] = _prune_empty_deploy_dirs(
        game_dir, main, ent["files"] or {}, data_dir)

    ent["files"] = {}
    ent["last_deploy"] = ""
    _mains(st)[main] = ent
    # 从 mod 的勾选也复位（"取消加载"的语义），但登记保留（玩家还能再勾）
    for rec in st.get("from") or []:
        rec["enabled"] = False
    save_state(data_dir, st)
    # ★ 还原 = 备份文件已搬回主 mod（os.replace 移动），成功的那批时间戳
    #   目录只剩空壳 —— 清掉，不留废目录。
    out["pruned_stale"] = prune_stale_backups(data_dir, game_dir, main)
    out["pruned_dirs"] = prune_empty_backups(game_dir, main, data_dir)
    out["ok"] = not out["failed"]
    return out


# ---------------------------------------------------------------------------
# 自动认主 mod / 列可添加的 mod
# ---------------------------------------------------------------------------
def list_mods_in(game_dir, count=True):
    """`<Mods>\\` 下的全部目录 + 是否含 data 根（用于「从现有 mod 里挑」）。

    ★ `count=False` 时**不统计文件数**。

    为什么要这个开关：`count_files` 会 `os.walk` 走遍每个 mod 的 data 树，
    一个 ESR mod 就是 6000+ 文件，四个版本 = 2.6 万次 `scandir`
    （实测 0.93 秒）。只需要「有哪些 mod」的地方（过滤器页找
    带 LootFilters 的 mod）传 `count=False`，那一圈遍历就省掉了。
    """
    root = mods_root(game_dir)
    out = []
    if not root or not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root), key=lambda s: s.lower()):
        d = os.path.join(root, name)
        if not os.path.isdir(d) or name == BACKUP_DIRNAME:
            continue
        dr, shape = data_root_of(d)
        out.append({"name": name, "path": d, "has_data": bool(dr),
                    "shape": shape,
                    "file_count": (count_files(dr) if dr else 0) if count else 0})
    return out


def auto_main(state, game_dir, default_mod=None):
    """把 `default_mod` 认成主 mod（没有就取第一个有 data 根的 Mods 目录）。

    认主 mod **不会**清账本：每个主 mod 各有一份账本（见「状态（账本）」），
    换过去之后 `plan()` 用的是那一份，不会再把旧主 mod 的"已部署"当成本次的。
    """
    mods = list_mods_in(game_dir)
    if default_mod:
        for m in mods:
            if m["name"] == default_mod and m["has_data"]:
                return set_main(state, default_mod)
    for m in mods:
        if m["has_data"]:
            return set_main(state, m["name"])
    return ""
