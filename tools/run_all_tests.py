# -*- coding: utf-8 -*-
"""全量单测批跑器（2026-12-10 新增）。

本项目**没有 pytest** —— `tests/test_*.py` 各自是一个能直接 `python xxx.py`
跑的脚本，结尾打印一条汇总行。用 `pytest` 跑不了（既没有 pytest 依赖，
也不符合这些脚本的运行方式）。

## 用法

```
.venv/Scripts/python.exe tools/run_all_tests.py
.venv/Scripts/python.exe tools/run_all_tests.py tests/test_lootfilters.py
```

## 两个必须记住的坑

1. **子进程 stdout 的编码**：管道场景下 Python 按**本地代码页**（本机 cp936）
   输出，用 `encoding="utf-8"` 去收会整片乱码 → 汇总行正则全部匹配不上
   → 报一堆**假红**。必须给子进程设 `PYTHONIOENCODING=utf-8` + `PYTHONUTF8=1`。
2. **汇总行有两种格式**：
   - 「共 63 项断言：63 通过，0 失败」（通过数在「通过」**前面**）
   - 「共 17 项：通过：17，失败 0」（通过数在「通过」**后面**）
   还有「17/17 passed」和「xxx：全部通过」。
   ⇒ 不写死位置：取**最后一行含「失败」**里的**最后两个数字**；
   找不到就退回数 `PASS` / `FAIL` 行。
3. **`unittest` 类式文件没有「失败」二字**（只打 `Ran 24 tests` + `OK`），
   上面那套规则一条都匹配不上 → 整份记成 `0 项`，总数看着没变。
   所以单独有一条 `_unittest_counts()` 兜底。

## 退出码

全部通过 → 0；有失败 → 1（并逐条打印失败的脚本名与原因）。
"""
import glob
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
ENV = dict(os.environ)
ENV["PYTHONIOENCODING"] = "utf-8"
ENV["PYTHONUTF8"] = "1"

num = re.compile(r"\d+")
pat_passed = re.compile(r"(\d+)\s*/\s*(\d+)\s*passed")
#: `unittest` 类式写的文件（`test_remote_exec.py` / `test_remote_exec_api.py` /
#: `test_remote_manifest.py`）只打 `Ran 24 tests in 1.9s` + `OK`：
#: **既没有「失败」二字，也没有 PASS 行**。旧逻辑因此把它们整份记成 `0 项` ——
#: 总数看着没变，实际上新增的 35 项一个都没进统计（本轮踩到）。
pat_unittest_ran = re.compile(r"^Ran (\d+) tests? in ", re.M)
pat_unittest_bad = re.compile(r"^FAILED \((.*)\)$", re.M)
pat_unittest_ok = re.compile(r"^OK(?: \(|$)", re.M)


def _unittest_counts(out):
    """从 `unittest` 的输出里算 `(通过, 失败)`；不像 unittest 就返回 None。"""
    m = pat_unittest_ran.search(out)
    if not m:
        return None
    total = int(m.group(1))
    bad = pat_unittest_bad.search(out)
    if bad:
        # `FAILED (failures=1, errors=2, skipped=3)`：skipped 不算失败
        n = 0
        for part in bad.group(1).split(","):
            k, _, v = part.partition("=")
            if k.strip() in ("failures", "errors") and v.strip().isdigit():
                n += int(v)
        return total - n, n
    if pat_unittest_ok.search(out):
        return total, 0
    return None


def run_one(path):
    """返回 `(通过数, 失败数, 失败行列表)`。"""
    try:
        p = subprocess.run([PY, path], capture_output=True, text=True, env=ENV,
                           encoding="utf-8", errors="replace", timeout=300)
    except subprocess.TimeoutExpired:
        return 0, 1, ["超时（>300s）"]
    out = (p.stdout or "") + (p.stderr or "")
    lines = out.splitlines()

    ms = None
    for ln in reversed([x for x in lines if "失败" in x]):
        nums = num.findall(ln)
        if len(nums) >= 2:
            ms = (int(nums[-2]), int(nums[-1]))
            break
    if ms is None:
        m2 = pat_passed.search(out)
        if m2:
            ms = (int(m2.group(1)), int(m2.group(2)) - int(m2.group(1)))
    if ms is None:
        ms = _unittest_counts(out)
    if ms is None:
        n_pass = len([x for x in lines if x.strip().startswith("PASS")])
        n_fail = len([x for x in lines if x.strip().startswith("FAIL")])
        if n_pass or n_fail:
            ms = (n_pass, n_fail)
    if ms is None:
        # 扫描型脚本（只有 OK 行，没有 PASS/FAIL）：rc=0 就算过
        if p.returncode == 0:
            ms = (0, 0)
        else:
            return 0, 1, ["rc=%d 且没有可识别的汇总行" % p.returncode]

    fails = [x.strip()[:220] for x in lines
             if x.strip().startswith("FAIL") or x.strip().startswith("✗")
             or "  FAIL" in x[:8]]
    return ms[0], ms[1], fails


def main(argv):
    if argv:
        files = [os.path.abspath(a) for a in argv]
    else:
        files = sorted(glob.glob(os.path.join(ROOT, "tests", "test_*.py")))

    tot_pass = tot_fail = 0
    failed = []
    for f in files:
        ok, bad, fails = run_one(f)
        tot_pass += ok
        tot_fail += bad
        name = os.path.relpath(f, ROOT)
        if bad:
            failed.append((name, "%d/%d" % (ok, ok + bad)))
            print("[FAIL] %s  %d/%d" % (name, ok, ok + bad))
            for ln in fails[:10]:
                print("      " + ln)
        else:
            print("[ ok ] %s  %d" % (name, ok))

    print("")
    print("==== TOTAL: %d passed, %d failed ====" % (tot_pass, tot_fail))
    for name, why in failed:
        print("  FAIL %s  %s" % (name, why))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
