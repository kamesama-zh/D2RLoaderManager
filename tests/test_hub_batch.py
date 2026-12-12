# -*- coding: utf-8 -*-
"""T10 插件 Hub 批量勾选：闭包计算与同名冲突预检（configview/hub_batch.py）。

验收（需求清单 T10）：
- 依赖闭包：needs 在本批候选里 → 自动补上（auto_added）并排到前面（拓扑序）
- 缺依赖如实报（missing），不静默
- 同名 dll：只列**启用态**的对抗条目；主键用 `plugin_library.entry_key()`
  （= `pkg_dir`）而非文件名 —— 文件名在多版本并存时相同
- 环依赖不炸（固定点迭代 + DFS 兜底）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import hub_batch as hb          # noqa: E402
from configview import plugin_library as pl     # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


# ---- 1. 闭包与拓扑序 ----
cands = {
    "a": {"stem": "d2rl-a", "provides": ["d2rl-a"], "needs": ["d2rl-b-core"]},
    "b": {"stem": "d2rl-b-core", "provides": ["d2rl-b-core"], "needs": []},
    "c": {"stem": "d2rl-c", "provides": ["d2rl-c"], "needs": []},
}
order, auto, missing = hb.collect_requires_closures(["a", "c"], cands)
check("[闭包] 被依赖者排前", order == ["b", "a", "c"], str(order))
check("[闭包] 自动补上的在 auto_added 里", auto == ["b"], str(auto))
check("[闭包] 满足得了 → missing 为空", missing == [], str(missing))

# 连环依赖 a→b→c
cands2 = {
    "a": {"provides": ["a"], "needs": ["b"]},
    "b": {"provides": ["b"], "needs": ["c"]},
    "c": {"provides": ["c"], "needs": []},
}
order, auto, missing = hb.collect_requires_closures(["a"], cands2)
check("[闭包] 连环依赖全部补齐", set(order) == {"a", "b", "c"}
      and set(auto) == {"b", "c"}, "%s / %s" % (order, auto))
check("[闭包] 拓扑序正确（c 在 b 前、b 在 a 前）",
      order.index("c") < order.index("b") < order.index("a"), str(order))

# ---- 2. 环 ----
cands3 = {
    "x": {"provides": ["x"], "needs": ["y"]},
    "y": {"provides": ["y"], "needs": ["x"]},
}
order, auto, missing = hb.collect_requires_closures(["x"], cands3)
check("[环] 不炸且两者都在列", set(order) == {"x", "y"} and missing == [],
      str(order))

# ---- 3. 缺依赖 ----
cands4 = {"a": {"provides": ["a"], "needs": ["nope-dll"]}}
order, auto, missing = hb.collect_requires_closures(["a"], cands4)
check("[缺依赖] 如实报出缺什么",
      missing == [{"slug": "a", "needs": ["nope-dll"]}] and auto == [],
      str(missing))
# 同一条报一次，不重复堆叠
order, auto, missing = hb.collect_requires_closures(["a"], cands4)
check("[缺依赖] 同一条只报一次", len(missing) == 1, str(missing))

# ---- 4. 同名冲突（主键 = pkg_dir）----
entries = [
    {"stem": "d2rl-map", "pkg_dir": "lib/p1", "lib_name": "d2rl-map.dll"},
    {"stem": "d2rl-map", "pkg_dir": "lib/p2", "lib_name": "d2rl-map (2).dll"},
    {"stem": "d2rl-x", "pkg_dir": "lib/p3", "lib_name": "d2rl-x.dll"},
]
states = {"lib/p1": "enabled", "lib/p2": "disabled", "lib/p3": "enabled"}
conf = hb.find_stem_conflicts(entries, states, ["d2rl-map", "d2rl-x"])
check("[冲突] 两个 stem 都列出（各自有启用态同名）",
      {c["stem"] for c in conf} == {"d2rl-map", "d2rl-x"}, str(conf))
m = [c for c in conf if c["stem"] == "d2rl-map"][0]
check("[冲突] 只列启用态（disabled 的 p2 不出现）",
      m["against"] == [{"pkg_dir": "lib/p1", "lib_name": "d2rl-map.dll",
                        "state": "enabled"}], str(m["against"]))
check("[冲突] 主键是 pkg_dir 而非文件名",
      all("pkg_dir" in a for c in conf for a in c["against"])
      and m["against"][0]["pkg_dir"] == "lib/p1", str(m["against"]))

# 全停用 → 零冲突（装上不顶掉任何人）
states2 = {"lib/p1": "disabled", "lib/p3": "disabled"}
conf2 = hb.find_stem_conflicts(entries, states2, ["d2rl-map", "d2rl-x"])
check("[冲突] 全停用 → 零冲突", conf2 == [], str(conf2))

# ---- 5. entry_key 口径（T10 验收原文）----
e1 = {"pkg_dir": "lib/p1", "lib_name": "same.dll"}
e2 = {"pkg_dir": "lib/p2", "lib_name": "same.dll"}
check("[entry_key] 同 lib_name 不同 pkg_dir → 主键不同",
      pl.entry_key(e1) != pl.entry_key(e2) and
      pl.entry_key(e1) == "lib/p1", "%s / %s" % (pl.entry_key(e1),
                                                 pl.entry_key(e2)))

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
