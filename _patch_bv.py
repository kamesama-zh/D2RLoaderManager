# -*- coding: utf-8 -*-
"""build_view 四项修补：
1. JSON 配置（d2rl-auto-organize.json）也能解析 → 只读展示；
2. auto_append 跳过数组块 section（`[[page_rules]]` 会摊成 "[page_rules]"
   段，把内部字段当独立选项显示，属于噪音）；
3. 裸键匹配优先取顶层（remote-stash 的顶层 enabled 被 diagnostics.enabled
   干扰成「歧义」而永远未命中）；
4. label_map 支持通配（`buttons.*.label` 一次覆盖所有动态按钮）。
"""
import io

p = "configview/player_options.py"
s = io.open(p, encoding="utf-8").read()

# ---------- 3) 裸键优先顶层 ----------
old_match = '''    if "." in key:
        sec, _, k = key.rpartition(".")
        hit = flat.get((sec, k))
        if hit is not None:'''
assert old_match in s
# 在其后（裸键分支之前）插入顶层优先：找到裸键分支的起始
import re
m = re.search(r'(\n    # 裸 key[^\n]*\n)(    hits = )', s)
assert m, "找不到裸键分支"
insert = (
    '\n    # 顶层键优先：remote-stash 这类文件顶层有 `enabled`，同时\n'
    '    # diagnostics.enabled 也存在，只按「全表唯一」判会永远歧义。\n'
    '    top = flat.get(("", key))\n'
    '    if top is not None:\n'
    '        return top\n'
)
s = s[:m.end(1)] + insert + s[m.end(1):]

# ---------- 4) label_map 通配 ----------
old_auto = '''def _auto_item(key, hit, label_map):
    """未声明键 → 自动项。label 用映射表，映射不到就给键名并标记来源。"""
    short = key.split(".")[-1]
    label = (label_map.get(key) or label_map.get(short)
             or short.replace("_", " ").replace("-", " "))'''
new_auto = '''def _wild_label(key, short, label_map):
    """label_map 查表，支持 `*` 通配（`buttons.*.label` → 所有按钮文字）。

    插件里像 `buttons.1.page` / `buttons.2.page` 这种按序号长出来的键，
    静态写法覆盖不全；通配让一条规则管住未来新增的第 N 个。
    """
    if key in label_map:
        return label_map[key]
    if short in label_map:
        return label_map[short]
    import fnmatch
    for pat, val in label_map.items():
        if "*" in pat and fnmatch.fnmatchcase(key, pat):
            return val
    return ""


def _auto_item(key, hit, label_map):
    """未声明键 → 自动项。label 用映射表，映射不到就给键名并标记来源。"""
    short = key.split(".")[-1]
    label = (_wild_label(key, short, label_map)
             or short.replace("_", " ").replace("-", " "))'''
assert old_auto in s
s = s.replace(old_auto, new_auto)

# ---------- 1) JSON 配置解析 ----------
old_flatten = '''def _flatten_lines(lines):'''
new_fn = '''def _flatten_json(text):
    """JSON 配置 → {全名: 值}。只用于展示（写入链路是按行的，不支持 JSON）。"""
    import json as _json
    try:
        data = _json.loads(text)
    except ValueError:
        return {}
    out = {}

    def walk(prefix, node):
        if not isinstance(node, dict):
            return
        for k, v in node.items():
            full = prefix + k
            if isinstance(v, dict):
                walk(full + ".", v)
            else:
                out[full] = v

    walk("", data)
    return out


def _flatten_lines(lines):'''
assert old_flatten in s
s = s.replace(old_flatten, new_fn, 1)

# ---------- build_view：接 JSON + 跳过数组块 ----------
old_head = '''    from configview import config_model
    lines, _meta = config_model.parse(config_text)
    flat = _flatten_lines(lines)
    hide = set(decl.get("hide_keys") or [])'''
new_head = '''    from configview import config_model
    is_json = str(decl.get("target") or "").lower().endswith(".json")
    if is_json:
        jmap = _flatten_json(config_text)
        flat = {}
    else:
        lines, _meta = config_model.parse(config_text)
        flat = _flatten_lines(lines)
    hide = set(decl.get("hide_keys") or [])'''
assert old_head in s
s = s.replace(old_head, new_head)

# declared 收集后、JSON 分支生成项
old_loop = '''        for o in g.get("options") or []:
            declared.add(o.get("key"))
            if o.get("key") in hide:
                continue
            hit = _match(flat, o.get("key"))
            opts_out.append(_item_of(o, hit))'''
new_loop = '''        for o in g.get("options") or []:
            declared.add(o.get("key"))
            if o.get("key") in hide:
                continue
            if is_json:
                val = jmap.get(o.get("key"))
                opts_out.append(_item_of(o, None, {
                    "present": val is not None,
                    "value": ("" if val is None else
                              (str(val).lower() if isinstance(val, bool) else str(val))),
                    # JSON 走按行写入的链路会毁格式，标只读：前端渲染成
                    # 不可编辑的展示行，并给「打开配置文件」入口
                    "readonly": True,
                    "jit": type(val).__name__ if val is not None else "",
                }))
                continue
            hit = _match(flat, o.get("key"))
            opts_out.append(_item_of(o, hit))'''
assert old_loop in s
s = s.replace(old_loop, new_loop)

# auto_append 分支：JSON 与数组块
old_autoapp = '''    if decl.get("auto_append") and groups_out:
        label_map = decl.get("label_map") or {}'''
new_autoapp = '''    if is_json and decl.get("auto_append") and groups_out:
        label_map = decl.get("label_map") or {}
        extra = []
        for key, val in jmap.items():
            if key in declared or key.split(".")[-1] in declared:
                continue
            item = _auto_item(key, {"vtype": "string", "value": str(val),
                                    "idx": None}, label_map)
            item["readonly"] = True
            item["present"] = True
            if isinstance(val, list):
                item["type"] = "list"
            elif isinstance(val, bool):
                item["type"] = "bool"
            elif isinstance(val, (int, float)):
                item["type"] = "number"
            else:
                item["type"] = "text"
            item["value"] = (str(val).lower() if isinstance(val, bool) else str(val))
            extra.append(item)
        if extra:
            groups_out[0]["options"].extend(extra)

    if decl.get("auto_append") and groups_out and not is_json:
        label_map = decl.get("label_map") or {}'''
assert old_autoapp in s
s = s.replace(old_autoapp, new_autoapp)

# 跳过数组块
old_skip = '''            if full in hide or key in hide:
                continue'''
new_skip = '''            if full in hide or key in hide:
                continue
            # 数组块（`[[page_rules]]` → section "[page_rules]"）内部字段
            # 不是独立选项，整块由 page_rules 那一行代表
            if sec.startswith("["):
                continue'''
assert old_skip in s
s = s.replace(old_skip, new_skip)

io.open(p, "w", encoding="utf-8").write(s)
print("build_view 四项修补完成")
