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

ALLOWED_TYPES = ("bool", "number", "text", "select", "color", "list", "table")

# 运行期 vtype → 声明 type 的兜底映射（auto_append 用）
_VTYPE_TO_TYPE = {"bool": "bool", "number": "number",
                  "string": "text", "array": "list"}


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
    """可声明的目标清单（内置 ∪ 用户），前端用来提示「哪些文件适配过」。

    以声明里的 ``target`` 为准，而不是从文件名反推 —— 配置本身是 .json 时
    （如 ``d2rl-auto-organize.json``）两者差一个后缀，反推会得到
    ``d2rl-auto-organize`` 这种对不上的名字。
    """
    names = set()
    for d in (builtin_dir(), user_dir(data_dir)):
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".json"):
                continue
            path = os.path.join(d, fn)
            try:
                decl = _read_json_file(path)
            except (OSError, ValueError):
                continue
            tgt = (decl or {}).get("target")
            names.add(tgt if tgt else fn[:-5])
    return sorted(names)


# ---------------------------------------------------------------- 视图

def _find_max_index(text, prefix):
    """`[prefix.N]` 里最大的 N（没有则 0）。"""
    import re as _re
    rx = _re.compile(r"^\[%s\.(\d+)\]\s*$" % _re.escape(prefix), _re.M)
    nums = [int(m.group(1)) for m in rx.finditer(text or "")]
    return max(nums) if nums else 0


def append_subtable_row(text, prefix):
    """给 `[prefix.N]` 编号子表加一条（N 自动 +1），复制最后一条的字段。

    「值恰好等于旧序号」的字段会跟着换成新序号 —— 像
    ``label = "8"`` / ``page = 8`` 这种按序号写的，新加的那条自然是 9。
    其他字段（如 code、tooltip）原样复制，避免把用户的自定义值弄丢。
    """
    import re as _re
    prefix = (prefix or "").strip()
    if not _re.match(r"^[A-Za-z0-9_-]+$", prefix):
        return None, "子表名不合法：%r" % (prefix,)
    nums = _find_max_index(text, prefix)
    if nums <= 0:
        return None, "配置文件里没有 [%s.N] 这种子表" % prefix
    new_n = nums + 1
    old_head = "[%s.%d]" % (prefix, nums)
    lines = text.splitlines(keepends=True)
    start = None
    for i, l in enumerate(lines):
        if l.strip() == old_head:
            start = i
            break
    if start is None:
        return None, "找不到 [%s.%d]" % (prefix, nums)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        t = lines[i].strip()
        if t.startswith("[") and t.endswith("]"):
            end = i
            break
    fields = []
    for i in range(start + 1, end):
        t = lines[i].strip()
        if not t or t.startswith("#") or "=" not in t:
            continue
        k, _, v = t.partition("=")
        v = v.strip()
        plain = v.strip('"').strip("'")
        if plain == str(nums):
            # label = "8" → "9"；page = 8 → 9（引号风格保持）
            v = ('"%d"' % new_n) if v[:1] in "\"'" else ("%d" % new_n)
        fields.append("%s= %s" % (k.rstrip(), v))
    if not fields:
        return None, "上一条子表没有可复制的字段"
    block = ["[%s.%d]\n" % (prefix, new_n)] + [f + "\n" for f in fields] + ["\n"]
    insert_at = end
    while insert_at > start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines[insert_at:insert_at] = ["\n"] + block
    new_text = "".join(lines)
    try:
        import tomllib
        before = tomllib.loads(text or "")
        after = tomllib.loads(new_text)
    except Exception as e:                       # noqa: BLE001
        return None, "插入后无法解析，已放弃：%s" % e

    def count(d):
        node = d
        for part in prefix.split("."):
            node = node.get(part) if isinstance(node, dict) else None
        return len(node) if isinstance(node, dict) else 0

    if count(after) != count(before) + 1:
        return None, "插入后条数不符（%d → %d），已放弃" % (count(before), count(after))
    return new_text, None


def append_row(text, name):
    """加一条：先按数组表 `[[name]]` 试，再按编号子表 `[name.N]` 试。"""
    new_text, err = append_table_row(text, name)
    if new_text:
        return new_text, None
    new2, err2 = append_subtable_row(text, name)
    if new2:
        return new2, None
    return None, err or err2


def append_table_row(text, table):
    """在最后一个 ``[[table]]`` 块之后插入一段同结构的新块。

    返回 ``(new_text, error)``；``error`` 非空时不改原文。
    只做**局部插入**，不动任何已有行 —— 前缀注释、缩进、引号风格都原样保留。
    """
    import re as _re
    table = (table or "").strip()
    if not _re.match(r"^[A-Za-z0-9_.-]+$", table):
        return None, "表名不合法：%r" % (table,)
    lines = text.splitlines(keepends=True)
    head = "[[%s]]" % table
    starts = [i for i, l in enumerate(lines) if l.strip() == head]
    if not starts:
        return None, "配置文件里没有 [[%s]] 这一段" % table
    last = starts[-1]
    # 块尾 = 下一个 section 起始行，或文件末尾
    end = len(lines)
    for i in range(last + 1, len(lines)):
        t = lines[i].strip()
        if t.startswith("[") and t.endswith("]"):
            end = i
            break
    # 抄最后一个块的字段（跳过注释与空行）
    fields = []
    for i in range(last + 1, end):
        t = lines[i].strip()
        if t and not t.startswith("#") and "=" in t:
            fields.append(t)
    if not fields:
        return None, "上一条规则没有可复制的字段"
    block = [head + "\n"] + [f + "\n" for f in fields] + ["\n"]
    # 插在块尾；若前面已经是空行，就不再补一个，避免连出两个空行
    insert_at = end
    while insert_at > last + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines[insert_at:insert_at] = ["\n"] + block
    new_text = "".join(lines)

    # 结构校验：能解析、且该表条数正好 +1，否则拒绝（绝不写出一份读不回来的文件）
    try:
        import tomllib
        before = tomllib.loads(text or "")
        after = tomllib.loads(new_text)
    except Exception as e:                      # noqa: BLE001
        return None, "插入后无法解析，已放弃：%s" % e
    b = before.get(table) or []
    a = after.get(table) or []
    if len(a) != len(b) + 1:
        return None, "插入后条数不符（%d → %d），已放弃" % (len(b), len(a))
    return new_text, None


def delete_table_row(text, table, index):
    """删除第 ``index`` 条 ``[[table]]`` 规则（0 起），返回 ``(new_text, error)``。

    块范围与 ``append_table_row`` 对称：
    - **起点**：``[[table]]`` 那行；如果上面紧贴着注释行（中间没有空行），
      一起删 —— 那些注释是这条规则的说明，留下会变成「解释内容已被删掉」的孤儿注释；
    - **终点**：下一个 section 起始行（或文件末尾），再去掉尾随空行。

    删完必须复验：能解析、且该表条数正好 -1，否则**放弃写入** ——
    绝不写出一份读不回来的配置。
    """
    import re as _re
    table = (table or "").strip()
    if not _re.match(r"^[A-Za-z0-9_.-]+$", table):
        return None, "表名不合法：%r" % (table,)
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return None, "条号不合法：%r" % (index,)

    lines = text.splitlines(keepends=True)
    head = "[[%s]]" % table
    starts = [i for i, l in enumerate(lines) if l.strip() == head]
    if not starts:
        return None, "配置文件里没有 [[%s]] 这一段" % table
    if idx < 0 or idx >= len(starts):
        return None, "条号越界：只有 %d 条" % len(starts)

    s = starts[idx]
    start = s
    while start > 0 and lines[start - 1].strip().startswith("#"):
        start -= 1
    end = len(lines)
    for i in range(s + 1, len(lines)):
        t = lines[i].strip()
        if t.startswith("[") and t.endswith("]"):
            end = i
            break
    while end > start and not lines[end - 1].strip():
        end -= 1
    del lines[start:end]
    # 删掉的是中间那条时，前后块会贴在一起 → 补一个空行保持可读
    if 0 < start < len(lines) and lines[start].strip().startswith("["):
        if lines[start - 1].strip():
            lines.insert(start, chr(10))
    new_text = "".join(lines)

    try:
        import tomllib
        before = tomllib.loads(text or "")
        after = tomllib.loads(new_text)
    except Exception as e:                      # noqa: BLE001
        return None, "删除后无法解析，已放弃：%s" % e
    b = before.get(table) or []
    a = after.get(table) or []
    if len(a) != len(b) - 1:
        return None, "删除后条数不符（%d → %d），已放弃" % (len(b), len(a))
    return new_text, None


def _collect_tables(lines):
    """`[[name]]` 数组表 → ``{name: [ {键: 值}, ... ]}``。

    config_model 把 `[[page_rules]]` 当成一个 section（raw 保留双方括号），
    里面的 page/codes 是普通 entry —— 单看 flat 只能看到「段里的键」，
    看不到「一共有几条规则」。这里按块收集，才能渲染成表格。
    """
    from configview import config_model as _cm
    out, cells = {}, {}
    cur = None
    # 必须用 enumerate 的行下标：写回是按**行号**定位的，
    # Line 对象本身不存自己的下标（_flatten_lines 也是这么干的）。
    for idx, ln in enumerate(lines):
        if ln.kind == "section":
            raw = (ln.raw or "").strip()
            if raw.startswith("[[") and raw.endswith("]]"):
                cur = raw[2:-2].strip()
                out.setdefault(cur, []).append({})
                cells.setdefault(cur, []).append([])
            else:
                cur = None
            continue
        if cur is not None and ln.kind == "entry" and getattr(ln, "key", None):
            out[cur][-1][ln.key] = ln.value
            # 逐格编辑要的东西：原始值文本（连引号/方括号一起给前端，
            # 改什么写什么，零转换）+ 行号 + 值类型
            try:
                token = _cm._value_token(ln)      # noqa: SLF001 同项目内部
            except Exception:                     # noqa: BLE001
                token = str(ln.value)
            cells[cur][-1].append({"k": ln.key, "raw": token,
                                   "t": getattr(ln, "vtype", "string"),
                                   "i": idx})
    return out, cells


def _flatten_json(text):
    """JSON 配置 → {全名: 值}（保留旧调用点）。"""
    vals, _paths = _flatten_json_paths(text)
    return vals


def _flatten_json_paths(text):
    """JSON 配置 → ({全名: 值}, {全名: 键名元组})。

    为什么要路径：JSON 的写入链路（`JsonTab`）**不用行号**，它按
    `path`（键名序列）做区间替换。前端只知道全名（`blacklist`），
    得由后端把路径一并给它，改值时才定位得到。

    ★ 2026-11-01：此前 JSON 一律标只读，理由是「按行写会毁格式」——
      但 JSON 走的是 `jsonconf.set_scalar / set_value` 的定点替换，
      注释、缩进、键序全保留，**本来就能安全编辑**。那条只读是误判。
    """
    import json as _json
    try:
        data = _json.loads(text)
    except ValueError:
        return {}, {}
    vals, paths = {}, {}

    def walk(prefix, node, path):
        if not isinstance(node, dict):
            return
        for k, v in node.items():
            full = prefix + str(k)
            if isinstance(v, dict):
                walk(full + ".", v, path + (k,))
            else:
                vals[full] = v
                paths[full] = path + (k,)

    walk("", data, ())
    return vals, paths


def _json_vtype(val):
    """JSON 值 → 前端控件类型。

    `objarray`（元素是对象的数组，如 `categoryPages`）单独一类：
    拿逗号分隔的文本框改对象数组只会写坏，所以这一类保持只读。
    """
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, (int, float)):
        return "number"
    if isinstance(val, str):
        return "text"
    if isinstance(val, list):
        return "list" if all(not isinstance(x, (dict, list)) for x in val) else "objarray"
    if isinstance(val, dict):
        return "object"
    return "text"


def _json_shown(val):
    """JSON 值 → 输入框里显示/回填的文本。

    约定与前端 `listText/listToken` 对齐：
    - bool → `true` / `false`（与 `jsonconf.coerce` 往返一致）
    - 数组 → 逗号分隔（`"a, b"`），前端就是照这个格式编辑
    - 其它 → str
    """
    if val is None:
        return ""
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, list):
        return ", ".join(str(x) for x in val)
    return str(val)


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
    # 顶层键优先：remote-stash 顶层有 `enabled`，同时 diagnostics.enabled
    # 也在表里，只按「全表唯一」判会永远歧义 → 顶层那份必须先命中。
    top = flat.get(("", key))
    if top is not None:
        return top
    hits = [v for (_sec, k), v in flat.items() if k == key]
    return hits[0] if len(hits) == 1 else None


_PASSTHROUGH = ("key", "label", "type", "desc", "advanced", "choices",
                "min", "max", "unit", "step")


def _item_of(decl_opt, hit, extra=None):
    """声明项 + 命中值 → 前端可渲染的 item（唯一入口，避免两处逻辑漂移）。"""
    item = {k: decl_opt[k] for k in _PASSTHROUGH if k in decl_opt}
    item.setdefault("advanced", False)
    item["present"] = hit is not None
    if hit:
        item["value"] = hit["value"]
        item["vtype"] = hit["vtype"]
        item["idx"] = hit["idx"]
    if extra:
        item.update(extra)
    return item


def _wild_label(key, short, label_map):
    """label_map 查表，支持 `*` 通配（`buttons.*.label` 管住所有按钮）。

    插件里 `buttons.1.page` / `buttons.2.page` 这种按序号长出来的键，
    静态枚举覆盖不全；一条通配规则就能管住未来新增的第 N 个。
    """
    if key in label_map:
        return label_map[key]
    if short in label_map:
        return label_map[short]
    import fnmatch
    for pat, val in label_map.items():
        if "*" not in pat or not fnmatch.fnmatchcase(key, pat):
            continue
        # `{*}` = 通配符命中的那段（buttons.3.page → "3"），
        # 否则一排按钮全叫「按钮文字」，玩家分不清改的是第几个
        if "{*}" in val:
            import re as _re
            rx = _re.escape(pat).replace(r"\*", "(.+?)")
            m = _re.match("^" + rx + "$", key)
            if m:
                return val.replace("{*}", m.group(1), 1)
        return val
    return ""


def _auto_item(key, hit, label_map):
    """未声明键 → 自动项。label 用映射表，映射不到就给键名并标记来源。"""
    short = key.split(".")[-1]
    label = (_wild_label(key, short, label_map)
             or short.replace("_", " ").replace("-", " "))
    declared_type = _VTYPE_TO_TYPE.get(hit.get("vtype"), "text")
    return {
        "key": key, "label": label, "type": declared_type,
        "advanced": False, "present": True,
        "value": hit["value"], "vtype": hit["vtype"], "idx": hit["idx"],
        # 前端据此在行尾标一个灰点：「这个选项还没有中文名」
        "label_source": "auto",
    }


def build_view(config_text, decl):
    """声明 + 配置现值 → 玩家视图。返回前端可直接渲染的结构。

    - 每个选项附 ``value``/``vtype``/``idx``/``present``；
    - ``hide_keys`` 里的键整体剔除（有专属控件，不进通用表单）；
    - ``present=false`` = 配置文件里找不到该键（mod 未装或版本不同），
      前端应置灰而不是渲染一个假开关；
    - ``auto_append=true`` 时，把配置里有、声明里没写的键自动追加到
      ``auto_append_target``（默认第一个分组）末尾 —— 插件升级新增配置
      不需要改代码，界面自动长出新行。
    """
    from configview import config_model
    is_json = str(decl.get("target") or "").lower().endswith(".json")
    jmap = {}
    tables, tcells = {}, {}
    if is_json:
        jmap, jpaths = _flatten_json_paths(config_text)
        flat = {}
    else:
        lines, _meta = config_model.parse(config_text)
        flat = _flatten_lines(lines)
        tables, tcells = _collect_tables(lines)
    hide = set(decl.get("hide_keys") or [])
    groups_out = []
    declared = set()
    for g in decl.get("groups") or []:
        opts_out = []
        for o in g.get("options") or []:
            declared.add(o.get("key"))
            if o.get("key") in hide:
                continue
            if is_json:
                val = jmap.get(o.get("key"))
                shown = _json_shown(val)
                typ = _json_vtype(val) if val is not None else (o.get("type") or "text")
                extra = {
                    "present": val is not None,
                    "value": shown,
                    "type": typ if typ != "objarray" else "list",
                    # 写入要用的键名路径（JSON 不走行号）
                    "jpath": list(jpaths.get(o.get("key")) or ()),
                }
                if typ in ("object", "objarray"):
                    # 对象 / 对象数组没法用一个输入框改，保持只读（用高级编辑器）
                    extra["readonly"] = True
                    if typ == "objarray":
                        extra["value"] = str(len(val)) + " 条（在高级编辑器里改）"
                    else:
                        extra["value"] = json.dumps(val, ensure_ascii=False)
                opts_out.append(_item_of(o, None, extra))
                continue
            if o.get("type") == "table":
                rows = tables.get(o.get("key")) or []
                item = _item_of(o, None, {
                    "present": bool(rows),
                    "type": "table",
                    "rows": rows,
                    # 与 rows 一一对应的单元格元信息（键名/原始值/行号）
                    "cells": tcells.get(o.get("key")) or [],
                    "rowcount": len(rows),
                    # 表格走原文编辑（每段 `[[名]]` 一个块），不在行级控件里改
                    "readonly": True,
                    "value": str(len(rows)),
                })
                item["present"] = True
                opts_out.append(item)
                continue
            hit = _match(flat, o.get("key"))
            opts_out.append(_item_of(o, hit))
        if opts_out:
            groups_out.append({"id": g.get("id") or "",
                               "name": g["name"],
                               "desc": g.get("desc") or "",
                               "advanced": bool(g.get("advanced", False)),
                               "options": opts_out})

    if is_json and decl.get("auto_append") and groups_out:
        label_map = decl.get("label_map") or {}
        extra = []
        for key, val in jmap.items():
            if key in declared or key.split(".")[-1] in declared:
                continue
            typ = _json_vtype(val)
            shown = _json_shown(val)
            item = _auto_item(key, {"vtype": "string", "value": shown,
                                    "idx": None}, label_map)
            item.update({"type": typ if typ != "objarray" else "list",
                         "value": shown,
                         "present": True,
                         "jpath": list(jpaths.get(key) or ())})
            if typ in ("object", "objarray"):
                item["readonly"] = True
                if typ == "objarray":
                    item["value"] = str(len(val)) + " 条（在高级编辑器里改）"
                else:
                    item["value"] = json.dumps(val, ensure_ascii=False)
            extra.append(item)
        if extra:
            groups_out[0]["options"].extend(extra)

    if decl.get("auto_append") and groups_out and not is_json:
        label_map = decl.get("label_map") or {}
        # 已声明键的「短名」也要算进去：声明写 general.enabled、
        # 配置里是 general.enabled 时 _match 命中的是全名，短名集合用来
        # 挡住「同名不同段」的误追加。
        declared_short = {str(k).split(".")[-1] for k in declared if k}
        extra = []
        for (sec, key), hit in flat.items():
            full = (sec + "." + key) if sec else key
            if full in declared or key in declared:
                continue
            if full in hide or key in hide:
                continue
            # 数组块（`[[page_rules]]` 摊成 section "[page_rules]"）内部
            # 字段不是独立选项，整块由 page_rules 那一行代表
            if sec.startswith("["):
                continue
            # 裸键只有在全表唯一时才算（重名键必须显式声明，与 _match 同哲学）
            if _match(flat, full) is not hit:
                continue
            item = _auto_item(full, hit, label_map)
            # 短名撞车（不同段有同名键）时用全名，避免两行完全一样
            if key in declared_short:
                item["label"] = item["label"] + "（" + sec + "）" if sec else item["label"]
            extra.append(item)
        if extra:
            tgt = decl.get("auto_append_target")
            idx = 0
            if tgt:
                for i, g in enumerate(groups_out):
                    if g["id"] == tgt or g["name"] == tgt:
                        idx = i
                        break
            groups_out[idx]["options"].extend(extra)

    return {"ok": True, "title": decl.get("title", ""),
            "target": decl.get("target", ""),
            "auto_append": bool(decl.get("auto_append")),
            # 声明「这个配置里有可增的编号子表」（如 buttons、category）。
            # 插件以后多写一段 [buttons.9]，界面上的按钮照样能加第 10 个。
            "subtable_add": decl.get("subtable_add") or [],
            "groups": groups_out}
