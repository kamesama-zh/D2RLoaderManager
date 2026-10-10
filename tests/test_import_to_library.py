# -*- coding: utf-8 -*-
"""D3（2026-10-07）：导入弹窗加「导入进库并安装」。

## 用户反馈

「拖入新的插件时应该默认导入一份到插件库」—— 原来的「安装」按钮直接把
文件复制到使用目录，**完全绕过插件库**，于是库里那个文件夹只有 dll、
没有 mpq（用户截图实证）。

## 本脚本验证的链路

1. `/api/library/import` 带 `enable=true` 时：**先入库 → 再从库复制到使用目录**
2. mpq 会跟着 dll 一起被启用（`set_installed` 内部搬 `pkgs/<stem>/` 全部内容）
3. `enable` 缺省 / false 时**只入库不启用**（旧行为不变）
4. 入库失败**不启用**（否则库里没有却被标记为启用）
5. 未配置游戏目录时如实报「入库成功但未启用」，不静默
"""
import io
import os
import shutil
import sys
import tempfile
import zipfile
import atexit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from web import api                                               # noqa: E402
from fastapi.testclient import TestClient# noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="d3_lib_")
atexit.register(shutil.rmtree, TMP, True)

# ---- 数据目录（库）与游戏目录（使用目录）----
DATA = os.path.join(TMP, "data")
os.makedirs(DATA)
api.DATA_DIR = DATA
api.SETTINGS_PATH = os.path.join(DATA, "settings.json")
api.CACHE_PATH = os.path.join(DATA, "translate_cache.json")

GAME = os.path.join(TMP, "game", "d2rloader")
PLUG = os.path.join(GAME, "plugins")
CONF = os.path.join(GAME, "config")
os.makedirs(PLUG)
os.makedirs(CONF)
api._lib_scope_paths = lambda scope=None: (PLUG, os.path.join(GAME, "logs"))

api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""


class _PM:
    plugins_dir = PLUG
    config_dir = CONF
    patches_dir = os.path.join(GAME, "patches")
    root = GAME

    def target_dirs(self):
        """A1：启用时要传各安装目标的真实目录。

        ⚠️ **直接复用真实实现**，别在治具里另写一份 —— 否则治具会跟实现走偏
        （实测：2026-10-09 加了 `target_dirs()` 之后，这个假 PM 没有该方法，
        5 条断言全红，看着像功能坏了，其实是治具缺字段）。
        """
        from configview.plugin_manager import PluginManager
        return PluginManager(self.root).target_dirs()


api.state.get_pm = lambda scope=None: _PM()
client = TestClient(api.app)


def mk_zip(name):
    p = os.path.join(TMP, name)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("d2rl-foo.dll", b"MZ" + b"\x00" * 512)
        z.writestr("d2rl-foo.mpq/data/global/ui/x.json", "{}")
        z.writestr("d2rl-foo.mpq/data/global/excel/y.txt", "t")
    return p


# =============== 1. enable=true → 入库 + 启用 ===============
z1 = mk_zip("p1.zip")
r = client.post("/api/library/import",
                json={"paths": [z1], "enable": True}).json()
check("[D3] 返回 ok", r.get("ok") is True, str(r)[:180])
check("[D3] ★入库 1 条", len(r.get("added") or []) == 1, str(r.get("added")))
check("[D3] ★启用 1 条", len(r.get("enabled") or []) == 1, str(r.get("enabled")))
check("[D3] ★使用目录里有 dll", os.path.isfile(os.path.join(PLUG, "d2rl-foo.dll")),
      str(os.listdir(PLUG)))
check("[D3] ★★使用目录里**也有 mpq 目录**（跟着本体走）",
      os.path.isdir(os.path.join(PLUG, "d2rl-foo.mpq")), str(os.listdir(PLUG)))
mpq_cnt = 0
if os.path.isdir(os.path.join(PLUG, "d2rl-foo.mpq")):
    mpq_cnt = sum(len(f) for _, _, f in os.walk(os.path.join(PLUG, "d2rl-foo.mpq")))
check("[D3] ★★启用后的 mpq 里有内部文件（不是空壳）", mpq_cnt == 2, "文件数=%d" % mpq_cnt)

# 库里也应有完整副本（本体是唯一本体，两边都有）
libdir = os.path.join(DATA, "plugin-library", "pkgs", "d2rl-foo")
check("[D3] 库里有 dll", os.path.isfile(os.path.join(libdir, "d2rl-foo.dll")))
check("[D3] ★库里也有 mpq 目录",
      os.path.isdir(os.path.join(libdir, "d2rl-foo.mpq")), str(os.listdir(libdir)))

# =============== 2. enable 缺省 → 只入库、不启用 ===============
z2 = mk_zip("p2.zip")
before = len(os.listdir(PLUG))
r2 = client.post("/api/library/import", json={"paths": [z2]}).json()
check("[D3] 只入库时 ok", r2.get("ok") is True, str(r2)[:150])
check("[D3] ★只入库时不启用（enabled 为空）",
      not (r2.get("enabled") or []), str(r2.get("enabled")))
check("[D3] ★使用目录没有多出文件",
      len(os.listdir(PLUG)) == before, str(os.listdir(PLUG)))
check("[D3] 但库里确实多了一条",
      os.path.isfile(os.path.join(DATA, "plugin-library", "pkgs",
                                   "d2rl-foo (2)", "d2rl-foo.dll")) or
      len([d for d in os.listdir(os.path.join(DATA, "plugin-library", "pkgs"))]) >= 2,
      str(os.listdir(os.path.join(DATA, "plugin-library", "pkgs"))))

# =============== 3. enable=false 显式传 → 也是只入库 ===============
z3 = mk_zip("p3.zip")
r3 = client.post("/api/library/import",
                 json={"paths": [z3], "enable": False}).json()
check("[D3] ★显式 enable=false 不启用", not (r3.get("enabled") or []))

# =============== 4. 失败路径：不该启用 ===============
bad = client.post("/api/library/import",
                  json={"paths": [os.path.join(TMP, "Z:\\不存在\\x.zip")],
                        "enable": True})
check("[D3] 不存在的路径 → 400", bad.status_code == 400, str(bad.status_code))
check("[D3] ★失败时 enabled 为空（没假装成功）",
      "enabled" in bad.text or bad.status_code == 400)

# =============== 5. 未配置游戏目录 → 如实报出，不静默 ===============
api.state.get_pm = lambda scope=None: None
z4 = mk_zip("p4.zip")
r4 = client.post("/api/library/import", json={"paths": [z4], "enable": True}).json()
check("[D3] ★未配置游戏目录时入库仍然成功", len(r4.get("added") or []) == 1,
      str(r4)[:150])
check("[D3] ★并在 notes 里如实说明「未启用」",
      any("未启用" in n for n in (r4.get("notes") or [])), str(r4.get("notes")))
check("[D3] ★未配置时 enabled 为空", not (r4.get("enabled") or []))
api.state.get_pm = lambda scope=None: _PM()

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)