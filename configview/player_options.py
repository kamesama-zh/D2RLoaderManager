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
      "auto_append": true,
      "auto_append_target": "lang",
      "label_map": {"start_menu_open": "进游戏时自动打开面板"},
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

**顶层字段**：``target``（目标配置文件名）/ ``title``（玩家看到的插件名）/ ``groups``
三项必填；``hide_keys``（不显示，支持全名与裸名）/ ``auto_append``（把配置里有、
声明里没写的键自动补行，**默认关**）/ ``auto_append_target``（补到哪个组）/
``label_map``（补行的中文名，支持 ``*`` 通配与 ``{*}`` 占位）/
``subtable_add``（声明可增的编号子表，如 ``buttons``）可选。

**选项字段**：``key`` / ``label`` / ``type`` 必填；``desc`` / ``advanced``（默认 false，
true = 折叠进「更多选项」）/ ``min`` / ``max`` / ``unit`` / ``step`` / ``choices`` /
``columns``（table 用）/ ``value_labels``（table 的只读列枚举中文）可选。

**八种 ``type``**（见 ``ALLOWED_TYPES``）：

- ``bool`` / ``number`` / ``text``：单值；
- ``select``：**必须**给非空 ``choices``（``[{value,label}]``）；
- ``color``：值形如 ``#RRGGBB`` / ``#RRGGBBAA``（也认 RGBA 浮点数组），
  写回时按原值位数保持；
- ``list``：无序短数组，界面上是逗号串；
- ``table``：``[[表名]]``、``[表名.N]`` 或 JSON 对象数组，必须给 ``columns``
  （列类型见 ``ALLOWED_COL_TYPES``：``page_range`` / ``item_tags`` /
  ``pattern_tags`` / ``text`` / ``number``；后两种标签列必须给 ``tag_set``）；
- ``keylist``：有序字符串数组，界面上是一排可拖动的编号芯片，
  **必须**给非空 ``choices``。

**硬约束**（与 plugin_rules 的 evidence 同一哲学：没依据的声明不让进来）：
label 缺失、type 非法、select/keylist 缺 choices、table 列不合法 ——
任一命中就**整份拒绝**，并把出错位置报出来。声明直接决定玩家看到什么，
错一个键就是给玩家看一个错误的开关，宁可整份不生效。

> 完整字段说明、写法建议与示例见 ``docs/手册-插件配置对接-2026-11-06.md``。
> 改这里的类型/字段时**必须同步那份手册**（它是插件作者的唯一入口）。
"""
import json
import os

from configview.paths import bundle_dir

BUILTIN_SUBDIR = os.path.join("configview", "player_options_builtin")
USER_SUBDIR = "player-options"

#: ``keylist`` = 有序键列表（排序依据 sortKeys 这种）：界面上是一排编号芯片，
#: 可拖动/换位/增删；``choices`` 给「插件认得哪些键」以及中文名。
ALLOWED_TYPES = ("bool", "number", "text", "select", "color", "list",
                 "table", "keylist")

# 表格列的**界面层类型**（2026-11-01 重构：格子不再直接显示文件里的原始 token）
#
#   page_range    箱子页：起 / 止两个数字框 → 写回 `page = "505-506"`
#   item_tags     收哪些物品：中文标签 chips → 写回 `codes = ["jew", "mjw"]`
#   pattern_tags  按名称规则：预设规则 chips → 写回 `patterns = ["##[a-k]"]`
#   text/number   普通文本框（少数确实要给玩家填的列）
#
# 没声明的列一律按 ``raw`` 处理：**只显示中文摘要、不可编辑**。宁可少给一个
# 能改的地方，也不能让玩家在格子里敲 TOML 然后把配置文件写坏。
ALLOWED_COL_TYPES = ("page_range", "item_tags", "pattern_tags", "text", "number")

# 运行期 vtype → 声明 type 的兜底映射（auto_append 用）
_VTYPE_TO_TYPE = {"bool": "bool", "number": "number",
                  "string": "text", "array": "list"}

# ★ 2026-11-01：没声明的键，值长得像颜色就给**色盘**而不是十六进制文本框。
#   宽松匹配：插件模板里常把占位写成 `"#RRGGBB"`（字母 R/G/B 并不是十六进制），
#   那种也当「颜色槽」—— 玩家点一下就能换成真颜色。
#   严格判定（是不是真颜色）在 `colorInfo` 里做，前端会显示「未设置」。
_COLORISH_RE = __import__("re").compile(r"^#[0-9A-Za-z]{6}([0-9A-Za-z]{2})?$")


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
        # ★ 2026-11-01：允许 `auto_append_target` 指向的那个组**暂时没有**自己的
        #   选项 —— 它的内容完全由「配置里有、声明里没写」的键自动补出来
        #   （典型：d2rl-stash-quick-pages 的 [buttons.N] 有 1..16 个，声明里
        #   没法逐个列举）。除它以外，空组仍然是错。
        tgt = decl.get("auto_append_target")
        is_auto_group = bool(tgt) and (g.get("id") == tgt or g.get("name") == tgt)
        if not isinstance(opts, list) or (not opts and not is_auto_group):
            errs.append(where + " 缺少 options（分组下至少一个选项）")
            continue
        opts = opts or []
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
            elif t == "keylist":
                ch = o.get("choices")
                if not isinstance(ch, list) or not ch:
                    errs.append(w + " keylist 类型必须给非空 choices"
                                     "（插件认得的键 + 中文名）")
                else:
                    for ci, c in enumerate(ch):
                        if not isinstance(c, dict) or not c.get("value") \
                                or not c.get("label"):
                            errs.append("%s choices[%d] 需要 value 与 label"
                                        % (w, ci))
            elif t == "number":
                # `allow` 只能是非空整数列表；写错会让界面给出错误的放行范围
                if "allow" in o:
                    al = o.get("allow")
                    if not isinstance(al, list) or not al or not all(
                            isinstance(x, int) and not isinstance(x, bool) for x in al):
                        errs.append(w + " allow 必须是非空的整数列表（例外允许值）")
                if "range_hint" in o and not str(o.get("range_hint") or "").strip():
                    errs.append(w + " range_hint 不能是空串（要么别写）")
            elif t == "table":
                for ci, col in enumerate(o.get("columns") or []):
                    cw = "%s.columns[%d]" % (w, ci)
                    if not str(col.get("key") or "").strip():
                        errs.append(cw + " 缺少 key")
                    if not str(col.get("label") or "").strip():
                        errs.append(cw + " 缺少 label（列中文名）")
                    ct = col.get("type")
                    if ct not in ALLOWED_COL_TYPES:
                        errs.append("%s type 非法：%r（允许 %s）"
                                    % (cw, ct, "|".join(ALLOWED_COL_TYPES)))
                    elif ct in ("item_tags", "pattern_tags") and \
                            not str(col.get("tag_set") or "").strip():
                        errs.append(cw + " 选了物品标签列就必须给 tag_set")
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


def remove_subtable_row(text, prefix, index):
    """删掉 ``[prefix.N]`` 子表块并把后面的编号**依次前移**（不留洞）。

    插件按连续编号遍历（buttons.1..K），中间挖掉一个会出现洞 —— 按钮会
    从洞的位置开始消失。只动段标题行，字段内容原样保留；块前的空行一并
    收掉，保持段落间距一致。
    """
    import re as _re
    prefix = (prefix or "").strip()
    if not _re.match(r"^[A-Za-z0-9_-]+$", prefix):
        return None, "子表名不合法：%r" % (prefix,)
    lines = text.splitlines(keepends=True)
    head = "[%s.%d]" % (prefix, int(index))
    start = None
    for i, l in enumerate(lines):
        if l.strip() == head:
            start = i
            break
    if start is None:
        return None, "找不到 [%s.%d]" % (prefix, index)
    end = len(lines)
    for i in range(start + 1, len(lines)):
        t = lines[i].strip()
        if t.startswith("[") and t.endswith("]"):
            end = i
            break
    s0 = start
    while s0 > 0 and lines[s0 - 1].strip() == "":
        s0 -= 1
    del lines[s0:end]
    pat = _re.compile(r"^\[(%s)\.(\d+)\]$" % _re.escape(prefix))
    out = []
    for l in lines:
        t = l.strip()
        m = pat.match(t)
        if m:
            n = int(m.group(2))
            if n > index:
                # ★ 只重写**纯段头行**：注释里的 `[buttons.N]` 字样不动
                l = "[%s.%d]" % (prefix, n - 1) + \
                    ("\n" if l.endswith("\n") else "")
        out.append(l)
    return "".join(out), None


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
        # 冒号左右都要空格：`label= "x"` 虽然合法，但和文件里其它行不一致，
        # 玩家一眼看不出这是机器写的
        fields.append("%s = %s" % (k.rstrip(), v))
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


def append_row(text, name, blank=(), bump=""):
    """加一条：先按数组表 `[[name]]` 试，再按编号子表 `[name.N]` 试。"""
    new_text, err = append_table_row(text, name, blank=blank, bump=bump)
    if new_text:
        return new_text, None
    new2, err2 = append_subtable_row(text, name)
    if new2:
        return new2, None
    return None, err or err2


def set_table_cell(text, table, index, key, token, insert=False):
    """改第 ``index`` 条 ``[[table]]`` 里的某一格 → ``(new_text, error)``。

    这是**界面层的写盘口**：界面只产生结构化值（页号区间 / 标签 id），
    token 由调用方用 :func:`page_token` / :func:`list_token` 构造好再进来，
    所以玩家永远不会把 `""5133-515""` 这种东西敲进文件。

    ``insert=True``：这一格在文件里**还不存在**时补一行（`key = token`），
    插在该段最后一个条目之后、缩进跟同段条目一致。用途是「这一条还没收
    任何物品类型」时玩家点「＋」加第一个标签 —— 以前这种行根本没有入口。

    写入仍然走 `config_model` 的无损行模型（只改这一行的值，注释/缩进/
    其他行一字不动），写完**复验**：
    1. 全文仍是合法 TOML；
    2. 该表条数不变（不能顺手多/少一条）；
    3. 该格的新值 == 期望值（写完读回来不对，就放弃）。
    """
    import re as _re
    table = (table or "").strip()
    key = (key or "").strip()
    if not _re.match(r"^[A-Za-z0-9_.-]+$", table) or not _re.match(r"^[A-Za-z0-9_.-]+$", key):
        return None, "表名/列名不合法"
    if not isinstance(token, str) or not token.strip():
        return None, "新值为空"
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return None, "条号不合法：%r" % (index,)

    from configview import config_model as _cm
    lines, meta = _cm.parse(text)
    head = "[[%s]]" % table
    blocks = [i for i, ln in enumerate(lines)
              if ln.kind == "section" and (ln.raw or "").strip() == head]
    if not blocks:
        return None, "配置文件里没有 [[%s]] 这一段" % table
    if idx < 0 or idx >= len(blocks):
        return None, "条号越界：只有 %d 条" % len(blocks)
    start = blocks[idx]
    end = blocks[idx + 1] if idx + 1 < len(blocks) else len(lines)
    target = None
    for i in range(start + 1, end):
        if lines[i].kind == "entry" and lines[i].key == key:
            target = i
            break
    old_vtype = "array"
    if target is None:
        if not insert:
            return None, "第 %d 条里没有 %s 这一项" % (idx + 1, key)
        # 补一行：放在这一段**最后一个条目之后**（不是段末 —— 段末可能挂着
        # 属于下一条的注释）。缩进抄同段第一个条目，视觉上才是一伙的。
        last, indent = None, ""
        for i in range(start + 1, end):
            if lines[i].kind == "entry":
                if last is None:
                    indent = lines[i].indent or ""
                last = i
        pos = last if last is not None else start
        nl, _m2 = _cm.parse("%s%s = %s" % (indent, key, token.strip()))
        if not nl or nl[0].kind != "entry":
            return None, "补这一项失败：%s = %s 解析不出来" % (key, token)
        lines.insert(pos + 1, nl[0])
        target = pos + 1
    else:
        old_vtype = lines[target].vtype

    tok = token.strip()
    if tok.startswith("["):
        if not _cm.set_array(lines[target], tok):
            return None, "数组格式不合法：%s" % tok
    else:
        _cm._set_value(lines[target], tok)       # noqa: SLF001 同项目内部
    new_text = _cm.serialize(lines, meta.get("newline", "\n"),
                             meta.get("trailing_newline", True))

    try:
        import tomllib
        before = tomllib.loads(text or "")
        after = tomllib.loads(new_text)
    except Exception as e:                       # noqa: BLE001
        return None, "写入后无法解析，已放弃：%s" % e
    b = before.get(table) or []
    a = after.get(table) or []
    if len(a) != len(b):
        return None, "写入后条数变了（%d → %d），已放弃" % (len(b), len(a))
    want = _parse_token_py(tok, old_vtype)
    if not (idx < len(a) and isinstance(a[idx], dict) and a[idx].get(key) == want):
        return None, "写回校验不符（写入 %r，读回 %r），已放弃" % (
            want, (a[idx] if idx < len(a) else {}).get(key))
    return new_text, None


def _parse_token_py(token, vtype):
    """把刚构造的 token 读成 Python 值（用于写后复验，判定口径与 config_model 一致）。"""
    t = (token or "").strip()
    if t.startswith("["):
        return _split_list_token(t)
    if len(t) >= 2 and t[0] in "\"'" and t[-1] == t[0]:
        return t[1:-1]
    if t.lower() in ("true", "false"):
        return t.lower() == "true"
    try:
        return int(t)
    except ValueError:
        try:
            return float(t)
        except ValueError:
            return t


def cell_meta(text, table, index, key):
    """定位某一格 → ``{"vtype","token","py"}``（找不到 → None）。

    用途：写盘前先看这一格原来是**字符串还是数字**。`page = 505`（数字）和
    `page = "505"`（字符串）在插件眼里的类型不同，改写时不能悄悄换掉。
    """
    from configview import config_model as _cm
    try:
        idx = int(index)
    except (TypeError, ValueError):
        return None
    lines, _meta = _cm.parse(text or "")
    head = "[[%s]]" % (table or "").strip()
    blocks = [i for i, ln in enumerate(lines)
              if ln.kind == "section" and (ln.raw or "").strip() == head]
    if idx < 0 or idx >= len(blocks):
        return None
    end = blocks[idx + 1] if idx + 1 < len(blocks) else len(lines)
    for i in range(blocks[idx] + 1, end):
        if lines[i].kind == "entry" and lines[i].key == (key or "").strip():
            try:
                token = _cm._value_token(lines[i])       # noqa: SLF001
            except Exception:                            # noqa: BLE001
                token = str(lines[i].value)
            cell = {"raw": token, "t": lines[i].vtype}
            return {"vtype": lines[i].vtype, "token": token, "py": _cell_py(cell)}
    return None


def set_json_cell(text, edits, expect=None):
    """JSON 里定点改若干标量（对象数组的一格 / 一对字段）→ ``(new_text, error)``。

    ★ 2026-11-22：实现并入 `_json_edit_scalar`（多了一条"顶层标量缺失键
    自动建键"），本函数保留为别名，老调用方一字不改。
    """
    return _json_edit_scalar(text, edits, expect)


def _insert_top_scalar(text, key, value):
    """顶层对象缺 key 时，在**第一个键之前**插入 ``"key": value,``。

    缩进对齐首键行；其余字节（注释、键序、空行）不动。JSON 声明里有、
    配置里还没出现的新键（如 1.93.0 的 allowMixedPages）首次修改时靠它落地。
    """
    import re as _re
    import json as _j
    m = _re.search(r"\{", text or "")
    if not m:
        return None, "不是 JSON 对象"
    nl = text.find("\n", m.end())
    first_line = text[m.end(): nl if nl != -1 else len(text)]
    indent = first_line[:len(first_line) - len(first_line.lstrip())] or "    "
    at = (nl + 1) if nl != -1 else len(text)
    ins = indent + '"%s": %s,\n' % (key, _j.dumps(value, ensure_ascii=False))
    return text[:at] + ins + text[at:], None


def _json_edit_scalar(text, edits, expect=None):
    """JSON 里定点改若干标量（对象数组的一格 / 一对字段）→ ``(new_text, error)``。

    ``edits`` = ``[(键名路径元组, 新值), ...]``。逐条走 `jsonconf.set_scalar`
    （区间替换：注释、缩进、键序不动），每写一条都重新解析一次 —— 上一处的
    替换会让后面所有 span 位移，拿旧 span 继续写会写错位置。

    写完必须复验：仍能解析，且每个路径的值 == 期望值；不符就放弃。
    """
    from configview import jsonconf
    cur = text or ""
    for path, value in edits or []:
        try:
            doc = jsonconf.parse(cur)
        except Exception as e:                   # noqa: BLE001
            return None, "JSON 解析失败：%s" % e
        try:
            cur = jsonconf.set_scalar(doc, tuple(path), value)
        except KeyError as e:
            # ★ 2026-11-22：声明里有、配置里还没写出的**顶层标量**（如
            #   1.93.0 的 allowMixedPages）首次修改时自动建键。
            if len(path) == 1:
                cur, ins_err = _insert_top_scalar(cur, path[0], value)
                if ins_err:
                    return None, "找不到这一项：%s" % e
            else:
                return None, "找不到这一项：%s" % e
        except Exception as e:                   # noqa: BLE001
            return None, "写入失败：%s" % e
    try:
        import json as _json
        data = _json.loads(cur)
    except Exception as e:                       # noqa: BLE001
        return None, "写入后不是合法 JSON，已放弃：%s" % e
    for path, value in (expect or edits or []):
        node = data
        try:
            for part in path:
                node = node[part]
        except (KeyError, IndexError, TypeError):
            return None, "写回后找不到 %r，已放弃" % (tuple(path),)
        if node != value:
            return None, "写回校验不符（%r 应为 %r，实际 %r），已放弃" % (
                tuple(path), value, node)
    return cur, None


def table_hints(decl, table):
    """从声明里取这张表的列口径 → ``(要清空的列, 要递增的页列)``。

    新增一条时**不能照抄上一条的物品清单**（会把上一页的东西也搬过来），
    所以物品列清空、页号往后顺延一位。都是按声明算的，不写死列名。
    """
    blank, bump = [], ""
    for g in (decl or {}).get("groups") or []:
        for o in g.get("options") or []:
            if o.get("key") != table or o.get("type") != "table":
                continue
            for col in o.get("columns") or []:
                ct = col.get("type")
                if ct in ("item_tags", "pattern_tags"):
                    blank.append(col.get("key"))
                elif ct == "page_range" and not bump:
                    bump = col.get("key")
    return blank, bump


def table_column(decl, table, column):
    """声明里这张表的某一列定义（找不到 → None；None 表示这一列不许改）。"""
    for g in (decl or {}).get("groups") or []:
        for o in g.get("options") or []:
            if o.get("key") != table or o.get("type") != "table":
                continue
            for c in o.get("columns") or []:
                if c.get("key") == column:
                    return c
    return None


def append_table_row(text, table, blank=(), bump=""):
    """在最后一个 ``[[table]]`` 块之后插入一段同结构的新块。

    返回 ``(new_text, error)``；``error`` 非空时不改原文。
    只做**局部插入**，不动任何已有行 —— 前缀注释、缩进、引号风格都原样保留。

    ``blank`` 里的列写空数组（物品清单），``bump`` 那一列页号 +1 ——
    否则「新增一条」会把上一条的物品也复制过来，玩家一不小心就把两个分类
    并到同一页。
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
            k, _, v = t.partition("=")
            k = k.strip()
            if k in (blank or ()):
                t = "%s = []" % k
            elif bump and k == bump:
                parts = page_parts(v)
                if parts:
                    nv = "%d" % (parts["end"] + 1)
                    q = v.strip()[:1]
                    t = "%s = %s" % (k, (q + nv + q) if q in ("\"", "'") else nv)
            fields.append(t)
    if not fields:
        return None, "上一条规则没有可复制的字段"
    # ★ 2026-11-21：块尾**不**再补空行。补了的话"加一条再删掉"会把文件末尾
    #   原有的空行一并吃掉（实测真实配置末尾本就有空行，删一次少 2 行）。
    #   现在新块只带前面的 1 个分隔空行，原有尾部空行原样留在后面。
    block = [head + "\n"] + [f + "\n" for f in fields]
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
    # 删的是**末尾那一块**（它后面只剩空行）→ 把它自己那个前导分隔空行也收掉。
    # ⚠ 只收**一个**：`append_table_row` 只加了一个；文件末尾原有的空行是玩家的
    #   历史内容，不能被"删一条规则"顺手抹掉（实测会少 2 行）。
    if not any(x.strip() for x in lines[end:]):
        if start > 0 and not lines[start - 1].strip():
            start -= 1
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
        # ★ 2026-11-01：多行「带结构的数组」会把行内表当成键。
        #   mapsense 的 targets 写成
        #       targets = [
        #         { level_id = 12 },
        #         { level_name = "Ancient Tunnels" },
        #       ]
        #   行解析按「有 = 就是条目」处理，于是多出 `{ level_id` 这种假键，
        #   界面上就冒出一行「「{ level id」= 119 },」——玩家完全看不懂。
        #   行内表不是独立选项（它属于上面那个数组），这里直接跳过。
        if ln.key.lstrip().startswith("{"):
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
                "min", "max", "unit", "step",
                # ★ 2026-11-21：`allow` = 允许的例外值（如金宠 `deposit_page`
                #   的 499 = 交给模组决定，它不在 0..255 里但合法）；
                #   `range_hint` = 给玩家看的区间说明（min–max 表达不了"或 499"这种）。
                "allow", "range_hint")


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
    if declared_type == "text" and _COLORISH_RE.match(str(hit.get("value") or "")):
        declared_type = "color"
    return {
        "key": key, "label": label, "type": declared_type,
        "advanced": False, "present": True,
        "value": hit["value"], "vtype": hit["vtype"], "idx": hit["idx"],
        # 前端据此在行尾标一个灰点：「这个选项还没有中文名」
        "label_source": "auto",
    }


def _split_list_token(raw):
    """`["a", "b c", 'd']` → ["a", "b c", "d"]（只拆引号外的逗号）。"""
    t = (raw or "").strip()
    if len(t) < 2 or not (t.startswith("[") and t.endswith("]")):
        return []
    inner, out, buf, quote = t[1:-1], [], "", ""
    for ch in inner:
        if quote:
            if ch == quote:
                quote = ""
            else:
                buf += ch
            continue
        if ch in "\"'":
            quote = ch
            continue
        if ch == ",":
            if buf.strip():
                out.append(buf.strip())
            buf = ""
            continue
        buf += ch
    if buf.strip():
        out.append(buf.strip())
    return out


def _cell_py(cell):
    """单元格原始 token → Python 值（与 config_model 的判读口径一致）。"""
    raw = "" if cell.get("raw") is None else str(cell["raw"])
    vt = cell.get("t") or "string"
    if vt == "array":
        return _split_list_token(raw)
    if vt == "bool":
        return raw.strip().lower() in ("true", "yes", "on")
    if vt == "number":
        try:
            return int(raw.strip())
        except ValueError:
            try:
                return float(raw.strip())
            except ValueError:
                return raw.strip()
    s = raw.strip()
    if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
        return s[1:-1]
    return s


def page_parts(raw):
    """``"505-506"`` / ``505`` → ``{"start":505,"end":506}``；认不出 → None。

    只认「纯数字」或「数字-数字」两种写法（插件注释里推荐的就是这两个）。
    认不出就返回 None，界面层据此把这一格标成只读 —— 不猜，也不改写。
    """
    import re as _re
    t = str(raw or "").strip().strip("\"'").strip()
    m = _re.match(r"^(\d{1,4})\s*[-–—~]\s*(\d{1,4})$", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return {"start": min(a, b), "end": max(a, b)}
    if _re.match(r"^\d{1,4}$", t):
        return {"start": int(t), "end": int(t)}
    return None


def page_shown(parts):
    if not parts:
        return ""
    if parts["start"] == parts["end"]:
        return "第 %d 页" % parts["start"]
    return "%d–%d 页" % (parts["start"], parts["end"])


def page_token(start, end, like_vtype="string", like_raw=""):
    """页号 → TOML token。单页沿用原类型，区间只能是字符串（插件要求）。"""
    try:
        a, b = int(start), int(end)
    except (TypeError, ValueError):
        raise ValueError("页号必须是数字")
    if a > b:
        a, b = b, a
    if a == b:
        if like_vtype == "number":
            return str(a)
        q = like_raw[:1] if like_raw[:1] in ("\"", "'") else '"'
        return q + str(a) + q
    q = like_raw[:1] if like_raw[:1] in ("\"", "'") else '"'
    return q + ("%d-%d" % (a, b)) + q


def list_token(values):
    """字符串列表 → TOML 数组 token（转义引号与反斜杠）。"""
    out = []
    for v in values or []:
        s = str(v).replace("\\", "\\\\").replace('"', '\\"')
        out.append('"' + s + '"')
    return "[" + ", ".join(out) + "]"


def _col_defaults(decl_cols, page_total=None):
    """声明列的表头清单（宽度/类型给前端渲染用，不含任何文件内容）。

    ★ 2026-11-21：箱子页列（`page_range`）如果声明里没写 `max`，就用**本机真实的
      共享仓库总页数**（`page_total`，来自 `d2rloader.toml` 的 5+add_shared_tabs）。
      原来前端兜底写死 999 —— 而共享仓库实际是 1000 页，第 1000 页会被误拒。
      读不到总数时（`page_total=None`）仍然退回声明值/前端兜底，不假报。
    """
    out = []
    for c in (decl_cols or []):
        if not c.get("key"):
            continue
        ct = c.get("type") or "text"
        mx = c.get("max")
        if ct == "page_range":
            # 箱子页的**真实上限只有运行期才知道**（5+add_shared_tabs，本机 1000），
            # 所以声明里的 max 只当"读不到总数时的兜底"；拿到了就以真实总数为准。
            # 否则声明里写死的 999 会把第 1000 页误判成越界。
            mx = page_total if isinstance(page_total, int) else mx
        out.append({"key": c["key"], "label": c["label"], "type": ct,
                    "tag_set": c.get("tag_set") or "",
                    "fields": list(c.get("fields") or []),
                    "readonly": bool(c.get("readonly", False)),
                    "min": c.get("min"), "max": mx,
                    "desc": c.get("desc") or ""})
    return out


def json_table_item(o, val, jpaths, game_root=None, data_dir=None,
                    page_total=None):
    """**JSON 对象数组** → 与 TOML 规则表**同一套**界面层（2026-11-01 用户要求）。

    `d2rl-auto-organize.json` 的 `categoryPages` 是 39 条
    ``{"key": "material:ore", "first": 10, "last": 19}``。以前只显示
    「39 条 · 需要文件编辑器」，玩家想改一页仓库号得自己去啃 JSON。

    现在按声明渲染成表格，风格与「分类存到指定的箱子」完全一致：

    - 分类列：只读，显示 `value_labels` 里的中文（映射不到就显示原 key —
      **不猜**，猜错等于给玩家一个错误的分类名）
    - 箱子页列：``type: page_range`` + ``fields: ["first","last"]``，
      一列两个数字框；写盘时拆成两个字段各自定点替换
    """
    decl_cols = o.get("columns") or []
    labels = o.get("value_labels") or {}
    base = tuple(jpaths.get(o.get("key")) or ())
    rows = val if isinstance(val, list) else []
    cells = []
    for ri, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        rc = []
        for col in decl_cols:
            ct = col.get("type") or "text"
            key = col["key"]
            if ct == "page_range":
                fs = list(col.get("fields") or [])
                if len(fs) != 2:
                    continue
                a, b = row.get(fs[0]), row.get(fs[1])
                ok = isinstance(a, int) and isinstance(b, int)
                parts = {"start": a, "end": b} if ok else None
                rc.append({"k": key, "ct": "page_range", "page": parts,
                           "shown": page_shown(parts) if ok else "",
                           "readable": ok, "i": ri, "fields": fs,
                           "jpath": list(base) + [ri]})
                continue
            v = row.get(key)
            shown = labels.get(str(v), str(v))
            rc.append({"k": key, "ct": "text" if col.get("readonly") else ct,
                       "raw": "" if v is None else str(v), "t": "string",
                       "i": ri, "shown": shown, "readable": True,
                       "readonly": bool(col.get("readonly", False)),
                       "jpath": list(base) + [ri, key]})
        cells.append(rc)

    return _item_of(o, None, {
        "present": True,
        "type": "table",
        "rows": rows,
        "cells": cells,
        "columns": _col_defaults(decl_cols, page_total),
        "rowcount": len(rows),
        # 表格有界面层，但不是「行内输入框」
        "readonly": True,
        "value": str(len(rows)),
        # 能不能改格子 / 能不能加删行 —— 两个开关分开（JSON 数组由插件定义，
        # 加行删行会让插件读到自己不认识的分类，所以只许改页号）
        "editable": True,
        "row_ops": "",
        "tag_sets": {},
        "tag_library": {"ok": True, "path": "", "error": ""},
    })


def _table_item(o, rows, cells, game_root=None, data_dir=None,
                page_total=None):
    """表格项 → 带**界面层**的单元格（chips / 页号区间 / 中文摘要）。

    关键点：前端拿到的每一格都有 ``ct``（列类型）与 ``shown``（中文摘要）；
    原始 token 仍放在 ``raw`` 里，但只用于「这一格能不能读懂」，不再上屏。
    """
    from configview import item_tags
    decl_cols = o.get("columns") or []
    coldefs = {c["key"]: c for c in decl_cols if c.get("key")}
    tag_cache = {}
    items, _isrc, ierr = item_tags.load_items(game_root)

    def _tags(name):
        if not name:
            return []
        if name not in tag_cache:
            try:
                tag_cache[name] = item_tags.tag_table(name, data_dir, game_root)["tags"]
            except Exception:                    # noqa: BLE001  物品库坏了不该炸整页
                tag_cache[name] = []
        return tag_cache[name]

    # 列 = 声明列（顺序由声明定）+ 数据里出现但没声明的列（只读兜底）
    cols = list(_col_defaults(decl_cols, page_total))
    known = {c["key"] for c in cols}
    for ri in range(len(cells or [])):
        for cell in cells[ri] or []:
            if cell["k"] not in known:
                known.add(cell["k"])
                cols.append({"key": cell["k"], "label": cell["k"], "type": "raw",
                             "tag_set": "", "min": None, "max": None, "desc": ""})

    out_cells = []
    for ri, row in enumerate(cells or []):
        row_out = []
        for cell in row or []:
            cd = coldefs.get(cell["k"]) or {}
            ct = cd.get("type") or "raw"
            val = _cell_py(cell)
            c = dict(cell)
            c["ct"] = ct
            c["col"] = cd.get("label") or cell["k"]
            if ct == "page_range":
                parts = page_parts(val)
                c["page"] = parts
                c["shown"] = page_shown(parts) or (str(val) if val else "")
                c["readable"] = bool(parts)
            elif ct in ("item_tags", "pattern_tags"):
                tags = _tags(cd.get("tag_set"))
                codes = val if isinstance(val, list) else ([val] if val else [])
                if ct == "item_tags":
                    cls = item_tags.classify(codes, [], tags)
                    extras = [{"code": x, "label": item_tags.item_label(items, x)}
                              for x in cls["extra"]]
                else:
                    cls = item_tags.classify([], codes, tags)
                    extras = [{"code": x, "label": x} for x in cls["extra_patterns"]]
                c["chips"] = cls["chips"]
                c["extras"] = extras
                names = [ch["label"] + ("（部分）" if ch.get("partial") else "")
                         for ch in cls["chips"]]
                names += [e["label"] for e in extras]
                c["shown"] = "、".join(names)
                c["readable"] = True
            else:
                c["shown"] = "" if val is None else str(val)
                c["readable"] = True
            row_out.append(c)
        # ★ 2026-11-01（用户反馈）：空列也要能加标签。
        #   文件里「这一条没有 patterns / codes 键」时，原来这一格**根本不存在**，
        #   前端拿到的是「—」占位，玩家想给这条加第一个物品类型时没有入口 ——
        #   只能等它先有标签才有「＋」。这里给声明成标签类型的列补一格空的，
        #   前端照常渲染 chips + 「＋」，点下去走同一个写盘口（后端负责补出这一行）。
        have = {c["k"] for c in row_out}
        for cd in cols:
            if cd.get("type") not in ("item_tags", "pattern_tags"):
                continue
            if cd["key"] in have:
                continue
            row_out.append({"k": cd["key"], "raw": "", "t": "array",
                            "ct": cd["type"], "col": cd.get("label") or cd["key"],
                            "chips": [], "extras": [], "shown": "",
                            "readable": True, "missing": True})
        out_cells.append(row_out)

    item = _item_of(o, None, {
        "present": True,
        "type": "table",
        "rows": rows,
        "cells": out_cells,
        "columns": cols,
        "rowcount": len(rows),
        # 表格本身不是「行内输入框」，它有自己的界面层
        "readonly": True,
        "value": str(len(rows)),
        # TOML 数组表可以加/删行（新增一条会写一段新的 [[表]]），JSON 不行
        "editable": True,
        "row_ops": "toml",
        # 前端标签面板要的标签清单（id/label/count），不含任何文件内容
        "tag_sets": {k: {"tags": [{"id": t["id"], "label": t["label"],
                                   "kind": t["kind"], "count": t["count"]}
                                  for t in v]}
                     for k, v in tag_cache.items()},
        # 物品库状态：缺了就把「添加」按钮标灰，别让玩家点了才报错
        "tag_library": {"ok": bool(items), "path": _isrc or "",
                        "error": ierr or ""},
    })
    return item


def build_view(config_text, decl, game_root=None, data_dir=None,
               page_total=None):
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
                # 声明成 table 的 JSON 对象数组 → 与 TOML 规则表**同一套**界面层
                # （2026-11-01 用户要求：分类对应的页要和「分类存到指定的箱子」
                #   一样的布局与交互，别再让玩家去啃 JSON 原文）
                if o.get("type") == "table" and isinstance(val, list) and \
                        (not val or all(isinstance(x, dict) for x in val)):
                    opts_out.append(json_table_item(
                        o, val, jpaths, game_root=game_root, data_dir=data_dir,
                        page_total=page_total))
                    continue
                # ★ 声明成 keylist 的 JSON 数组（排序依据 sortKeys）必须**保留
                #   声明的控件类型** —— 下面这句原本按「值是什么」推类型，
                #   会把 keylist 改成 list，芯片编辑器就退化回一个文本框了。
                if o.get("type") == "keylist" and isinstance(val, list) and                         all(not isinstance(x, (dict, list)) for x in val):
                    typ = "keylist"
                extra = {
                    "present": val is not None,
                    "value": shown,
                    "type": typ if typ != "objarray" else "list",
                    # 写入要用的键名路径（JSON 不走行号）
                    # ★ 2026-11-22：声明里有、配置里还没写出的**顶层标量**
                    #   （如 1.93.0 的 allowMixedPages）—— jpath 回退 [键名]，
                    #   写盘端点会自动建键（见 _insert_top_scalar）。
                    "jpath": list(jpaths.get(o.get("key")) or
                                  ([o.get("key")]
                                   if o.get("key") else ())),
                }
                if typ in ("object", "objarray"):
                    # 对象 / 对象数组没法用一个输入框改 → 只读，并给一个
                    # **真实存在**的入口：开发者模式的文件编辑器。
                    # ★ 2026-11-01：原来这里的提示指向一个**界面上并不存在**
                    #   的「高级编辑器」——死链文案，已换成真实入口（文件编辑器）。
                    extra["readonly"] = True
                    extra["editor_open"] = True
                    if typ == "objarray":
                        extra["value"] = str(len(val)) + " 条 · 需要文件编辑器"
                    else:
                        extra["value"] = json.dumps(val, ensure_ascii=False)
                opts_out.append(_item_of(o, None, extra))
                continue
            if o.get("type") == "table":
                rows = tables.get(o.get("key")) or []
                # 2026-11-01 重构：表格走**界面层**（页号区间 + 中文标签 chips），
                # 不再把文件里的原始 token 摆到格子里让玩家照着敲
                opts_out.append(_table_item(
                    o, rows, tcells.get(o.get("key")) or [],
                    game_root=game_root, data_dir=data_dir,
                    page_total=page_total))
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
                item["editor_open"] = True
                if typ == "objarray":
                    item["value"] = str(len(val)) + " 条 · 需要文件编辑器"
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
            found = False
            if tgt:
                for i, g in enumerate(groups_out):
                    if g["id"] == tgt or g["name"] == tgt:
                        idx, found = i, True
                        break
            if tgt and not found:
                # ★ 2026-11-01：目标组声明了、但**当前没有自己的选项**（比如
                #   「每个按钮」这种只靠自动补行填充的组），groups_out 里就没有
                #   它，`idx` 会退回 0 —— 于是按钮的颜色/页号挤进了「常用」。
                #   这里按声明的名字补一个空组，自动补的行就会落到它下面。
                for g in decl.get("groups") or []:
                    if g.get("id") == tgt or g.get("name") == tgt:
                        groups_out.append({"id": g.get("id") or "",
                                           "name": g["name"],
                                           "desc": g.get("desc") or "",
                                           "advanced": bool(g.get("advanced", False)),
                                           "options": []})
                        idx = len(groups_out) - 1
                        break
            groups_out[idx]["options"].extend(extra)

    return {"ok": True, "title": decl.get("title", ""),
            "target": decl.get("target", ""),
            "auto_append": bool(decl.get("auto_append")),
            # 声明「这个配置里有可增的编号子表」（如 buttons、category）。
            # 插件以后多写一段 [buttons.9]，界面上的按钮照样能加第 10 个。
            "subtable_add": decl.get("subtable_add") or [],
            "groups": groups_out}
