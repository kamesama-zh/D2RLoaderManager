# -*- coding: utf-8 -*-
"""A1（安装目标）/ A2（安装清单）单测。全部在临时沙盒里跑，**不碰用户真实目录**。

沙盒用 `atexit.register(shutil.rmtree, ...)` 清理——`try/finally` 在抛异常
或提前 return 时不执行，会把垃圾留在磁盘上。

## 要夹住的三个真实缺陷

1. **A1**：旧实现 `target_root = {"plugins": plugins_dir}` 只认一个目标，
   `config` / `patches` / `data` 全部**静默退回 `plugins\\`** ——
   数据表和内存补丁被丢进插件目录，永远不会被加载，且不报错。
2. **A2**：停用回收靠 `os.path.splitext(名)[0] == stem` 猜文件名。
   配置名常跟插件名不同（`d2rl-gold-pet.dll` ↔ `gold-pet.toml`），
   数据表更是八竿子打不着（`lvlprest.txt`）——猜不中的就**留在原地**。
3. `_doc`（README）不该被装进游戏目录。
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview.plugin_library import (PluginLibrary, entry_key,
                                      library_dir)  # noqa: E402
from configview.plugin_manager import PLUGIN_EXT, PluginManager  # noqa: E402

# ---------------- 迷你断言框架 ----------------
_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def listdir_or(path, default=None):
    """列目录；目录不存在时返回空列表（**不用裸 os.listdir**，见项目教训）。"""
    try:
        return sorted(os.listdir(path))
    except OSError:
        return [] if default is None else default


def exists(p):
    try:
        return os.path.exists(p)
    except OSError:
        return False


def report():
    bad = 0
    for name, ok, detail in _results:
        if not ok:
            bad += 1
        print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                             ("  -> %s" % detail) if (detail and not ok) else ""))
    print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), len(_results) - bad, bad))
    return bad


# ---------------- 沙盒 ----------------
ROOT = tempfile.mkdtemp(prefix="libtargets-")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def mk_mod_scope(name):
    """造一个**模组层**使用目录：`ROOT/<name>/d2rloader/` ＋ 同级的 mpq 覆盖目录。

    ⚠️ 必须造出 `ROOT/<name>/<name>.mpq/` —— `target_dirs()` 只有在找到
    mpq 覆盖目录时才给 `data` 目标。测试里的路径假设必须是沙盒里**真实造出来
    的**，别写本机未必存在的路径（本项目已踩过）。
    """
    base = os.path.join(ROOT, name)
    d2r = os.path.join(base, "d2rloader")
    for sub in ("plugins", "config", "patches"):
        os.makedirs(os.path.join(d2r, sub), exist_ok=True)
    # 官方约定：模组的 `.mpq` 覆盖目录与 `d2rloader\` **同级并列**
    os.makedirs(os.path.join(base, name + ".mpq"), exist_ok=True)
    pm = PluginManager(d2r)
    return pm, pm.target_dirs()


def mk_pkg(base, dll="d2rl-gold-pet.dll"):
    """造一个待入库的插件包：dll + 配置 + 补丁 + 数据表 + 说明。

    ⚠️ 故意让**每个文件的名字都跟插件 stem 不一样** —— 这样才能反向夹住
    「按 stem 猜文件名」的旧回收逻辑（`d2rl-gold-pet` ↔ `gold-pet.toml`
    ↔ `mypatch.json` ↔ `lvlprest.txt`，一个都对不上）。
    """
    os.makedirs(base, exist_ok=True)
    files = {
        dll: b"MZ" + b"\x00" * 100,
        "gold-pet.toml": b"[pet]\nauto = true\n",
        "mypatch.json": b'{"patches": []}',
        "lvlprest.txt": b"Level\tPrest\n1\t0\n",
        "README.md": b"# readme\n",
    }
    for n, b in files.items():
        with open(os.path.join(base, n), "wb") as f:
            f.write(b)
    return os.path.join(base, dll)


DATA = os.path.join(ROOT, "appdata")
os.makedirs(DATA, exist_ok=True)
LIB = PluginLibrary(library_dir(DATA))
LIB.ensure_dirs()

# =============== 1. 目标目录解析（A1）===============
pm, TD = mk_mod_scope("esr")
check("★ 模组层能解出 data 目标（mpq 覆盖目录里）",
      TD.get("data", "").replace("\\", "/").endswith(
          "esr/esr.mpq/data/global/excel"),
      str(TD.get("data")))
for k in ("plugins", "config", "patches"):
    check("★ 目标 %s 指向 d2rloader\\%s\\" % (k, k),
          TD.get(k) == os.path.join(pm.root, k), str(TD.get(k)))

pm_glob, TD_glob = mk_mod_scope("global")
os.makedirs(os.path.join(ROOT, "vanilla", "d2rloader", "plugins"), exist_ok=True)
pm_v = PluginManager(os.path.join(ROOT, "vanilla", "d2rloader"))
check("★ 没有 mpq 覆盖目录的层**不给** data 目标（不猜、不乱放）",
      "data" not in pm_v.target_dirs(), str(pm_v.target_dirs()))

# =============== 2. 入库：整包在一个文件夹里（B1）===============
src = os.path.join(ROOT, "srcpkg")
dll = mk_pkg(src)
entry = LIB.import_file(
    dll, name_hint="d2rl-gold-pet", plugin_id="gold-pet",
    extras=[
        {"name": "gold-pet.toml", "path": os.path.join(src, "gold-pet.toml"),
         "shape": "file", "target": "config", "role": "配置"},
        {"name": "mypatch.json", "path": os.path.join(src, "mypatch.json"),
         "shape": "file", "target": "patches", "role": "补丁"},
        {"name": "lvlprest.txt", "path": os.path.join(src, "lvlprest.txt"),
         "shape": "file", "target": "data", "role": "数据表"},
        {"name": "README.md", "path": os.path.join(src, "README.md"),
         "shape": "file", "target": "_doc", "role": "说明"},
    ])
check("入库成功", entry.get("lib_name") == "d2rl-gold-pet" + ".dll",
      str(entry.get("lib_name")))
check("★ 整包 5 个文件都在同一个插件文件夹里",
      sorted(LIB.pkg_files("d2rl-gold-pet")) == [
          "README.md", "d2rl-gold-pet.dll", "gold-pet.toml",
          "lvlprest.txt", "mypatch.json"],
      str(LIB.pkg_files("d2rl-gold-pet")))

# =============== 3. 启用：各文件去该去的地方（A1）===============
pm2, TD2 = mk_mod_scope("esr2")
r = LIB.set_installed(entry["lib_name"], True, pm2.plugins_dir,
                      config_dir=pm2.config_dir, target_dirs=TD2)
check("启用返回 ok", r.get("ok"), str(r))
check("★ dll 进了 plugins\\",
      exists(os.path.join(TD2["plugins"], "d2rl-gold-pet.dll")))
check("★ 配置进了 config\\（不是 plugins\\）",
      exists(os.path.join(TD2["config"], "gold-pet.toml"))
      and not exists(os.path.join(TD2["plugins"], "gold-pet.toml")))
check("★ 补丁进了 patches\\（不是 plugins\\）",
      exists(os.path.join(TD2["patches"], "mypatch.json"))
      and not exists(os.path.join(TD2["plugins"], "mypatch.json")))
# ⚠️ 2026-10-09 用户拍板：`data` 目标**不自动落盘**，只报「未放置」。
#    理由：这类 txt 是**覆盖整表**的，而真实插件要的是「往现有表里插列」
#    （`LvlPrestDifficultyFiles/readme.txt` 原文：you need to insert columns
#    in lvlprest.txt）。盲复制会把模组自己的表整个冲掉，比不放更糟。
check("★ 数据表**不自动落盘**（改表不是换表，盲覆盖会冲掉模组数据）",
      not exists(os.path.join(TD2["data"], "lvlprest.txt")),
      str(listdir_or(TD2["data"])))
_acts2 = " ".join((a or {}).get("action", "") for a in r.get("actions") or [])
check("★ 数据表报了「未放置」，且**给出了该放哪**的完整路径",
      "未放置" in _acts2 and TD2["data"] in _acts2, _acts2)
check("★ 说明文件 _doc **没有被装进游戏目录**",
      not exists(os.path.join(TD2["plugins"], "README.md"))
      and not exists(os.path.join(TD2["config"], "README.md"))
      and not exists(os.path.join(TD2["patches"], "README.md"))
      and not exists(os.path.join(TD2["data"], "README.md")))
check("★ 库本体纹丝不动（启用是复制不是移动）",
      sorted(LIB.pkg_files("d2rl-gold-pet")) == [
          "README.md", "d2rl-gold-pet.dll", "gold-pet.toml",
          "lvlprest.txt", "mypatch.json"])

# =============== 4. 不传 target_dirs：如实报「未放置」，绝不塞回 plugins（A1）===============
pm3, _ = mk_mod_scope("esr3")
r3 = LIB.set_installed(entry["lib_name"], True, pm3.plugins_dir,
                       config_dir=pm3.config_dir)
acts3 = " ".join((a or {}).get("action", "") for a in r3.get("actions") or [])
check("★ 没给 data 目标时如实报「未放置」，而不是塞进 plugins\\",
      "未放置" in acts3 and "data" in acts3, acts3)
check("★ 没给 patches 目标时同样不被塞进 plugins\\",
      not exists(os.path.join(pm3.plugins_dir, "mypatch.json"))
      and not exists(os.path.join(pm3.plugins_dir, "lvlprest.txt")),
      str(listdir_or(pm3.plugins_dir)))

# =============== 5. 停用：照清单回收（A2）===============
# ⚠️ 不能再断「数据表被收回」—— 它压根没被放过，那条断言恒绿，抓不到东西。
#    改成断真正要紧的：**用户手工放的数据表，停用时不能被工具删掉**
#    （清单里没记它 = 工具不拥有它）。
#    ★ 顺序必须对：**先手工放、再停用**。放在停用之后创建的话，
#    回收早就跑完了，断言永远绿 —— 反向验证（M7）就是这么抓出来的。
_manual = os.path.join(TD2["data"], "lvlprest.txt")
os.makedirs(TD2["data"], exist_ok=True)
with open(_manual, "w", encoding="utf-8") as _f:
    _f.write("玩家手工合并过的表\n")
check("★ 前置：手工放的数据表确实在（反证下一条不是空转）",
      exists(_manual))
r4 = LIB.set_installed(entry["lib_name"], False, pm2.plugins_dir,
                       config_dir=pm2.config_dir, target_dirs=TD2)
check("停用返回 ok", r4.get("ok"), str(r4))
check("★ dll 被收回（停用 = 删除 + 备份）",
      not exists(os.path.join(TD2["plugins"], "d2rl-gold-pet.dll")),
      str(listdir_or(TD2["plugins"])))
check("★ 补丁被收回（名字跟插件名不同也收得回）",
      not exists(os.path.join(TD2["patches"], "mypatch.json")),
      str(listdir_or(TD2["patches"])))
check("★ 配置**留在** config\\（关插件不该丢调参成果）",
      exists(os.path.join(TD2["config"], "gold-pet.toml")),
      str(listdir_or(TD2["config"])))
check("★ 回收前都备份到了 backup\\",
      os.path.isdir(os.path.join(TD2["plugins"], "backup")),
      str(listdir_or(TD2["plugins"])))
check("★ 用户手工放的数据表，停用时**不被删**（清单里没它，工具不拥有）",
      exists(_manual) and open(_manual, encoding="utf-8").read()
      == "玩家手工合并过的表\n",
      str(listdir_or(TD2["data"])))

# =============== 6. 清单本身 ===============
# ⚠️ **每个范围各有一份清单**（按使用目录取 sha1 命名）。上面第 4 段在 pm3
#   也启用过一次（而且没给 target_dirs），所以库里现在**至少两份**清单。
#   直接遍历取「第一个匹配到的」会读到 pm3 那份（只有 plugins）——
#   我第一版就是这么写错的，看着像实现有问题，其实是测试自己读错了文件。
#   要看就**明确指定范围**：`LIB._manifest_load(pm2.plugins_dir)`。
_mdir = os.path.join(LIB.dir, "install-manifests")
check("★ 启用时写下了安装清单",
      bool([f for f in listdir_or(_mdir) if f.endswith(".json")]),
      str(listdir_or(_mdir)))
check("★ 不同范围各有各的清单（互不串）",
      len([f for f in listdir_or(_mdir) if f.endswith(".json")]) >= 2,
      str(listdir_or(_mdir)))
# 重新启用一次，确认清单会被重新写回（停用不删清单，只是照它回收）
LIB.set_installed(entry["lib_name"], True, pm2.plugins_dir,
                  config_dir=pm2.config_dir, target_dirs=TD2)
_rec2 = LIB._manifest_load(pm2.plugins_dir).get(entry_key(entry))
check("★ 重新启用后 pm2 的清单里又有了记录", _rec2 is not None,
      str(LIB._manifest_load(pm2.plugins_dir)))
_tgts = sorted((x or {}).get("target") for x in (_rec2 or {}).get("files") or [])
# data 不自动落盘 ⇒ 清单里也不该有它（没放过的东西不该记进回收单）
check("★ 清单记了 3 类目标（含 dll 本体，不含 _doc，也不含没放的 data）",
      _tgts == ["config", "patches", "plugins"], str(_tgts))
# pm3 那份没给 target_dirs，所以它只有 plugins —— 反证「没目标就不记账」
_rec3 = LIB._manifest_load(pm3.plugins_dir).get(entry_key(entry))
_tgts3 = sorted((x or {}).get("target") for x in (_rec3 or {}).get("files") or [])
check("★ 没给目标目录的范围，清单里也只记 plugins（不会假装放过了）",
      _tgts3 == ["plugins"], str(_tgts3))

# =============== 7. 删库条目 → 清单一起清（A2 配套）===============
rm = LIB.remove(entry["lib_name"])
check("删除成功", rm.get("ok"), str(rm))
check("★ 删除后连整包目录一起没了",
      not os.path.isdir(LIB.pkg_dir("d2rl-gold-pet")),
      str(LIB.pkg_dir("d2rl-gold-pet")))
_left = []
for _fn in [f for f in listdir_or(_mdir) if f.endswith(".json")]:
    with open(os.path.join(_mdir, _fn), encoding="utf-8") as _f:
        _d = json.load(_f)
    if entry["lib_name"] in (_d or {}):
        _left.append(_fn)
check("★ 删除后所有范围的安装清单都不再留它的记录", not _left, str(_left))

# =============== 8. A3：本体不一定是 dll（内存补丁装进 patches\）===============
# 真实缺陷（2026-10-09 实测）：`Disable Legacy Local Blood Censorship.json`
# 是个**纯内存补丁包**（没有 dll）。它自己的 readme 第一行写着 `patches`，
# 官方 `patches\readme.txt` 也写着「Patch files must use the `.json`
# extension」。但旧实现把**本体一律塞进 plugins\** → 补丁永远不会被加载。
pm4, TD4 = mk_mod_scope("esr4")
src4 = os.path.join(ROOT, "src4")
os.makedirs(src4, exist_ok=True)
patch_name = "Disable Legacy Local Blood Censorship.json"
with open(os.path.join(src4, patch_name), "w", encoding="utf-8") as f:
    f.write('{"version": 1, "patches": []}')
e4 = LIB.import_file(os.path.join(src4, patch_name), name_hint="bloodpatch")
# ⚠️ `import_file()` 自己不写 `target` —— 是 `/api/library/import` 按规则表
#    判完后补上去的（api.py：`ent["target"] = pkg["target"]`）。
#    这里显式补上，模拟的就是那一步；规则表对这个包的判定实测也是 `patches`。
e4["target"] = "patches"
_idx4 = LIB.load_index()
for _e in _idx4["entries"]:
    if _e["lib_name"] == e4["lib_name"]:
        _e["target"] = "patches"
LIB.save_index(_idx4)

r5 = LIB.set_installed(e4["lib_name"], True, pm4.plugins_dir,
                       config_dir=pm4.config_dir, target_dirs=TD4)
check("★ A3 补丁类启用成功", r5.get("ok"), str(r5))
check("★ A3 补丁进了 patches\\（不是 plugins\\）",
      exists(os.path.join(TD4["patches"], patch_name))
      and not exists(os.path.join(TD4["plugins"], patch_name)),
      "plugins=%s patches=%s" % (listdir_or(TD4["plugins"]),
                                 listdir_or(TD4["patches"])))
# ★ 界面状态：只扫 plugins 的话，装好了也显示「没启用」
e4v = [x for x in LIB.list_entries(pm4.plugins_dir, target_dirs=TD4)
       if x.get("lib_name") == e4["lib_name"]]
check("★ A3 装好后界面读得到「已启用」（补丁不在 plugins\\ 里）",
      bool(e4v) and (e4v[0].get("installed") or {}).get("enabled") == patch_name,
      str((e4v[0].get("installed") if e4v else None)))
e4b = [x for x in LIB.list_entries(pm4.plugins_dir)
       if x.get("lib_name") == e4["lib_name"]]
check("★ A3 不传目标目录时扫不到它（反证上面那条不是恒绿）",
      bool(e4b) and not (e4b[0].get("installed") or {}),
      str((e4b[0].get("installed") if e4b else None)))
# 停用：照清单从 patches\ 收回
r6 = LIB.set_installed(e4["lib_name"], False, pm4.plugins_dir,
                       config_dir=pm4.config_dir, target_dirs=TD4)
check("★ A3 停用把补丁从 patches\\ 收回",
      not exists(os.path.join(TD4["patches"], patch_name)),
      str(listdir_or(TD4["patches"])))
# 没给目标目录 → 拒绝安装，且报的是**真实原因**
pm5, _ = mk_mod_scope("esr5")
r7 = LIB.set_installed(e4["lib_name"], True, pm5.plugins_dir,
                       config_dir=pm5.config_dir)
check("★ A3 目标目录没配置时拒绝安装（而不是偷偷塞进 plugins\\）",
      r7.get("ok") is False and "patches" in (r7.get("error") or ""),
      str(r7))
check("★ A3 拒绝时 plugins\\ 里什么都没多出来",
      listdir_or(pm5.plugins_dir) == [], str(listdir_or(pm5.plugins_dir)))

sys.exit(1 if report() else 0)
