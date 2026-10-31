# -*- coding: utf-8 -*-
"""「玩家选项声明」机制（子母结构的「母」）。

开发者在这里声明：某个配置文件里哪些键暴露给玩家、显示什么中文名、
用什么控件、是否折叠进「更多选项」。玩家模式前端**只渲染声明过的键**；
未声明配置文件的兼容显示（机翻兜底）由另一条链路负责，本模块不管。

## 目录约定

- 内置声明：``configview/player_options_builtin/<名>.json``
  随 exe 打包（spec 显式收录——是数据文件，PyInstaller 静态分析看不见）。
  d2rloader.toml 的全量中文声明就内置在这里，新装用户开箱即得。
- 用户声明：``<数据目录>/player-options/<名>.json``
  同名文件**整体覆盖**内置版 —— 开发者在自己的机器上新增/修正声明
  不需要动代码、不用重新打包。

## 声明 schema（v1）

.. code-block:: json

    {
      "version": 1,
      "target": "d2rloader.toml",
      "title": "启动器设置",
      "hide_keys": ["default_mod"],
      "groups": [
        {"id": "lang", "name": "语言与显示", "advanced": false,
         "options": [
           {"key": "text_locale", "label": "游戏文本语言",
            "type": "select",
            "choices": [{"value": "zhCN", "label": "简体中文"}],
            "desc": "……", "advanced": false}
         ]}
      ]
    }

选项字段：``key``/``label``/``type`` 必填（type ∈ bool|number|text|select|color）；
``desc`` 可选；``advanced`` 默认 false（true = 折叠进「更多选项」）；
``choices`` 为 select 必填；``min``/``max`` 为 number 可选。
``hide_keys``：玩家模式不显示的键（例如 default_mod 在启动页有专属的
模组下拉，不进通用表单）。

**硬约束**（与 plugin_rules 的 evidence 同一哲学：没依据的声明不让进来）：
label 缺失、type 非法、select 缺 choices —— 任一命中就**整份拒绝**，
并把出错位置报出来。声明直接决定玩家看到什么，错一个键就是给玩家
看一个错误的开关，宁可整份不生效。
"""
import json
import os

from configview.paths import bundle_dir

BUILTIN_SUBDIR = os.path.join("configview", "player_options_builtin")
USER_SUBDIR = "player-options"

ALLOWED_TYPES = ("bool", "number", "text", "select", "color")


# ---------------------------------------------------------------- 目录

def builtin_dir():
    """内置声明目录（源码态 = 项目根，打包态 = 解包目录）。"""
    return os.path.join(bundle_dir(), BUILTIN_SUBDIR)


def user_dir(data_dir):
    """用户声明目录（数据目录下，可不存在）。"""
    return os.path.join(data_dir, USER_SUBDIR)


# ---------------------------------------------------------------- 校验

def validate_decl(decl):
    """校验声明合法性。返回错误列表（空 = 合法）。

    只做**结构级**校验（字段有没有、类型对不对）；键是否真的存在于
    目标配置文件属于运行期事实（mod 没装/版本不同都正常），由
    :func:`build_view` 标 ``present=false``，不算声明错误。
    """
    errs = []
    if not isinstance(decl, dict):
        return ["声明顶层必须是对象"]
    if not decl.get("target"):
        errs.append("缺少 target（目标配置文件名）")
    if not str(decl.get("title") or "").strip():
        errs.append("缺少 title（玩家看到的插件名）")
    groups = decl.get("groups")
    if not isinstance(groups, list) or not groups:
        errs.append("缺少 groups（至少一个分组）")
        return errs
    for gi, g in enumerate(groups):
        where = "groups[%d]" % gi
        if not str(g.get("name") or "").strip():
            errs.append(where + " 缺少 name（分组中文名）")
        opts = g.get("options")
        if not isinstance(opts, list) or not opts:
            errs.append(where + " 缺少 options（分组下至少一个选项）")
            continue
        for oi, o in enumerate(opts):
            w = "%s.options[%d]" % (where, oi)
            if not str(o.get("key") or "").strip():
                errs.append(w + " 缺少 key")
            if not str(o.get("label") or "").strip():
                errs.append(w + " 缺少 label（中文选项名）")
            t = o.get("type")
            if t not in ALLOWED_TYPES:
                errs.append("%s type 非法：%r（允许 %s）" % (w, t, "|".join(ALLOWED_TYPES)))
            elif t == "select" and not isinstance(o.get("choices"), list) or \
                    (t == "select" and isinstance(o.get("choices"), list) and not o.get("choices")):
                errs.append(w + " select 类型必须给非空 choices")
    return errs


# ---------------------------------------------------------------- 加载

def _read_json_file(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_decl(name, data_dir):
    """按名加载声明。返回 ``(decl, source, error)``。

    查找顺序：用户目录 → 内置目录；用户文件**存在但非法**时报错并拒绝
    回落内置（开发者改坏了必须立刻看见，静默用旧版会掩盖问题）。
    ``source`` ∈ "user" | "builtin" | None。
    """
    fname = name if name.endswith(".json") else name + ".json"
    user_path = os.path.join(user_dir(data_dir), fname)
    builtin_path = os.path.join(builtin_dir(), fname)
    if os.path.isfile(user_path):
        try:
            decl = _read_json_file(user_path)
        except (OSError, ValueError) as e:
            return None, "user", "用户声明 %s 解析失败：%s" % (fname, e)
        errs = validate_decl(decl)
        if errs:
            return None, "user", "用户声明 %s 不合法：%s" % (fname, "；".join(errs))
        return decl, "user", None
    if os.path.isfile(builtin_path):
        try:
            decl = _read_json_file(builtin_path)
        except (OSError, ValueError) as e:
            return None, "builtin", "内置声明 %s 解析失败：%s" % (fname, e)
        errs = validate_decl(decl)
        if errs:
            return None, "builtin", "内置声明 %s 不合法：%s" % (fname, "；".join(errs))
        return decl, "builtin", None
    return None, None, None


def list_targets(data_dir):
    """可声明的目标清单（内置 ∪ 用户），前端用来提示「哪些文件适配过」。"""
    names = set()
    for d in (builtin_dir(), user_dir(data_dir)):
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if fn.endswith(".json"):
                    names.add(fn[:-5])
    return sorted(names)


# ---------------------------------------------------------------- 视图

def _flatten_lines(lines):
    """把 config_model.parse 的行数组摊平成 {(section, key): 条目}。

    section 形如 ``d2rloader`` / ``monsters.normal``（不含方括号）；
    顶层键（section 尚未出现）section 记空串。
    """
    out, cur = {}, ""
    for idx, ln in enumerate(lines):
        if ln.kind == "section":
            cur = ln.raw.strip()[1:-1]
            continue
        if ln.kind != "entry" or not getattr(ln, "key", None):
            continue
        # 顶层裸键（如 mapsense 的 schema_version）记在空 section 下
        out[(cur, ln.key)] = {"idx": idx, "value": ln.value,
                              "vtype": ln.vtype}
    return out


def _match(flat, key):
    """声明 key → 现值条目。支持 ``section.key`` 全名与裸 ``key``。

    全名按**最后一个点**拆分（section 自身可含点，如
    ``d2rloader.developer.logs`` = section、``enabled`` = key）。
    裸 key 只在**全表唯一**时命中——重名键（如 mapsense 里十几个
    ``enabled``）必须用全名声明，歧义即视为未声明（present=false），
    绝不猜。
    """
    if "." in key:
        sec, _, k = key.rpartition(".")
        hit = flat.get((sec, k))
        if hit is not None:
            return hit
    hits = [v for (_sec, k), v in flat.items() if k == key]
    return hits[0] if len(hits) == 1 else None


def build_view(config_text, decl):
    """声明 + 配置现值 → 玩家视图。返回前端可直接渲染的结构。

    - 每个选项附 ``value``/``vtype``/``idx``/``present``；
    - ``hide_keys`` 里的键整体剔除（有专属控件，不进通用表单）；
    - ``present=false`` = 配置文件里找不到该键（mod 未装或版本不同），
      前端应置灰而不是渲染一个假开关。
    """
    from configview import config_model
    lines, _meta = config_model.parse(config_text)
    flat = _flatten_lines(lines)
    hide = set(decl.get("hide_keys") or [])
    groups_out = []
    for g in decl.get("groups") or []:
        opts_out = []
        for o in g.get("options") or []:
            if o.get("key") in hide:
                continue
            hit = _match(flat, o.get("key"))
            item = {k: o[k] for k in
                    ("key", "label", "type", "desc", "advanced",
                     "choices", "min", "max", "unit") if k in o}
            item.setdefault("advanced", False)
            item["present"] = hit is not None
            if hit:
                item["value"] = hit["value"]
                item["vtype"] = hit["vtype"]
                item["idx"] = hit["idx"]
            opts_out.append(item)
        if opts_out:
            groups_out.append({"id": g.get("id") or "",
                               "name": g["name"],
                               "advanced": bool(g.get("advanced", False)),
                               "options": opts_out})
    return {"ok": True, "title": decl.get("title", ""),
            "target": decl.get("target", ""), "groups": groups_out}
