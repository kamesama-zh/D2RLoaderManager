# -*- coding: utf-8 -*-
"""第 7 轮回归测试：启动页开关「保存失败: [object Object]」。

真因（两层，都要防复发）：

1. **传参类型**：`launch.js` 的开关 onclick 传 JS 布尔字面量（`setEntry(20, true)`），
   而 `UpdateReq.value: Optional[str]` → Pydantic 422 → 开关 100% 存不上。
2. **错误不可读**：`errText()` 对 422 的 `{detail:[{loc,msg,...}]}` 直接字符串化，
   只显示 `[object Object]`，真实原因被吞掉。

**为什么上一轮的 338+143+55 条验证全绿还是漏了**：
- 后端单测只测 `/api/launch` 的读取，测不到前端传参类型；
- DOM E2E 的 H6 写值断言用的是 `API.updateEntry(id, idx, "true")`，
  **绕开了界面的 onclick**，等于把出问题的那一行跳过去了。

所以本文件除了接口断言，还有一条**静态契约检查**：直接扫 launch.js 源码，
禁止 `Launch.setEntry(i, <裸布尔/数字>)` 这种写法复现。

运行：.venv/Scripts/python.exe tests/test_round7.py
（对真实 d2rloader.toml 的**副本**操作，绝不写用户真实文件）
"""
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402
from web import api  # noqa: E402

REAL_TOML = r"H:\gamess\D2r3.29777\d2rloader\config\d2rloader.toml"
JS_DIR = os.path.join(_ROOT, "web", "static", "js")

# ★ 免得环境里游戏/loader 恰好在跑导致写操作全被 409 拦下
#   （实测 2026-10-07：2 项假失败全是这个）。`_running_guard` 调的是
#   `which_game_process()`，打桩要打在它上面，只打 is_game_running 会漏。
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""
client = TestClient(api.app)
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def main():
    tmp = tempfile.mkdtemp(prefix="r7_")
    try:
        # ============ 1. 422 必须返回可读中文（不是对象数组）============
        # 用真实端点触发：body 校验发生在路由函数体之前，所以假 tab_id 也会先吃 422
        print("\n=== 1. 请求体校验失败 → 可读中文 ===")
        URL = "/api/tab/__probe__/update"

        r = client.post(URL, json={"idx": 1, "value": True})
        check("布尔 value 被拒（契约保持严格）", r.status_code == 422, str(r.status_code))
        body = r.json()
        detail = body.get("detail")
        check("detail 是字符串而非数组", isinstance(detail, str), type(detail).__name__)
        check("detail 不含 [object Object]",
              "[object Object]" not in str(detail), str(detail))
        check("detail 是中文可读", "不合法" in str(detail) and "文本" in str(detail),
              str(detail))
        errs = body.get("errors")
        check("errors 保留结构化明细（可调试）",
              isinstance(errs, list) and errs and errs[0].get("field") == "value",
              str(errs)[:120])

        r2 = client.post(URL, json={"idx": "x", "value": "ok"})
        check("idx 类型错也中文化",
              r2.status_code == 422 and "行号" in str(r2.json().get("detail")),
              str(r2.json().get("detail")))

        # 合法 body 会继续往下走（此处因 tab 不存在而 404），说明 handler 没误伤
        r3 = client.post(URL, json={"idx": 1, "value": "ok"})
        check("合法 body 通过校验、继续执行", r3.status_code == 404, str(r3.status_code))
        check("/api/meta 正常", client.get("/api/meta").status_code == 200, "")

        # 一般 HTTPException 的 detail 仍是原文（别被 handler 改写）
        r4 = client.post("/api/open", params={"path": os.path.join(tmp, "nope.toml")})
        check("404 的 detail 仍是原始字符串",
              r4.status_code == 404 and "文件不存在" in str(r4.json().get("detail")),
              str(r4.json().get("detail")))

        # ============ 2. 真实 toml 副本：写一项 → 只有 1 行变 ============
        print("\n=== 2. 端到端写一项（真实 toml 副本）===")
        if not os.path.isfile(REAL_TOML):
            check("真实 toml 存在（缺则跳过本节）", True, "文件不存在，跳过")
        else:
            copy = os.path.join(tmp, "d2rloader.toml")
            shutil.copy2(REAL_TOML, copy)
            r = client.post("/api/open", params={"path": copy, "scope": "global"})
            check("open 副本", r.status_code == 200, str(r.status_code))
            data = r.json()
            tid = data["tab_id"]
            ent = next(e for g in data["data"]["groups"]
                       for e in g["entries"] if e["vtype"] == "bool")

            # 模拟界面开关的真实点击结果：**字符串** 'true'/'false'
            r = client.post(f"/api/tab/{tid}/update",
                            json={"idx": ent["idx"], "value": "false"})
            check("开关点击（字符串）写入成功", r.status_code == 200, r.text[:120])

            before = read(copy).splitlines(keepends=True)
            r = client.post(f"/api/tab/{tid}/save")
            check("save 成功", r.status_code == 200, r.text[:120])
            after = read(copy).splitlines(keepends=True)

            diffs = [i for i in range(min(len(before), len(after)))
                     if before[i] != after[i]]
            check("行数不变", len(before) == len(after),
                  f"{len(before)} -> {len(after)}")
            check("只有被点的那 1 行不同", len(diffs) == 1, str(diffs))
            if diffs:
                check(f"改的正是 {ent['key']}",
                      ent["key"] in after[diffs[0]], after[diffs[0]].strip())
            check("注释行数量不变",
                  sum(1 for l in after if l.lstrip().startswith("#")) ==
                  sum(1 for l in before if l.lstrip().startswith("#")),
                  f"{sum(1 for l in before if l.lstrip().startswith('#'))} -> "
                  f"{sum(1 for l in after if l.lstrip().startswith('#'))}")

        # ============ 3. 静态契约检查（防复发）============
        # ⚠️ 规则必须严格到能抓住**真的有 bug 的那一版**写法，否则就是假防线：
        #    坏：onclick="Launch.setEntry(${e.idx}, ${on ? "false" : "true"})"
        #        ↑ 它内部虽然出现了带引号的 "false"，但整体是个 JS 表达式，
        #          求值结果是布尔 → 422。只查「有没有引号」是抓不到的。
        #    好：onclick="Launch.setEntry(${e.idx}, '${next}')"
        print("\n=== 3. 静态契约：setEntry 第二参数必须是字符串 ===")

        def arg_ok(a):
            a = a.strip()
            if a.startswith("'") or a.startswith('"'):
                return True                                # 字符串字面量
            if re.fullmatch(r"-?\d+(\.\d+)?|true|false|null|undefined", a):
                return False                               # 裸字面量
            if a.startswith("$"):
                return False                               # 模板表达式 → 结果类型不可控
            return True                                    # this.value 等变量形式

        launch_src = read(os.path.join(JS_DIR, "launch.js"))
        calls = re.findall(r"Launch\.setEntry\(\s*([^,()]+?)\s*,\s*([^)]+?)\s*\)",
                           launch_src)
        check("找到 setEntry 调用点", len(calls) >= 2, f"{len(calls)} 处")
        bad_args = [a for _, a in calls if not arg_ok(a)]
        check("所有参数都安全（无裸字面量 / 无模板表达式）", not bad_args, str(bad_args))
        check("开关那处是带引号的字符串字面量",
              sum(1 for _, a in calls if a.strip().startswith("'")) >= 1,
              str([a for _, a in calls]))

        # 规则自检：拿「修复前的那一行」喂进去，必须判为不安全
        bad_line = 'onclick="Launch.setEntry(${e.idx}, ${on ? "false" : "true"})">'
        bad_hit = re.findall(r"Launch\.setEntry\(\s*([^,()]+?)\s*,\s*([^)]+?)\s*\)",
                             bad_line)
        check("规则自检：能抓住修复前的写法",
              bool(bad_hit) and not arg_ok(bad_hit[0][1]), str(bad_hit))

        app_src = read(os.path.join(JS_DIR, "app.js"))
        check("errText 会解析 detail 数组（422 可读）",
              "Array.isArray(raw)" in app_src, "")
        check("errText 不再直接返回对象",
              "return d || e.message" not in app_src, "")

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
