# -*- coding: utf-8 -*-
"""扫模板字符串（反引号）内是否混进了注释。

项目犯过两次、用户截图过两次：反引号里的 `//` 只是普通字符，
会被整段当正文渲染到页面上。所以每次改前端都要扫一遍。

## 为什么不能用「找反引号之间的原文」这种朴素写法
`${}` 里可以**再嵌一层模板串**，朴素的「遇到反引号就结束」会在
嵌套处提前收尾，之后整段错位 → 满屏假阳性（第一版就栽在这：
library.js 报出 15 处，实际 0 处）。

所以这里是一个小状态机，跟 JS 的词法走：
  模板串 → `${` 进表达式（**数花括号配对**，且表达式里还能再嵌模板串）
        → 表达式里遇到引号/反引号都按各自的规则跳过
        → 回到模板正文
另外要跳掉普通代码里的行注释与块注释 —— 否则 `// 见上面那段`
这种真注释会被当成模板串的开头。

⚠️ 反斜杠一律用 chr(92) 表示：走 shell heredoc 时反斜杠会被吃掉一层
（实测踩过：`'\\\\'` 变成 `'\\'` 直接 SyntaxError）。
"""
import io
import sys

BS = chr(92)
Q = chr(34)      # "
A = chr(39)      # '
PLACEHOLDER = chr(1)   # ${...} 的替身：不含斜杠，删掉会拼出假的 "//"


def _skip_string(src, i, q):
    """跳过 i 处的字符串（q是引号），返回结束后的下标。"""
    n = len(src)
    j = i + 1
    while j < n:
        c = src[j]
        if c == BS:
            j += 2
            continue
        if c == q:
            return j + 1
        j += 1
    return j


def _skip_line_comment(src, i):
    j = src.find(chr(10), i)
    return len(src) if j < 0 else j + 1


def _skip_block_comment(src, i):
    j = src.find("*/", i + 2)
    return len(src) if j < 0 else j + 2


def _skip_template(src, i, bad):
    """i 处是反引号。扫到配对的反引号，途中检查正文里有没有注释痕迹。

    返回结束后的下标。bad 是要收集的 [(相对行偏移, 片段)] 列表。
    """
    n = len(src)
    j = i + 1
    body = []                # 只累积「正文」部分，${} 里的代码不算
    while j < n:
        c = src[j]
        if c == BS:
            body.append(src[j:j + 2])
            j += 2
            continue
        if c == "`":
            text = "".join(body)
            # ⚠️ 排除 `https://` 这类**协议里的双斜杠**：模板串里很常见
            #   （`<input placeholder="https://api.deepseek.com/v1">`），
            #   它不是注释。第一版把plugins.js 的设置弹窗误报成1 处。
            if _has_comment(text):
                bad.append(text.strip()[:140])
            return j + 1
        if c == "$" and j + 1 < n and src[j + 1] == "{":
            j = _skip_expr(src, j + 2)
            # ⚠️ 替换成**不含斜杠**的占位符，不能直接删掉 ——
            #   `/api/tab/${id}/edit` 删掉 ${id} 就成了 `/api/tab//edit`，
            #   被误判成注释（第一版就栽在这，app.js 报了 12 处假阳性）。
            body.append(PLACEHOLDER)
            continue
        body.append(c)
        j += 1
    return j


def _skip_expr(src, i):
    """i 处是 `${` 之后。数花括号配对跳完整个表达式。

    表达式里可以再嵌模板串（那里面又有 `//` 也不能误报），
    所以遇到反引号要递归进 _skip_template（但**不**收集其内容）。
    """
    n = len(src)
    depth = 1
    j = i
    while j < n and depth:
        c = src[j]
        if c == BS:
            j += 2
            continue
        if c in (Q, A):
            j = _skip_string(src, j, c)
            continue
        if c == "`":
            j = _skip_template(src, j, [])
            continue
        if c == "/" and j + 1 < n and src[j + 1] == "/":
            j = _skip_line_comment(src, j)
            continue
        if c == "/" and j + 1 < n and src[j + 1] == "*":
            j = _skip_block_comment(src, j)
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        j += 1
    return j


def _has_comment(text):
    """这段模板正文里有没有**真正的**注释痕迹。

    排除两种合法的双斜杠：
      · `https://` / `http://` —— URL 的协议分隔符，模板串里到处都是；
      · 行尾URL 后面接文字（`//` 前一个字符是 `:`、`/`、字母数字的
        协议名一律放过）。
    判据：`//` 的**前一个字符**是 `:` 或 `/` → 当URL 放过；
    其余情况都当注释痕迹报出来（宁可多报，别漏报）。
    """
    for i, ch in enumerate(text):
        if ch != "/":
            continue
        nxt = text[i + 1:i + 2]
        if nxt == "*":
            return True
        if nxt == "/":
            prev = text[i - 1] if i else ""
            # URL 协议（https://）或路径里的双斜杠（a//b）→ 不是注释
            if prev in (":", "/"):
                continue
            return True
    return False


def scan(path):
    """返回 [(行号, 片段)]：模板串正文里混进注释痕迹的地方。"""
    src = io.open(path, encoding="utf-8").read()
    bad, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "`":
            hits = []
            i = _skip_template(src, i, hits)
            base = src[:i].count(chr(10))
            for k, txt in enumerate(hits):
                bad.append((max(1, base - 1), txt))
            continue
        if c in (Q, A):
            i = _skip_string(src, i, c)
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            i = _skip_line_comment(src, i)
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            i = _skip_block_comment(src, i)
            continue
        i += 1
    return bad


def main(paths):
    total = 0
    for p in paths:
        bad = scan(p)
        total += len(bad)
        print("%s -> %d 处" % (p, len(bad)))
        for line, txt in bad:
            print("   L~%d: %s" % (line, txt))
    print(chr(10) + "合计 %d 处" % total)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))