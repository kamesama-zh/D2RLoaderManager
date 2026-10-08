# -*- coding: utf-8 -*-
"""死断言筛查 #1：静态提取探针里所有 push 的键，与实际输出键集对比。

用途：找出「探针里写了 push(...) 但本次运行从未执行」的键 —— 静默跳过的断言
（假绿入口）。`writeback_guard` 就是这样一条（见团队报告；本轮已改成真断言）。

## 它怎么核

1. 从 `web/static/_e2e.html` 静态抽出所有 `push("<字面量键>", ...)` 的键（跨行也吃，
   排除箭头函数定义 `log.push(k + "=" + v)`）。
2. 从 e2e 输出里抽出实际出现的键（`^ +key = ` 行，去重）。
3. 差集 = **静态有、实际无** = 死断言候选。

## ⚠️ 已知局限（复核时要看）

- 只看**合并后**的输出（`res1|res2`），**分不出**「只在 real 段 / 只在 sandbox 段」执行的键；
  真正严格的做法是**分段**捕获再各比一次（见 `probe_dead_assertions_permode.py`）。
- `--dump-dom` 会把探针 `<script>` 源码原样吐出，源码里也有 `push("...")` 字面量；
  本脚本只读**输出文件**里的 `key = ` 行，不碰 DOM 原文，故不受此影响。
- 注释里若写了 `push("...")` 也会被静态抽出 → 可能产生**假死候选**（需人工看一眼）。

## 实现约束

本项目测试纪律要求**探针里不许用正则**（正则转义在写文件时极易被 shell / Python
吃掉，已踩过一次）。所以下面的提取全部用 `str.find` 手写，不 import re。

跑法：
    .venv/Scripts/python.exe tests/probe_dead_assertions.py [输出文件]
默认输出文件：`_after_e2eui2.out`
"""
import collections
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
PROBE = os.path.join(_ROOT, "web", "static", "_e2e.html")


def _is_ident_char(ch):
    """近似 re 的 `\\w`（含 CJK）+ 点号 —— 用于负向后顾 `(?<![\\w.])`。"""
    return ch.isalnum() or ch == "_" or ch == "."


def static_push_keys(src):
    """抽出所有 `push("<字面量>")` 的键。零正则，用 find 手写。

    等价于 `(?<![\\w.])push\\(\\s*(["'])((?:(?!\\1).)+?)\\1`：
      - `push(` 前一个字符不能是标识符字符或点号（排除 `log.push(` / `xxxpush(`）；
      - `(` 与引号之间允许空白；
      - 引号成对，键取到下一个同类引号为止。
    """
    keys = []
    i = 0
    while True:
        j = src.find("push(", i)
        if j < 0:
            break
        i = j + 5
        if j > 0 and _is_ident_char(src[j - 1]):
            continue
        k = j + 5
        while k < len(src) and src[k] in " \t\n\r":
            k += 1
        if k >= len(src):
            break
        q = src[k]
        if q != '"' and q != "'":
            continue
        e = src.find(q, k + 1)
        if e < 0:
            continue
        keys.append(src[k + 1:e])
    return keys


def output_line_keys(out):
    """从输出里抽 `   key = value` 形态的键。零正则。"""
    keys = []
    for line in out.split("\n"):
        s = line.lstrip(" \t")
        if s == line or not s:              # 必须**有**前导空白（区分正文）
            continue
        p = s.find(" = ")
        if p <= 0:
            continue
        key = s[:p].strip()
        if not key or " " in key:
            continue
        keys.append(key)
    return keys


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        _ROOT, "_after_e2eui2.out")
    src = open(PROBE, encoding="utf-8").read()
    keys = static_push_keys(src)
    stat = set(keys)
    dups = {k: c for k, c in collections.Counter(keys).items() if c > 1}

    out = open(out_path, encoding="utf-8").read()
    linekeys = output_line_keys(out)
    dyn = set(linekeys)

    print("== 静态 ==")
    print("push( 文本出现次数        :", src.count("push("))
    print("抽出『字面量键』push 次数 :", len(keys))
    print("distinct 键数             :", len(stat))
    print("重复的键                  :", dups if dups else "无")
    print("\n== 实际输出 (%s) ==" % os.path.basename(out_path))
    print("key = 行数                :", len(linekeys))
    print("distinct 键数             :", len(dyn))
    print("\n== 差集 ==")
    print("静态有 / 输出无（死断言候选）:", sorted(stat - dyn))
    print("输出有 / 静态无（动态键？）  :", sorted(dyn - stat))
    return 0


if __name__ == "__main__":
    sys.exit(main())
