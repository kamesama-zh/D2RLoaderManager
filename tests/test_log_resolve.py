# -*- coding: utf-8 -*-
"""C3（2026-10-07）：插件日志文件名解析 —— 修了「加载过却恒显示『还不知道』」。

## 缺陷本体

`web/api.py` 原来这样拼日志名：

    log_name = "%s.log" % (e.get("plugin_id") or e.get("stem") or "")

实测本机`H:\\gamess\\Diablo3.3\\d2rloader\\logs\\` 里：

    库里的 stem                真实日志文件
    ------------------------  ---------------------------
    d2rl-auto-organize        d2rl-auto-organize.log            命中
    d2rl-item-quality-backgrounds  item-quality-backgrounds.log     ★ 少了 d2rl- 前缀

于是第二个插件读到 0 条记录 → 三态恒为 `unknown` → 界面显示「还不知道」，
而它的日志里明明有一条 `[ERROR] safety-check patch failed` 能判出「不能用」。

## 修法

`_resolve_log_name()` 依次尝试：plugin_id.log → stem.log → 去前缀.log →
模糊匹配（**必须唯一命中**）。找不到才退回旧猜测值。

本脚本用**真实的文件名组合**建沙盒，逐个验证策略，并做破坏自验证。
"""
import io
import os
import shutil
import sys
import tempfile
import atexit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web import api                                    # noqa: E402
from configview import plugin_observe as observe       # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def w(p, text):
    """写一个日志文件（带真实格式的时间戳行）。"""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with io.open(p, "w", encoding="utf-8") as f:
        f.write(text)


TMP = tempfile.mkdtemp(prefix="c3_log_")
atexit.register(shutil.rmtree, TMP, True)
LOGS = os.path.join(TMP, "logs")
os.makedirs(LOGS)

# ---- 铺真实形态的日志文件（内容抄自本机实测）----
w(os.path.join(LOGS, "d2rl-auto-organize.log"),
  "[2026-10-07 09:47:28.004] [INFO] [Plugin:d2rl-auto-organize] AutoOrganize: loaded.\n")
w(os.path.join(LOGS, "item-quality-backgrounds.log"),
  "[2026-10-07 09:47:28.016] [ERROR] [Plugin:item-quality-backgrounds] "
  "Plugin safety-check patch failed at RVA 0x2F5020: game bytes did not match\n"
  "[2026-10-07 09:47:35.328] [INFO] [Plugin:item-quality-backgrounds] active.\n")
# 干扰项：模糊匹配必须**不会**被它骗到
w(os.path.join(LOGS, "unrelated-other-tool.log"),
  "[2026-10-07 09:47:00.000] [INFO] something else\n")
# 两个都含 `beta` 的候选 → 模糊匹配必须拒绝（不唯一）
w(os.path.join(LOGS, "beta-one.log"), "[2026-10-07 09:47:00.000] [INFO] x\n")
w(os.path.join(LOGS, "beta-two.log"), "[2026-10-07 09:47:00.000] [INFO] y\n")


# =============== 1. 三种精确策略 ===============
check("[C3] 策略1：plugin_id.log 优先",
      api._resolve_log_name(LOGS, {"stem": "whatever", "plugin_id": "d2rl-auto-organize"})
      == "d2rl-auto-organize.log",
      api._resolve_log_name(LOGS, {"stem": "whatever", "plugin_id": "d2rl-auto-organize"}))

check("[C3] 策略2：stem.log 命中",
      api._resolve_log_name(LOGS, {"stem": "d2rl-auto-organize"})
      == "d2rl-auto-organize.log")

# ★ 这是本缺陷的核心样本
got = api._resolve_log_name(LOGS, {"stem": "d2rl-item-quality-backgrounds"})
check("[C3] ★策略3：去 d2rl- 前缀后命中（缺陷本体）",
      got == "item-quality-backgrounds.log", got)

# =============== 2. 三态真的判出来了 ===============
obs = observe.observed_dimensions(LOGS, got)
merged = observe.merge_manual({"stem": "d2rl-item-quality-backgrounds"}, obs)
check("[C3] ★找到日志后 has_log 为真", bool(obs.get("runs")), str(obs.get("runs")))
check("[C3] ★三态判为 broken（修前是 unknown）",
      merged.get("state") == "broken", str(merged.get("state")))

obs2 = observe.observed_dimensions(LOGS, "d2rl-auto-organize.log")
merged2 = observe.merge_manual({"stem": "d2rl-auto-organize"}, obs2)
check("[C3] 未改名那个仍判 works（没被改坏）",
      merged2.get("state") == "works", str(merged2.get("state")))

# =============== 2b. ★打 _lib_view 真实路径（不能只测函数）===============
# ⚠️ 上面 2 段的断言全都**直接调 `_resolve_log_name`**。自验证时把
#   `_lib_view` 里那行调用换回旧写法（`stem + ".log"`），上面 13 项
#   **照样全绿** —— 因为被破坏的是调用点，不是被测函数。
#   同一个原则的第 N 次出现（前几次：规则表前置校验被路径检查抢在前面、
#   白名单测试直接调函数而端点里的调用点没测、
#   B7 断检查元素「存在」而非「可见」）。
#   修法：**必须有一条断言走真实调用链**，否则测的是函数不是功能。
view = api._lib_view([{"stem": "d2rl-item-quality-backgrounds",
                      "plugin_id": None}], LOGS)
v0 = view[0] if view else {}
check("[C3] ★★_lib_view 走真实路径→解析出去前缀日志名",
      v0.get("log_name") == "item-quality-backgrounds.log",
      str(v0.get("log_name")))
check("[C3] ★★_lib_view 走真实路径 → has_log 真",
      bool(v0.get("has_log")), str(v0.get("has_log")))
check("[C3] ★★_lib_view 走真实路径 → 三态 broken",
      v0.get("state") == "broken", str(v0.get("state")))

# =============== 3. 找不到时的行为 ===============
missing = api._resolve_log_name(LOGS, {"stem": "AttackSpeedUncap"})
check("[C3] 找不到时退回猜测值（界面据此显示「暂无日志」）",
      missing == "AttackSpeedUncap.log", missing)
obs3 = observe.observed_dimensions(LOGS, missing)
check("[C3] 找不到时三态仍是 unknown（不是硬猜 works）",
      observe.merge_manual({"stem": "x"}, obs3).get("state") == "unknown")

# =============== 4. 模糊匹配的护栏 ===============
amb = api._resolve_log_name(LOGS, {"stem": "d2rl-beta"})
check("[C3] ★模糊匹配遇多个候选时拒绝（不张冠李戴）",
      amb == "d2rl-beta.log", amb)

single = api._resolve_log_name(LOGS, {"stem": "d2rl-unrelated-other"})
check("[C3] 模糊匹配唯一命中时才认",
      single == "unrelated-other-tool.log", single)

# =============== 5. 边界 ===============
check("[C3] 空 stem 返回 .log 而不崩",
      api._resolve_log_name(LOGS, {"stem": ""}) == ".log")
check("[C3] logs_dir 不存在时返回猜测值不崩",
      api._resolve_log_name(os.path.join(TMP, "nope"),
                            {"stem": "d2rl-x"}) == "d2rl-x.log")
check("[C3] logs_dir 为 None 时返回猜测值不崩",
      api._resolve_log_name(None, {"stem": "d2rl-x"}) == "d2rl-x.log")

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)
