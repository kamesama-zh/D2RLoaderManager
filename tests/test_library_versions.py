# -*- coding: utf-8 -*-
"""插件库：多文件迁移 / 版本区分与分版本加载 / Hub 记录（2026-10-21 用户反馈）。

## 三个问题与它们的根因

用户报的三件事，根因**是同一个**：`lib_name`（文件名）被当成了插件主键，
而它**不唯一** —— 同一个插件的多个版本在库里是多个 `pkg_dir`
（`d2rl-buff-panel` / `(2)` / `(3)`），`lib_name` 完全相同。于是：

  ① 「挪到插件库」/删除 → 靠 stem 猜文件名、只扫 `plugins\\` 顶层
     → mpq / patches 里的附属物留在原地 → 从库里装回去时"文件乱放"；
  ② 启用/停用 → 安装清单以 `lib_name` 记账 → 三个版本共用一条清单、互相覆盖；
     启用另一个版本还会用 `unique_path` 造出 `xxx (2).dll`；库里也没有版本字段
     → 「按版本区分 / 指定版本加载」无从谈起；
  ③ Hub 溯源用 `set_hub_info(lib_name)` → `find_entry` 只取第一条
     → 记录可能落到**另一个版本**的条目上 → 在线卡片状态错。

本文件按「一句话一个断言」钉住这三条。
"""
import atexit
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview import library_view                    # noqa: E402
from configview.plugin_library import (                # noqa: E402
    PluginLibrary, entry_key, library_dir, sha256_of)
from configview.plugin_manager import PluginManager    # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def ls(p):
    try:
        return sorted(os.listdir(p))
    except OSError:
        return []


ROOT = tempfile.mkdtemp(prefix="libver-")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def mk_scope(name):
    """一个模组层使用目录（plugins/config/patches + 同级 mpq 覆盖目录）。"""
    base = os.path.join(ROOT, name)
    d2r = os.path.join(base, "d2rloader")
    for sub in ("plugins", "config", "patches"):
        os.makedirs(os.path.join(d2r, sub), exist_ok=True)
    os.makedirs(os.path.join(base, name + ".mpq"), exist_ok=True)
    pm = PluginManager(d2r)
    return pm, pm.target_dirs()


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


DATA = os.path.join(ROOT, "appdata")
os.makedirs(DATA, exist_ok=True)
LIB = PluginLibrary(library_dir(DATA))
LIB.ensure_dirs()

# ===========================================================================
# 1. 多文件：入库时把**各目标目录**里的同名文件都收进来，并记好 target
# ===========================================================================
pm, TD = mk_scope("s1")
dll_a = write(os.path.join(ROOT, "src1", "d2rl-multi.dll"), b"MZ-A" + b"\0" * 64)
mpq_a = write(os.path.join(ROOT, "src1", "d2rl-multi.mpq"), b"MPQ-A" * 10)
patch_a = write(os.path.join(ROOT, "src1", "d2rl-multi.json"), b'{"p":1}')
e1 = LIB.import_file(dll_a, name_hint="d2rl-multi",
                     extras=[{"name": "d2rl-multi.mpq", "path": mpq_a,
                              "shape": "file", "target": "plugins",
                              "role": "附属物"},
                             {"name": "d2rl-multi.json", "path": patch_a,
                              "shape": "file", "target": "patches",
                              "role": "附属物"}],
                     version="2.0.0")
check("[多文件] 条目记下了 dll + 2 个附属物",
      e1.get("lib_name") == "d2rl-multi.dll" and len(e1.get("extras") or []) == 2,
      str([x.get("name") for x in (e1.get("extras") or [])]))
check("[多文件] 附属物**各自记住 target**（否则装回去会全丢进 plugins）",
      {x.get("target") for x in (e1.get("extras") or [])} == {"plugins", "patches"},
      str([(x.get("name"), x.get("target")) for x in (e1.get("extras") or [])]))

r = LIB.set_installed("d2rl-multi.dll", True, pm.plugins_dir,
                      config_dir=pm.config_dir, target_dirs=TD)
check("[多文件] 启用成功", r.get("ok") is True, str(r)[:160])
check("[多文件] 三个文件都落到了各自目录",
      os.path.isfile(os.path.join(pm.plugins_dir, "d2rl-multi.dll"))
      and os.path.isfile(os.path.join(pm.plugins_dir, "d2rl-multi.mpq"))
      and os.path.isfile(os.path.join(TD["patches"], "d2rl-multi.json")),
      str(ls(pm.plugins_dir)) + " / " + str(ls(TD["patches"])))

placed = LIB.manifest_files(pm.plugins_dir, e1)
check("[多文件] ★安装清单登记了**全部三个**文件（旧实现只记 dll）",
      len(placed) == 3, json.dumps(placed, ensure_ascii=False))
check("[多文件] 清单用 pkg_dir 记账，不是 lib_name",
      entry_key(e1) in (LIB._manifest_load(pm.plugins_dir) or {}),
      str(list((LIB._manifest_load(pm.plugins_dir) or {}).keys())))

collected = LIB.collect_entry_files(e1, pm.plugins_dir, TD)
check("[多文件] ★collect 能数出三个（跨目标目录）",
      len(collected) == 3, json.dumps(collected, ensure_ascii=False))
check("[多文件] collect 不含 config 目标",
      all(x.get("target") != "config" for x in collected))

acts = LIB._remove_from_scope(e1, pm.plugins_dir,
                              os.path.join(pm.plugins_dir, "backup"),
                              target_dirs=TD)
check("[多文件] ★移除时把 patches 里的那个也带走了（旧实现只扫 plugins 顶层）",
      not os.path.exists(os.path.join(TD["patches"], "d2rl-multi.json")),
      str(acts))
check("[多文件] 移除后 plugins 里也不剩同名文件",
      [f for f in ls(pm.plugins_dir) if f.startswith("d2rl-multi")] == [],
      str(ls(pm.plugins_dir)))
check("[多文件] ★移除后清单记录被摘掉（不留过期的账）",
      entry_key(e1) not in (LIB._manifest_load(pm.plugins_dir) or {}))

# ===========================================================================
# 2. 版本：两条版本各自的清单不串；切版本是**替换**而不是造 `(2)` 副本
# ===========================================================================
pm2, TD2 = mk_scope("s2")
v10 = write(os.path.join(ROOT, "src2", "d2rl-ver.dll"), b"MZ-1.0" + b"\0" * 32)
v11 = write(os.path.join(ROOT, "src2b", "d2rl-ver.dll"), b"MZ-1.1" + b"\0" * 32)
e10 = LIB.import_file(v10, name_hint="d2rl-ver", version="1.0.0")
e11 = LIB.import_file(v11, name_hint="d2rl-ver", version="1.1.1")
check("[版本] 两条记录、同名不同 pkg_dir",
      e10["lib_name"] == e11["lib_name"] and entry_key(e10) != entry_key(e11),
      "%s / %s" % (entry_key(e10), entry_key(e11)))
check("[版本] 版本字段存下来了",
      (e10.get("version"), e11.get("version")) == ("1.0.0", "1.1.1"),
      "%r %r" % (e10.get("version"), e11.get("version")))
check("[版本] 显式传入时来源标 manual",
      e10.get("version_source") == "manual", str(e10.get("version_source")))

LIB.set_installed("d2rl-ver.dll", True, pm2.plugins_dir,
                  config_dir=pm2.config_dir, target_dirs=TD2, pkg_dir=entry_key(e10))
on_disk = os.path.join(pm2.plugins_dir, "d2rl-ver.dll")
check("[版本] 启用 1.0.0 后磁盘是 1.0.0 的字节",
      os.path.isfile(on_disk) and io.open(on_disk, "rb").read(6) == b"MZ-1.0")

# ★ 关键：切到 1.1.1
r11 = LIB.set_installed("d2rl-ver.dll", True, pm2.plugins_dir,
                        config_dir=pm2.config_dir, target_dirs=TD2,
                        pkg_dir=entry_key(e11))
check("[版本] ★切换版本时先停用了另一版（报告里说清楚）",
      any("已先停用同名的另一版本" in (a.get("action") or "")
          for a in (r11.get("actions") or [])),
      str([a.get("action") for a in (r11.get("actions") or [])]))
check("[版本] ★磁盘上换成 1.1.1 的字节（不是「已存在，跳过」）",
      io.open(on_disk, "rb").read(6) == b"MZ-1.1",
      repr(io.open(on_disk, "rb").read(6)))
check("[版本] ★没有造出 `d2rl-ver (2).dll` 这种副本（同名=同一插件）",
      [f for f in ls(pm2.plugins_dir) if f.startswith("d2rl-ver")] == ["d2rl-ver.dll"],
      str(ls(pm2.plugins_dir)))
m_after = LIB._manifest_load(pm2.plugins_dir) or {}
check("[版本] ★只留下当前启用那一版的清单（旧版清单已摘）",
      entry_key(e11) in m_after and entry_key(e10) not in m_after,
      str(list(m_after.keys())))
check("[版本] 状态：1.1.1 enabled、1.0.0 disabled",
      (LIB.find_entry(LIB.load_index(), "d2rl-ver.dll", entry_key(e11)) or {}).get(
          "installed", {}).get("state") == "enabled"
      and (LIB.find_entry(LIB.load_index(), "d2rl-ver.dll", entry_key(e10)) or {}).get(
          "installed", {}).get("state") == "disabled")

check("[版本] find_entry 带 pkg_dir 时能精确命中",
      (LIB.find_entry(LIB.load_index(), "d2rl-ver.dll", entry_key(e10)) or {}).get(
          "version") == "1.0.0")
check("[版本] find_entry 带错的 pkg_dir 时**返回 None**（不退化成随便给一条）",
      LIB.find_entry(LIB.load_index(), "d2rl-ver.dll", "不存在的pkg") is None)

# ===========================================================================
# 3. Hub：溯源写到**指定版本**上；卡片状态按 slug 配对
# ===========================================================================
idx = LIB.load_index()
hub = {"slug": "buff-hud", "pluginId": "p-1", "releaseId": "r-1",
       "version": "1.1.0", "sha256": "a" * 64, "fileName": "buff-hud-1.1.0.zip",
       "sizeBytes": 100, "updatedAt": "2026-10-14T00:00:00Z",
       "sourceUrl": "https://example/x", "fetchedAt": "2026-10-15T00:00:00Z",
       "lastCheckedAt": None}
got = LIB.set_hub_info("d2rl-ver.dll", hub, pkg_dir=entry_key(e11))
check("[Hub] set_hub_info 带 pkg_dir 时命中了**指定**的那条",
      got is not None and entry_key(got) == entry_key(e11)
      and (got.get("hub") or {}).get("slug") == "buff-hud",
      str((got or {}).get("hub")))
other = LIB.find_entry(LIB.load_index(), "d2rl-ver.dll", entry_key(e10)) or {}
check("[Hub] ★另一条同名条目**没有**被误挂 hub 记录", not other.get("hub"),
      str(other.get("hub")))
check("[Hub] hub 的 release 版本会补进条目 version（界面才有版本可显示）",
      (got or {}).get("version") == "1.1.0" and (got or {}).get("version_source") == "hub",
      "%r/%r" % ((got or {}).get("version"), (got or {}).get("version_source")))

items = library_view.merge_items(
    [e for e in LIB.load_index().get("entries") or []
     if (e.get("stem") or "") == "d2rl-ver"],
    [{"slug": "buff-hud", "name": "Buff HUD",
      "latestRelease": {"sha256": "b" * 64, "version": "1.1.1", "id": "r-2"}}])
paired = [x for x in items if x.get("slug") == "buff-hud"]
check("[Hub] 按 slug 与本地条目配上了对", len(paired) == 1, str(len(paired)))
if paired:
    p0 = paired[0]
    # 只要**不是 not_downloaded** 就对了；`installed`（当前启用）比 downloaded 更强
    check("[Hub] ★卡片状态不是「未下载」（已下载 / 可更新 / 当前安装）",
          p0.get("downloaded") is True
          and p0.get("status") in ("downloaded", "update_available", "installed"),
          "%s/%s" % (p0.get("status"), p0.get("downloaded")))
    check("[Hub] 卡片的本地版本来自条目 version（不是空）",
          (p0.get("version") or {}).get("local") == "1.1.0",
          str(p0.get("version")))
    check("[Hub] localVersions 带版本号",
          [v.get("version") for v in (p0.get("localVersions") or [])] == ["1.1.0"],
          str(p0.get("localVersions")))

# 本地条目（没有 hub 记录）也要能显示版本
local_only = library_view._local_only_item(e10)
check("[版本] 纯本地条目在界面上也能拿到版本",
      (local_only.get("version") or {}).get("local") == "1.0.0",
      str(local_only.get("version")))

# ===========================================================================
# 4. 同一份字节只留一条（find_by_sha + merge_extras）
# ===========================================================================
idx = LIB.load_index()
same = LIB.find_by_sha(idx, sha256_of(dll_a))
check("[去重] 按 sha 找得回已有条目", same is not None and
      entry_key(same) == entry_key(e1), str((same or {}).get("pkg_dir")))
n_before = len(LIB.load_index().get("entries") or [])
extra2 = write(os.path.join(ROOT, "src1b", "d2rl-multi.extra"), b"E")
LIB.merge_extras(e1, [{"name": "d2rl-multi.extra", "path": extra2,
                       "shape": "file", "target": "plugins", "role": "附属物"}])
n_after = len(LIB.load_index().get("entries") or [])
check("[去重] merge_extras 不会新增条目", n_before == n_after, "%d→%d" % (n_before, n_after))
merged = LIB.find_entry(LIB.load_index(), "d2rl-multi.dll", entry_key(e1)) or {}
check("[去重] 新的附属物并进了原条目",
      "d2rl-multi.extra" in [x.get("name") for x in (merged.get("extras") or [])],
      str([x.get("name") for x in (merged.get("extras") or [])]))

# ===========================================================================
print("=" * 66)
bad = 0
for name, ok, detail in _results:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> " + str(detail)) if (detail and not ok) else ""))
print("=" * 66)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), len(_results) - bad, bad))
sys.exit(0 if bad == 0 else 1)
