# -*- coding: utf-8 -*-
"""守卫：**只读 GET 端点必须是同步 `def`，不许写 `async def`**（2026-10-31）。

## 为什么（这是真实回归，不是洁癖）

FastAPI 的调度规则：

  · `async def` 端点 → 跑在**事件循环**上。里面只要有一处阻塞 I/O
    （扫磁盘、`urllib` 请求、`json.load` 大文件），**所有请求**都会被串起来排队；
  · 普通 `def` 端点 → 被丢到**线程池**，天然并行。

2026-10-17 那一轮把 **27 个只读端点**从 `async def` 改成 `def`，实测 8 并发
从「8 × 单次耗时」降到接近单次。随后新加的端点又写回了 `async def`，
到 2026-10-31 已经有 **6 个**只读 GET 中招：

    /api/library/health       扫整个插件库
    /api/tab/{tab_id}
    /api/plugins/name-overrides
    /api/hub/meta             urllib 走网络
    /api/hub/list             urllib 走网络 + 读索引
    /api/hub/progress

`hub_client` 用的是**同步** `urllib.request`，所以那两个端点在事件循环上
做网络请求——任意一次慢响应都会把整站拖住。

## 这个测试怎么判

1. **硬线**：扫描 `web/api.py` 的 AST，凡是 `@app.get(...)` / `@router.get(...)`
   装饰的函数，必须是 `def`；是 `async def` 且不在白名单 → **失败**。
2. **反向对照**：拿一段合成的「async GET」源码喂给同一个扫描函数，
   必须能被抓到（证明这条测试有牙齿，不是恒真断言）。
3. **信息项**：`async` 写端点里「零 await 却调用阻塞 API」的**存量清单**照实打印，
   **不判失败**——那些是写操作，改成同步会引入并发写（需另配锁，风险更高），
   留给后续单独评估，但列出来防止它继续膨胀。

白名单只给"确实必须 async 的 GET"（例如 SSE 流式响应）。加进来时必须写清原因。
"""
import ast
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
API = os.path.join(ROOT, "web", "api.py")

#: 需要保留 `async def` 的 GET 端点：{函数名: 原因}。
#: 空字典 = 目前**一个都不该有**。真要加，请写清为什么不能同步。
ASYNC_GET_ALLOW = {}

#: 调用即视为阻塞的常见名字（用于统计 async 写端点的存量，不判失败）。
BLOCKING = {
    "open", "walk", "listdir", "stat", "makedirs", "copy2", "copyfile",
    "remove", "rename", "replace", "Popen", "run", "load", "dump",
    "read_text", "write_text", "extractall", "rglob", "glob", "urlopen",
}

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))


def _decorator_names(dec):
    """`@app.get("/x")` → 'app.get'；`@app.get` → 'app.get'。"""
    if isinstance(dec, ast.Call):
        dec = dec.func
    if isinstance(dec, ast.Attribute):
        base = dec.value
        if isinstance(base, ast.Name):
            return "%s.%s" % (base.id, dec.attr)
        return dec.attr
    if isinstance(dec, ast.Name):
        return dec.id
    return ""


def scan(src):
    """扫一段源码，返回 `(violations, blocking_async)`。

    `violations`：async GET 端点（不在白名单里）的 `(函数名, 行号, 装饰器)`；
    `blocking_async`：async 函数里「零 await 却调用阻塞 API」的 `(函数名, 行号, 调用名)`。
    """
    tree = ast.parse(src)
    violations = []
    blocking_async = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        decs = [_decorator_names(d) for d in node.decorator_list]
        is_get = any(n.endswith(".get") for n in decs)
        is_async = isinstance(node, ast.AsyncFunctionDef)
        if is_get and is_async and node.name not in ASYNC_GET_ALLOW:
            violations.append((node.name, node.lineno, ",".join(d for d in decs if d.endswith(".get"))))
        if is_async:
            awaits = [n for n in ast.walk(node)
                      if isinstance(n, (ast.Await, ast.AsyncWith, ast.AsyncFor))]
            if not awaits:
                calls = set()
                for n in ast.walk(node):
                    if isinstance(n, ast.Call):
                        f = n.func
                        if isinstance(f, ast.Attribute):
                            calls.add(f.attr)
                        elif isinstance(f, ast.Name):
                            calls.add(f.id)
                hit = sorted(calls & BLOCKING)
                if hit:
                    blocking_async.append((node.name, node.lineno, ",".join(hit[:4])))
    return violations, blocking_async


# ---------------------------------------------------------------- 真实文件
src = io.open(API, encoding="utf-8", newline="").read()
violations, blocking_async = scan(src)

check("[守卫] ★ api.py 里没有 `async def` 的 GET 端点", not violations,
      "；".join("%s(L%d)" % (n, l) for n, l, _ in violations))
check("[守卫] 白名单为空时，扫描器确实认得出 GET 装饰器（自检）",
      len(scan('@app.get("/x")\ndef ok():\n    return 1\n')[0]) == 0)

# ---------------------------------------------------------------- 反向对照
# 合成一段"故意写错"的源码，同一个扫描器必须抓到 —— 证明断言不是恒真。
BAD = '''
@app.get("/api/demo")
async def demo_async_get():
    import urllib.request
    return urllib.request.urlopen("http://x")


@router.get("/api/demo2")
async def demo_async_get2():
    return 1


@app.post("/api/demo3")
async def demo_async_post():
    return 1
'''
bad_v, bad_b = scan(BAD)
check("[守卫] ★反向对照：合成的 async GET 被抓到（app.get）",
      any(n == "demo_async_get" for n, _, _ in bad_v), str(bad_v))
check("[守卫] ★反向对照：`router.get` 形式也被抓到", 
      any(n == "demo_async_get2" for n, _, _ in bad_v), str(bad_v))
check("[守卫] 反向对照：`async POST` 不算违规（只锁 GET）",
      not any(n == "demo_async_post" for n, _, _ in bad_v), str(bad_v))
check("[守卫] ★反向对照：async 里做阻塞 IO 会被统计出来",
      any(n == "demo_async_get" for n, _, _ in bad_b), str(bad_b))

# ---------------------------------------------------------------- 白名单机制
ASYNC_GET_ALLOW["demo_async_get"] = "自检：登记后应放行"
try:
    allow_v, _ = scan(BAD)
finally:
    ASYNC_GET_ALLOW.clear()
check("[守卫] 白名单登记后该端点放行",
      not any(n == "demo_async_get" for n, _, _ in allow_v), str(allow_v))

# ---------------------------------------------------------------- 信息项（不判失败）
print("")
print("  ── 信息项：async 写端点里「零 await + 调阻塞 API」的存量（不判失败）──")
print("     共 %d 个。这些是写操作，改同步会引入并发写，需另配锁后单独评估：" % len(blocking_async))
for n, l, h in blocking_async[:16]:
    print("       %-30s L%-5d %s" % (n, l, h))
print("")

print("=" * 66)
bad = 0
for name, ok, detail in _res:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> " + str(detail)) if (detail and not ok) else ""))
print("=" * 66)
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - bad, bad))
sys.exit(0 if bad == 0 else 1)
