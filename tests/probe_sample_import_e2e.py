# -*- coding: utf-8 -*-
"""用 `实验用插件包` 里的**真实插件包**跑一遍完整链路（只读源、写沙盒）。

⚠️ **绝不写用户的真实库 / 真实游戏目录**：库落在临时 `DATA`，
使用目录是临时造的模组层（含 mpq 覆盖目录，好让 `data` 目标能解析）。

选 4 个包（用户要求「挑选几个即可别全试」），覆盖 4 种形态：
  1. monsterdisplay        —— 目录形态整包（config/ + plugins/ + mpq 目录 + readme）
  2. LvlPrestDifficultyFiles —— dll + 数据表 txt（data 目标）
  3. Disable Legacy Local Blood Censorship —— **只有 json，没有 dll**（patches 目标）
  4. 自动拾取入库插件.zip   —— zip 包，且**配置名 ≠ 插件名**

链路：import → install(启用) → install(停用) → remove，每一步都打印真实动作。
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient                          # noqa: E402
from web import api                                                # noqa: E402
from configview.plugin_manager import PluginManager                # noqa: E402

SAMPLES = os.path.join(ROOT, "实验用插件包", "for d2rloader")
ZIPDIR = os.path.join(ROOT, "实验用插件包")

CASES = [
    ("目录形态整包", os.path.join(SAMPLES, "monsterdisplay")),
    ("数据表目标", os.path.join(SAMPLES, "LvlPrestDifficultyFiles")),
    ("纯补丁（无 dll）", os.path.join(SAMPLES, "Disable Legacy Local Blood Censorship")),
    ("zip + 配置名不同", os.path.join(ZIPDIR, "自动拾取入库插件.zip")),
]

TMP = tempfile.mkdtemp(prefix="sample_e2e_")
atexit.register(shutil.rmtree, TMP, True)

# ---- 沙盒：数据目录（库）----
DATA = os.path.join(TMP, "data")
os.makedirs(DATA)
api.DATA_DIR = DATA
api.SETTINGS_PATH = os.path.join(DATA, "settings.json")
api.CACHE_PATH = os.path.join(DATA, "translate_cache.json")

# ---- 沙盒：一个**模组层**使用目录，且同级造出 mpq 覆盖目录 ----
MOD = os.path.join(TMP, "game", "Mods", "TestMod")
GAME = os.path.join(MOD, "d2rloader")
PLUG = os.path.join(GAME, "plugins")
for s in ("plugins", "config", "patches"):
    os.makedirs(os.path.join(GAME, s), exist_ok=True)
os.makedirs(os.path.join(MOD, "TestMod.mpq"), exist_ok=True)
api._lib_scope_paths = lambda scope=None: (PLUG, os.path.join(GAME, "logs"))
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""


class _PM:
    plugins_dir = PLUG
    config_dir = os.path.join(GAME, "config")
    patches_dir = os.path.join(GAME, "patches")
    root = GAME

    def target_dirs(self):
        return PluginManager(self.root).target_dirs()


api.state.get_pm = lambda scope=None: _PM()

client = TestClient(api.app)

TD = _PM().target_dirs()
print("=" * 72)
print("沙盒使用目录：%s" % GAME)
print("解析出的安装目标：")
for k in ("plugins", "config", "patches", "data"):
    print("   %-8s %s" % (k, TD.get(k) or "（无）"))
print("=" * 72)


def show(label, resp):
    try:
        d = resp.json()
    except Exception:
        print("   HTTP %s  %s" % (resp.status_code, resp.text[:200]))
        return None
    print("   [%s] HTTP %s ok=%s" % (label, resp.status_code, d.get("ok")))
    for a in (d.get("added") or []):
        # `extras` 在这一层是**个数**（int），不是列表
        ex = a.get("extras")
        print("      入库：%-40s 附属物 %s" % (a.get("lib_name"),
                                          ex if isinstance(ex, int)
                                          else len(ex or [])))
    for f in (d.get("failed") or []):
        print("      失败：%s -> %s" % (f.get("path"), f.get("error")))
    for n in (d.get("notes") or []):
        print("      提示：%s" % n)
    return d


results = []
for title, path in CASES:
    print("\n" + "-" * 72)
    print("### %s：%s" % (title, os.path.basename(path)))
    print("-" * 72)
    if not os.path.exists(path):
        print("   ⚠️ 样本不存在，跳过")
        results.append((title, "样本不存在"))
        continue

    # 1) 导入
    r = client.post("/api/library/import",
                    json={"paths": [path], "enable": False})
    d = show("导入", r)
    if not d or not d.get("added"):
        results.append((title, "导入失败"))
        continue
    lib_name = d["added"][0]["lib_name"]

    # 2) 启用
    r2 = client.post("/api/library/install",
                     json={"lib_name": lib_name, "value": "1"})
    print("   [启用] HTTP %s" % r2.status_code)
    for a in (r2.json().get("actions") or []):
        print("      %-32s %s" % (a.get("file"), a.get("action")))

    # ---- 实际落点核对 ----
    landed = {}
    for k in ("plugins", "config", "patches", "data"):
        dd = TD.get(k)
        if not dd or not os.path.isdir(dd):
            continue
        try:
            landed[k] = sorted(os.listdir(dd))
        except OSError:
            landed[k] = []
    print("   落点：")
    for k, v in landed.items():
        print("      %-8s %s" % (k, v))

    # 2.5) ★ A3：界面读到的「是否已启用」对不对（补丁类不在 plugins\ 里）
    rl = client.get("/api/library")
    _j = rl.json()
    print("   [接口字段] %s" % sorted(_j.keys()))
    inst = "?"
    for it in (_j.get("entries") or []):
        if it.get("lib_name") == lib_name:
            inst = it.get("installed")
            break
    print("   [界面状态] installed=%s" % (inst,))

    # 3) 停用
    r3 = client.post("/api/library/install",
                     json={"lib_name": lib_name, "value": "0"})
    print("   [停用] HTTP %s" % r3.status_code)
    for a in (r3.json().get("actions") or []):
        print("      %-32s %s" % (a.get("file"), a.get("action")))
    after = {}
    for k in ("plugins", "config", "patches", "data"):
        dd = TD.get(k)
        if not dd or not os.path.isdir(dd):
            continue
        after[k] = sorted(os.listdir(dd))
    print("   停用后：")
    for k, v in after.items():
        print("      %-8s %s" % (k, v))

    # 4) 从库删除
    r4 = client.post("/api/library/remove", json={"lib_name": lib_name})
    ok4 = r4.status_code == 200 and r4.json().get("ok")
    print("   [删除] HTTP %s ok=%s" % (r4.status_code, ok4))
    pkgs = os.path.join(DATA, "plugin-library", "pkgs")
    left = sorted(os.listdir(pkgs)) if os.path.isdir(pkgs) else []
    print("   删除后 pkgs/ 剩下：%s" % left)
    results.append((title, "ok" if ok4 else "删除失败"))

print("\n" + "=" * 72)
print("汇总：")
for t, s in results:
    print("   %-22s %s" % (t, s))
print("=" * 72)
print(json.dumps({"tmp": TMP}, ensure_ascii=False))
