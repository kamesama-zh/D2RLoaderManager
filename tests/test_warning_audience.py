# -*- coding: utf-8 -*-
"""计划警告的「给谁看」分流（2026-12-12 玩家截图反馈）。

## 为什么

截图里「提醒 2 条」展开后是这种话：

    清单里有 116 个配置同时出现在 files 与 configPolicy.ifMissing 中
    （这是清单的正常形态：配置必须有文件条目，包里才收得到源）……
    否则全新安装会把同一个文件写两遍：基线段用 os.replace 把解包源文件
    搬走后，配置段再去取就会 FileNotFoundError。

这是**发布方诊断**（清单该怎么写才不自伤），跟玩家这台机器的现状无关。
玩家看了既不懂也不知道要不要做什么。手册的立场一贯是「看不懂的东西不要
摊给玩家」，所以给警告加 `audience`，界面按它分流。

## 分流规则

| audience | 含义 | 玩家模式显示 |
|---|---|---|
| `player` | 这台机器上真要注意的（扫描失败、两份都在） | 显示 |
| `author` | 发布方诊断（清单写法、模式口径） | 隐藏 |
| 未标 | 保守按 author 处理 | 隐藏 |

隐藏不等于丢弃：`plan.warnings` 原样保留，开发者模式/发布方自检可以看全。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import remote_plan as rp     # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


def _warn_codes(plan):
    return {w.get("code"): w.get("audience") for w in plan.get("warnings") or []}


root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANI = os.path.join(root, "release", "manifest.json")
GAME = r"H:\gamess\Diablo3.3"


def _plan(mode="size"):
    doc, sha = rp.manifest_fingerprint(MANI)
    disk = rp.scan_disk(GAME, rp.rm.managed_roots(doc["mod"]["name"]),
                        with_hash=(mode == "hash"))
    return rp.build_plan(doc, disk, manifest_sha=sha, game_dir=GAME, mode=mode)


if not (os.path.isfile(MANI) and os.path.isdir(GAME)):
    check("[跳过] 本机没有发布清单或游戏目录", True)
else:
    codes = _warn_codes(_plan("size"))
    print("  实测警告：", codes)

    # ★ 截图里那两条必须标 author
    check("[截图] config-also-in-files 标为 author",
          codes.get("config-also-in-files") == "author",
          str(codes.get("config-also-in-files")))
    check("[截图] size-only 标为 author",
          codes.get("size-only") == "author",
          str(codes.get("size-only")))

    # 玩家模式过滤后应为 0 条（这台机器的实际情况：无扫描错误、无两份都在）
    p = _plan("size")
    player_ws = [w for w in (p.get("warnings") or [])
                 if (w.get("audience") or "author") == "player"]
    check("[分流] 玩家模式可见 0 条（截图那 2 条都是发布方口径）",
          len(player_ws) == 0, str([w.get("code") for w in player_ws]))

    # 警告本身不许丢（发布方自检要看）
    check("[不丢] plan.warnings 原样保留 2 条",
          len(p.get("warnings") or []) == 2,
          str(len(p.get("warnings") or [])))

# ---- 静态检查：所有警告都标了 audience ----
src = open(os.path.join(root, "configview", "remote_plan.py"),
           encoding="utf-8").read()
import re
missing = []
for m in re.finditer(r'"code":\s*"([a-z-]+)"', src):
    code = m.group(1)
    # 从 "code" 往后找到这个 dict 字面量结束（`warnings.append({` 起算的
    # 右花括号），在**同一个 dict 内**找 audience —— 不能只截固定窗口，
    # 注释长度不固定（第一版写 220 字符窗口，config-also-in-files 的注释
    # 比窗口长，误报成遗漏）。
    start = m.start()
    depth, end = 0, start
    for i in range(start, min(len(src), start + 2000)):
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth <= 0:
                end = i
                break
    else:
        end = min(len(src), start + 2000)
    seg = src[start:end]
    if '"audience"' not in seg:
        missing.append(code)
check("[静态] 每条警告都声明了 audience（同一 dict 内）",
      not missing, "%d 条漏标：%s" % (len(missing), missing))

# ---- 前端确实按 audience 过滤 ----
js = open(os.path.join(root, "web", "static", "js", "player.js"),
          encoding="utf-8").read()
check("[前端] 提醒区按 audience 过滤",
      '"author") === "player"' in js or "audience" in js)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
