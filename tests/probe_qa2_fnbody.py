# -*- coding: utf-8 -*-
"""QA2 独立评估：`tests/test_h_fixes.py` 的 `fn_body()` 下标缺陷（主理人第四问）。

## 缺陷
```python
i = src.find(header)
j = src.find(end, i)        # j 是**绝对**下标
return src[i:] if j < 0 else src[i:i + j]   # ← 却当成"长度"用
```
`j` 已是绝对下标，`i + j` 相当于从 `2*i` 起截 → **多截 i 个字符**。
`i` 通常是几百上千（文件开头到该函数的距离），于是"函数体"里混进了
**函数之前**的一大段无关代码。

## 关键问题：它到底会不会造成假绿？
主理人问的是「修了之后转红的，是真缺陷还是断言本身写错」。
所以我不猜，去**实测**：把正确的截取（`src[i:j]`）换上去，看：
  ① 多出来的到底是什么内容（是不是纯噪声）
  ② 有哪些断言的**判定条件**会因此改变
  ③ 改完会不会转红

跑法：.venv/Scripts/python.exe tests/probe_qa2_fnbody.py
"""
from __future__ import print_function

import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

TARGET = os.path.join(ROOT, 'tests', 'test_h_fixes.py')
src = io.open(TARGET, encoding='utf-8').read()


def fn_body_buggy(s, header, end='\n  },'):
    i = s.find(header)
    if i < 0:
        return ''
    j = s.find(end, i)
    return s[i:] if j < 0 else s[i:i + j]


def fn_body_fixed(s, header, end='\n  },'):
    i = s.find(header)
    if i < 0:
        return ''
    j = s.find(end, i)
    return s[i:] if j < 0 else s[i:j]


# ---------- 1) 找出所有调用点 ----------
calls = re.findall(r'fn_body\(\s*([A-Za-z_][\w\.]*)\s*,\s*(.+?)\s*\)', src)
print('=== 1) fn_body 调用点：%d 处 ===' % len(calls))
for a, b in calls:
    print('   fn_body(%s, %s)' % (a, b[:60]))

# ---------- 2) 逐个量化多截了多少、混进了什么 ----------
print('\n=== 2) 每个调用点：buggy vs fixed 的差异 ===')
# 找出被检查的源文件变量
SRC_VARS = {}
for m in re.finditer(r'^(\w+)\s*=\s*(?:io\.open|open)\(', src, re.M):
    pass

# 直接从测试文件里把源码变量找出来：形如  XXX = io.open(...)
for m in re.finditer(r'(\w+)\s*=\s*_read\("([^"]+)"\)', src):
    SRC_VARS[m.group(1)] = m.group(2)
for m in re.finditer(r'(\w+)\s*=\s*io\.open\(\s*([^,]+),', src):
    SRC_VARS[m.group(1)] = m.group(2)
for m in re.finditer(r'(\w+)\s*=\s*_src\(\)', src):
    SRC_VARS.setdefault(m.group(1), '?')
print('   识别到的源码变量：', SRC_VARS)

# 从 api.py / editor.js / app.js 里取真实源码
REAL = {
    'web/api.py': io.open(os.path.join(ROOT, 'web', 'api.py'), encoding='utf-8').read(),
    'web/static/js/editor.js': io.open(
        os.path.join(ROOT, 'web/static/js/editor.js'), encoding='utf-8').read(),
    'web/static/js/app.js': io.open(
        os.path.join(ROOT, 'web/static/js/app.js'), encoding='utf-8').read(),
}
for k, v in REAL.items():
    REAL[os.path.basename(k)] = v

# 收集所有 (header, end) 组合：手工从源码里提
combos = []
for m in re.finditer(r'fn_body\(\s*(\w+)\s*,\s*("(?:[^"\\]|\\.)*")\s*(?:,\s*("(?:[^"\\]|\\.)*")\s*)?\)',
                     src):
    var, header, end = m.group(1), m.group(2), m.group(3)
    header = header[1:-1].encode().decode('unicode_escape')
    end = (end[1:-1].encode().decode('unicode_escape')) if end else '\n  },'
    combos.append((var, header, end))
# 变量循环形式的：fn_body(s, "xxx") where s is a loop var
for m in re.finditer(r'for\s+(\w+)\s*,\s*(\w+)\s+in\s+.*?:\s*(?:.*?)fn_body\(\s*\1\s*,\s*("(?:[^"\\]|\\.)*")',
                     src, re.S):
    pass

print('\n   逐个对比：')
total_extra = 0
details = []
for var, header, end in combos:
    # 找到这个 header 对应的源码文本
    srcs = list(REAL.values())
    for s in srcs:
        if header in s:
            b = fn_body_buggy(s, header, end)
            f = fn_body_fixed(s, header, end)
            if not f:
                continue
            extra = b[len(f):] if b.startswith(f) else '(不是前缀关系)'
            n = len(b) - len(f)
            if n > 0:
                total_extra += n
                details.append((header[:40], n, extra[:200]))
            print('   header=%-42s buggy=%5d fixed=%5d  多截 %d 字符'
                  % (header[:42], len(b), len(f), n))
            break

print('\n=== 3) 多截出来的内容是什么（噪声还是函数体）===')
for h, n, ex in details:
    print('\n--- header=%s  多 %d 字符 ---' % (h, n))
    print(repr(ex[:300]))

# ---------- 4) 关键判断：多截的内容会不会影响断言 ----------
print('\n=== 4) 关键判断：多截内容是否含"判定用的关键字" ===')
print('（若含，则断言可能在断函数体之外的代码 → 改对了反而会红 =假绿风险）')
for h, n, ex in details:
    # 找test_h_fixes.py 里跟这些 header 配对的断言关键词
    print('\n--- header=%s ---' % h)
    # 抓该header 之后的断言行
    idx = src.find('fn_body(')
    lines = [ln for ln in src.splitlines()
             if 'fn_body(' in ln]
    print('   相关断言行数：', len(lines))