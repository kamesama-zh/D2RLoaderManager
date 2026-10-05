# -*- coding: utf-8 -*-
"""第 7 轮修复验证：开关传参类型 + 422 可读化 + 端到端落盘。

对真实 d2rloader.toml 的**副本**操作，绝不写用户真实文件。
"""
import os
import sys
import json
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(HERE)
sys.path.insert(0, PARENT)

from fastapi.testclient import TestClient
from web import api as api_mod

REAL_TOML = r"H:\gamess\D2r3.29777\d2rloader\config\d2rloader.toml"
client = TestClient(api_mod.app)
passed = failed = 0


def check(label, cond, actual=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  [PASS] {label}")
    else:
        failed += 1
        print(f"  [FAIL] {label}  --> {actual}")


def main():
    tmp = tempfile.mkdtemp(prefix="verify_r7_")
    copy = os.path.join(tmp, "d2rloader.toml")
    shutil.copy2(REAL_TOML, copy)
    r = client.post("/api/open", params={"path": copy, "scope": "global"})
    assert r.status_code == 200, r.text
    d = r.json()
    tid = d["tab_id"]

    bool_ent = next(e for g in d["data"]["groups"] for e in g["entries"]
                    if e["vtype"] == "bool")

    print("\n=== 1. 422 现在返回可读中文（不是对象数组）===")
    r = client.post(f"/api/tab/{tid}/update",
                    json={"idx": bool_ent["idx"], "value": True})
    check("布尔值仍被拒（契约保持严格）", r.status_code == 422, r.status_code)
    body = r.json()
    print(f"      detail = {body.get('detail')!r}")
    check("detail 是字符串", isinstance(body.get("detail"), str), type(body.get("detail")))
    check("detail 不含 [object Object]", "[object Object]" not in str(body.get("detail")), body)
    check("detail 是中文可读", "不合法" in str(body.get("detail")), body.get("detail"))
    check("errors 保留结构化明细", isinstance(body.get("errors"), list) and body["errors"], body)

    print("\n=== 2. 字符串正常写入 ===")
    r = client.post(f"/api/tab/{tid}/update",
                    json={"idx": bool_ent["idx"], "value": "false"})
    check("字符串 200", r.status_code == 200, r.text[:200])

    print("\n=== 3. 端到端落盘：注释/顺序一字不动，只有该行变 ===")
    before_lines = open(copy, encoding="utf-8").read().splitlines(keepends=True)
    r = client.post(f"/api/tab/{tid}/save")
    check("save 200", r.status_code == 200, r.text[:200])
    after_lines = open(copy, encoding="utf-8").read().splitlines(keepends=True)
    diffs = [(i, before_lines[i], after_lines[i])
             for i in range(min(len(before_lines), len(after_lines)))
             if before_lines[i] != after_lines[i]]
    check("行数不变", len(before_lines) == len(after_lines),
          f"{len(before_lines)} -> {len(after_lines)}")
    check("只有 1 行不同", len(diffs) == 1, diffs)
    if diffs:
        print(f"      {diffs[0][1].strip()!r}  ->  {diffs[0][2].strip()!r}")
        check("改的正是该项", bool_ent["key"] in diffs[0][2], diffs[0][2])
    check("注释行未被动过",
          sum(1 for l in after_lines if l.lstrip().startswith("#")) ==
          sum(1 for l in before_lines if l.lstrip().startswith("#")))

    print("\n=== 4. 其它字段的校验也中文化 ===")
    for payload, label in [({"idx": "not-an-int", "value": "x"}, "idx 类型错"),
                           ({}, "全空")]:
        r = client.post(f"/api/tab/{tid}/update", json=payload)
        print(f"      {label}: {r.status_code} {r.json().get('detail')!r}")

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n汇总: {passed} 通过, {failed} 失败")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
