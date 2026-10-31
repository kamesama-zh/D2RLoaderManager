# -*- coding: utf-8 -*-
"""开发者侧声明读写端点测试（步骤②）+ 完成标志全链。

**DATA_DIR 打到临时沙盒**（monkeypatch web.api.DATA_DIR），不碰真实数据目录；
配置文件本身用只读的真实 gold-pet.toml（端点只读它，不写）。

全链完成标志：POST 声明（gold-pet 2 键）→ GET /api/player/options 立即可见
→ DELETE 用户声明 → 玩家端点回到 no_decl。
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient  # noqa: E402

import web.api as api_mod  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


# ---- 沙盒：把数据目录指到 tmp（声明读写只发生在沙盒里）----
SANDBOX = tempfile.mkdtemp(prefix="pdecl_test_")
api_mod.DATA_DIR = SANDBOX
client = TestClient(api_mod.app)

REAL_GOLDPET = os.path.join("H:" + os.sep, "gamess", "Diablo3.3",
                            "d2rloader", "config", "gold-pet.toml")

DECL = {
    "version": 1, "target": "gold-pet.toml", "title": "金币宠物",
    "hide_keys": [],
    "groups": [{"id": "main", "name": "玩家选项", "advanced": False, "options": [
        {"key": "pickup_gold", "label": "捡金币", "type": "bool",
         "desc": "宠物自动拾取掉落的金币。"},
        {"key": "pickup_range", "label": "拾取范围", "type": "number",
         "desc": "宠物自动捡拾的距离（游戏内单位）。"},
    ]}],
}
# 非法声明：选项缺 label
DECL_BAD = {
    "version": 1, "target": "gold-pet.toml", "title": "金币宠物",
    "groups": [{"id": "main", "name": "玩家选项", "options": [
        {"key": "general.enabled", "type": "bool"}]}],
}

# =============== 1. 名字守卫 ===============
r = client.get("/api/player/decl?name=" + os.path.join("a", "..", "x"))
check("守卫：路径穿越被拒", r.status_code == 400, r.text[:120])
r = client.post("/api/player/decl", json={"name": "..\\evil", "decl": DECL})
check("守卫：反斜杠穿越被拒", r.status_code == 400, r.text[:120])

# =============== 2. 读：未声明 ===============
# 用一个确定没有任何声明（内置/用户都没有）的名字：gold-pet 现在内置了
# 完整中文声明，拿它测「未声明」会被内置命中，属于数据变化而不是缺陷。
r = client.get("/api/player/decl?name=__no_such_decl__.toml")
check("读：未声明 → ok:false, source:null",
      r.status_code == 200 and r.json() == {"ok": False, "source": None, "decl": None},
      r.text[:120])

# =============== 3. 写：非法不落盘 ===============
r = client.post("/api/player/decl", json={"name": "gold-pet.toml", "decl": DECL_BAD})
check("写：缺 label → 400", r.status_code == 400 and "label" in r.text, r.text[:160])
check("写：非法声明未落盘",
      not os.path.isfile(os.path.join(SANDBOX, "player-options", "gold-pet.toml.json")))

# =============== 4. 写：合法落盘 ===============
r = client.post("/api/player/decl", json={"name": "gold-pet.toml", "decl": DECL})
check("写：合法 → ok",
      r.status_code == 200 and r.json().get("ok") is True, r.text[:160])
p = os.path.join(SANDBOX, "player-options", "gold-pet.toml.json")
check("写：文件存在且无 tmp 残留",
      os.path.isfile(p) and not os.path.exists(p + ".tmp"))

# =============== 5. 读：回来的是用户版 ===============
r = client.get("/api/player/decl?name=gold-pet.toml")
j = r.json()
check("读：用户版回读一致",
      j["ok"] and j["source"] == "user" and j["decl"]["title"] == "金币宠物"
      and len(j["decl"]["groups"][0]["options"]) == 2, r.text[:200])

# =============== 6. ★ 完成标志：玩家端点立即可见 ===============
if os.path.isfile(REAL_GOLDPET):
    r = client.get("/api/player/options",
                   params={"path": REAL_GOLDPET})
    j = r.json()
    opts = [o for g in j.get("groups", []) for o in g.get("options", [])]
    check("★ 玩家端点：声明保存后立即可见（source=user）",
          j.get("ok") is True and j.get("source") == "user"
          and j.get("title") == "金币宠物", str(j)[:200])
    check("★ 玩家端点：2 个选项带现值与 idx",
          len(opts) == 2 and all(o["present"] and "idx" in o for o in opts),
          str([(o["key"], o["present"], o.get("value")) for o in opts]))
else:
    check("★ 玩家端点：真实 gold-pet.toml 不在本机，跳过", True)

# =============== 7. 删：回滚到 no_decl ===============
r = client.post("/api/player/decl/delete", json={"name": "gold-pet.toml", "decl": {}})
check("删：返回 removed:true", r.status_code == 200 and r.json()["removed"] is True,
      r.text[:120])
r = client.get("/api/player/decl?name=gold-pet.toml")
# 删掉用户声明后**不一定**是 no_decl —— 该配置若已有内置声明（gold-pet
# 2026-11-01 起内置了完整中文声明），就会回落到 builtin。断言只要求
# 「用户那份没了」，这样不依赖「有没有内置」这种数据事实。
_j = r.json()
check("删：用户声明已不存在（回落到内置或 no_decl）",
      _j.get("source") != "user" and _j.get("ok") in (True, False),
      str(_j)[:160])
r = client.post("/api/player/decl/delete", json={"name": "gold-pet.toml", "decl": {}})
check("删：幂等（再删 removed:false）",
      r.status_code == 200 and r.json()["removed"] is False)

# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
