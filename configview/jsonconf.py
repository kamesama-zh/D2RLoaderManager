# -*- coding: utf-8 -*-
"""JSON / JSONC 配置读写（F 节）。

## 为什么不能 `json.load` + `json.dump`

实测你机器上的真实文件：

- `config/BulkSkillPointAllocation.json`、`config/ForceLarzukSockets.json`
  **带 `//` 注释**（JSONC）。标准 `json.load` 直接抛异常 → 这些文件根本打不开。
- 注释里写的是**使用说明**（「Ctrl + click invests up to this many points…」），
  用 `json.dump` 重写会**把注释全部丢掉**，等于毁掉插件作者留下的文档。

## 因此采取「原文定点改写」策略

解析时记录每个值在原文中的**字符区间**；保存时只替换被改动值的区间，
其余字节（注释、空行、缩进、键序、尾随逗号风格）**一个都不动**。
这样天然满足 F2「保持原缩进与键序」。
"""
import json
import re

_NUM_RE = re.compile(r"^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$")


class JsonParseError(ValueError):
    """JSON/JSONC 语法错误。message 内含「第 N 行第 M 列」便于定位。"""

    def __init__(self, msg, pos, text):
        line = text.count("\n", 0, pos) + 1
        col = pos - (text.rfind("\n", 0, pos) + 1) + 1
        super().__init__(f"{msg}（第 {line} 行第 {col} 列）")
        self.line = line
        self.col = col
        self.pos = pos


class JsonDoc:
    """一个 JSON/JSONC 文档：解析结果 + 每个值在原文中的区间。"""

    __slots__ = ("text", "root", "spans", "newline", "trailing_newline", "path")

    def __init__(self, text, root, spans, path=None):
        self.text = text
        self.root = root
        self.spans = spans                      # {path_tuple: (start, end)}
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.trailing_newline = text.endswith(("\n", "\r\n"))
        self.path = path


class _Parser:
    def __init__(self, s):
        self.s = s
        self.i = 0
        self.n = len(s)
        self.spans = {}

    # ---- 空白与注释（JSONC 支持） ----
    def skip_ws(self):
        s, n = self.s, self.n
        while self.i < n:
            c = s[self.i]
            if c in " \t\r\n":
                self.i += 1
            elif c == "/" and self.i + 1 < n and s[self.i + 1] == "/":
                j = s.find("\n", self.i)
                self.i = n if j < 0 else j + 1
            elif c == "/" and self.i + 1 < n and s[self.i + 1] == "*":
                j = s.find("*/", self.i + 2)
                if j < 0:
                    raise JsonParseError("块注释未闭合", self.i, s)
                self.i = j + 2
            else:
                break

    def error(self, msg, pos=None):
        raise JsonParseError(msg, self.i if pos is None else pos, self.s)

    def parse(self):
        self.skip_ws()
        if self.i >= self.n:
            self.error("文件为空")
        v = self.parse_value(())
        self.skip_ws()
        if self.i < self.n:
            self.error("多余的字符")
        return v

    def parse_value(self, path):
        self.skip_ws()
        if self.i >= self.n:
            self.error("值缺失")
        start = self.i
        c = self.s[self.i]
        if c == "{":
            v = self.parse_object(path)
        elif c == "[":
            v = self.parse_array(path)
        elif c == '"':
            v = self.parse_string()
        else:
            v = self.parse_scalar()
        self.spans[path] = (start, self.i)
        return v

    def parse_object(self, path):
        out = {}
        self.i += 1                      # {
        self.skip_ws()
        if self.i < self.n and self.s[self.i] == "}":
            self.i += 1
            return out
        while True:
            self.skip_ws()
            if self.i >= self.n:
                self.error("对象未闭合")
            if self.s[self.i] != '"':
                self.error("键名必须是双引号字符串")
            key = self.parse_string()
            self.skip_ws()
            if self.i >= self.n or self.s[self.i] != ":":
                self.error("键名后缺少 ':'")
            self.i += 1
            out[key] = self.parse_value(path + (key,))
            self.skip_ws()
            if self.i < self.n and self.s[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.s[self.i] == "}":   # 容忍尾随逗号
                    break
                continue
            break
        self.skip_ws()
        if self.i >= self.n or self.s[self.i] != "}":
            self.error("对象未闭合")
        self.i += 1
        return out

    def parse_array(self, path):
        out = []
        self.i += 1                      # [
        idx = 0
        self.skip_ws()
        if self.i < self.n and self.s[self.i] == "]":
            self.i += 1
            return out
        while True:
            out.append(self.parse_value(path + (idx,)))
            idx += 1
            self.skip_ws()
            if self.i < self.n and self.s[self.i] == ",":
                self.i += 1
                self.skip_ws()
                if self.i < self.n and self.s[self.i] == "]":
                    break
                continue
            break
        self.skip_ws()
        if self.i >= self.n or self.s[self.i] != "]":
            self.error("数组未闭合")
        self.i += 1
        return out

    def parse_string(self):
        s = self.s
        start = self.i
        self.i += 1
        buf = []
        while self.i < self.n:
            c = s[self.i]
            if c == "\\":
                if self.i + 1 >= self.n:
                    self.error("转义未结束")
                esc = s[self.i + 1]
                mapping = {'"': '"', "\\": "\\", "/": "/", "b": "\b",
                           "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
                if esc == "u":
                    hexs = s[self.i + 2:self.i + 6]
                    try:
                        buf.append(chr(int(hexs, 16)))
                    except ValueError:
                        self.error("\\u 转义非法", self.i)
                    self.i += 6
                    continue
                buf.append(mapping.get(esc, esc))
                self.i += 2
                continue
            if c == '"':
                self.i += 1
                return "".join(buf)
            buf.append(c)
            self.i += 1
        self.error("字符串未闭合", start)

    def parse_scalar(self):
        s = self.s
        m = re.match(r"(true|false|null)", s[self.i:])
        if m:
            self.i += len(m.group(1))
            return {"true": True, "false": False, "null": None}[m.group(1)]
        m = re.match(r"-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?", s[self.i:])
        if m and m.group(0):
            self.i += len(m.group(0))
            txt = m.group(0)
            try:
                return float(txt) if ("." in txt or "e" in txt or "E" in txt) \
                    else int(txt)
            except ValueError:
                self.error("数字非法")
        self.error("无法识别的值")


def parse(text, path=None):
    """解析 JSON/JSONC。失败抛 JsonParseError（含行号列号）。"""
    p = _Parser(text)
    root = p.parse()
    return JsonDoc(text, root, p.spans, path)


def scalar_token(value):
    """把 Python 标量渲染成 JSON 字面量文本。"""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value) if isinstance(value, float) else str(value)
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def value_token(value, like_text=None, base_indent=0):
    """把**任意** JSON 值渲染成文本（数组 / 对象也支持）。

    与 `scalar_token` 的区别：那个只懂标量，数组会被 `str()` 成 Python repr
    （`['a', 'b']` 单引号），写进 JSON 就是非法文本。

    排版规则（尽量与原文件一字不差，diff 才干净）：
    - 原值单行（`["type", "name"]`）→ 输出单行
    - 原值跨多行 → 按**原文推断**的每层缩进宽度重排。
      缩进宽度不能写死 4：`d2rl-auto-organize.json` 用的是 **2 空格**
      （`  "blacklist": [` / `    "box",`），按 4 排会把 `]` 顶到行首，
      整个文件看起来被重排过。
    - `base_indent` = 该值所在行的行首缩进（`[` 所在的列），用来把 `]` 对齐回去。
    """
    if not isinstance(value, (list, dict)):
        return scalar_token(value)
    if like_text is None or chr(10) not in like_text:
        return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))

    m = re.search(chr(10) + r"([ \t]+)", like_text)
    first = len(m.group(1)) if m else base_indent + 2
    ind = max(1, first - base_indent)     # 每层缩进宽度（原文推断，通常 2）
    body = json.dumps(value, ensure_ascii=False, indent=ind)
    out = [body.split(chr(10))[0]]
    for ln in body.split(chr(10))[1:]:
        stripped = ln.lstrip(" ")
        depth = (len(ln) - len(stripped)) // ind
        out.append(" " * (base_indent + ind * depth) + stripped)
    return chr(10).join(out)


def set_value(doc, path, new_value):
    """把 path 处的值替换为任意 JSON 值（含数组 / 对象），其余字节不动。

    ★ 与 `set_scalar` 的分工：标量用哪个都行；**数组必须用这个** ——
      `set_scalar` 走 `scalar_token`，数组会被渲染成 Python repr，写出去是坏 JSON
      （2026-11-01：`blacklist` / `typeOrder` 这类数组因此一直没敢开放编辑）。
    """
    span = doc.spans.get(path)
    if span is None:
        raise KeyError(f"路径不存在: {path}")
    start, end = span
    like = doc.text[start:end]
    # 该值所在行的行首缩进（`[` 的列），用来把收尾的 `]` 对齐回原位
    line_start = doc.text.rfind(chr(10), 0, start) + 1
    head = doc.text[line_start:start]
    base = len(head) - len(head.lstrip(" "))
    return doc.text[:start] + value_token(new_value, like, base) + doc.text[end:]


def set_scalar(doc, path, new_value):
    """把 doc 中 path 处的标量替换为 new_value，返回新文本（其余字节不动）。

    只做**区间替换**，因此注释、缩进、键序、空行全部保留。
    """
    span = doc.spans.get(path)
    if span is None:
        raise KeyError(f"路径不存在: {path}")
    start, end = span
    return doc.text[:start] + scalar_token(new_value) + doc.text[end:]


def vtype_of(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "number"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "object" if isinstance(value, dict) else "array"


def display_value(value):
    """把标量渲染成输入框里可编辑的文本（往返一致）。"""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, float):
        return repr(value)
    return str(value)


def coerce(text, vtype):
    """把用户输入的文本还原成带类型的值。"""
    t = (text or "").strip()
    if vtype == "bool":
        low = t.lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
        raise ValueError("布尔值只能是 true / false")
    if vtype == "number":
        try:
            if _NUM_RE.match(t) and ("." not in t and "e" not in t.lower()):
                return int(t)
            return float(t)
        except ValueError:
            raise ValueError(f"不是合法数字：{t}")
    if vtype == "null":
        if t.lower() in ("null", ""):
            return None
        raise ValueError("null 字段不能填其它值（如需赋值请改文件）")
    return text


# ---------- 面向编辑器的展平（与 TOML 的 groups/entries 结构对齐） ----------

def to_editor(doc, kind="config"):
    """把 JSON 文档展平成编辑器可直接渲染的 groups/entries。

    分组规则：
    - 顶层对象的每个键 → 一个分组；键值是标量时归入「(顶层)」组
    - 顶层 `patches` 数组（内存补丁定义）→ **每个补丁一个分组**，便于 F5 结构化编辑
    - 其它数组 → 元素按 `键[i]` 逐项列出
    """
    groups = []
    root = doc.root

    if isinstance(root, dict):
        loose = []
        for key, val in root.items():
            if isinstance(val, dict):
                groups.append(_group(key, _flatten(val, (key,))))
            elif isinstance(val, list) and key == "patches":
                for i, el in enumerate(val):
                    if isinstance(el, dict):
                        title = el.get("description") or f"补丁 #{i + 1}"
                        groups.append(_group(f"补丁 #{i + 1} · {title}",
                                             _flatten(el, (key, i))))
                    else:
                        groups.append(_group(f"{key}[{i}]",
                                             [_entry((key, i), str(i), el)]))
            elif isinstance(val, list):
                groups.append(_group(key, _flatten_list(val, (key,))))
            else:
                loose.append(_entry((key,), key, val))
        if loose:
            groups.insert(0, _group("(顶层)", loose))
    elif isinstance(root, list):
        if root and all(isinstance(el, dict) for el in root):
            for i, el in enumerate(root):
                title = el.get("description") or f"#{i + 1}"
                groups.append(_group(f"#{i + 1} · {title}", _flatten(el, (i,))))
        else:
            groups.append(_group("(数组)", _flatten_list(root, ())))
    else:
        groups.append(_group("(值)", [_entry((), "(根)", root)]))

    entry_count = sum(len(g["entries"]) for g in groups)
    return {"fmt": "json", "kind": kind, "groups": groups,
            "entry_count": entry_count,
            "newline": doc.newline, "trailing_newline": doc.trailing_newline}


def _group(section, entries):
    return {"section": section, "start_idx": 0, "entries": entries}


def _flatten(obj, prefix):
    """把一个对象展平成叶子条目（嵌套对象用「a.b」当显示名）。"""
    out = []
    for k, v in obj.items():
        out.extend(_walk(v, prefix + (k,), str(k)))
    return out


def _walk(val, path, label):
    if isinstance(val, dict):
        out = []
        for k, v in val.items():
            out.extend(_walk(v, path + (k,), f"{label}.{k}"))
        return out
    if isinstance(val, list):
        return _flatten_list(val, path, label)
    return [_entry(path, label, val)]


def _flatten_list(lst, path, label=None):
    out = []
    for i, v in enumerate(lst):
        name = f"{label}[{i}]" if label else f"[{i}]"
        out.extend(_walk(v, path + (i,), name))
    return out


def _entry(path, key, value):
    return {
        "idx": len(path),                 # 仅用于前端 key（真索引用 path）
        "path": list(path),
        "key": key,
        "value": display_value(value),
        "vtype": vtype_of(value),
        "comment": "",
        "inline": "",
        "inline_pad": " ",
        "range": None,
        "items": [],
        "arr_sep": ", ",
        "quote": "",
        "has_key_comment": False,
        "tr_comment": "",
        "tr_key": "",
    }
