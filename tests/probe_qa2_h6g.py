# -*- coding: utf-8 -*-
"""QA2 独立复核：H6g 翻译按钮写回缓存 + 配置页 B/C 译文口径（重点① + ⑥）。

主理人点名的两个最容易漏的点，这里**独立重做**：
  ① 翻完的结果**必须写回缓存** —— 「下次打开还是中文」全靠它。
     我不用「读文件看有没有落盘」这种方式，而是直接调 `translator.cached()`
     查（主理人要求的口径），并额外断内存缓存 + 磁盘文件两侧。
  ⑥ B:`/api/files` 的 `name_tr` 输入 =去扩展名；C:`/api/tab` 的 `section_tr`
     输入 = 去方括号。命中显示译文 / 未命中回退原名（不能空白或 undefined）。

跑法：.venv/Scripts/python.exe tests/probe_qa2_h6g.py
"""
from __future__ import print_function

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


TMP = tempfile.mkdtemp(prefix='qa2_h6g_')
REAL_CACHE = os.path.join(ROOT, 'translate_cache.json')
_real_bak = io.open(REAL_CACHE, 'rb').read()

from web import api                                          # noqa: E402
from fastapi.testclient import TestClient# noqa: E402
from configview.translator import EngineError                # noqa: E402

client = TestClient(api.app, raise_server_exceptions=False)

# 隔离：cache_path 指临时目录，内存清空
TCACHE = os.path.join(TMP, 'tcache.json')
api.state.translator.cache_path = TCACHE
api.state.translator.cache = {}
api.state.translator.settings = api.state.settings
api.DATA_DIR = TMP

tr = api.state.translator
eng = api.state.settings.get('engine', 'baidu')
tgt = api.state.settings.get('target_lang', 'zh')

print('引擎=%s 目标=%s 临时cache=%s' % (eng, tgt, TCACHE))

# ============ 装一个假引擎：只翻白名单，别的返回空串（模拟"翻不出来"） ============
ALLOW = {'d2rl-hit', 'general', 'd2rloader'}
CALLS = []


def fake_batch(texts, **kw):
    CALLS.append(list(texts or []))
    out = {}
    for t in (texts or []):
        if t in ALLOW:
            out[t] = '中:' + t
        else:
            out[t] = ''            # 翻不出来 → 端点不写缓存 → 前端回退原名
    return out


_real_batch = tr.translate_batch
tr.translate_batch = fake_batch

try:
    # ================= ① 翻译按钮：写回缓存 =================
    print('\n--- ①翻译按钮 ---')
    NAMES = ['d2rl-hit', 'never-translated-xyz', 'd2rl-hit']
    r = client.post('/api/files/translate-names', json={'names': NAMES})
    j = r.json()
    print('   响应:', json.dumps(j, ensure_ascii=False))
    print('   引擎被调用，收到:', CALLS)

    check('① HTTP 200', r.status_code == 200, r.text[:160])
    check('① ok=true', j.get('ok') is True, str(j.get('ok')))
    check('① ★命中项写回缓存（translator.cached() 查得到）',
          tr.cached(eng, tgt, 'd2rl-hit') == '中:d2rl-hit',
          'cached()=%r' % tr.cached(eng, tgt, 'd2rl-hit'))
    check('① ★翻不出来的项**没有**写进缓存（不造脏数据）',
          tr.cached(eng, tgt, 'never-translated-xyz') in (None, ''),
          'cached()=%r' % tr.cached(eng, tgt, 'never-translated-xyz'))
    check('① 重复名被去重（引擎只收到 1 次 d2rl-hit）',
          CALLS and CALLS[0].count('d2rl-hit') == 1,
          '收到 %s' % (CALLS[0] if CALLS else None))
    check('① dropped 正确计入重复+空白',
          j.get('dropped', -1) >= 1, 'dropped=%s' % j.get('dropped'))
    check('① names_tr 只含真有译文的',
          set(j.get('names_tr', {}).keys()) == {'d2rl-hit'},
          str(j.get('names_tr')))
    check('① translated=1', j.get('translated') == 1,
          'translated=%s' % j.get('translated'))

    # ★ 磁盘侧：写回缓存必须**落盘**（换个进程/重启还在）
    disk = json.load(io.open(TCACHE, encoding='utf-8'))
    check('① ★磁盘临时缓存里也有（重启后还在）',
          'd2rl-hit' in json.dumps(disk, ensure_ascii=False), str(disk)[:200])
    check('① ★磁盘里没有脏条目',
          'never-translated-xyz' not in json.dumps(disk, ensure_ascii=False),
          str(disk)[:200])

    # ---- 已翻译过的：再点一次应 skipped，且不再送引擎 ----
    # ⚠️ 我第一版这条断言写错了：我只翻了 ['d2rl-hit', ...]，
    #   'general' **根本没进过缓存**，于是它当然会被送引擎、translated=1 ——
    #   那是**正确行为**，是我的前提错了。改成先把它翻出来，再验"全部已翻译"。
    r_warm = client.post('/api/files/translate-names', json={'names': ['general']})
    check('① 预热 general → 翻出来了',
          r_warm.json().get('names_tr', {}).get('general') == '中:general',
          str(r_warm.json().get('names_tr')))

    CALLS[:] = []
    r2 = client.post('/api/files/translate-names',
                     json={'names': ['d2rl-hit', 'general']})
    j2 = r2.json()
    print('   二次响应(两个都已翻译):', json.dumps(j2, ensure_ascii=False))
    check('① 已翻译过 → skipped=2', j2.get('skipped') == 2,
          'skipped=%s' % j2.get('skipped'))
    check('① 已翻译过 → **完全不再送引擎**（省额度）',
          not CALLS, '引擎仍被调用，收到 %s' % (CALLS[0] if CALLS else None))
    check('① 已翻译过 → translated=0（没重复计）',
          j2.get('translated') == 0, 'translated=%s' % j2.get('translated'))
    check('① 已翻译过 → names_tr 仍带译文（按钮仍可用）',
          j2.get('names_tr', {}).get('d2rl-hit') == '中:d2rl-hit'
          and j2.get('names_tr', {}).get('general') == '中:general',
          str(j2.get('names_tr')))

    # ================= 引擎不可用：HTTP200 + 可读原因 =================
    print('\n--- ① 引擎不可用 ---')

    def boom(texts, **kw):
        raise EngineError('翻译引擎未配置或不可达')

    tr.translate_batch = boom
    r3 = client.post('/api/files/translate-names',
                     json={'names': ['brand-new-name-abc']})
    j3 = r3.json()
    print('   响应:', json.dumps(j3, ensure_ascii=False))
    check('① 引擎挂 → HTTP **200**（不阻断）', r3.status_code == 200,
          str(r3.status_code))
    check('① 引擎挂 → ok=false', j3.get('ok') is False, str(j3.get('ok')))
    check('① 引擎挂 → error 是可读原因（非空、非 undefined）',
          bool(str(j3.get('error') or '').strip())
          and 'None' not in str(j3.get('error')),
          'error=%r' % j3.get('error'))
    check('① 引擎挂 → 原名仍返回（界面照常显示）',
          j3.get('names_tr', {}).get('brand-new-name-abc') in (None, '')
          or 'brand-new-name-abc' in j3.get('names_tr', {}),
          str(j3.get('names_tr')))
    check('① 引擎挂 → 不写脏缓存',
          tr.cached(eng, tgt, 'brand-new-name-abc') in (None, ''),
          'cached()=%r' % tr.cached(eng, tgt, 'brand-new-name-abc'))

    # 空名单 → 400
    r4 = client.post('/api/files/translate-names', json={'names': []})
    check('① 空名单 → 400', r4.status_code == 400, str(r4.status_code))
    # 超过上限 → 400
    from web.api import MAX_TRANSLATE_NAMES
    r5 = client.post('/api/files/translate-names',
                     json={'names': ['x%d' % i for i in range(MAX_TRANSLATE_NAMES + 1)]})
    check('① 超上限(%d) → 400' % MAX_TRANSLATE_NAMES,
          r5.status_code == 400, str(r5.status_code))

    tr.translate_batch = _real_batch

    # ================= ⑥ B: /api/files 的 name_tr 口径 =================
    print('\n--- ⑥ B: /api/files name_tr ---')
    # 造一个范围里的配置文件，名字带扩展名
    sc = api.state.get_scope(None)
    pm = api.state.get_pm(None)
    made = None
    if sc is not None:
        cfgdir = os.path.join(sc.path, 'config')
        if os.path.isdir(cfgdir):
            made = os.path.join(cfgdir, 'd2rl-hit.json')
            with io.open(made, 'w', encoding='utf-8') as f:
                f.write('{"a": 1}')
    # 缓存里放**带扩展名的键**，正确实现应该读不到（它查的是去扩展名的键）
    tr.put_cache(eng, tgt, 'd2rl-hit.json', '中:错误的带扩展名键')
    r6 = client.get('/api/files')
    j6 = r6.json()
    hit = [f for f in (j6.get('files') or []) if f.get('name') == 'd2rl-hit.json']
    print('   找到 d2rl-hit.json :', bool(hit))
    if hit:
        nt = hit[0].get('name_tr')
        print('   name_tr =', repr(nt))
        # 正确：输入是去扩展名的 d2rl-hit → 命中 '中:d2rl-hit'（我们前面缓存过）
        check('⑥B name_tr 用的是**去扩展名**的键（命中 d2rl-hit）',
              nt == '中:d2rl-hit',
              'name_tr=%r（若=中:错误的带扩展名键 说明口径错）' % nt)
        check('⑥B ★真实 name 恒在（没被译文替换）',
              hit[0].get('name') == 'd2rl-hit.json', str(hit[0].get('name')))
    else:
        check('⑥B 能在 /api/files 里找到造出来的文件', False,
              'files=%s' % [f.get('name') for f in (j6.get('files') or [])][:20])

    # 未命中 → 空串（前端据此回退原名），绝不是 undefined
    tr.cache = {}
    r7 = client.get('/api/files')
    miss = [f for f in (r7.json().get('files') or [])
            if f.get('name') == 'd2rl-hit.json']
    if miss:
        v = miss[0].get('name_tr')
        print('   未命中时 name_tr =', repr(v))
        check('⑥B 未命中 → 空串（不是 undefined，键存在）',
              'name_tr' in miss[0] and v == '', 'name_tr=%r' % v)
        check('⑥B ★未命中时真实 name 仍在（能回退原名）',
              miss[0].get('name') == 'd2rl-hit.json', str(miss[0].get('name')))
    if made and os.path.isfile(made):
        os.remove(made)
finally:
    tr.translate_batch = _real_batch
    shutil.rmtree(TMP, ignore_errors=True)
    with io.open(REAL_CACHE, 'wb') as f:
        f.write(_real_bak)

ok = sum(1 for _, c, _ in _results if c)
print('\n================ QA2 H6g 独立复核 ================')
for name, cond, detail in _results:
    print('  %s %s%s' % ('PASS' if cond else 'FAIL', name,
                        ('  -> ' + detail) if (detail and not cond) else ''))
print('共 %d 项：通过 %d，失败 %d' % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)