# -*- coding: utf-8 -*-
"""「允许编辑」：游戏运行中保存配置的放行语义（2026-10-22 用户要求）。

## 两层防护 → 两层放开

只读原来是两层：前端置灰（`Editor.applyReadonlyState`）+ 后端 `save_tab` 里
`_running_guard("保存配置")` 抛 409。用户在横幅上点「允许编辑」后：

- 前端：`App.editWhileRunning=true`（**会话级**，不写设置）→ 控件不再置灰；
- 后端：`save_tab` 的请求体带 `allow_while_running=true` → 不再 409，但**先留
  时间戳备份**到 `backups/running-save/`，并写一条 `client.log` 审计。

本文件钉住后端这一层（前端由 E2E 的 F3q 组覆盖）。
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
from fastapi import HTTPException          # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="allowedit-")
DATA = os.path.join(ROOT, "data")
os.makedirs(DATA, exist_ok=True)
CFG = os.path.join(ROOT, "test-config.toml")
with io.open(CFG, "w", encoding="utf-8", newline="") as f:
    f.write("[section]\nkey = 1\n")

_real_data = api.DATA_DIR
_real_log = api.CLIENT_LOG
_real_running = gameproc.is_game_running
_real_which = gameproc.which_game_process
_real_settings = dict(api.state.settings)
api.DATA_DIR = DATA
api.CLIENT_LOG = os.path.join(DATA, "client.log")


def _set_running(v):
    """同时替换两个来源 —— `save_tab` 与 `_running_guard` 必须看到同一个事实。"""
    gameproc.is_game_running = lambda *a, **k: v
    gameproc.which_game_process = lambda *a, **k: ("d2rloader.exe" if v else None)


def _open_tab():
    tid, tab, _reused = api.state.open_tab(CFG, None)
    return tid, tab


def _save(tid, allow):
    req = api.TabSaveReq(allow_while_running=allow) if allow is not None else None
    return asyncio.run(api.save_tab(tid, req))


try:
    # ---- ① 游戏在跑 + 未放行 → 仍然 409（默认行为不变）----
    _set_running(True)
    tid, tab = _open_tab()
    raised = None
    try:
        _save(tid, None)
    except HTTPException as e:
        raised = e
    check("[放行] 游戏在跑且未放行时仍然被拒（409）",
          getattr(raised, "status_code", None) == 409, repr(raised))
    check("[放行] 被拒时文件没被改",
          io.open(CFG, encoding="utf-8", newline="").read() == "[section]\nkey = 1\n")
    check("[放行] 被拒时没留下 running-save 备份",
          not os.path.isdir(os.path.join(DATA, "backups", "running-save")))

    # ---- ② 游戏在跑 + 显式放行 → 保存成功，且留了时间戳备份 ----
    tab.set_value if False else None
    # 改一点内容（走真实的行模型接口）
    if hasattr(tab, "lines") and tab.lines is not None:
        for i, ln in enumerate(tab.lines):
            if "key" in getattr(ln, "key", "") or "key" in str(getattr(ln, "text", "")):
                try:
                    ln.value = "2"
                except Exception:             # noqa: BLE001
                    pass
                break
    tab.modified = True
    out = _save(tid, True)
    check("[放行] ★放行后保存成功", out.get("ok") is True, str(out)[:120])
    check("[放行] 返回里标明这是「游戏运行中写入」",
          out.get("forced_while_running") is True, str(out.get("forced_while_running")))
    check("[放行] 提示里给出了备份位置",
          "running-save" in (out.get("note") or ""), str(out.get("note"))[:90])
    bdir = os.path.join(DATA, "backups", "running-save")
    bfiles = os.listdir(bdir) if os.path.isdir(bdir) else []
    check("[放行] ★backups/running-save 里真的有一份时间戳备份",
          len(bfiles) == 1 and bfiles[0].startswith("test-config."),
          str(bfiles))
    log = ""
    if os.path.isfile(api.CLIENT_LOG):
        log = io.open(api.CLIENT_LOG, encoding="utf-8").read()
    check("[放行] ★client.log 里留了审计（写了哪个文件）",
          "游戏运行中强制保存" in log and "test-config.toml" in log, log[-120:])

    # ---- ③ 游戏没在跑 → 常规保存，不带 forced 标记 ----
    _set_running(False)
    out2 = _save(tid, True)
    check("[放行] 没在跑时照常保存", out2.get("ok") is True)
    check("[放行] 没在跑时不会误标 forced",
          not out2.get("forced_while_running"), str(out2.get("forced_while_running")))

    # ---- ④ 老调用方（不传 body）在游戏没跑时语义不变 ----
    out3 = _save(tid, None)
    check("[放行] 老调用方（无 body）常规保存不受影响", out3.get("ok") is True)
finally:
    api.DATA_DIR = _real_data
    api.CLIENT_LOG = _real_log
    gameproc.is_game_running = _real_running
    gameproc.which_game_process = _real_which
    api.state.settings.clear()
    api.state.settings.update(_real_settings)
    try:
        api.state.tabs.clear()
    except Exception:                          # noqa: BLE001
        pass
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
