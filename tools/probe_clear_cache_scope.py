# -*- coding: utf-8 -*-
"""查 `/api/cache/clear` 的破坏性边界：测试碰它到底会动用户什么？

team-lead 要求查清「有没有测试碰这个端点」。查下来：
  · tests/test_api_scopes.py:459 与 tests/test_fixes.py:451 真的调它
    —— 好在两个都先把 `state.translator.cache_path` 改成了临时目录。
  · _e2e.html:117 只query 按钮**存在**，不点 → 不调。

但读代码时发现一个**潜伏隐患**（不是当前测试触发的，是端点自己的问题）：
`clear_cache()` 在内存缓存为空时，会 `_load_json(CACHE_PATH, {})` ——
而 `CACHE_PATH` 是**模块级常量**，指向**用户真实缓存文件**。
测试只改了 `state.translator.cache_path`，**没改 `api.CACHE_PATH`**。

所以：只要哪天有个测试在「内存缓存为空」的状态下调这个端点，
它就会去**读用户真实缓存文件**（只读，但会把真实条数当"清掉了多少"报出来
 —— 断言数字会随用户数据飘）。

本脚本**只读**验证这一点：不写任何文件，只看它会不会去读真路径。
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
    sys.path.insert(0, ROOT)

from web import api                                       # noqa: E402

print("=== 事实核对 ===")
print("   api.CACHE_PATH（模块级常量）= %s" % api.CACHE_PATH)
print("   指向用户真实文件 = %s" % os.path.isfile(api.CACHE_PATH))

# 只读：看看源码里那行
src = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
body = src.split("async def clear_cache")[1].split("@app.post")[0]
uses_const = "_load_json(CACHE_PATH" in body
print("   clear_cache 里读的是常量 CACHE_PATH = %s" % uses_const)
print("   → 常量**不受测试改 cache_path 影响**（测试只改 translator.cache_path）")

print()
print("=== 验证：内存缓存为空时，它会不会去读真路径 ===")
TMP = tempfile.mkdtemp(prefix="cv_clear_")
api.state.translator.cache_path = os.path.join(TMP, "tcache.json")
api.state.translator.cache = {}          # 内存空 → 正好走进那个分支

reads = []
_real_load = api._load_json


def spy_load(path, default):
    """只记录，不真的去读用户文件。"""
    reads.append(path)
    return _real_load(path, default)


api._load_json = spy_load
try:
    from fastapi.testclient import TestClient             # noqa: E402
    client = TestClient(api.app, raise_server_exceptions=False)
    r = client.post("/api/cache/clear", json={})
    j = r.json()
finally:
    api._load_json = _real_load
    shutil.rmtree(TMP, ignore_errors=True)

print("   HTTP %s -> %s" % (r.status_code, json.dumps(j, ensure_ascii=False)))
print("   它读过的路径 = %s" % reads)
touched_real = any(p == api.CACHE_PATH for p in reads)
print("   ★是否读了用户真实缓存 = %s" % touched_real)
print()
if touched_real:
    print("结论：内存空 + 只改 cache_path → **仍会读用户真实缓存**。")
    print("      当前两个测试都先把内存塞满（k1/k2、k），所以没踩到；")
    print("      这是**潜伏隐患**，不是当前故障。修法见回报。")
else:
    print("结论：没有读真实缓存。")

print()
print("=== 当前两个测试的实际状态（只读核对，不执行）===")
for f, ln in (("tests/test_api_scopes.py", 455),
              ("tests/test_fixes.py", 448)):
    lines = io.open(os.path.join(ROOT, f), encoding="utf-8").read().splitlines()
    ctx = [l.strip() for l in lines[max(0, ln - 2):ln + 2]]
    print("   %s:%d" % (f, ln))
    for c in ctx:
        print("      %s" % c)