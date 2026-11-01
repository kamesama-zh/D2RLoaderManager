# -*- coding: utf-8 -*-
"""`/api/launch`：已有实例时的「拒绝 → 确认 → 放行」（2026-10-22 用户要求）。

## 背景

用户要「允许启动第二个游戏」。旧实现是**硬拒绝**：

```python
if gameproc.is_game_running("D2R.exe") or gameproc.is_game_running("D2RLoader.exe"):
    return {"ok": False, "launched": False, "running": True,
            "reason": "游戏或 loader 已在运行，未重复启动"}
```

双开根本没路走（截图里就是这句 toast）。现在的语义：

- **默认仍然拒绝**（防误点开一堆实例），并回 `can_force=True` 让界面知道"可以确认后再来"；
- 带 `force=true` → **照常启动**，返回里带 `second=True`（界面提示要区别开）。

## 为什么单独测

启动端点会 `subprocess.Popen` 真起进程 —— 这里把 `Popen` 与进程检测都替换掉，
只断言「该不该起、起了几次」，一个真实进程都不启动。
"""
import asyncio
import io
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from web import api                        # noqa: E402
from configview import gameproc            # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="launch2-")
shutil.rmtree(ROOT, ignore_errors=True) if False else None

# 造一个假游戏目录（含 D2RLoader.exe 占位）
GAME = os.path.join(ROOT, "game")
os.makedirs(GAME, exist_ok=True)
EXE = os.path.join(GAME, "D2RLoader.exe")
with io.open(EXE, "wb") as f:
    f.write(b"MZ")

_real_settings = dict(api.state.settings)
_real_running = gameproc.is_game_running
_real_popen = api.subprocess.Popen


class _FakeProc:
    pid = 424242

    def poll(self):
        """启动后 1.2 秒会问一次「还在不在」；假进程永远活着（返回 None）。"""
        return None

    def wait(self, *a, **k):
        return 0


def _run(force=None, running=False, exe_exists=True):
    """跑一次端点，返回 (结果, Popen 调用次数)。"""
    calls = {"n": 0}

    def _popen(*a, **kw):
        calls["n"] += 1
        return _FakeProc()

    gameproc.is_game_running = lambda name=None, *a, **k: running
    api.subprocess.Popen = _popen
    if exe_exists:
        with io.open(EXE, "wb") as f:
            f.write(b"MZ")
    elif os.path.isfile(EXE):
        os.remove(EXE)
    req = None if force is None else api.LaunchReq(force=force)
    try:
        r = asyncio.run(api.launch_game(req))
    finally:
        gameproc.is_game_running = _real_running
        api.subprocess.Popen = _real_popen
    return r, calls["n"]


try:
    api.state.settings["game_dir"] = GAME

    # ① 已有实例 + 不带 force → 拒绝，且**一个进程都不起**
    r1, n1 = _run(force=None, running=True)
    check("[启动] 已有实例时默认拒绝（ok=False）", r1.get("ok") is False, str(r1)[:120])
    check("[启动] 拒绝时回 running=True 让界面能弹确认", r1.get("running") is True)
    check("[启动] ★拒绝时给 can_force=True（界面据此才敢问“再开一个？”）",
          r1.get("can_force") is True, str(r1.get("can_force")))
    check("[启动] ★拒绝时**没有**真的启动进程", n1 == 0, "Popen 调用 %d 次" % n1)

    # ② 已有实例 + force → 放行，且标明 second
    r2, n2 = _run(force=True, running=True)
    check("[启动] ★force=True 时放行（这正是用户要的“第二个游戏”）",
          r2.get("ok") is True and r2.get("launched") is True, str(r2)[:120])
    check("[启动] 返回里标明这是第二个实例（second=True）",
          r2.get("second") is True, str(r2.get("second")))
    check("[启动] 只起了 1 个进程", n2 == 1, "Popen 调用 %d 次" % n2)
    check("[启动] 返回真实 pid", r2.get("pid") == 424242)

    # ③ 没在跑 → 常规启动，second=False
    r3, n3 = _run(force=None, running=False)
    check("[启动] 没在跑时照常启动", r3.get("ok") is True and n3 == 1)
    check("[启动] 常规启动 second=False（界面提示不会说“再启动”",
          r3.get("second") is False, str(r3.get("second")))

    # ④ force 也救不了「exe 不存在」
    r4, n4 = _run(force=True, running=True, exe_exists=False)
    check("[启动] exe 不存在时即使 force 也如实报错",
          r4.get("ok") is False and "找不到" in (r4.get("reason") or ""),
          str(r4)[:120])
    check("[启动] exe 不存在时不起进程", n4 == 0)

    # ⑤ 老调用方（完全不传 body）行为不变
    r5, n5 = _run(force=None, running=True)
    check("[启动] 老调用方（无 body）语义不变：已有实例仍拒绝",
          r5.get("ok") is False and r5.get("running") is True and n5 == 0)

    # ⑥ 设置里的收藏键存在（界面要靠它渲染下拉）
    check("[种子] DEFAULT_SETTINGS 里有 seed_favorites 且是列表",
          isinstance(api.DEFAULT_SETTINGS.get("seed_favorites"), list),
          str(api.DEFAULT_SETTINGS.get("seed_favorites")))
finally:
    api.state.settings.clear()
    api.state.settings.update(_real_settings)
    gameproc.is_game_running = _real_running
    api.subprocess.Popen = _real_popen
    shutil.rmtree(ROOT, ignore_errors=True)

print("=" * 60)
bad = 0
for name, ok, detail in _results:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> " + str(detail)) if (detail and not ok) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), len(_results) - bad, bad))
sys.exit(0 if bad == 0 else 1)
