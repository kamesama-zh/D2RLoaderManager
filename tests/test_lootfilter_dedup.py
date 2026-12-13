# -*- coding: utf-8 -*-
"""随包过滤器与 LIVE 仓库同内容时的去重（2026-12-13 截图问题）。

⚠ 夹具必须**显式指定 user 目录**：`lf.user_folder()` 会落到真实的
`Saved Games\\...`（不接受 save_path_fn 覆盖），第一版测试因此把文件写进了
玩家的真目录，把去重判定也带偏了。
"""
import io
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview import lootfilters as lf  # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


def _w(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


SAME = '{"title":"东日掉落过滤器","author":"kahak","filterLevels":[{"name":"中"}]}'

tmp = tempfile.mkdtemp(prefix="lfdedup-")
game = os.path.join(tmp, "game")
mod = "M"
shipped = os.path.join(game, "Mods", mod, "LootFilters")
user = os.path.join(tmp, "userfilters")          # 显式指定，绝不碰真实存档
os.makedirs(shipped, exist_ok=True)
os.makedirs(user, exist_ok=True)
print("shipped:", shipped)
print("user   :", user)
assert not user.lower().startswith(
    os.path.join(os.path.expanduser("~"), "Saved Games").lower()), "别指向真实存档"

try:
    # ① 随包一份 + LIVE 同内容 → 只留 LIVE
    _w(os.path.join(shipped, "sully.json"), SAME)
    repo = os.path.join(user, "ESR-Official")
    _w(os.path.join(repo, ".esr-repo.json"), '{"formatVersion":1}')
    _w(os.path.join(repo, "sully.json"), SAME)

    items = lf.scan(game, mod, user)
    check("同内容不重复：只剩 1 条", len(items) == 1, [f["id"] for f in items])
    check("保留的是 LIVE（repo）那份",
          bool(items) and items[0]["kind"] == "repo", [f["id"] for f in items])

    # ② 内容不同 → 两条都在
    _w(os.path.join(repo, "sully.json"), SAME.replace("东日", "东日改"))
    items = lf.scan(game, mod, user)
    check("内容不同 → 两条都保留", len(items) == 2, [f["id"] for f in items])

    # ③ 没有 LIVE（离线首装）→ 随包那份要在
    shutil.rmtree(repo)
    items = lf.scan(game, mod, user)
    check("没有 LIVE 时随包那份出现（离线也能用）",
          len(items) == 1 and items[0]["kind"] == "shipped", [f["id"] for f in items])

    # ④ 玩家自建的同样内容 → 不参与去重
    _w(os.path.join(user, "我的副本.json"), SAME)
    items = lf.scan(game, mod, user)
    check("玩家自建的相同内容不被藏掉", len(items) == 2, [f["id"] for f in items])
finally:
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _res if not r[1]]
print("\n共 %d 项断言：%d 通过，%d 失败" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
