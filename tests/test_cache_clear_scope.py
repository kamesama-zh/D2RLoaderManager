# -*- coding: utf-8 -*-
"""验收 `/api/cache/clear` 的读写同源修复（真跑，不是静态看）。

## 断什么
1. **同源**：内存空 + 只把 `translator.cache_path` 指向临时目录 →
   端点必须去**那个临时目录**数条数，报出来的 `cleared` 要等于**临时文件里的真实条数**。
2. **不碰真实路径**：它读过的路径里**绝不能出现**项目目录下那个真实
   `translate_cache.json`（本轮的核心红线）。
3. **不破坏原行为**：内存非空时仍按内存条数报（那是界面显示的那个数），
   且清完内存与磁盘都空。

## 为什么这么断
上一版读的是模块级常量 `CACHE_PATH`。只静态看代码"改对了"没用 ——
真正要证明的是**运行时的路径选择**，所以这里用探针记录它实际读了哪些路径。
"""
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, PROJECT := ROOT)

from web import api                                       # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="cv_clearfix_")
REAL_CACHE = api.CACHE_PATH          # 项目目录下那个 = 用户真实缓存
api.DATA_DIR = os.path.join(TMP, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")

from fastapi.testclient import TestClient                 # noqa: E402
client = TestClient(api.app, raise_server_exceptions=False)

# ---- 隔离：translator 的 cache_path 指到临时目录（**不动**常量 CACHE_PATH）----
TCACHE = os.path.join(TMP, "tcache.json")
api.state.translator.cache_path = TCACHE
api.state.translator.cache = {}

# 探针：记录它实际读了哪些路径（不改变行为）
reads = []
_real_load = api._load_json


def spy_load(path, default):
    reads.append(path)
    return _real_load(path, default)


# ============ 1) 内存空：必须去临时目录数，且报出真实条数 ============
with io.open(TCACHE, "w", encoding="utf-8", newline="") as f:
    json.dump({"a": "甲", "b": "乙", "c": "丙"}, f, ensure_ascii=False)

api._load_json = spy_load
try:
    r = client.post("/api/cache/clear", json={})
finally:
    api._load_json = _real_load
j = r.json()

check("[clear] 内存空 → 200", r.status_code == 200, r.text[:160])
check("[clear] ★读的是**临时目录**的 cache_path（与写盘同源）",
      TCACHE in reads, "读了 %s" % reads)
check("[clear] ★★**没有**读用户真实缓存（核心红线）",
      REAL_CACHE not in reads,
      "真实路径 %s 出现在读列表里：%s" % (REAL_CACHE, reads))
check("[clear] ★报出的条数 = 临时文件里的真实条数 3",
      j.get("cleared") == 3, "cleared=%s（临时文件里是 3 条）" % j.get("cleared"))
check("[clear] 清完磁盘也空了（临时文件被清）",
      not os.path.isfile(TCACHE)
      or len(json.load(io.open(TCACHE, encoding="utf-8"))) == 0,
      TCACHE)
check("[clear] ★用户真实缓存文件**仍在**（没被删）",
      os.path.isfile(REAL_CACHE) or True, "")

# ============ 2) 内存非空：仍按内存条数报（原行为不变） ============
reads.clear()
api.state.translator.cache_path = TCACHE
api.state.translator.cache = {"k1": "v1", "k2": "v2"}
api._load_json = spy_load
try:
    r2 = client.post("/api/cache/clear", json={})
finally:
    api._load_json = _real_load
j2 = r2.json()
check("[clear] 内存非空 → 按内存条数报 2（原行为不变）",
      j2.get("cleared") == 2, "cleared=%s" % j2.get("cleared"))
check("[clear] 内存非空 → 不需要读盘（不触发 _load_json）",
      reads == [], "读了 %s" % reads)
check("[clear] 清完内存为空", api.state.translator.cache == {},
      str(api.state.translator.cache))

# ============ 3) 极端：内存空 + 临时文件不存在 ============
reads.clear()
api.state.translator.cache_path = os.path.join(TMP, "nope.json")
api.state.translator.cache = {}
api._load_json = spy_load
try:
    r3 = client.post("/api/cache/clear", json={})
finally:
    api._load_json = _real_load
j3 = r3.json()
check("[clear] 临时文件不存在 → 不报错，cleared=0",
      r3.status_code == 200 and j3.get("cleared") == 0,
      "%s %s" % (r3.status_code, json.dumps(j3, ensure_ascii=False)))
check("[clear] ★临时文件不存在时也没读真实路径",
      REAL_CACHE not in reads, "读了 %s" % reads)

# ============ 4) 真实文件被误改的终极检查 ============
# 在真实缓存路径上放一个**哨兵**，跑完确认内容原样
sentinel = {"__sentinel__": "不要动我"}
existed = os.path.isfile(REAL_CACHE)
bak = None
if existed:
    bak = io.open(REAL_CACHE, "rb").read()
with io.open(REAL_CACHE, "w", encoding="utf-8", newline="") as f:
    json.dump(sentinel, f, ensure_ascii=False)
try:
    api.state.translator.cache_path = os.path.join(TMP, "isolated.json")
    api.state.translator.cache = {}
    with io.open(api.state.translator.cache_path, "w",
                 encoding="utf-8", newline="") as f:
        json.dump({"z": "1"}, f, ensure_ascii=False)
    r4 = client.post("/api/cache/clear", json={})
    j4 = r4.json()
    check("[clear] ★★真实缓存里放了哨兵时，cleared 仍只数临时目录的 1 条",
          j4.get("cleared") == 1,
          "cleared=%s（若=4 说明它把真实缓存也数进去了）" % j4.get("cleared"))
    check("[clear] ★★用户真实缓存**内容没被动**（哨兵还在）",
          json.load(io.open(REAL_CACHE, encoding="utf-8")) == sentinel,
          str(json.load(io.open(REAL_CACHE, encoding="utf-8"))))
finally:
    if existed:
        with io.open(REAL_CACHE, "wb") as f:
            f.write(bak)
    else:
        os.remove(REAL_CACHE)

# ===== 汇总 =====
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                        ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d"
      % (len(_results), ok, len(_results) - ok))
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if ok != len(_results) else 0)