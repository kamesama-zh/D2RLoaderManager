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
  "files": {
    "data/local/lng/strings/bnet.json": {"chain": ["汉化"], "base": "20261101-0110"},
    "data/hd/.../head_lod0.model":      {"chain": ["法师变2B"], "base": null}
  }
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


def count_files(root):
    n = 0
    for _base, _dirs, files in os.walk(root):
        n += len(files)
    return n


def iter_tree(root):
    """产出 (相对路径, 绝对路径)，相对路径统一用 `/`。"""
    for base, _dirs, files in os.walk(root):
        for fn in files:
            full = os.path.join(base, fn)
            yield os.path.relpath(full, root).replace("\\", "/"), full


# ---------------------------------------------------------------------------
# 状态（账本）
# ---------------------------------------------------------------------------
def state_path(data_dir):
    return os.path.join(data_dir, STATE_NAME)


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
# 从 mod 列表
# ---------------------------------------------------------------------------
def enrich(entry):
    """给一条从 mod 记录补上「现在还在不在 / 有多少文件 / data 根在哪」。"""
    out = dict(entry)
    path = out.get("path") or ""
    dr, shape = data_root_of(path)
    out["exists"] = bool(path and os.path.isdir(path))
    out["data_root"] = dr
    out["shape"] = shape
    out["file_count"] = count_files(dr) if dr else 0
    out["ok"] = bool(dr)
    if not out["ok"] and out["exists"]:
        out["why"] = "这个目录里没有 data\\（也不是 <名字>.mpq\\data\\ 形态）"
    elif not out["ok"]:
        out["why"] = "目录不存在（可能被移走或删了）"
    return out


def ordered_from(state):
    lst = [dict(x) for x in (state.get("from") or [])]
    lst.sort(key=lambda x: (x.get("order", 0), x.get("name", "")))
    return lst


def add_from(state, path, name=None):
    """登记一个从 mod（按路径引用，**不复制文件**）。返回 (ok, 记录或错误文案)。"""
    p = os.path.abspath(path or "")
    if not os.path.isdir(p):
        return False, "目录不存在：%s" % path
    dr, _shape = data_root_of(p)
    if not dr:
        return False, "这个目录里没有 data\\（也不是 <名字>.mpq\\data\\ 形态）"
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
    """按顺序叠加所有 enabled 的从 mod，得到 {相对路径: [来源名...]}。"""
    chain = {}
    for rec in ordered_from(state):
        if not rec.get("enabled"):
            continue
        info = enrich(rec)
        if not info["ok"]:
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


def plan(state, game_dir=None, main_name=None):
    """算出这次部署要做什么。返回 dict（供 `/api/modwall/plan` 与部署共用）。

    `actions` 的 `type`：
      - `create`  主 mod 原本没有这个文件，直接从无到有
      - `replace` 主 mod 有同名文件，先搬进备份再写
      - `switch`  已经被别的从 mod 覆盖过，换成另一个来源（无需再备份）
      - `restore` 取消覆盖：把备份搬回原位
      - `delete`  取消覆盖且主 mod 原本没有 → 删掉
    """
    main = main_name or state.get("main") or ""
    ledger = state.get("files") or {}
    target = target_map(state)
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

    for rel in sorted(target):
        want_chain = target[rel]
        want = want_chain[-1]
        cur = ledger.get(rel)
        if cur is None:
            actions.append({"rel": rel, "type": "replace" if _dest_exists(
                game_dir, main, rel) else "create", "mod": want,
                "chain": want_chain})
        elif (cur.get("chain") or [])[-1:] != [want]:
            actions.append({"rel": rel, "type": "switch", "mod": want,
                            "chain": want_chain,
                            "from_mod": (cur.get("chain") or [None])[-1]})

    for rel, cur in sorted(ledger.items()):
        if rel in target:
            continue
        # 提供这个文件的 mod 现在不可用 → 保留现状（见上面 missing_names 的说明）
        if missing_names & set((cur or {}).get("chain") or []):
            continue
        if cur.get("base"):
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


def _dest_path(game_dir, main_name, rel):
    dr, _shape = data_root_of(main_mod_dir(game_dir, main_name))
    return os.path.join(dr, rel.replace("/", os.sep)) if dr else ""


def _dest_exists(game_dir, main_name, rel):
    p = _dest_path(game_dir, main_name, rel)
    return bool(p and os.path.isfile(p))


def _src_path(rec, rel):
    info = enrich(rec)
    if not info["ok"]:
        return ""
    p = os.path.join(info["data_root"], rel.replace("/", os.sep))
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
    if not mroot:
        report["error"] = "主 mod 目录不可用（找不到 data 根）：%s" % mdir
        return report
    report["main_dir"] = mdir

    p = plan(st, game_dir, main)
    report["actions"] = p["actions"]
    report["counts"] = p["counts"]
    report["warnings"] = p["warnings"]
    report["enabled_mods"] = p["enabled_mods"]
    if not p["actions"]:
        report["ok"] = True
        report["note"] = "没有需要变更的文件（已经是最新状态）"
        return report
    if dry_run:
        report["ok"] = True
        return report

    ts = _ts()
    bdir = _unique_dir(backup_root(game_dir, main))
    bfiles = os.path.join(bdir, BACKUP_FILES)
    os.makedirs(bfiles, exist_ok=True)
    by_name = {r.get("name"): r for r in ordered_from(st)}
    done = []
    ledger = dict(st.get("files") or {})
    failed = []

    for a in p["actions"]:
        rel = a["rel"]
        dest = os.path.join(mroot, rel.replace("/", os.sep))
        try:
            if a["type"] in ("replace", "create", "switch"):
                rec = by_name.get(a["mod"]) or {}
                src = _src_path(rec, rel)
                if not src:
                    failed.append({"rel": rel, "why": "源文件缺失（%s）" % a.get("mod")})
                    continue
                cur = ledger.get(rel) or {}
                base = cur.get("base")
                if a["type"] in ("replace", "create") and os.path.isfile(dest):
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
                cur = ledger.get(rel) or {}
                base = cur.get("base")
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
            failed.append({"rel": rel, "why": str(e)})

    report["actions"] = done
    report["failed"] = failed
    report["ok"] = not failed
    report["counts"] = {}
    for a in done:
        report["counts"][a["type"]] = report["counts"].get(a["type"], 0) + 1
    report["backup_dir"] = bdir

    manifest = {"time": report["time"], "main": main, "main_dir": mdir,
                "backup_dir": bdir, "enabled_mods": report["enabled_mods"],
                "actions": done, "failed": failed, "counts": report["counts"]}
    try:
        with open(os.path.join(bdir, MANIFEST_NAME), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=1)
        _write_note(os.path.join(bdir, NOTE_NAME), report)
    except OSError:
        pass

    st["files"] = ledger
    st["last_deploy"] = ts
    save_state(data_dir, st)
    return report


def restore_all(data_dir, game_dir, main_name=None):
    """全部还原到基线：所有被覆盖的原文件搬回、所有新增的删掉，账本清空。"""
    st = load_state(data_dir)
    main = main_name or st.get("main") or ""
    out = {"ok": False, "main": main, "restored": 0, "deleted": 0, "failed": []}
    if not main:
        out["error"] = "还没有选择主 mod"
        return out
    mdir = main_mod_dir(game_dir, main)
    mroot, _shape = data_root_of(mdir)
    if not mroot:
        out["error"] = "主 mod 目录不可用：%s" % mdir
        return out
    for rel, cur in list((st.get("files") or {}).items()):
        dest = os.path.join(mroot, rel.replace("/", os.sep))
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
    st["files"] = {}
    st["last_deploy"] = ""
    # 从 mod 的勾选也复位（"取消加载"的语义），但登记保留（玩家还能再勾）
    for rec in st.get("from") or []:
        rec["enabled"] = False
    save_state(data_dir, st)
    out["ok"] = not out["failed"]
    return out


# ---------------------------------------------------------------------------
# 自动认主 mod / 列可添加的 mod
# ---------------------------------------------------------------------------
def list_mods_in(game_dir):
    """`<Mods>\\` 下的全部目录 + 是否含 data 根（用于「从现有 mod 里挑」）。"""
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
                    "shape": shape, "file_count": count_files(dr) if dr else 0})
    return out


def auto_main(state, game_dir, default_mod=None):
    """把 `default_mod` 认成主 mod（没有就取第一个有 data 根的 Mods 目录）。"""
    mods = list_mods_in(game_dir)
    if default_mod:
        for m in mods:
            if m["name"] == default_mod and m["has_data"]:
                state["main"] = default_mod
                return state["main"]
    for m in mods:
        if m["has_data"]:
            state["main"] = m["name"]
            return state["main"]
    return ""
