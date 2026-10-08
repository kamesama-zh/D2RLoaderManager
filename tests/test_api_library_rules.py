# -*- coding: utf-8 -*-
"""库页「打开当前文件夹」与「导入规则卡片」两个端点的单测（B5/B6）。

B6 的重点：每条规则**必须带 README 出处**（那是「AI 读错README」的护栏），
所以除了「拿得到」，还要断言「出处非空」。
"""
import atexit
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from fastapi.testclient import TestClient  # noqa: E402
from web import api  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_b56_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""

client = TestClient(api.app)

# =============== 1. 规则列表端点 ===============
r = client.get("/api/library/rules")
check("[B6] 规则接口 200", r.status_code == 200, r.text[:120])
d = r.json()
mods = d.get("modules") or []
check("[B6] ★读到内置规则模块（≥3 个）", len(mods) >= 3,
      "只读到 %d 个" % len(mods))
check("[B6] ★没有被跳过的模块", d.get("skipped") == [], str(d.get("skipped")))
names = [m["module"] for m in mods]
check("[B6] ★标准/patches/txt 三个模块都在",
      {"d2rl-standard", "d2rl-patches", "d2rl-data-txt"} <= set(names),
      str(names))

# =============== 2. 每条规则都要有 README 出处 ===============
all_rules = [(m["module"], r) for m in mods for r in (m.get("rules") or [])]
check("[B6] ★有规则可展示", len(all_rules) >= 5, str(len(all_rules)))
no_ev = [(m, r["kind"]) for m, r in all_rules
         if not (r.get("evidence") or "").strip()]
check("[B6] ★★每条规则都带 README 出处（AI 读错时的护栏）",
      not no_ev, "缺出处的规则：%s" % no_ev[:3])

# =============== 3. 规则字段完整（卡片 UI 要用）====================
need = ("kind", "target", "role", "match", "evidence")
missing = [(m, r.get("kind")) for m, r in all_rules
           if any(k not in r for k in need)]
check("[B6] ★每条规则字段齐全（卡片要展示）", not missing, str(missing[:3]))
bad_target = [(m, r.get("target")) for m, r in all_rules
              if r.get("target") not in
              ("plugins", "config", "patches", "data")]
check("[B6] ★目标目录都在已知集合内", not bad_target, str(bad_target[:3]))
check("[B6] ★模块描述与整体依据都有",
      all(m.get("description") for m in mods), "有模块缺 description")
check("[B6] ★附了目标目录的中文说明（卡片上要显示「→ plugins」是什么意思）",
      set(d.get("target_names") or {}) ==
      {"plugins", "config", "patches", "data"},
      str(d.get("target_names")))

# =============== 4. 打开库目录（白名单）================
# 库目录得先存在 —— 端点如实报「库目录还不存在」而不是凭空打开一个空路径。
api._library().ensure_dirs()
opened = []
orig_startfile = os.startfile
try:
    os.startfile = lambda p: opened.append(p)
    r2 = client.post("/api/library/open-folder", json={})
    check("[B5] 打开库目录 200", r2.status_code == 200, r2.text[:140])
    check("[B5] ★打开的正是库自己的目录",
          r2.json().get("path") == api._library().dir,
          str(r2.json().get("path")))
    check("[B5] ★真的调了系统的打开动作", len(opened) == 1, str(opened))
finally:
    if hasattr(os, "startfile"):
        os.startfile = orig_startfile

# =============== 5. 白名单校验真的生效 ===============
check("[B5] ★只放行工具自己的数据目录（有白名单校验函数）",
      hasattr(api, "_reveal_whitelist_check"),
      "没有白名单校验 = 能打开任意路径")
try:
    api._reveal_whitelist_check(r"C:\Windows\System32")
    check("[B5] ★白名单拦住库外的路径", False, "竟然放行了 C:\\Windows")
except Exception as e:
    check("[B5] ★白名单拦住库外的路径", "只允许" in str(e), str(e)[:80])
# ★★ 上面那条**直接调函数**，测不到端点里的调用点 —— 自验证时把端点里的
#   `_reveal_whitelist_check(target)` 删掉，它照样绿。所以必须再打一次端点。
#   做法：把白名单换成「一定抛 403」的桩 —— 端点若真在校验，就该拒绝。
#   （这是「断言必须打在真正生效的那一行」的第二实例；第一实例是规则表
#   前置校验被路径检查抢在前面。）
_real_guard = api._reveal_whitelist_check


def _boom(target):
    raise api.HTTPException(403, "桩：假装白名单不通过")


api._reveal_whitelist_check = _boom
try:
    r_open2 = client.post("/api/library/open-folder", json={})
    check("[B5] ★★端点确实调了白名单（桩抛 403 → 端点也该403）",
          r_open2.status_code == 403,
          "端点返回 %s，说明它没走白名单校验" % r_open2.status_code)
finally:
    api._reveal_whitelist_check = _real_guard
try:
    # 库目录（DATA_DIR 下的子目录）应放行
    api._reveal_whitelist_check(api._library().dir)
    check("[B5] ★白名单放行库目录（DATA_DIR 的子目录）", True)
except Exception as e:
    check("[B5] ★白名单放行库目录（DATA_DIR 的子目录）", False, str(e)[:80])


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)