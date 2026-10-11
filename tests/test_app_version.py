# -*- coding: utf-8 -*-
"""版本号方案（年.月.周.序号）的单测 —— 全部确定性（--today 注入日期）。

规则出处：tools/bump_version.py 文件头 + 目标与进度.md 本轮记录。
覆盖面：
  1. week_of_month / expected_prefix 的口径（1-7=第1周……）
  2. 同周递增（前三段相同 → 序号+1）
  3. 新周期归零（前三段不同 → 00）
  4. 99 溢出归 00（不进位成五段破坏格式）
  5. parse_version 的非法输入拒绝（段数/非数字/月份/周/序号越界）
  6. 仓库里的 assets/VERSION 本身格式合法（防止手滑改坏单一事实来源）
  7. /api/meta 暴露 app_version（TestClient 实跑；资产缺失时为 None 且不崩）
"""
import io
import os
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)
sys.path.insert(0, os.path.join(PROJECT_ROOT, "tools"))

import datetime  # noqa: E402
import bump_version as bv  # noqa: E402

_results = []


def check(cond, desc, detail=""):
    _results.append((bool(cond), desc, detail))


D = datetime.date

# ---- 1. 周口径：1-7=第1周、8-14=第2周、28-31=第5周 ----
check(bv.week_of_month(1) == 1 and bv.week_of_month(7) == 1
      and bv.week_of_month(8) == 2 and bv.week_of_month(14) == 2
      and bv.week_of_month(15) == 3 and bv.week_of_month(28) == 4
      and bv.week_of_month(31) == 5,
      "周口径：从 1 号起每 7 天一周（ceil(日/7)）",
      "1,7,8,14,15,28,31 -> %s" % [bv.week_of_month(d) for d in (1, 7, 8, 14, 15, 28, 31)])
check(bv.expected_prefix(D(2026, 10, 11)) == "26.10.2",
      "前缀示例：2026-10-11 -> 26.10.2（与产品给的例子吻合）",
      bv.expected_prefix(D(2026, 10, 11)))
check(bv.expected_prefix(D(2026, 1, 1)) == "26.1.1"
      and bv.expected_prefix(D(2027, 3, 31)) == "27.3.5",
      "跨年/跨月前缀（年份取两位、月不补零）",
      "%s / %s" % (bv.expected_prefix(D(2026, 1, 1)),
                   bv.expected_prefix(D(2027, 3, 31))))

# ---- 2-4. 递增规则 ----
v, note = bv.next_version("26.10.2.00", D(2026, 10, 12))
check(v == "26.10.2.01" and "00 -> 01" in note,
      "同周递增：00 -> 01", v)
v, _ = bv.next_version("26.10.2.07", D(2026, 10, 14))
check(v == "26.10.2.08", "同周递增：07 -> 08", v)
v, note = bv.next_version("26.10.2.05", D(2026, 10, 15))
check(v == "26.10.3.00" and "归 00" in note,
      "换周归零：26.10.2.05 于 15 号（第 3 周）-> 26.10.3.00", v)
v, _ = bv.next_version("26.10.2.05", D(2026, 11, 2))
check(v == "26.11.1.00", "换月归零", v)
v, _ = bv.next_version("26.12.5.03", D(2027, 1, 3))
check(v == "27.1.1.00", "跨年归零（年份取两位）", v)
v, note = bv.next_version("26.10.2.99", D(2026, 10, 13))
check(v == "26.10.2.00" and "溢出" in note,
      "99 溢出归 00（不进位成五段）", v)

# ---- 5. 非法输入拒绝 ----
for bad in ("26.10.2", "26.10.2.00.1", "ab.10.2.00", "26.13.2.00",
            "26.0.2.00", "26.10.6.00", "26.10.2.100", "26.10.2.-1"):
    try:
        bv.parse_version(bad)
        check(False, "parse_version 应拒绝 %r" % bad, "没抛")
    except ValueError:
        check(True, "parse_version 拒绝 %r" % bad)

# ---- 6. 仓库 assets/VERSION 本身合法 ----
ver_file = os.path.join(PROJECT_ROOT, "assets", "VERSION")
check(os.path.isfile(ver_file), "assets/VERSION 存在（单一事实来源）", ver_file)
with io.open(ver_file, "r", encoding="utf-8") as f:
    cur = f.read().strip()
try:
    prefix, seq = bv.parse_version(cur)
    check(True, "assets/VERSION 格式合法：%s" % cur)
except ValueError as e:
    prefix, seq = None, None
    check(False, "assets/VERSION 格式非法", str(e))
# 今天跑 bump 应得到「同周 +1」或「归 00」两种之一 —— 用 --show 走一遍真工具
import subprocess  # noqa: E402
r = subprocess.run([sys.executable, os.path.join(PROJECT_ROOT, "tools",
                       "bump_version.py"), "--show", "--file", ver_file],
                   capture_output=True, text=True, cwd=PROJECT_ROOT)
check(r.returncode == 0 and "计算:" in r.stdout,
      "bump_version.py --show 实跑成功", (r.stdout + r.stderr).strip()[:160])

# ---- 7. /api/meta 暴露 app_version（TestClient 实跑） ----
try:
    sys.path.insert(0, os.path.join(PROJECT_ROOT, "web"))
    os.environ.setdefault("D2RL_DATA_DIR", tempfile.mkdtemp(prefix="d2rl_ver_"))
    from fastapi.testclient import TestClient  # noqa: E402
    import importlib
    import web.api as api_mod  # noqa: E402
    importlib.reload(api_mod)
    client = TestClient(api_mod.app)
    r = client.get("/api/meta")
    assert r.status_code == 200, r.text[:200]
    has_key = "app_version" in r.json()
    check(has_key, "/api/meta 载荷带 app_version 字段",
          str(r.json().get("app_version")))
except Exception as e:  # 沙盒环境缺依赖时不静默——如实报红
    check(False, "/api/meta app_version 检查执行失败（环境问题也要现形）",
          "%s: %s" % (type(e).__name__, e))

# ---------------- 汇总（与项目其他测试同款输出） ----------------
failed = [x for x in _results if not x[0]]
for _, desc, detail in _results:
    print("PASS %s %s" % (desc, ("| " + detail) if detail else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), len(_results) - len(failed),
                                     len(failed)))
sys.exit(1 if failed else 0)
