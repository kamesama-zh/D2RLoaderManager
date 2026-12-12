# -*- coding: utf-8 -*-
"""Hub 批量勾选安装（T10）的**纯逻辑层**：闭包计算与冲突预检。

## 为什么单独立一层

`/api/hub/install` 是**单个**安装（一个 slug 一个事务）。批量勾选是另一回事：

- N 个 slug 依次入库，中间任何一个失败不能让前面已入库的白装 —— 要有**部分成功**
  的如实报告（成功列表 / 失败列表各自给出，不假装全成）；
- 远端数据**没有** `requires[]` 字段（实测 list/detail 都没有，P3 设计稿里的
  依赖声明从未上线）→ 依赖闭包只能从**包内容**推：解压后看缺什么 dll/config，
  在同一批勾选里找得到就自动补上并提示；
- 同名 dll 冲突：同一 scope 启用目录里**同 stem 只能有一个生效**（库层
  `set_installed` 已强制"启用新版先停旧版"，这里要在**装之前**把冲突摆到
  确认弹窗里，主键一律 `plugin_library.entry_key()`（= `pkg_dir`），不用文件名
  —— 文件名在多版本并存时相同（实测 buff-panel 三条同 lib_name）。

## 输出契约（`plan_batch_install`）

    {
      "order": [slug…],              # 建议安装顺序（被依赖者在前）
      "autoAdded": [slug…],          # 勾选闭包自动补上的（非玩家直接勾）
      "missingDeps": [{slug, needs:[…]}],   # 推出的依赖在本批/Hub 都找不到
      "conflicts": [{slug, stem, against:[{pkg_dir, lib_name, state}]}],
      "notes": [str…],
    }
"""
from . import plugin_library as _pl


def _stem_of(lib_name):
    return str(lib_name or "").rsplit(".", 1)[0].lower()


def _hub_stem(slug):
    """slug → 猜测的插件 stem（`d2rl-xxx` / `xxx`）。

    远端没有文件清单字段，下载前只能按 slug 与 fileName 猜；解包后
    `plan_batch_install` 会用**真实文件名**重算一次（见 `resolve_batch`）。
    """
    s = str(slug or "").rsplit("/", 1)[-1]
    return s.lower()


def collect_requires_closures(wanted, candidates):
    """勾选闭包：wanted 缺的文件若在本批其它 slug 的包里，自动补上。

    `wanted`: [slug]（玩家勾的）
    `candidates`: {slug: {"stem": str, "provides": [stem…], "needs": [stem…]}}
        —— provides/needs 由调用方解包后按真实文件填；下载前只有 slug 猜测版。

    返回 `(order, auto_added, missing)`：
      - `order`：被依赖者排前的安装顺序（拓扑序，环时按输入序兜底）
      - `auto_added`：自动补进来的 slug
      - `missing`：[{"slug", "needs":[stem…]}] 本批与候选都满足不了的
    """
    wanted = [str(x) for x in (wanted or []) if str(x).strip()]
    cands = {str(k): v for k, v in (candidates or {}).items() if isinstance(v, dict)}

    sel = list(dict.fromkeys(wanted))
    auto = []
    missing = []
    # 依赖闭包：固定点迭代（依赖可能连环）
    for _round in range(8):
        changed = False
        for slug in sel:
            info = cands.get(slug) or {}
            for need in (info.get("needs") or []):
                nl = str(need).lower()
                # 已有提供者？（本批选中 or 候选包里）
                providers = [k for k, v in cands.items()
                             if nl in [str(x).lower()
                                       for x in (v.get("provides") or [])]]
                have = [k for k in providers if k in sel]
                if have:
                    continue
                if providers:
                    pick = providers[0]
                    sel.append(pick)
                    auto.append(pick)
                    changed = True
                else:
                    if not any(m["slug"] == slug for m in missing):
                        missing.append({"slug": slug, "needs": [need]})
        if not changed:
            break

    # 拓扑排序：被依赖者在前。用简单 DFS（环时按输入顺序兜底，不炸）。
    order, seen = [], set()

    def _visit(slug, stack):
        if slug in seen or slug in stack:
            return
        stack = stack + [slug]
        info = cands.get(slug) or {}
        for need in (info.get("needs") or []):
            nl = str(need).lower()
            for k, v in cands.items():
                if k in sel and k != slug and \
                        nl in [str(x).lower() for x in (v.get("provides") or [])]:
                    _visit(k, stack)
        seen.add(slug)
        order.append(slug)

    for s in sel:
        _visit(s, [])
    for s in sel:                       # 环/漏网兜底：保证全部在列
        if s not in order:
            order.append(s)
    return order, auto, missing


def find_stem_conflicts(entries, installed_states, batch_stems):
    """同名冲突预检：同一 scope 里**同 stem** 的其它启用条目会被新装顶掉。

    `entries`: 库索引 entries（含 stem / pkg_dir / lib_name）
    `installed_states`: {pkg_dir: "enabled"|"disabled"|...}（当前启用态）
    `batch_stems`: 本批要装的 stem 集合（小写）

    返回 [{"stem", "against": [{pkg_dir, lib_name, state}]}] —— 只列**当前启用**
    的同名条目（停用态的不冲突，装上也不会顶掉谁）。
    主键一律 `pkg_dir`（= `plugin_library.entry_key()`），不是文件名。
    """
    by_stem = {}
    for e in (entries or []):
        if not isinstance(e, dict):
            continue
        stem = str(e.get("stem") or "").lower()
        if not stem:
            continue
        state = str((installed_states or {}).get(
            str(e.get("pkg_dir") or "")) or "")
        by_stem.setdefault(stem, []).append({
            "pkg_dir": e.get("pkg_dir") or "",
            "lib_name": e.get("lib_name") or "",
            "state": state,
        })
    out = []
    for stem in (batch_stems or []):
        others = [x for x in (by_stem.get(str(stem).lower()) or [])
                  if x["state"] == "enabled"]
        if others:
            out.append({"stem": stem, "against": others})
    return out
