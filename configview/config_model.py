# -*- coding: utf-8 -*-
"""配置文件解析层：TOML 与 key=value 双格式无损读写。纯逻辑，不依赖 UI。"""
import re

NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")
BOOL_KV = {"true", "false", "yes", "no", "on", "off"}
BOOL_TOML = {"true", "false"}
RANGE_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:to|–|—)\s*(-?\d+(?:\.\d+)?)", re.I)
RANGE_GUARDED_RE = re.compile(
    r"range\W{0,40}?(-?\d+(?:\.\d+)?)\s*(?:to|–|—)\s*(-?\d+(?:\.\d+)?)", re.I)
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


class Line:
    """配置文件中的一行。entry 行携带结构化值；其余行保留 raw 原样写回。"""
    __slots__ = ("kind", "raw", "indent", "key", "value", "sep",
                 "inline", "inline_pad", "vtype", "fmt", "quote",
                 "items", "arr_sep")

    def __init__(self, kind="blank", raw="", fmt="kv"):
        self.kind = kind          # blank | comment | section | entry
        self.raw = raw
        self.indent = ""
        self.key = ""
        self.value = ""
        self.sep = " = "
        self.inline = ""          # 行尾注释（含 # 或 ; 起始）
        self.inline_pad = " "     # 注释前的空白
        self.vtype = "string"     # bool | number | string | array
        self.fmt = fmt            # toml | kv
        self.quote = ""           # 字符串引号字符（TOML）
        self.items = []           # 数组元素（原始 token）
        self.arr_sep = ", "

    def copy(self):
        ln = Line(self.kind, self.raw, self.fmt)
        for s in self.__slots__:
            v = getattr(self, s)
            setattr(ln, s, list(v) if isinstance(v, list) else v)
        return ln


def has_cjk(text):
    return bool(CJK_RE.search(text or ""))


def detect_fmt(text):
    """出现带引号字符串或数组值则按 TOML 处理，否则按 key=value。"""
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith(("#", ";", "[")):
            continue
        if "=" in s:
            val = s.split("=", 1)[1].strip()
            if val[:1] in "[\"'":
                return "toml"
    return "kv"


def _split_inline(value_raw, fmt):
    """拆出行尾注释。字符串/数组括号内的 # ; 不算注释。
    返回 (值, 注释, 注释前空白)。"""
    in_str = None
    depth = 0
    for i, ch in enumerate(value_raw):
        if in_str:
            if ch == in_str:
                in_str = None
            continue
        if ch in "\"'":
            in_str = ch
            continue
        if ch == "[":
            depth += 1
            continue
        if ch == "]":
            depth -= 1
            continue
        if ch == "#" or (ch == ";" and fmt == "kv"):
            if i > 0 and value_raw[i - 1] in " \t":
                j = i
                while j > 0 and value_raw[j - 1] in " \t":
                    j -= 1
                return value_raw[:j].rstrip(), value_raw[i:], value_raw[j:i]
    return value_raw, "", ""


def _split_array_items(inner):
    items, buf, in_str, depth = [], [], None, 0
    for ch in inner:
        if in_str:
            buf.append(ch)
            if ch == in_str:
                in_str = None
            continue
        if ch in "\"'":
            in_str = ch
            buf.append(ch)
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
        if ch == "," and depth == 0:
            items.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        items.append(tail)
    return items


def _set_value(ln, token):
    """把值 token 分类填充到 Line。"""
    if token.startswith("[") and token.endswith("]") and len(token) >= 2:
        inner = token[1:-1].strip()
        ln.vtype = "array"
        ln.arr_sep = ", " if ", " in inner else ","
        ln.items = _split_array_items(inner)
        ln.value = token
        return
    if (len(token) >= 2 and token[0] in "\"'" and token[-1] == token[0]):
        ln.vtype = "string"
        ln.quote = token[0]
        ln.value = token[1:-1]
        return
    low = token.lower()
    if low in BOOL_TOML or (ln.fmt == "kv" and low in BOOL_KV):
        ln.vtype = "bool"
        ln.value = token
        return
    if NUM_RE.match(token):
        ln.vtype = "number"
        ln.value = token
        return
    ln.vtype = "string"
    ln.quote = ""
    ln.value = token


def set_array(ln, token):
    """把数组 token 写进 Line，并**同步 `items`**。

    ★ `items` 才是数组真正被渲染的字段（见 `Line.render`：
      `return "[" + ln.arr_sep.join(ln.items) + "]"`）。
      只改 `ln.value` 不动 `items`，序列化出来还是旧内容 ——
      2026-11-01 实测「界面上改了数组，保存后文件没变」就是这个原因。
    返回 False 表示 token 不是合法的 `[...]`。
    """
    t = (token or "").strip()
    if len(t) < 2 or not (t.startswith("[") and t.endswith("]")):
        return False
    inner = t[1:-1].strip()
    ln.vtype = "array"
    ln.arr_sep = ", " if ", " in inner else ","
    ln.items = _split_array_items(inner)
    ln.value = t
    return True


def parse(text, fmt=None):
    """解析配置文本。返回 (lines, meta)；meta 含 fmt/newline/trailing_newline。"""
    if fmt is None:
        fmt = detect_fmt(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = []
    for raw in text.splitlines():
        s = raw.strip()
        ln = Line("blank", raw, fmt)
        if not s:
            pass
        elif s.startswith("#") or s.startswith(";"):
            ln.kind = "comment"
        elif s.startswith("[") and s.endswith("]") and "=" not in s:
            ln.kind = "section"
        elif "=" in s:
            key_raw, eq, val_raw = raw.partition("=")
            val_raw = val_raw.rstrip()  # 行尾空白不保留进值
            value_token, inline, inline_pad = _split_inline(val_raw.strip(), fmt)
            if not value_token and not inline:
                # 形如 "key =" 的空值行，按注释保留以免误写
                ln.kind = "comment"
            else:
                ln.kind = "entry"
                ln.indent = raw[:len(raw) - len(raw.lstrip())]
                ln.key = key_raw.strip()
                ln.sep = key_raw[len(key_raw.rstrip()):] + "=" + \
                    val_raw[:len(val_raw) - len(val_raw.lstrip())]
                ln.inline = inline
                if inline:
                    ln.inline_pad = inline_pad or " "
                _set_value(ln, value_token)
        else:
            ln.kind = "comment"
        lines.append(ln)
    meta = {"fmt": fmt, "newline": newline,
            "trailing_newline": text.endswith(("\n", "\r\n"))}
    return lines, meta


def _value_token(ln):
    if ln.vtype == "array":
        return "[" + ln.arr_sep.join(ln.items) + "]"
    if ln.vtype == "string" and ln.quote:
        return ln.quote + ln.value + ln.quote
    return ln.value


def serialize(lines, newline="\n", trailing=True):
    out = []
    for ln in lines:
        if ln.kind == "entry":
            tail = (ln.inline_pad + ln.inline) if ln.inline else ""
            out.append(f"{ln.indent}{ln.key}{ln.sep}{_value_token(ln)}{tail}")
        else:
            out.append(ln.raw)
    text = newline.join(out)
    if trailing and out:
        text += newline
    return text


def entry_comment(lines, idx):
    """条目上方连续注释块合并文本。"""
    comments = []
    i = idx - 1
    while i >= 0 and lines[i].kind == "comment":
        comments.insert(0, lines[i].raw.strip().lstrip("#;").strip())
        i -= 1
    return " ".join(c for c in comments if c)


def comment_block_range(lines, idx):
    """返回条目上方连续注释块的 [start, end) 行区间。"""
    i = idx - 1
    while i >= 0 and lines[i].kind == "comment":
        i -= 1
    return i + 1, idx


def has_key_comment(lines, idx):
    """选项上方是否已有翻译注释（含中文的注释行）。"""
    if idx <= 0 or lines[idx - 1].kind != "comment":
        return False
    return has_cjk(lines[idx - 1].raw)


def insert_key_comment(lines, idx, text):
    """在选项行正上方插入翻译注释行，返回插入位置。"""
    if not text.strip():
        return idx
    text = text.strip().replace("\n", " ")
    ln = make_comment_line(text, lines[idx].fmt)
    lines.insert(idx, ln)
    return idx


def insert_entry(lines, at_idx, key, value, fmt, comment=None):
    """在 at_idx 处插入新选项行（可选同时插入注释行）。返回新条目行索引。"""
    if comment:
        lines.insert(at_idx, make_comment_line(comment, fmt))
        at_idx += 1
    ln = Line("entry", "", fmt)
    ln.indent = ""
    ln.key = key
    ln.sep = " = "
    _set_value(ln, value)
    lines.insert(at_idx, ln)
    return at_idx


def delete_entry(lines, idx):
    """删除选项行。返回被删行。"""
    return lines.pop(idx)


def extract_range(comment):
    """从注释提取有效范围 (lo, hi)，无则 None。"""
    if not comment:
        return None
    m = RANGE_GUARDED_RE.search(comment) or RANGE_RE.search(comment)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


def make_comment_line(text, fmt):
    return Line("comment", f"# {text.strip()}", fmt)


_COMMENT_PREFIX_RE = re.compile(r"^(\s*[#;]+\s*)")


def set_key(lines, idx, key):
    """改写选项名。返回旧选项名。"""
    old = lines[idx].key
    lines[idx].key = key
    return old


def set_entry_comment(lines, idx, text):
    """整块改写选项上方的注释：删除原注释块后插入新注释行（多行按行拆）。
    text 为空则只删除不插入。返回 (起始行, 删除行数, 插入行数)。

    注意：翻译写回产生的注释行也在同一块里，会被一并替换——这是「编辑注释」
    的预期语义（用户看到的就是这个块）。"""
    start, end = comment_block_range(lines, idx)
    removed = end - start
    prefix = "# "
    if removed > 0:
        m = _COMMENT_PREFIX_RE.match(lines[start].raw)
        if m:
            prefix = m.group(1)
    fmt = lines[idx].fmt
    del lines[start:end]
    parts = [p.strip() for p in (text or "").splitlines() if p.strip()]
    for k, part in enumerate(parts):
        lines.insert(start + k, Line("comment", prefix + part, fmt))
    return start, removed, len(parts)
