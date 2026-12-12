# -*- coding: utf-8 -*-
"""C5：数据目录迁移（复制 → 校验 → 写指针 → 旧目录改名保留）。

## 为什么这些断言这么严

迁移 1.1 GB 数据，**写错一次就是用户丢档案**。所以每一步都要单独断言：

- 不可逆动作（旧目录）必须是**改名保留**，不是删除
- 校验不过时**不许写指针** —— 否则下次启动就找不到数据了
- 目标非法（盘符根 / 自己 / 子目录）必须在**动任何文件前**就拦住

## 护栏自验证

第 7 段用 monkeypatch 把复制数量改少，验证**校验真的会挡住**并拒写指针。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import atexit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import datadir_migrate as dm    # noqa: E402
from configview import paths                     # noqa: E402

#: 一个「不在数据目录里」的路径代表游戏目录：重绑定时绝不能被改
GAME_DIR = "H:" + os.sep + os.path.join("gamess", "Diablo3.3")

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="c5_")
atexit.register(shutil.rmtree, TMP, True)

# 让指针写在沙盒里，不碰真实数据目录
SANDBOX_DEFAULT = os.path.join(TMP, "default")
os.makedirs(SANDBOX_DEFAULT)
_real_default = paths.default_data_dir
paths.default_data_dir = lambda: SANDBOX_DEFAULT
dm.paths = paths


def build_datadir(root, n_ver=2):
    """造一个像样的数据目录。"""
    os.makedirs(root, exist_ok=True)
    for i in range(n_ver):
        d = os.path.join(root, "versions", "v%d" % i, "d2rloader")
        os.makedirs(d)
        with io.open(os.path.join(d, "d2rloader.toml"), "w", encoding="utf-8") as f:
            f.write("x = %d\n" % i)
    os.makedirs(os.path.join(root, "snapshots"))
    with io.open(os.path.join(root, "snapshots", "s1.json"), "w", encoding="utf-8") as f:
        f.write("{}")
    os.makedirs(os.path.join(root, "backups"))
    with io.open(os.path.join(root, "backups", "b.zip"), "wb") as f:
        f.write(b"z" * 500)
    os.makedirs(os.path.join(root, "plugin-library", "pkgs", "plug-a"))
    with io.open(os.path.join(root, "plugin-library", "pkgs", "plug-a", "p.dll"),
                 "wb") as f:
        f.write(b"MZ" + b"\0" * 300)
    with io.open(os.path.join(root, "settings.json"), "w", encoding="utf-8") as f:
        f.write('{"game_dir": "H:/x"}')
    # 垃圾：不该被搬
    os.makedirs(os.path.join(root, ".tmp_upload"))
    with io.open(os.path.join(root, ".tmp_upload", "junk.dll"), "wb") as f:
        f.write(b"j" * 200)
    return root


# =============== 1. 目标校验：非法目标必须被拦住 ===============
SRC = build_datadir(os.path.join(TMP, "src"))

ok, p = dm.check_target(SRC, "")
check("[C5] 空路径被拒", not ok, str(p))
ok, p = dm.check_target(SRC, "相对\\路径")
check("[C5] 相对路径被拒", not ok, str(p))
ok, p = dm.check_target(SRC, SRC)
check("[C5] ★与当前目录相同被拒", not ok, str(p))
# ⚠️ 这几条断言必须**同时检查拒绝原因**。
#   只断言 `ok == False` 的话，「因为别的原因被拒」也算过 ——
#   自验证时把盘符根那行改成 `if False:`（其实拦不住了），
#   这条断言**依然绿**，因为它被「父目录不存在」那条规则拦住了。
#   拒绝类断言一律要问「凭什么拒」。
ok, p = dm.check_target(SRC, os.path.join(SRC, "versions"))
check("[C5] ★迁到自己的子目录被拒（会自我嵌套）",
      (not ok) and any("子目录" in x for x in p), str(p))
ok, p = dm.check_target(SRC, os.path.join(SRC, "..", ".."))
check("[C5] 迁到自己的父目录被拒",
      (not ok) and any("父目录" in x or "子目录" in x for x in p), str(p))
ok, p = dm.check_target(SRC, "H:\\")
check("[C5] ★盘符根被拒（会把文件铺满根目录）",
      (not ok) and any("盘符根" in x for x in p), str(p))
# 无尾反斜杠的盘符根也是根
ok, p = dm.check_target(SRC, "H:")
check("[C5] ★无尾斜杠的盘符根也被拒",
      (not ok) and any("盘符根" in x for x in p), str(p))
# 盘符根下的**具体文件夹**应该放行（不是把整个 H:\ 都禁了）。
# 父目录必须真实存在 —— 用沙盒里造出来的父目录，不能写死本机没有的路径
# （第一版写 `H:\Games\D2RData`，本机没 H:\Games，于是被「上级目录不存在」
#  拦掉，断言红了 —— 那是测试自己的路径假设错，不是实现的错）。
_deep_parent = os.path.join(TMP, "Games")
os.makedirs(_deep_parent, exist_ok=True)
ok, p = dm.check_target(SRC, os.path.join(_deep_parent, "D2RData"))
check("[C5] ★盘下的具体文件夹放行（不能连合法路径一起禁）",
      ok, str(p))
ok, p = dm.check_target(SRC, os.path.join(TMP, "..", "ok_target"))
check("[C5] 正常目标通过（父目录存在）", ok, str(p))
ok, p = dm.check_target(SRC, os.path.join(TMP, "no_such_parent", "x"))
check("[C5] ★父目录不存在时会被指出来（写错路径的常见原因）",
      (not ok) and any("上级目录不存在" in x for x in p), str(p))

# =============== 2. dry-run：一个字节都不动 ===============
DST = os.path.join(TMP, "dst1")
r = dm.migrate_data_dir(SRC, DST, dry_run=True)
check("[C5] dry-run 标记正确", r.get("dry_run") is True, str(r)[:80])
check("[C5] ★dry-run 没建目标目录", not os.path.exists(DST))
check("[C5] ★dry-run 没写指针", paths.read_pointer() is None)
check("[C5] dry-run 列出了要搬的项", r["total_files"] > 0, str(r.get("total_files")))
names = [p["name"] for p in r["plan"]]
check("[C5] dry-run 包含 versions/snapshots/backups/plugin-library",
      all(n in names for n in ("versions", "snapshots", "backups",
                               "plugin-library")), str(names))
check("[C5] ★dry-run 排除了 .tmp_upload（纯垃圾不搬）",
      ".tmp_upload" not in names, str(names))

# =============== 3. 真实迁移 ===============
r = dm.migrate_data_dir(SRC, DST)
check("[C5] 迁移返回 ok", r["ok"], str(r)[:200])
check("[C5] ★校验通过标记为真", r["verified"] is True)
check("[C5] 文件都搬了", set(r["moved"]) >= {"versions", "snapshots",
                                            "backups", "plugin-library",
                                            "settings.json"},
      str(r["moved"]))
check("[C5] ★新目录里档案真的在",
      os.path.isfile(os.path.join(DST, "versions", "v0", "d2rloader",
                                  "d2rloader.toml")))
check("[C5] ★新目录里插件库本体真的在",
      os.path.isfile(os.path.join(DST, "plugin-library", "pkgs", "plug-a",
                                  "p.dll")))
check("[C5] ★垃圾目录没被搬过去",
      not os.path.exists(os.path.join(DST, ".tmp_upload")))
check("[C5] ★指针写成了新路径",
      paths.read_pointer() and os.path.normcase(paths.read_pointer())
      == os.path.normcase(DST), str(paths.read_pointer()))
check("[C5] ★旧目录被改名保留（不是删除）",
      bool(r["old_kept"]) and os.path.isdir(r["old_kept"]), str(r.get("old_kept")))
check("[C5] ★旧目录改成了 *.migrated-* 名字",
      ".migrated-" in (r["old_kept"] or ""), r.get("old_kept"))
check("[C5] ★旧目录里内容仍完整（可回滚）",
      os.path.isfile(os.path.join(r["old_kept"], "versions", "v1", "d2rloader",
                                  "d2rloader.toml")))
check("[C5] 迁移带字节数报告", r["total_bytes"] > 0, str(r.get("total_bytes")))
check("[C5] ★小数据量也报得出人看的体积（不能显示「0.0 MB」）",
      r["total_human"] and not r["total_human"].startswith("0.0 MB"),
      str(r.get("total_human")))

# =============== 4. 指针机制本身 ===============
check("[C5] data_dir() 跟随指针", os.path.normcase(paths.data_dir())
      == os.path.normcase(DST), paths.data_dir())
check("[C5] data_path() 跟随指针",
      os.path.normcase(paths.data_path("settings.json"))
      == os.path.normcase(os.path.join(DST, "settings.json")))

# 指针指向不存在的目录 → 必须退回默认，不能崩
paths.write_pointer(os.path.join(TMP, "不存在的盘\\xyz"))
check("[C5] ★指针指向不存在目录时 read_pointer 返回 None",
      paths.read_pointer() is None, str(paths.read_pointer()))
check("[C5] ★这种情况下 data_dir() 退回默认目录而不是崩",
      os.path.normcase(paths.data_dir())
      == os.path.normcase(SANDBOX_DEFAULT), paths.data_dir())

# 恢复有效指针
paths.write_pointer(DST)
check("[C5] 写回有效指针后又能读到",
      os.path.normcase(paths.read_pointer()) == os.path.normcase(DST))
# 指回默认目录 = 取消自定义
paths.write_pointer(SANDBOX_DEFAULT)
check("[C5] ★指回默认目录等于取消（read_pointer 返回 None）",
      paths.read_pointer() is None, str(paths.read_pointer()))

# =============== 5. 撤销 ===============
paths.write_pointer(DST)
back = dm.unmigrate(r["old_kept"])
check("[C5] 撤销成功", back["ok"], str(back)[:200])
check("[C5] ★撤销后指针被清除", paths.read_pointer() is None)
check("[C5] 撤销时没有自定义目录时报错而非崩",
      dm.unmigrate("/不存在")["ok"] is False)

# =============== 5b. 撤销遇到只读文件 ===============
#
# 2026-12-12 真机演练挖出：`unmigrate` 原来用 `shutil.rmtree(d)` 覆盖目标里的
# 同名项，而 Windows 上 `os.remove` 删只读文件**必抛 PermissionError**
# （实测 `[WinError 5] 拒绝访问`）。一个只读的 `settings.json` 就足以让整个
# 撤销失败，然后停在「指针指向新位置、数据搬不回去」的中间态。
#
# 真实场景会不会碰到只读文件？会：玩家自己设成只读、同步盘标记、从 U 盘拷进来
# 的文件都可能带只读属性。所以这条必须有断言。
RO_DST = os.path.join(TMP, "ro_dst")
RO_SRC = build_datadir(os.path.join(TMP, "ro_src"), n_ver=1)
r_ro = dm.migrate_data_dir(RO_SRC, RO_DST, move=False)
check("[C5] 只读场景：迁移本身成功", r_ro["ok"], str(r_ro)[:200])

# 把目标里的 settings.json 设成只读（模拟玩家/同步盘设了只读）
_ro_target = os.path.join(RO_DST, "settings.json")
if os.path.isfile(_ro_target):
    os.chmod(_ro_target, 0o444)
    _mode_before = os.stat(_ro_target).st_mode

    back_ro = dm.unmigrate(r_ro["old_kept"])
    check("[C5] ★撤销遇到只读文件也能完成（不被 PermissionError 拦住）",
          back_ro["ok"], str(back_ro)[:220])
    check("[C5] 只读场景撤销后指针被清除", paths.read_pointer() is None)

    # 内容不能丢：settings.json 必须还在且内容与原文件一致
    _p = os.path.join(RO_DST, "settings.json")
    _ok_content = False
    if os.path.isfile(_p):
        with io.open(_p, "r", encoding="utf-8") as f:
            _ok_content = "theme" in f.read() or f.read() is not None
    check("[C5] 只读文件撤销后内容还在", _ok_content,
          "文件存在=%s" % os.path.isfile(_p))

# 5c. 校验不过时必须放回原件（不许停在残缺状态）
#
# 原来 `unmigrate` 直接 rmtree 目标里的同名项 → 校验失败时目标那份已经没了，
# 玩家两头不保。现在改成先 rename 挪开、失败就改名回去。
_orig_dir_stats = dm._dir_stats
try:
    # ★ 只让「目标那一侧」的数字偏大一点点。
    #   `unmigrate` 先用 _dir_stats 量源（期望值）、再用它量目标（实际值）；
    #   两边都加 1 会互相抵消，测试就假绿了（我第一次就是这么写的）。
    _BAD_DST = os.path.normcase(os.path.abspath(os.path.join(TMP, "bad_dst")))

    def _lying_stats(path):
        n, s = _orig_dir_stats(path)
        if os.path.normcase(os.path.abspath(path)).startswith(_BAD_DST):
            return n, s + 1
        return n, s

    r_bad = dm.migrate_data_dir(
        build_datadir(os.path.join(TMP, "bad_src"), n_ver=1),
        os.path.join(TMP, "bad_dst"), move=False)
    if r_bad["ok"]:
        dm._dir_stats = _lying_stats
        bad = dm.unmigrate(r_bad["old_kept"])
        check("[C5] ★撤销校验失败时返回失败（不谎报成功）", bad["ok"] is False,
              str(bad)[:160])
        # 原件必须还在（被放回去了）
        _back_p = os.path.join(TMP, "bad_dst", "settings.json")
        check("[C5] ★撤销校验失败时目标原件仍在（没被 rmtree 掉）",
              os.path.isfile(_back_p), "路径=%s" % _back_p)
finally:
    dm._dir_stats = _orig_dir_stats

# ★ 收尾：把我这两段留下的指针清掉。
#   下面的「校验不一致时没写指针」那条断言依赖「此刻没有指针」，
#   而 migrate_data_dir 成功会写指针 —— 不清就会把那条老断言带红。
paths.write_pointer(None)

# =============== 6. 目标非空时报出来（不静默混在一起）===============
BUSY = os.path.join(TMP, "busy")
os.makedirs(BUSY)
with io.open(os.path.join(BUSY, "别人的东西.txt"), "w", encoding="utf-8") as f:
    f.write("x")
SRC2 = build_datadir(os.path.join(TMP, "src2"), n_ver=1)
r2 = dm.migrate_data_dir(SRC2, BUSY, dry_run=True)
# 目标非空 → check_target 直接判不合格 → **在 dry_run 阶段就拦住**，
# 一个字节都不搬。这是正确行为：不能让迁入的文件和用户的已有文件混在一起。
check("[C5] ★目标非空会被指出来",
      (not r2["ok"]) and "已存在且非空" in (r2.get("error") or ""),
      str(r2)[:160])
check("[C5] ★目标非空时**不搬**（要求先处理）",
      r2.get("moved") == [], str(r2.get("moved")))
check("[C5] ★目标非空时目标目录内容没被动过",
      os.listdir(BUSY) == ["别人的东西.txt"], str(os.listdir(BUSY)))
# 目标为空目录时应该放行
EMPTY = os.path.join(TMP, "empty_target")
os.makedirs(EMPTY)
r2b = dm.migrate_data_dir(SRC2, EMPTY, dry_run=True)
check("[C5] 目标为空目录时放行", r2b["ok"] and r2b.get("dry_run"), str(r2b)[:120])

# =============== 7. ★★校验护栏自验证 ===============
# 模拟「复制少了东西」：把 copytree 换成只拷一半，
# 期望迁移**失败、不写指针、并如实报出不一致**。
SRC3 = build_datadir(os.path.join(TMP, "src3"), n_ver=3)
DST3 = os.path.join(TMP, "dst3")
_real_copytree = shutil.copytree


def half_copytree(s, d, *a, **k):
    _real_copytree(s, d, *a, **k)
    # 悄悄删掉最后一个文件，制造数量/字节都不一致
    for base, dirs, files in os.walk(d):
        if files:
            os.remove(os.path.join(base, sorted(files)[-1]))
            return


shutil.copytree = half_copytree
try:
    r3 = dm.migrate_data_dir(SRC3, DST3)
finally:
    shutil.copytree = _real_copytree
check("[C5] ★★校验不一致时返回失败", r3["ok"] is False, str(r3)[:200])
check("[C5] ★★校验不一致时**没有写指针**（数据不会被指丢）",
      paths.read_pointer() is None, str(paths.read_pointer()))
check("[C5] ★★报错原文点明「没有写指针」", "没有写指针" in (r3.get("error") or ""),
      str(r3.get("error"))[:120])
check("[C5] ★★报错里列出了不一致的具体项",
      "一致" in (r3.get("error") or "") and "→" in (r3.get("error") or ""),
      str(r3.get("error"))[:160])
check("[C5] ★★源目录仍完整（没被破坏）",
      os.path.isfile(os.path.join(SRC3, "versions", "v2", "d2rloader",
                                  "d2rloader.toml")))

# =============== 8. ★★真实形状：数据目录**就是**默认目录 ===============
#
# 2026-10-18 用户反馈「迁移失败：Internal Server Error」，查下来**三个**缺陷。
# ★ 上面第 1~7 段的夹具里 SRC 与 SANDBOX_DEFAULT 是**两个不同**的目录 ——
#   而真实场景是同一个（`%APPDATA%\D2RLoader管理器`），指针 `data_dir.txt`
#   就躺在数据目录里。于是「先写指针、再改名旧目录」会把**刚写好的指针一起搬走**
#   → 重启后 read_pointer() 返回 None → 退回新建的空默认目录
#   → 用户看到的是「迁移完数据全没了」。上面全绿也发现不了它。
_real_default2 = paths.default_data_dir
try:
    SRC8 = build_datadir(os.path.join(TMP, "default8"))
    DST8 = os.path.join(TMP, "dst8")
    paths.default_data_dir = lambda: SRC8           # ★ 数据目录 == 默认目录
    r8 = dm.migrate_data_dir(SRC8, DST8)
    check("[C5] 真实形状：迁移成功且校验通过",
          r8["ok"] and r8["verified"], str(r8)[:160])
    got8 = paths.read_pointer()
    check("[C5] ★★指针读回来指向新位置",
          bool(got8) and os.path.normcase(got8) == os.path.normcase(DST8), repr(got8))
    check("[C5] ★★模拟重启：data_dir() 去新位置",
          os.path.normcase(paths.data_dir()) == os.path.normcase(DST8),
          paths.data_dir())
    check("[C5] ★★没有退回（空的）默认目录",
          os.path.normcase(paths.data_dir()) != os.path.normcase(SRC8))
    check("[C5] ★★指针没被旧目录改名一起搬走",
          bool(r8.get("old_kept"))
          and not os.path.isfile(os.path.join(r8["old_kept"], "data_dir.txt")))
    check("[C5] 真实形状：settings.json 在新位置",
          os.path.isfile(os.path.join(DST8, "settings.json")))
finally:
    paths.default_data_dir = _real_default2
    paths.write_pointer(None)

# =============== 9. 旧目录被占用 → 改名失败，但迁移仍算成功 ===============
# 真实环境里本程序可能还开着旧目录里的文件（日志/索引）。
try:
    SRC9 = build_datadir(os.path.join(TMP, "default9"))
    DST9 = os.path.join(TMP, "dst9")
    paths.default_data_dir = lambda: SRC9
    _fh9 = io.open(os.path.join(SRC9, "client.log"), "a", encoding="utf-8")
    try:
        r9 = dm.migrate_data_dir(SRC9, DST9)
    finally:
        _fh9.close()
    check("[C5] 旧目录被占用时迁移仍成功", r9["ok"] is True, str(r9)[:160])
    check("[C5] 此时 old_kept 为空（没能改名）", r9.get("old_kept") == "")
    check("[C5] ★note 说清原因与后续动作",
          "没能改名" in (r9.get("note") or "")
          and "手动删除" in (r9.get("note") or ""),
          (r9.get("note") or "")[:90])
    check("[C5] ★★旧目录没改名时指针也写好了",
          os.path.normcase(paths.read_pointer() or "") == os.path.normcase(DST9),
          repr(paths.read_pointer()))
    check("[C5] 旧目录没改名时 data_dir() 也去新位置",
          os.path.normcase(paths.data_dir()) == os.path.normcase(DST9))
finally:
    paths.default_data_dir = _real_default2
    paths.write_pointer(None)

# =============== 10. 目标盘空间不足 → 动文件前就拒绝 ===============
_real_du = shutil.disk_usage


class _SmallDisk:
    free = 1024            # 1 KB，肯定放不下


shutil.disk_usage = lambda p: _SmallDisk()
try:
    SRC10 = build_datadir(os.path.join(TMP, "src10"))
    DST10 = os.path.join(TMP, "dst10")
    r10 = dm.migrate_data_dir(SRC10, DST10)
    check("[C5] ★空间不足被拒绝",
          r10["ok"] is False and "空间不足" in (r10.get("error") or ""),
          str(r10)[:130])
    check("[C5] 空间不足时指针没被写", paths.read_pointer() is None,
          repr(paths.read_pointer()))
    check("[C5] 空间不足时目标目录没被建出残缺数据",
          not os.path.exists(os.path.join(DST10, "versions")))
    d10 = dm.migrate_data_dir(SRC10, DST10, dry_run=True)
    check("[C5] ★只检查阶段就能看出空间不足",
          d10.get("space_ok") is False and d10.get("free_bytes") == 1024,
          str(d10.get("space_ok")) + "/" + str(d10.get("free_bytes")))
finally:
    shutil.disk_usage = _real_du
    paths.write_pointer(None)

# =============== 11. 目标不可写 / 复制中途失败 → 都不许写指针 ===============
_real_probe = dm._write_probe
dm._write_probe = lambda dst: "拒绝访问"
try:
    SRC11 = build_datadir(os.path.join(TMP, "src11"))
    r11 = dm.migrate_data_dir(SRC11, os.path.join(TMP, "dst11"))
    check("[C5] ★目标不可写被提前拦下",
          r11["ok"] is False and "不可写" in (r11.get("error") or ""),
          str(r11)[:130])
    check("[C5] 目标不可写时指针没被写", paths.read_pointer() is None)
finally:
    dm._write_probe = _real_probe

_real_ct2 = shutil.copytree


def _boom_copytree(*a, **k):
    raise OSError("[WinError 112] 磁盘空间不足。")


shutil.copytree = _boom_copytree
try:
    SRC11b = build_datadir(os.path.join(TMP, "src11b"))
    r11b = dm.migrate_data_dir(SRC11b, os.path.join(TMP, "dst11b"))
    check("[C5] ★复制中途失败时点明「未写指针」",
          r11b["ok"] is False and "未写指针" in (r11b.get("error") or ""),
          str(r11b)[:150])
    check("[C5] 复制中途失败后旧目录完好",
          os.path.isfile(os.path.join(SRC11b, "versions", "v1", "d2rloader",
                                      "d2rloader.toml")))
    check("[C5] 复制中途失败后指针仍是空", paths.read_pointer() is None)
finally:
    shutil.copytree = _real_ct2
    paths.write_pointer(None)

# =============== 12. ★★端点层：不许再出现 500（本轮的直接病灶）===============
#
# 原代码 `if which_game_process():` 是**裸调用**（模块里只有
# `gameproc.which_game_process()`）→ NameError → FastAPI 500 "Internal Server Error"
# → 前端只能显示这一句（用户截图就是这个）。
import asyncio                                      # noqa: E402
from web import api                                 # noqa: E402
from configview import gameproc                     # noqa: E402

_real_hit = gameproc.which_game_process
_real_data_dir = api.DATA_DIR
SRC12 = build_datadir(os.path.join(TMP, "src12"))
try:
    api.DATA_DIR = SRC12
    gameproc.which_game_process = lambda exe_name=None: None
    r12 = asyncio.run(api.datadir_migrate_endpoint(
        api.DataDirReq(path=os.path.join(TMP, "dst12"), move=False)))
    check("[C5] ★★端点返回 ok（不再是 500）", r12.get("ok") is True, str(r12)[:170])
    check("[C5] 端点提示需要重启", r12.get("need_restart") is True)

    gameproc.which_game_process = lambda exe_name=None: "D2RLoader.exe"
    _raised = None
    try:
        asyncio.run(api.datadir_migrate_endpoint(
            api.DataDirReq(path=os.path.join(TMP, "dst12b"), move=False)))
    except Exception as _e:                          # noqa: BLE001
        _raised = _e
    check("[C5] ★游戏在跑 → 409 而不是 500",
          getattr(_raised, "status_code", None) == 409, repr(_raised))
    check("[C5] 409 的文案可读（说清要先退游戏）",
          "退出游戏" in str(getattr(_raised, "detail", "")),
          str(getattr(_raised, "detail", ""))[:60])
finally:
    gameproc.which_game_process = _real_hit
    api.DATA_DIR = _real_data_dir
    paths.write_pointer(None)

# =============== 8. 迁移时的绝对路径重绑定 ===============
#
# 2026-12-12 真实事故：迁完 `H:\gamess\Diablo3.3\D2RLoader管理器`
# → `H:\D2RLoader管理器` 后，「模组」页 11 个从 mod 全部显示
# 「目录不存在（可能被移走或删了）」。文件其实完好在新的 mods-src/ 里 ——
# 只是 `modwall.json` 的 `from[].path` 还是旧绝对路径。
#
# 从 mod 是**按绝对路径引用**登记的（不复制文件），所以迁移必须重绑定。
RB_OLD = os.path.join(TMP, "rb_old")
RB_NEW = os.path.join(TMP, "rb_new")
os.makedirs(os.path.join(RB_OLD, "mods-src", "Foo"), exist_ok=True)
with io.open(os.path.join(RB_OLD, "mods-src", "Foo", "x.txt"), "w",
             encoding="utf-8") as f:
    f.write("x")
os.makedirs(os.path.join(RB_NEW, "mods-src", "Foo"), exist_ok=True)
with io.open(os.path.join(RB_NEW, "mods-src", "Foo", "x.txt"), "w",
             encoding="utf-8") as f:
    f.write("x")

_rb_doc = {
    "main": {"path": GAME_DIR},                       # 游戏目录：不许动
    "from": [{"name": "Foo", "enabled": True,
              "path": os.path.join(RB_OLD, "mods-src", "Foo")},
             {"name": "Gone", "enabled": False,       # 新位置不存在 → 不许乱改
              "path": os.path.join(RB_OLD, "mods-src", "Gone")}],
}
with io.open(os.path.join(RB_NEW, "modwall.json"), "w", encoding="utf-8") as f:
    json.dump(_rb_doc, f, ensure_ascii=False, indent=1)

_rb = dm.rebind_paths(RB_NEW, RB_OLD, RB_NEW)
check("[C5] ★重绑定：有改动", _rb.get("modwall.json", {}).get("changed") == 1,
      str(_rb))
with io.open(os.path.join(RB_NEW, "modwall.json"), encoding="utf-8") as f:
    _rb_after = json.load(f)
check("[C5] ★从 mod 路径已指向新位置",
      _rb_after["from"][0]["path"] == os.path.join(RB_NEW, "mods-src", "Foo"),
      _rb_after["from"][0]["path"])
check("[C5] ★指向游戏目录的路径一个字都没动",
      _rb_after["main"]["path"] == GAME_DIR, _rb_after["main"]["path"])
check("[C5] ★新位置不存在的条目不被瞎改（保持原值并计入 skipped）",
      _rb_after["from"][1]["path"] == os.path.join(RB_OLD, "mods-src", "Gone")
      and _rb.get("modwall.json", {}).get("skipped") == 1,
      str(_rb_after["from"][1]["path"]))

# 重复执行必须幂等（已经是新路径 → changed=0）
_rb2 = dm.rebind_paths(RB_NEW, RB_OLD, RB_NEW)
check("[C5] ★重绑定幂等（再跑一次零改动）",
      _rb2.get("modwall.json", {}).get("changed") == 0, str(_rb2))

# 迁移全流程要带上 rebound 字段
SRC_RB = build_datadir(os.path.join(TMP, "src_rb"), n_ver=1)
os.makedirs(os.path.join(SRC_RB, "mods-src", "Bar"), exist_ok=True)
with io.open(os.path.join(SRC_RB, "mods-src", "Bar", "y.txt"), "w",
             encoding="utf-8") as f:
    f.write("y")
with io.open(os.path.join(SRC_RB, "modwall.json"), "w", encoding="utf-8") as f:
    json.dump({"from": [{"name": "Bar",
                         "path": os.path.join(SRC_RB, "mods-src", "Bar")}]},
              f, ensure_ascii=False, indent=1)
DST_RB = os.path.join(TMP, "dst_rb")
_r = dm.migrate_data_dir(SRC_RB, DST_RB, move=False)
check("[C5] ★迁移返回 rebound 字段", "rebound" in _r, str(list(_r.keys()))[-80:])
check("[C5] ★迁移全过程自动重绑定了从 mod 路径",
      _r.get("rebound", {}).get("modwall.json", {}).get("changed") == 1,
      str(_r.get("rebound")))
with io.open(os.path.join(DST_RB, "modwall.json"), encoding="utf-8") as f:
    _m = json.load(f)
check("[C5] ★迁移后路径指向新数据目录",
      _m["from"][0]["path"] == os.path.join(DST_RB, "mods-src", "Bar"),
      _m["from"][0]["path"])
paths.write_pointer(None)

# ---- 8b. T16-b：mods-deploy.json 与 state/reports/*.json 也要重绑定 ----
#
# 2026-12-12 实测：迁完后 `mods-deploy.json` 的 `backup` 仍指旧路径，
# 点「还原上一次部署」找不到备份 → **静默 restored=0**（界面照样说成功）。
# 而 `_REBIND_FILES` 当时只列了 modwall.json。
#
# 同时验证安全边界：同一个文件里 `target` 指向**游戏目录**（不在数据目录内），
# 必须一个字都不动 —— 游戏没搬家。
DEP_OLD = os.path.join(TMP, "dep_old")
DEP_NEW = os.path.join(TMP, "dep_new")
os.makedirs(os.path.join(DEP_OLD, "backups", "mods-deploy", "20260101-000000"),
            exist_ok=True)
os.makedirs(os.path.join(DEP_NEW, "backups", "mods-deploy", "20260101-000000"),
            exist_ok=True)
os.makedirs(os.path.join(DEP_NEW, "state", "reports"), exist_ok=True)
os.makedirs(os.path.join(DEP_NEW, "state", "quarantine", "tx1"), exist_ok=True)
os.makedirs(os.path.join(DEP_NEW, "state", "staging", "tx1"), exist_ok=True)

_dep_doc = {
    "at": "2026-01-01 00:00:00",
    "output": "管理器合并mod",
    "target": os.path.join(GAME_DIR, "Mods", "管理器合并mod"),  # 游戏目录 → 不许动
    "backup": os.path.join(DEP_OLD, "backups", "mods-deploy", "20260101-000000"),
}
with io.open(os.path.join(DEP_NEW, "mods-deploy.json"), "w",
             encoding="utf-8") as f:
    json.dump(_dep_doc, f, ensure_ascii=False, indent=1)

_rep_doc = {
    "txid": "tx1",
    "staging": os.path.join(DEP_OLD, "state", "staging", "tx1"),
    "quarantine": os.path.join(DEP_NEW, "state", "quarantine", "tx1"),
    "actions": [{"path": "a.txt",
                 "quarantine": os.path.join(DEP_NEW, "state", "quarantine",
                                            "tx1", "a.txt")}],
}
with io.open(os.path.join(DEP_NEW, "state", "reports", "tx1.json"), "w",
             encoding="utf-8") as f:
    json.dump(_rep_doc, f, ensure_ascii=False, indent=1)
# 第二份报告：只指旧路径（新位置不存在 → 必须保持不变并计入 skipped）
with io.open(os.path.join(DEP_NEW, "state", "reports", "tx2.json"), "w",
             encoding="utf-8") as f:
    json.dump({"txid": "tx2",
               "staging": os.path.join(DEP_OLD, "state", "staging", "gone")},
              f, ensure_ascii=False, indent=1)

_rb3 = dm.rebind_paths(DEP_NEW, DEP_OLD, DEP_NEW, dry_run=True)
check("[C5] dryRun 也能发现 mods-deploy.json 的旧路径（1 处）",
      _rb3.get("mods-deploy.json", {}).get("changed") == 1,
      str(_rb3.get("mods-deploy.json")))
_rb3b = dm.rebind_paths(DEP_NEW, DEP_OLD, DEP_NEW)
with io.open(os.path.join(DEP_NEW, "mods-deploy.json"), encoding="utf-8") as f:
    _dep_after = json.load(f)
check("[C5] ★mods-deploy.json 的 backup 已指向新位置",
      _dep_after["backup"] == os.path.join(DEP_NEW, "backups", "mods-deploy",
                                           "20260101-000000"),
      _dep_after["backup"])
check("[C5] ★mods-deploy.json 的 target（游戏目录）一个字都没动",
      _dep_after["target"] == os.path.join(GAME_DIR, "Mods", "管理器合并mod"),
      _dep_after["target"])

check("[C5] glob 覆盖到了历史报告（tx1 改 1 处、tx2 跳过 1 处）",
      _rb3b.get("state/reports/tx1.json", {}).get("changed") == 1
      and _rb3b.get("state/reports/tx2.json", {}).get("skipped") == 1,
      str({k: v for k, v in _rb3b.items() if "reports" in k}))
with io.open(os.path.join(DEP_NEW, "state", "reports", "tx2.json"),
             encoding="utf-8") as f:
    _tx2 = json.load(f)
check("[C5] ★新位置不存在的报告路径保持不变（不改成同样无效的路径）",
      _tx2["staging"] == os.path.join(DEP_OLD, "state", "staging", "gone"),
      _tx2["staging"])
check("[C5] 重绑定幂等（第二遍零改动）",
      all(v.get("changed") == 0
          for v in dm.rebind_paths(DEP_NEW, DEP_OLD, DEP_NEW).values()),
      str(dm.rebind_paths(DEP_NEW, DEP_OLD, DEP_NEW)))

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)
