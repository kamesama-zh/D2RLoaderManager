# -*- coding: utf-8 -*-
"""QA2 独立全量单测跑器：逐个跑 tests/test_*.py，统计每个脚本的通过/失败数。

为什么要自己写跑器（本项目没有 pytest，是一堆独立脚本）：
  - 逐脚本隔离：一个崩了不影响后面的，退出码也收得到
  - 拿到**每个脚本**的独立数字，而不是一个笼统的总数
  - 记录每个脚本的耗时，方便看有没有卡住的

用法：.venv/Scripts/python.exe tests/probe_qa2_runall.py
"""
from __future__ import print_function

import io
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = os.path.join(ROOT, '.venv', 'Scripts', 'python.exe')

PASS_RE = re.compile(r'通过\s*(\d+)')
PASS2_RE = re.compile(r'(\d+)\s*passed')
OK_RE = re.compile(r'^OK$', re.M)
FAIL_RE = re.compile(r'(?:FAIL|失败)\D{0,20}(\d+)')
# 「通过 15，失败 0」这种成对写法最可靠（几乎每个脚本都这么收尾）
PAIR_RE = re.compile(r'通过\s*(\d+)\s*[，,、]\s*失败\s*(\d+)')
# 兜底：行尾的「失败 0」/「失败：0」。
# ★ 2026-11-21：以前用的是「失败」后 6 个非数字内抓数字，结果 close_game 输出里
#   那句**报错文案**（`TerminateProcess 失败，错误码 5`）被读成"失败 5 条"——
#   全量每周都挂着 5 个假失败。改成要求"失败"后面紧跟数字且到行尾。
FAIL_TAIL_RE = re.compile(r'失败\s*[:：]?\s*(\d+)\s*$', re.M)


def count_from(out):
    """从输出里尽量提取 (通过, 失败)。取不到就返回 None，由退出码兜底。"""
    p = f = None
    m = PAIR_RE.search(out)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = PASS_RE.search(out)
    if m:
        p = int(m.group(1))
    m2 = PASS2_RE.search(out)
    if m2:
        p = int(m2.group(1))
    # 失败数：只认"行尾的 失败 N"，不认报错文案里的"失败，错误码 5"
    mt = FAIL_TAIL_RE.search(out)
    if mt:
        f = int(mt.group(1))
    return p, f


def main():
    scripts = sorted(f for f in os.listdir(HERE)
                     if f.startswith('test_') and f.endswith('.py'))
    print('发现 %d 个test_*.py 脚本\n' % len(scripts))
    rows = []
    total_pass = 0
    total_fail = 0
    unknown = 0
    failed_scripts = []
    for s in scripts:
        t0 = time.time()
        try:
            r = subprocess.run([PY, os.path.join('tests', s)],
                               cwd=ROOT, capture_output=True,
                               timeout=600)
            out = (r.stdout or b'').decode('utf-8', 'replace')
            err = (r.stderr or b'').decode('utf-8', 'replace')
            code = r.returncode
        except subprocess.TimeoutExpired:
            out, err, code = '', 'TIMEOUT', -99
        dt = time.time() - t0
        p, f = count_from(out + '\n' + err)
        status = 'OK' if code == 0 else 'FAIL(exit=%s)' % code
        if code != 0:
            failed_scripts.append((s, code))
        if p is None:
            # 输出里没标数（这个项目大部分脚本是自打印格式，不统一）→ 按退出码兜底
            unknown += 1
            p = 0
            f = 0 if code == 0 else 1
        elif f is None:
            f = 0
        elif code != 0 and not f:
            f = 1
        total_pass += p
        total_fail += f
        rows.append((s, status, p, f, dt))

    print('%-42s %-14s %6s %6s %8s' % ('脚本', '状态', '通过', '失败', '耗时'))
    print('-' * 84)
    for s, status, p, f, dt in rows:
        print('%-42s %-14s %6d %6d %7.1fs' % (s, status, p, f, dt))
    print('-' * 84)
    print('合计：%d 个脚本 | 通过 %d | 失败 %d | 输出未标数(按退出码判定) %d'
          % (len(rows), total_pass, total_fail, unknown))
    if failed_scripts:
        print('\n★ 退出码非 0 的脚本：')
        for s, c in failed_scripts:
            print('   %s (exit=%s)' % (s, c))
    return 0 if not failed_scripts else 1


if __name__ == '__main__':
    sys.exit(main())