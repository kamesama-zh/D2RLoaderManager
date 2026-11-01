# -*- coding: utf-8 -*-
"""物品类型标签库 —— 界面层与配置文件之间的翻译层。

## 为什么要有这一层

插件配置里写的是**物品代码**：`["jew", "mjw"]`、`["##[a-k]"]`。让玩家
在格子里直接敲这些，等于让玩家改代码 —— 上一个版本就是这么做的，结果
玩家照着格子里的原始 token（连引号）输进去，写出了

.. code-block:: toml

    page = ""5133-515""     # TOML 直接解析失败

所以界面层只认**中文标签**：玩家看到「珠宝」「古代兑换券」，勾选即可；
标签 → 代码的展开由本模块负责，玩家永远碰不到 code，也就写不坏。

## 三个数据源（都在插件包里，不是我们编的）

- `sizes.json`：`{"jew": [宽, 高, 类型号, 子类型号], ...}`  共 2320 件
- `names.json`：`{"jew": ["珠宝", "invgswe"], ...}`          共 2309 件中文名
- `item_tags_builtin.json`（本目录）：**标签定义**，用 `match` 规则描述
  「哪些物品属于这个标签」，而不是把 2320 个 code 抄一遍

`match` 命中规则（全部满足才算命中）：

``typeId``    物品类型号（5=符文 6=宝石 7=珠宝 8=戒指 9=护身符 10=咒符 11=兑换券…）
``subId``     子类型号
``height``    占格高度（咒符就是靠它分 小/大/特大）
``nameLike``  中文名包含这段字（如「奇异」护符）

## 标签的两种形态

- ``kind="codes"``：展开成代码数组，写给 `codes = [...]` 这种字段
- ``kind="pattern"``：写的是**名称规则**（正则片段），给 `patterns = [...]`
  用。兑换券有 758 个 code，逐个展开既丑又容易超出插件限制，所以用
  `##[a-k]` 一条规则代替 —— 规则本身也是插件作者写在注释里推荐的写法。

## 找不到物品库时

`load_items()` 返回 `ok=False`，界面层降级为「只显示文件名/不可编辑」，
绝不猜 —— 猜错的标签会写出玩家不想要的配置。
"""
import json
import os

from configview.paths import bundle_dir

BUILTIN_FILE = os.path.join("configview", "item_tags_builtin.json")
USER_SUBDIR = "item-tags"          # <数据目录>/item-tags/<集合>.json 覆盖内置

# 物品库的候选位置（按优先级）。auto-organize 插件包自带这两份 json，
# 装了插件就有；没装就不是世界末日，界面降级即可。
_ITEM_SOURCES = (
    os.path.join("d2rloader", "plugins", "d2rl-auto-organize.mpq"),
    os.path.join("D2RLoader管理器", "plugin-library", "pkgs",
                 "d2rl-auto-organize", "d2rl-auto-organize.mpq"),
)

_cache = {}


# ---------------------------------------------------------------- 基础

def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def builtin_catalog_path():
    return os.path.join(bundle_dir(), BUILTIN_FILE)


def catalog_path(set_name, data_dir):
    """用户覆盖优先（`<数据目录>/item-tags/<名>.json`），否则内置总表。"""
    if data_dir and set_name:
        p = os.path.join(data_dir, USER_SUBDIR, set_name + ".json")
        if os.path.isfile(p):
            return p
    return builtin_catalog_path()


def load_catalog(data_dir, set_name=None):
    """读标签定义。返回 ``(catalog, path, error)``（错误不抛，交给界面降级）。"""
    path = catalog_path(set_name, data_dir)
    key = ("cat", path, os.path.getmtime(path) if os.path.isfile(path) else 0)
    if key in _cache:
        return _cache[key]
    try:
        cat = _read_json(path)
    except (OSError, ValueError) as e:
        out = ({"version": 1, "type_names": {}, "sets": {}}, path, str(e))
        _cache[key] = out
        return out
    if set_name and path != builtin_catalog_path():
        # 用户单套覆盖文件可以只写一套：{"tags":[...]} —— 补成完整形状
        cat = {"version": 1, "type_names": (cat.get("type_names") or {}),
               "sets": {set_name: {"tags": cat.get("tags") or []}}}
    out = (cat, path, None)
    _cache[key] = out
    return out


# ---------------------------------------------------------------- 物品库

def item_source_dir(game_root):
    """找到第一个同时有 sizes.json / names.json 的目录（找不到返回 ""）。"""
    if not game_root:
        return ""
    for rel in _ITEM_SOURCES:
        d = os.path.join(game_root, rel)
        if os.path.isfile(os.path.join(d, "sizes.json")) and \
                os.path.isfile(os.path.join(d, "names.json")):
            return d
    return ""


def load_items(game_root):
    """code → {name, w, h, t, s}。返回 ``(items, source, error)``。"""
    d = item_source_dir(game_root)
    if not d:
        return {}, "", "没找到物品库（需要装有自动整理背包插件的 sizes.json / names.json）"
    sizes_p = os.path.join(d, "sizes.json")
    names_p = os.path.join(d, "names.json")
    try:
        key = ("items", sizes_p, os.path.getmtime(sizes_p), os.path.getmtime(names_p))
    except OSError as e:
        return {}, d, str(e)
    if key in _cache:
        return _cache[key]
    try:
        sizes = _read_json(sizes_p)
        names = _read_json(names_p)
    except (OSError, ValueError) as e:
        return {}, d, str(e)
    items = {}
    for code, v in (sizes or {}).items():
        if not isinstance(v, (list, tuple)) or len(v) < 3:
            continue
        nm = names.get(code)
        label = ""
        if isinstance(nm, (list, tuple)) and nm:
            label = str(nm[0] or "")
        elif isinstance(nm, str):
            label = nm
        items[code] = {
            "name": label.replace("\n", " ").strip(),
            "w": v[0], "h": v[1], "t": v[2],
            "s": v[3] if len(v) > 3 else 0,
        }
    out = (items, d, None)
    _cache[key] = out
    return out


def item_label(items, code):
    """code → 中文名（没有中文名就退回 code 本身，绝不显示空）。"""
    it = (items or {}).get(code) or {}
    return it.get("name") or str(code)


# ---------------------------------------------------------------- 标签展开

def _match_codes(match, items):
    """按 match 规则从物品库里筛出 code 列表（升序，稳定）。"""
    if not isinstance(match, dict) or not items:
        return []
    out = []
    for code, it in items.items():
        if "typeId" in match and it.get("t") != match["typeId"]:
            continue
        if "subId" in match and it.get("s") != match["subId"]:
            continue
        if "height" in match and it.get("h") != match["height"]:
            continue
        if "nameLike" in match and str(match["nameLike"]) not in it.get("name", ""):
            continue
        out.append(code)
    out.sort()
    return out


MAX_CODES = 120        # 单个标签展开成代码的上限（超了就劝退，use pattern）


def tag_table(set_name, data_dir, game_root):
    """某个标签集的**可渲染**形态（界面层拿到的就是它）。

    返回::

        {"ok": bool, "set": 名, "title": 中文标题, "source": 物品库路径,
         "tags": [{"id","label","kind","codes","patterns","count"}],
         "error": 错误文本}

    ``codes`` 是展开后的代码 —— 前端拿它算「哪些已选」，不拿它做写盘
    （写盘一律回后端用 id 重新展开，防前端被改坏）。
    """
    cat, _path, err = load_catalog(data_dir, set_name)
    sets = cat.get("sets") or {}
    node = sets.get(set_name)
    if isinstance(node, list):
        node = {"tags": node}
    if not node:
        return {"ok": False, "set": set_name, "title": "", "source": "",
                "tags": [], "error": err or ("没有名为 %s 的标签集" % set_name)}
    items, src, ierr = load_items(game_root)
    tags = []
    for t in node.get("tags") or []:
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        kind = "pattern" if t.get("kind") == "pattern" or \
            (t.get("patterns") and not t.get("match")) else "codes"
        codes = _match_codes(t.get("match"), items) if kind == "codes" else []
        if kind == "codes" and len(codes) > MAX_CODES:
            # 展开太长：改成「规则」形态没意义（我们没有正则），直接收窄提示
            kind = "codes"
        tags.append({
            "id": tid,
            "label": str(t.get("label") or tid),
            "kind": kind,
            "codes": codes,
            "patterns": list(t.get("patterns") or []),
            "count": len(codes) if kind == "codes" else len(t.get("patterns") or []),
        })
    return {"ok": bool(tags), "set": set_name,
            "title": str(node.get("title") or set_name),
            "source": src, "tags": tags,
            "error": (ierr if (not items and tags) else None)}


def classify(cell_codes, cell_patterns, tags):
    """单元格现值 → 界面要显示的中文 chips。

    返回 ``{"chips": [...], "extra": [...]}``：

    - ``chips``：``{"kind":"tag","id","label","partial":bool,"covered":n,"total":n}``
      （`partial` = 只覆盖了这个标签的一部分物品，界面上标「部分」）
    - ``extra``：不属于任何标签的零散项
      ``{"kind":"item","code","label"}`` 或 ``{"kind":"pattern","text"}``
    """
    codes = list(cell_codes or [])
    pats = list(cell_patterns or [])
    chips, used, used_pat = [], set(), set()
    # 完整覆盖优先，其次部分覆盖（顺序稳定：先完整后部分）
    cand = []
    for t in tags or []:
        if t.get("kind") == "codes":
            inter = [c for c in codes if c in set(t.get("codes") or [])]
            if inter:
                full = len(inter) == len(t.get("codes") or [])
                cand.append((0 if full else 1, t, inter))
        else:
            inter = [p for p in pats if p in (t.get("patterns") or [])]
            if inter:
                full = len(inter) == len(t.get("patterns") or [])
                cand.append((0 if full else 1, t, inter))
    cand.sort(key=lambda x: (x[0], str(x[1].get("id"))))
    for _py, t, inter in cand:
        if t.get("kind") == "codes":
            if used & set(inter):
                continue
            used |= set(inter)
            chips.append({"kind": "tag", "id": t["id"], "label": t["label"],
                          "partial": len(inter) != len(t.get("codes") or []),
                          "covered": len(inter),
                          "total": len(t.get("codes") or [])})
        else:
            if used_pat & set(inter):
                continue
            used_pat |= set(inter)
            chips.append({"kind": "tag", "id": t["id"], "label": t["label"],
                          "partial": len(inter) != len(t.get("patterns") or []),
                          "covered": len(inter),
                          "total": len(t.get("patterns") or [])})
    extra = [c for c in codes if c not in used]
    return {"chips": chips, "extra": extra,
            "extra_patterns": [p for p in pats if p not in used_pat]}


def expand(tag_ids, tags):
    """标签 id 列表 → ``(codes, patterns)``。未知 id 直接忽略（不猜）。"""
    by_id = {t["id"]: t for t in tags or []}
    codes, pats = [], []
    for tid in tag_ids or []:
        t = by_id.get(tid)
        if not t:
            continue
        if t.get("kind") == "codes":
            for c in t.get("codes") or []:
                if c not in codes:
                    codes.append(c)
        else:
            for p in t.get("patterns") or []:
                if p not in pats:
                    pats.append(p)
    return codes, pats


def tags_of_kind(tags, kind):
    return [t for t in (tags or []) if t.get("kind") == kind]
