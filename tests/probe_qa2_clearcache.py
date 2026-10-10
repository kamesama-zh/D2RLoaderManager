# -*- coding: utf-8 -*-
"""QA2 独立复核：`/api/cache/clear` 到底读了哪个文件（重点③）。

主理人担心的是：原来读模块级常量 `CACHE_PATH`，写盘走
`state.translator.cache_path` —— 两者不同源，于是「清缓存」会去**读用户真实数据**。

工程师已有 tests/test_cache_clear_scope.py。按规矩「改断言必须第二个看」，
我**不看它的结论、自己重做一遍**，而且用两种它没用的手段取证：

  手段1（黑盒·文件系统级）：把真实缓存换成「内容可辨识」的形态，
         跑完比对字节 —— 不依赖任何 monkeypatch，spy 不到就说明真没读。
  手段2（白盒·打开记录）：在 `open` 层记录所有被打开的路径，
         断言真实缓存路径**一次都没被打开**。

另外补一条它没验的：clear 之后**真实缓存必须仍可被正常读取**，
且 clear **不能删**真实缓存文件（只读不删）。

跑法：.venv/Scripts/python.exe tests/probe_qa2_clearcache.py
"""
from __future__ import print_function

import builtins
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

_results = []


def check(name, cond, detail=''):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix='qa2_cc_')
REAL_CACHE = os.path.join(ROOT, 'translate_cache.json')

#给真实缓存放一个**可辨识**的内容：读它必然产生可观测后果
REAL_MARK = {'__qa2_probe__': 'REAL-SHOULD-NEVER-BE-COUNTED__',
             'x1': '真实1', 'x2': '真实2', 'x3': '真实3', 'x4': '真实4'}
_real_existed = os.path.isfile(REAL_CACHE)
_real_bak = io.open(REAL_CACHE, 'rb').read() if _real_existed else None
with io.open(REAL_CACHE, 'w', encoding='utf-8', newline='') as f:
    json.dump(REAL_MARK, f, ensure_ascii=False, indent=2)
_real_bytes = io.open(REAL_CACHE, 'rb').read()
print('真实缓存已置为可辨识形态：%d 字节 / %d 条'
      % (len(_real_bytes), len(REAL_MARK)))

from web import api                                          # noqa: E402
from fastapi.testclient import TestClient# noqa: E402

client = TestClient(api.app, raise_server_exceptions=False)

# ================= 手段2：open 级路径记录 =================
# ⚠️ 必须区分**读**与**写**：`translator.clear_cache()` 内部会 `_save()`，
#    而 `_save` 是 `open(self.cache_path, "w")` —— 那是**写**临时文件，本来就该发生。
#    我第一版断言写成「完全不open 任何缓存路径」，结果被这条正常的写盘打红，
#    那是**我的断言写错了**，不是源码缺陷。正确断言：没有「读」真实缓存。
_open_log = []          # (abs_path, mode)
_real_open = builtins.open


def spy_open(file, *a, **kw):
    try:
        p = os.path.abspath(file) if isinstance(file, str) else str(file)
        mode = kw.get('mode', a[0] if a else 'r')
        if 'translate_cache' in p or 'cache' in os.path.basename(p).lower():
            _open_log.append((p, mode))
    except Exception:
        pass
    return _real_open(file, *a, **kw)


def run_clear(cache_path, in_mem):
    """在 open 监控下 POST /api/cache/clear，返回 (响应json, 打开记录)"""
    api.state.translator.cache_path = cache_path
    api.state.translator.cache = dict(in_mem)
    _open_log[:] = []
    builtins.open = spy_open
    try:
        r = client.post('/api/cache/clear', json={})
    finally:
        builtins.open = _real_open
    return r, list(_open_log)


def reads_of(opened, path):
    """只取「读」模式的记录（'w'/'a' 是写，不算读用户数据）"""
    target = os.path.abspath(path)
    return [rec for rec in opened if rec[0] == target and 'r' in rec[1]]


def writes_of(opened, path):
    target = os.path.abspath(path)
    return [rec for rec in opened if rec[0] == target and any(
        c in rec[1] for c in 'wax')]


try:
    # ---------- 场景 A：内存空 + cache_path 指临时目录（临时里有 3 条） ----------
    TCACHE = os.path.join(TMP, 'tcache.json')
    with io.open(TCACHE, 'w', encoding='utf-8', newline='') as f:
        json.dump({'a': '甲', 'b': '乙', 'c': '丙'}, f, ensure_ascii=False)

    r, opened = run_clear(TCACHE, {})
    j = r.json()
    print('\n--- 场景A：内存空，cache_path -> 临时目录(3条) ---')
    print('   响应:', json.dumps(j, ensure_ascii=False))
    print('   打开记录:', opened)

    check('A HTTP 200', r.status_code == 200, r.text[:120])
    check('A ★读的是临时目录（TCACHE 被读了）',
          len(reads_of(opened, TCACHE)) > 0, str(opened))
    check('A ★★真实缓存路径一次都没被**读**（核心红线）',
          not reads_of(opened, REAL_CACHE),
          '真实缓存被读：%s' % opened)
    check('A ★★真实缓存连**写**都没有（清缓存不该动真实文件）',
          not writes_of(opened, REAL_CACHE),
          '真实缓存被写：%s' % opened)
    check('A ★cleared=3（只数临时目录的 3 条，不是真实的 4 条）',
          j.get('cleared') == 3,
          'cleared=%s（真实缓存里是 %d 条，若读到它会>=%d）'
          % (j.get('cleared'), len(REAL_MARK), len(REAL_MARK)))
    check('A cleared != 真实缓存条数 %d' % len(REAL_MARK),
          j.get('cleared') != len(REAL_MARK),
          'cleared=%s 恰好等于真实条数 → 说明读了真实缓存'
          % j.get('cleared'))
    check('A 临时文件真被清空了',
          (not os.path.isfile(TCACHE))
          or len(json.load(io.open(TCACHE, encoding='utf-8'))) == 0, TCACHE)

    # ---------- 场景 B：内存非空 → 不该读盘 ----------
    r, opened = run_clear(TCACHE, {'k1': 'v1', 'k2': 'v2'})
    j = r.json()
    print('\n--- 场景B：内存非空(2条) ---')
    print('   响应:', json.dumps(j, ensure_ascii=False))
    print('   打开记录:', opened)
    check('B 按内存条数报 2（原行为不变）', j.get('cleared') == 2,
          'cleared=%s' % j.get('cleared'))
    check('B 内存非空时不读盘取条数（不该数磁盘）',
          reads_of(opened, TCACHE) == [], '读了临时文件：%s' % opened)
    check('B 内存非空时只写临时文件（_save 的正常写盘）',
          len(writes_of(opened, TCACHE)) > 0, str(opened))
    check('B ★真实缓存没被读',
          not reads_of(opened, REAL_CACHE), str(opened))
    check('B ★真实缓存没被写',
          not writes_of(opened, REAL_CACHE), str(opened))
    check('B 清完内存为空', api.state.translator.cache == {},
          str(api.state.translator.cache))

    # ---------- 场景 C：临时文件不存在 ----------
    r, opened = run_clear(os.path.join(TMP, 'nope.json'), {})
    j = r.json()
    print('\n--- 场景C：临时文件不存在 ---')
    print('   响应:', json.dumps(j, ensure_ascii=False))
    check('C 不报错、200 + cleared=0',
          r.status_code == 200 and j.get('cleared') == 0,
          '%s %s' % (r.status_code, json.dumps(j, ensure_ascii=False)))
    check('C 真实缓存没被读', not reads_of(opened, REAL_CACHE), str(opened))
    check('C 真实缓存没被写', not writes_of(opened, REAL_CACHE), str(opened))

    # ---------- 场景 D：真实缓存里有 4 条时，清完真实缓存必须原封不动 ----------
    check('D ★真实缓存内容一字未改（sha1 级比对）',
          io.open(REAL_CACHE, 'rb').read() == _real_bytes,
          '真实缓存被改动了！')
    check('D ★真实缓存仍可正常解析且哨兵还在',
          '__qa2_probe__' in json.load(io.open(REAL_CACHE, encoding='utf-8')),
          '哨兵丢了')
finally:
    # 还原真实缓存（QA 只读纪律：验完必须还原）
    if _real_existed:
        with _real_open(REAL_CACHE, 'wb') as f:
            f.write(_real_bak)
    elif os.path.isfile(REAL_CACHE):
        os.remove(REAL_CACHE)
    shutil.rmtree(TMP, ignore_errors=True)

ok = sum(1 for _, c, _ in _results if c)
print('\n================ QA2 clear_cache 独立复核 ================')
for name, cond, detail in _results:
    print('  %s %s%s' % ('PASS' if cond else 'FAIL', name,
                        ('  -> ' + detail) if (detail and not cond) else ''))
print('共 %d 项：通过 %d，失败 %d' % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)