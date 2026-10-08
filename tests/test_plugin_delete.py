# -*- coding: utf-8 -*-
"""插件管理页「挪到插件库」/「删除」两个端点的单测（B4）。

两者语义**完全不同**，所以分开测、也必须都测：
- 挪回库 = 安全：先入库存一份原件，再从使用目录移除
- 删除 = 不可逆：只删使用目录，库里没原件就找不回来（后端要如实告知）

全部在临时沙盒里跑，**不碰用户真实目录**。
"""
import atexit
import json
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


def listdir_or(p):
    try:
        return sorted(os.listdir(p))
    except OSError:
        return []


ROOT = tempfile.mkdtemp(prefix="cv_b4_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
DLL = b"MZ" + b"\x00" * 200

api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}
# 打桩游戏进程（`_running_guard` 调 which_game_process，两个都要打）
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""

GAME = os.path.join(ROOT, "game")
PLUG = os.path.join(GAME, "d2rloader", "plugins")
CONF = os.path.join(GAME, "d2rloader", "config")
os.makedirs(PLUG, exist_ok=True)
os.makedirs(CONF, exist_ok=True)


def mkplug(stem, with_mpq=False):
    """在沙盒使用目录里造一个插件（可选带同名 mpq 目录）。"""
    p = os.path.join(PLUG, stem + ".dll")
    with open(p, "wb") as f:
        f.write(DLL)
    if with_mpq:
        d = os.path.join(PLUG, stem + ".mpq", "data")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "x.json"), "w") as f:
            f.write("{}")
    return p


def reset():
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": GAME,
                          "current_scope": "global", "theme": "dark"}
    api.state.translator.settings = api.state.settings
    lib = api._library()
    shutil.rmtree(lib.dir, ignore_errors=True)
    shutil.rmtree(PLUG, ignore_errors=True)
    os.makedirs(PLUG, exist_ok=True)
    return lib


client = TestClient(api.app)

# =============== 1. 挪到库：安全、库里有原件、附属物一起进 ===============
lib = reset()
mkplug("plug-a", with_mpq=True)
r = client.post("/api/plugins/to-library", json={"stem": "plug-a", "scope": None})
check("[1] 挪回库 200", r.status_code == 200, r.text[:140])
j = r.json()
check("[1] ★库里多了一条", len(lib.load_index()["entries"]) == 1,
      str(lib.load_index()["entries"]))
check("[1] ★mpq 跟着进库了（B1 整包入库）",
      os.path.isdir(lib.pkg_dir("plug-a") + "/plug-a.mpq"
                    .replace("/", os.sep)),
      str(lib.pkg_files("plug-a")))
check("[1] ★使用目录里已移除（挪库 = 移走，不是复制）",
      not os.path.exists(os.path.join(PLUG, "plug-a.dll")),
      str(os.listdir(PLUG)))
check("[1] ★移除前备份到 backup/",
      os.path.isfile(os.path.join(PLUG, "backup", "plug-a.dll")),
      str(listdir_or(os.path.join(PLUG, "backup"))))
check("[1] 库里本来没有 → existed_in_lib=False",
      j.get("existed_in_lib") is False, str(j.get("existed_in_lib")))

# =============== 2. 库里已有时如实报「重复收」====================
lib = reset()
mkplug("plug-b")
client.post("/api/library/import", json={"paths": [os.path.join(PLUG, "plug-b.dll")]})
os.remove(os.path.join(PLUG, "plug-b.dll"))       # 制造「库里有、使用目录没有」
mkplug("plug-b")
r2 = client.post("/api/plugins/to-library", json={"stem": "plug-b", "scope": None})
check("[2] 重复收不报错", r2.status_code == 200, r2.text[:140])
check("[2] ★如实标记库里原本就有",
      r2.json().get("existed_in_lib") is True, str(r2.json()))

# =============== 3. 删除：不可逆，库里没时要警告 ===============
lib = reset()
mkplug("plug-c", with_mpq=True)
r3 = client.post("/api/plugins/delete", json={"stem": "plug-c", "scope": None})
check("[3] 删除 200", r3.status_code == 200, r3.text[:140])
j3 = r3.json()
check("[3] ★dll 与 mpq 都删了",
      not os.path.exists(os.path.join(PLUG, "plug-c.dll"))
      and not os.path.exists(os.path.join(PLUG, "plug-c.mpq")),
      str(os.listdir(PLUG)))
check("[3] ★已备份到 backup/",
      os.path.isfile(os.path.join(PLUG, "backup", "plug-c.dll"))
      and os.path.isdir(os.path.join(PLUG, "backup", "plug-c.mpq")),
      str(listdir_or(os.path.join(PLUG, "backup"))))
check("[3] ★库里没原件 → 如实警告「找不回来了」",
      j3.get("in_library") is False and "找不回来" in (j3.get("warning") or ""),
      str(j3.get("warning")))
check("[3] ★删除**不碰库**", len(lib.load_index()["entries"]) == 0)

# =============== 4. 库里有的插件删掉时不该警告 ===============
lib = reset()
mkplug("plug-d")
client.post("/api/library/import", json={"paths": [os.path.join(PLUG, "plug-d.dll")]})
r4 = client.post("/api/plugins/delete", json={"stem": "plug-d", "scope": None})
check("[4] ★库里有原件 → 不给警告",
      r4.json().get("in_library") is True and not r4.json().get("warning"),
      str(r4.json().get("warning")))

# =============== 5. 异常情况的报错要说清 ===============
reset()
r5 = client.post("/api/plugins/delete", json={"stem": "不存在的插件", "scope": None})
check("[5] 删除不存在的插件 → 404", r5.status_code == 404, r5.text[:120])
r6 = client.post("/api/plugins/to-library", json={"stem": "也没有这个", "scope": None})
check("[5] 挪不存在的插件 → 404", r6.status_code == 404, r6.text[:120])

# =============== 6. 只有停用态副本（无 .dll）时挪不了，要说清 ===============
reset()
with open(os.path.join(PLUG, "plug-f"), "wb") as f:
    f.write(DLL)                      # 真 dll，但没有 .dll 后缀
r7 = client.post("/api/plugins/to-library", json={"stem": "plug-f", "scope": None})
check("[6] ★只有停用态副本时报「先启用再挪」而不是含糊报错",
      r7.status_code == 400 and "先启用" in r7.text, r7.text[:140])


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)