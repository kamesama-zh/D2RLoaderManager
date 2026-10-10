# -*- coding: utf-8 -*-
"""插件库单测。全部在临时沙盒里跑，**不碰用户真实目录**。

沙盒用 `atexit.register(shutil.rmtree, ...)` 清理——`try/finally` 在抛异常
或提前return 时不执行，会把垃圾留在磁盘上。
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview.plugin_library import (  # noqa: E402
    LIB_SUFFIX, PRESET_TAGS, ST_BROKEN, ST_UNKNOWN, ST_WORKS,
    PluginLibrary, library_dir, unique_path,
)
from configview.plugin_manager import PLUGIN_EXT  # noqa: E402

# ---------------- 迷你断言框架 ----------------
_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def listdir_or(path, default=None):
    """列目录；**目录不存在时返回 `default`**（默认空列表）。

    ⚠️ 不要用裸 `os.listdir`：目录不存在时它抛 `FileNotFoundError`，
    测试会带着 traceback 崩在汇总行之前 —— 输出里看不到哪条断言失败，
    看起来像「没报任何失败」（本项目已踩过两次，见 `tests/test_statepack.py`）。
    这里把「读不到」统一成空列表，断言就能正常报红。
    """
    try:
        return sorted(os.listdir(path))
    except OSError:
        return [] if default is None else default


def file_size(path):
    """取文件大小；文件不存在返回 None。

    **不要直接用 os.path.getsize** —— 文件被删/移走时它抛
    FileNotFoundError，测试会带着 traceback 崩掉，跑不到汇总，
    失败形态不可读（实测踩过：把实现的 copy2 改成 move，测试直接崩，
    看不到任何 FAIL）。这里统一吞成 None，让断言正常报 FAIL。
    """
    try:
        return os.path.getsize(path)
    except OSError:
        return None


# ---------------- 沙盒 ----------------
ROOT = tempfile.mkdtemp(prefix="libtest-")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def mkbmpq_dir(base, name):
    """造一个**目录形态**的 mpq（实测真实存在这种形态）。"""
    d = os.path.join(base, name)
    os.makedirs(os.path.join(d, "data"), exist_ok=True)
    with open(os.path.join(d, "organize.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    return d


def mk_scope_plugins(name, plugin_stems=(), extras=()):
    """造一个使用目录：<scope>/d2rloader/plugins/"""
    sd = os.path.join(ROOT, name, "d2rloader")
    pd = os.path.join(sd, "plugins")
    os.makedirs(pd, exist_ok=True)
    os.makedirs(os.path.join(sd, "config"), exist_ok=True)
    for stem, size in plugin_stems:
        with open(os.path.join(pd, stem + PLUGIN_EXT), "wb") as f:
            f.write(b"MZ" + b"\x00" * (size - 2))
    for e in extras:
        if e.endswith(".mpq") and e in ("dirbased.mpq",):
            mkbmpq_dir(pd, e)
        else:
            with open(os.path.join(pd, e), "wb") as f:
                f.write(b"MPQ\x00\x00\x00\x00")
    return sd, pd


DATA = os.path.join(ROOT, "appdata")
os.makedirs(DATA, exist_ok=True)
LIB = PluginLibrary(library_dir(DATA))
LIB.ensure_dirs()


# =============== 1. 库位置与纯函数 ===============
check("库位置在工具数据目录下（不放游戏目录）",
      library_dir(DATA) == os.path.join(DATA, "plugin-library"),
      library_dir(DATA))

check("unique_path：无冲突时原样返回",
      unique_path(ROOT, "abc.dll") == os.path.join(ROOT, "abc.dll"))

p_existing = os.path.join(ROOT, "dup.dll")
with open(p_existing, "wb") as f:
    f.write(b"x")
got = unique_path(ROOT, "dup.dll")
check("unique_path：冲突时加 (2)", os.path.basename(got) == "dup (2).dll",
      os.path.basename(got))

check("unique_path 是纯函数（连调两次结果一致）",
      unique_path(ROOT, "dup.dll") == unique_path(ROOT, "dup.dll"))

check("预置标签正好 8 个", len(PRESET_TAGS) == 8, str(PRESET_TAGS))

# =============== 2. 入库 ===============
src_scope, src_pd = mk_scope_plugins("s1",
                                     plugin_stems=[("d2rl-auto-organize", 542720)],
                                     extras=["d2rl-auto-organize.mpq"])
src_dll = os.path.join(src_pd, "d2rl-auto-organize.dll")

e1 = LIB.import_file(src_dll, plugin_id="d2rl-auto-organize",
                     author="呆狸狸", state=ST_WORKS)
check("入库成功", e1["stem"] == "d2rl-auto-organize", str(e1.get("stem")))
check("库本体文件名带 .dll 后缀",
      e1["lib_name"] == "d2rl-auto-organize" + LIB_SUFFIX, e1["lib_name"])
check("入库后原文件仍在使用目录（入库是复制不是移动）",
      os.path.isfile(src_dll))
check("索引里能读回该条目",
      any(x["lib_name"] == e1["lib_name"] for x in LIB.load_index()["entries"]))

# =============== 3. 启停：核心不变量 ===============
tgt_scope, tgt_pd = mk_scope_plugins("s2")

r = LIB.set_installed(e1["lib_name"], True, tgt_pd)
check("启用成功", r["ok"], str(r))
check("启用后使用目录顶层有它",
      os.path.isfile(os.path.join(tgt_pd, e1["lib_name"])))
check("★ 库本体在启用后依然存在（启用是复制不是移动）",
      os.path.isfile(LIB.lib_path(e1["lib_name"])))

r = LIB.set_installed(e1["lib_name"], False, tgt_pd)
check("停用成功", r["ok"], str(r))
check("停用后顶层没有了",
      not os.path.isfile(os.path.join(tgt_pd, e1["lib_name"])))
check("★ 停用后顶层彻底没有它（连无后缀副本也不留）",
      not any(os.path.splitext(f)[0] == os.path.splitext(e1["lib_name"])[0]
              for f in listdir_or(tgt_pd)),
      str(listdir_or(tgt_pd)))
check("★ 停用前已备份到 backup/（删除不可逆，要留退路）",
      os.path.isfile(os.path.join(tgt_pd, "backup", e1["lib_name"])),
      # ⚠️ 用 listdir_or 而不是裸 os.listdir：目录不存在时裸调会抛
      # FileNotFoundError，测试带着 traceback 崩在汇总之前 ——
      # 输出里看不到哪条断言失败，看起来像「没报任何失败」。
      listdir_or(os.path.join(tgt_pd, "backup")))
check("★ 停用后库本体依然存在（停用绝不动库）",
      os.path.isfile(LIB.lib_path(e1["lib_name"], e1)))

r = LIB.set_installed(e1["lib_name"], True, tgt_pd)
check("重新启用成功", r["ok"], str(r))
check("重新启用后回到顶层",
      os.path.isfile(os.path.join(tgt_pd, e1["lib_name"])))
check("重新启用后 disabled/ 里没了",
      not os.path.isfile(os.path.join(tgt_pd, "disabled", e1["lib_name"])))

# 反复切换 10 次：每次都要「顶层有 / 停用后 disabled 有」，且互不重复堆积
# 每一次动作后都立刻查库本体 —— 否则「库被掏空」这种破坏可能延迟到
# 几轮之后才暴露，断言就抓不到真正的第一现场。
_lib_vanished_at = None
for i in range(5):
    LIB.set_installed(e1["lib_name"], True, tgt_pd)
    if not os.path.isfile(LIB.lib_path(e1["lib_name"])) and _lib_vanished_at is None:
        _lib_vanished_at = "第%d次启用后" % (i + 1)
    LIB.set_installed(e1["lib_name"], False, tgt_pd)
    if not os.path.isfile(LIB.lib_path(e1["lib_name"])) and _lib_vanished_at is None:
        _lib_vanished_at = "第%d次停用后" % (i + 1)
check("★ 反复 10 次全程库本体都在（启停绝不删库）",
      _lib_vanished_at is None, "消失于%s" % _lib_vanished_at)
# 上面循环结束在「停用」态，所以 disabled/ 里应有 1 份、顶层应为 0 份
_topl = [f for f in listdir_or(tgt_pd) if os.path.isfile(os.path.join(tgt_pd, f))]
_dis = os.path.join(tgt_pd, "disabled")
_disl = sorted(listdir_or(_dis)) if os.path.isdir(_dis) else []
check("反复 10 次后顶层无插件残留（停用态就该是 0）",
      _topl == [], str(_topl))
check("★ 反复 10 次后副本在 backup/ 里（停用=删除+备份）",
      any(f.startswith(os.path.splitext(e1["lib_name"])[0])
          for f in (sorted(listdir_or(os.path.join(tgt_pd, "backup")))
                    if os.path.isdir(os.path.join(tgt_pd, "backup")) else [])),
      str(listdir_or(os.path.join(tgt_pd, "backup")))
      if os.path.isdir(os.path.join(tgt_pd, "backup")) else "无 backup 目录")
check("★ 反复 10 次后顶层与 disabled/ 都干净（没有一开一关两条）",
      _topl == [] and not any(
          os.path.splitext(f)[0] == os.path.splitext(e1["lib_name"])[0]
          for f in _disl),
      "顶层=%s disabled=%s" % (_topl, _disl))
check("反复 10 次后库本体字节数不变（一个字节都没丢）",
      file_size(LIB.lib_path(e1["lib_name"], e1)) == e1["size"],
      "%s vs %s" % (file_size(LIB.lib_path(e1["lib_name"], e1)), e1["size"]))

# =============== 4. mpq 两种形态都要跟着动 ===============
# plug-a 挂**目录形态** mpq，plug-b 挂**文件形态** mpq
# （实测两种都真实存在，是本项目的老坑）
s3_scope, s3_pd = mk_scope_plugins("s3",
                                   plugin_stems=[("plug-a", 1000),
                                                 ("plug-b", 2000)])
mkbmpq_dir(s3_pd, "plug-a.mpq")          # 目录形态
with open(os.path.join(s3_pd, "plug-b.mpq"), "wb") as f:
    f.write(b"MPQ")                      # 文件形态
check("前置：plug-a 挂的是目录形态 mpq",
      os.path.isdir(os.path.join(s3_pd, "plug-a.mpq")))
check("前置：plug-b 挂的是文件形态 mpq",
      os.path.isfile(os.path.join(s3_pd, "plug-b.mpq")))

# ★ B1 之后：mpq 必须**跟着 dll 一起入库**（`import_file(extras=...)`），
#   库里才有东西可在「重新启用」时取回。
#   旧写法只 import dll、把 mpq 留在使用目录 —— 那是 B1 之前的世界，
#   重新启用时 mpq 取不回来（实测报「重新启用时 mpq 回来了」失败）。
ea = LIB.import_file(os.path.join(s3_pd, "plug-a.dll"), name_hint="plug-a",
                    extras=[{"name": "plug-a.mpq",
                             "path": os.path.join(s3_pd, "plug-a.mpq"),
                             "shape": "dir", "target": "plugins",
                             "role": "附属物"}])
eb = LIB.import_file(os.path.join(s3_pd, "plug-b.dll"), name_hint="plug-b",
                    extras=[{"name": "plug-b.mpq",
                             "path": os.path.join(s3_pd, "plug-b.mpq"),
                             "shape": "file", "target": "plugins",
                             "role": "附属物"}])
check("★ B1：mpq 与 dll 落在同一个插件文件夹里",
      sorted(listdir_or(LIB.pkg_dir("plug-a"))) == ["plug-a.dll", "plug-a.mpq"]
      and sorted(listdir_or(LIB.pkg_dir("plug-b"))) == ["plug-b.dll", "plug-b.mpq"],
      str(listdir_or(LIB.pkg_dir("plug-a"))))
LIB.set_installed(ea["lib_name"], False, s3_pd)
# ★ B2：停用 = **删掉** mpq（先备份），不再移到 disabled/
check("★ 目录形态 mpq 跟着停用被删",
      not os.path.exists(os.path.join(s3_pd, "plug-a.mpq")),
      str(listdir_or(s3_pd)))
check("★ 目录形态 mpq 已备份到 backup/",
      os.path.isdir(os.path.join(s3_pd, "backup", "plug-a.mpq")),
      str(listdir_or(os.path.join(s3_pd, "backup"))))
LIB.set_installed(eb["lib_name"], False, s3_pd)
check("★ 文件形态 mpq 跟着停用被删",
      not os.path.exists(os.path.join(s3_pd, "plug-b.mpq")),
      str(listdir_or(s3_pd)))
LIB.set_installed(ea["lib_name"], True, s3_pd)
check("★ 重新启用时 mpq 回来了",
      os.path.exists(os.path.join(s3_pd, "plug-a.mpq")),
      str(listdir_or(s3_pd)))
check("★ 启停 mpq 时库本体不受影响",
      os.path.isfile(LIB.lib_path(ea["lib_name"], ea))
      and os.path.isfile(LIB.lib_path(eb["lib_name"], eb)))

# =============== 5. 同名不同版本共存 ===============
same = []
for i in range(3):
    p = os.path.join(ROOT, "ver%d.dll" % i)
    with open(p, "wb") as f:
        f.write(b"MZ" + bytes([i]) * 500)
    same.append(LIB.import_file(p, name_hint="dupver"))
names = [x["lib_name"] for x in same]
pkgdirs = [x["pkg_dir"] for x in same]
# ★ B1 之后同名不同版本靠**文件夹**区分（`pkgs/<名> (2)/`），
#   而不是靠文件名 —— 一个插件一个文件夹，同名的靠文件夹名加后缀。
check("同名不同版本三者共存（库本体三个条目都在）",
      len(set(names)) == 3 and len(set(pkgdirs)) == 3,
      "lib_name=%s pkg_dir=%s" % (names, pkgdirs))
check("★ 共存时**文件夹名**带 (2)/(3) 区分",
      any("(2)" in d for d in pkgdirs) and any("(3)" in d for d in pkgdirs),
      str(pkgdirs))
check("★ 三个版本本体文件都真实落盘（各自文件夹里）",
      all(os.path.isfile(LIB.lib_path(x["lib_name"], x)) for x in same),
      str(pkgdirs))
check("★ 每个版本各占一个文件夹（一眼看得清哪个是哪版）",
      len([d for d in listdir_or(LIB.pkgs_dir)
           if os.path.isdir(os.path.join(LIB.pkgs_dir, d))]) >= 3,
      str(listdir_or(LIB.pkgs_dir)))
check("三个版本 sha256 各不相同（不会互相覆盖）",
      len({x["sha256"] for x in same}) == 3)

# =============== 6. 三态严格区分 ===============
unk = LIB.import_file(os.path.join(ROOT, "ver0.dll"), name_hint="neverrun")
check("新入库默认状态是「还不知道」（不是「不能用」）",
      unk["state"] == ST_UNKNOWN, unk["state"])
entries = {e["lib_name"]: e for e in LIB.list_entries()}
check("「还不知道」有中文标签且不混同「不能用」",
      entries[unk["lib_name"]]["state_label"] == "还不知道",
      entries[unk["lib_name"]]["state_label"])
brk = LIB.import_file(os.path.join(ROOT, "ver1.dll"), name_hint="brokenone",
                      state=ST_BROKEN)
entries2 = LIB.list_entries()
# ★ B1 之后同名条目会落到不同文件夹，但 `lib_name`（文件名）可能相同 ——
#   所以按状态找，而不是按文件名查表（查表会撞车）。
_brk2 = [e for e in entries2 if e.get("state") == ST_BROKEN]
check("★ 「不能用」标签正确（且只有 1 条）",
      len(_brk2) == 1 and _brk2[0]["state_label"] == "不能用",
      str([(e["lib_name"], e["state_label"]) for e in _brk2]))

# =============== 7. 出厂配置 + 已改动判定 ===============
cfg_src = os.path.join(ROOT, "gold-pickup-range.toml")
with open(cfg_src, "w", encoding="utf-8") as f:
    f.write("[general]\nrange = 3\n")
rel = LIB.store_factory_config(e1["lib_name"], cfg_src)
check("出厂配置入库成功", bool(rel) and os.path.isfile(
    os.path.join(LIB.dir, rel.replace("/", os.sep))), str(rel))
ent = {e["lib_name"]: e for e in LIB.list_entries()}[e1["lib_name"]]
check("出厂配置可从条目取到",
      bool(LIB.factory_config_path(ent)))

# =============== 8. 索引损坏不致命（用独立沙盒，不破坏主线条目）===============
_bad_lib = PluginLibrary(library_dir(os.path.join(ROOT, "appdata_broken")))
_bad_lib.ensure_dirs()
_bad_src = os.path.join(ROOT, "badsrc.dll")
with open(_bad_src, "wb") as f:
    f.write(b"MZ" + b"\x00" * 98)
_bad_e = _bad_lib.import_file(_bad_src, name_hint="badsrc")
with open(_bad_lib.index_path, "w", encoding="utf-8") as f:
    f.write("{ this is not json")
idx_broken = _bad_lib.load_index()
check("索引损坏时退回空索引而不是抛错",
      idx_broken.get("entries") == [], str(idx_broken))
check("索引损坏时库仍可列条目（返回列表，不崩）",
      isinstance(_bad_lib.list_entries(), list))
check("索引损坏时本体文件不被误删",
      os.path.isfile(_bad_lib.lib_path(_bad_e["lib_name"])))

# =============== 8b. 索引非 dict / entries 非列表也容错 ================
with open(_bad_lib.index_path, "w", encoding="utf-8") as f:
    f.write('["不是 dict"]')
check("索引是数组时退回空索引",
      _bad_lib.load_index().get("entries") == [])
with open(_bad_lib.index_path, "w", encoding="utf-8") as f:
    f.write('{"version":1,"entries":"不是列表"}')
check("entries 不是列表时归一为空列表",
      _bad_lib.load_index()["entries"] == [])

# =============== 9. 作者分组 ===============
LIB.import_file(os.path.join(ROOT, "ver0.dll"),
                name_hint="d2rl-ruffneckk-floating-damage")
LIB.import_file(os.path.join(ROOT, "ver1.dll"), name_hint="d2rl-other-thing")
groups = LIB.group_by_author(LIB.list_entries())
check("能按作者分组", isinstance(groups, dict) and len(groups) >= 1,
      str(sorted(groups)))

# =============== 10. 删除是唯一不可逆操作，且可备份 ===============
bk = os.path.join(ROOT, "libbackup")
rr = LIB.remove(ea["lib_name"], to_backup_dir=bk)
check("删除成功", rr["ok"], str(rr))
check("删除后库本体文件真的没了",
      not os.path.isfile(LIB.lib_path(ea["lib_name"])))
# ⚠️ 2026-10-09 语义变更：备份从「只拷一个 dll」升级为「整包备份」，
#    因为删除也从「只删一个 dll」升级为「删整个包目录」。所以这里断的是
#    **备份目录里有 dll 也有 mpq**，不是「备份是个文件」。
check("删除前已**整包**备份（dll 与 mpq 都在），可恢复",
      bool(rr["backup"]) and os.path.isdir(rr["backup"])
      and os.path.isfile(os.path.join(rr["backup"], ea["lib_name"]))
      and os.path.isdir(os.path.join(rr["backup"], "plug-a.mpq")),
      str(rr.get("backup")))
# ★ 用户报的现象：「在管理器删除时还会留一个空文件夹」
check("★ 删除后整包目录也没了（不会剩一个空文件夹）",
      not os.path.isdir(LIB.pkg_dir("plug-a")),
      str(LIB.pkg_dir("plug-a")))
check("★ 删除后 pkgs/ 下没有该包的孤儿文件夹",
      "plug-a" not in listdir_or(LIB.pkgs_dir),
      str(listdir_or(LIB.pkgs_dir)))
# A2 配套：库里都没了，安装清单里的记录也要一起摘掉
_left = []
_mdir = os.path.join(LIB.dir, "install-manifests")
if os.path.isdir(_mdir):
    for _fn in os.listdir(_mdir):
        if not _fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(_mdir, _fn), encoding="utf-8") as _f:
                _d = json.load(_f)
        except (OSError, ValueError):
            continue
        if ea["lib_name"] in (_d or {}):
            _left.append(_fn)
check("★ 删除后安装清单里也不留该插件的记录", not _left, str(_left))
check("删除不存在的插件返回 ok=False 而不是抛错",
      LIB.remove("不存在的.dll")["ok"] is False)


# =============== 11. 无扩展名 dll =停用态（A5，2026-10-07）===============
# 起因（实测）：真实使用目录里有 `plugins\AttackSpeedUncap`，没有 `.dll`
# 后缀但头两字节是 `MZ` —— 因为**D2RLoader 停用插件的方式就是去掉 `.dll`
# 后缀**（`plugin_manager.py:6-9` 明写）。
# 旧 `sync_scope()` 只按「文件在哪个目录」打标、不看文件名 → 顶层那个
# 停用态 dll 被标成 `{"enabled": ...}`，库页显示为**已启用**，
# 而它实际根本没被加载。
LIB2 = PluginLibrary(os.path.join(ROOT, "lib_a5"))
pdir_a5 = os.path.join(ROOT, "scope_a5", "plugins")
os.makedirs(pdir_a5, exist_ok=True)
# 一个真 dll（有 .dll 后缀）= 启用态
with open(os.path.join(pdir_a5, "d2rl-alpha.dll"), "wb") as f:
    f.write(b"MZ" + b"\x00" * 60)
# 一个真 dll但**没有后缀** = D2RLoader 的停用表示法
with open(os.path.join(pdir_a5, "d2rl-beta"), "wb") as f:
    f.write(b"MZ" + b"\x00" * 60)
# 一个不是插件的垃圾文件（无后缀、非 MZ）
with open(os.path.join(pdir_a5, "readme.txt"), "w", encoding="utf-8") as f:
    f.write("x")
LIB2.import_file(os.path.join(ROOT, "ver0.dll"), name_hint="d2rl-alpha")
LIB2.import_file(os.path.join(ROOT, "ver1.dll"), name_hint="d2rl-beta")
LIB2.sync_scope(pdir_a5)
inst = {e["stem"]: e["installed"] for e in LIB2.load_index()["entries"]}
check("★带 .dll 后缀的判为已启用", inst.get("d2rl-alpha", {}).get("enabled")
      == "d2rl-alpha.dll", str(inst.get("d2rl-alpha")))
check("★★无后缀的 MZ dll 判为**停用**（不是启用）",
      "enabled" not in inst.get("d2rl-beta", {})
      and inst.get("d2rl-beta", {}).get("disabled") == "d2rl-beta",
      str(inst.get("d2rl-beta")))
check("非插件文件（readme.txt）不污染任何条目",
      all("readme" not in (e.get("stem") or "")
          for e in LIB2.load_index()["entries"]), str(inst))
# 反向验证：把 disabled 目录里的那份挪到顶层并去掉后缀，仍应判停用
ddir = os.path.join(pdir_a5, "disabled")
os.makedirs(ddir, exist_ok=True)
with open(os.path.join(ddir, "d2rl-gamma.dll"), "wb") as f:
    f.write(b"MZ" + b"\x00" * 60)
LIB2.import_file(os.path.join(ROOT, "ver1.dll"), name_hint="d2rl-gamma")
LIB2.sync_scope(pdir_a5)
inst2 = {e["stem"]: e["installed"] for e in LIB2.load_index()["entries"]}
check("disabled/ 目录下的判为停用",
      inst2.get("d2rl-gamma", {}).get("disabled") == "d2rl-gamma.dll"
      and "enabled" not in inst2.get("d2rl-gamma", {}),
      str(inst2.get("d2rl-gamma")))


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
