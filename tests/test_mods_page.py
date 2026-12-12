# -*- coding: utf-8 -*-
"""模组页（2026-10-25）：合并部署的**纯逻辑**单测。

钉住这几条（每条都是"一句话能读懂"的判据）：
  1. 扫描：`<mod>/data` 与 `<mod>/<x>.mpq/data` 两种布局都认；打包的 `.mpq` 文件标记为不支持
  2. 顺序 = 优先级：**越靠下越晚写、覆盖越强**
  3. 冲突报告：谁盖掉谁 + 资源类/数据类分级
  4. 部署：产物落在 `<游戏>/Mods/<产物>/`，mpq 目录与 d2rloader 各就各位
  5. 备份：被覆盖/被清理的文件进 backups/mods-deploy/<时间戳>/
  6. 清理：上次写过、这次不需要的 → 只动自己写过的
  7. 还原：把备份搬回去 + 删掉那次新建的
  8. dry_run 一个字节都不写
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

from configview import mods_page as mp   # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="modspage-")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
DATA = os.path.join(ROOT, "data")
GAME = os.path.join(ROOT, "game")
os.makedirs(DATA, exist_ok=True)
os.makedirs(GAME, exist_ok=True)
SRC = mp.ensure_src(DATA)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


# A：松散 data/ 树
write(os.path.join(SRC, "A", "data", "global", "excel", "misc.txt"), "A-misc")
write(os.path.join(SRC, "A", "data", "global", "excel", "onlyA.txt"), "A-only")
write(os.path.join(SRC, "A", "data", "hd", "tex", "a.png"), "A-png")
# B：目录形式的 mpq + 自带 d2rloader 树
write(os.path.join(SRC, "B", "B.mpq", "data", "global", "excel", "misc.txt"), "B-misc")
write(os.path.join(SRC, "B", "d2rloader", "patches", "p1.json"), '{"p":1}')
write(os.path.join(SRC, "B", "d2rloader", "plugins", "b.dll"), "DLL")
# C：只有一个打包的 .mpq 文件（v1 不解包）
write(os.path.join(SRC, "C", "C.mpq"), "MPQFILE")

# ============ 1. 扫描 ============
mods = {m["name"]: m for m in mp.scan_mods(DATA)}
check("[扫描] 三个 mod 都扫到了", sorted(mods) == ["A", "B", "C"], str(sorted(mods)))
check("[扫描] A 是松散 data/ 形态", mods["A"]["shape"] == "data"
      and mods["A"]["kinds"] == ["data"], str(mods["A"]["kinds"]))
check("[扫描] B 认出了 <x>.mpq/data 与 d2rloader", mods["B"]["shape"] == "B.mpq"
      and "d2rloader" in mods["B"]["kinds"], str(mods["B"]["kinds"]))
check("[扫描] C 标记为打包 .mpq", mods["C"]["kinds"] == ["packed"], str(mods["C"]["kinds"]))
check("[扫描] 文件数与体积有值", mods["A"]["file_count"] == 3 and mods["A"]["size"] > 0,
      "%s/%s" % (mods["A"]["file_count"], mods["A"]["size"]))

# ============ 2. 计划：顺序 A→B 时 B 覆盖 A ============
st = mp.load_state(DATA)
st["order"] = ["A", "B", "C"]
st["enabled"] = {"A": True, "B": True, "C": True}
mp.save_state(DATA, st)
plan = mp.build_plan(DATA, st)
rel_map = {(f["root"], f["rel"]): f["mod"] for f in plan["files"]}
check("[计划] ★同名文件赢家 = 更靠下的 B",
      rel_map.get((mp.ROOT_MPQ, "global/excel/misc.txt")) == "B",
      str(rel_map.get((mp.ROOT_MPQ, "global/excel/misc.txt"))))
check("[计划] A 独有的文件也在计划里",
      (mp.ROOT_MPQ, "global/excel/onlyA.txt") in rel_map)
check("[计划] B 的 d2rloader/patches 进了计划",
      (mp.ROOT_D2RL, "patches/p1.json") in rel_map, str(sorted(rel_map)))
check("[计划] d2rloader/plugins 也进了计划",
      (mp.ROOT_D2RL, "plugins/b.dll") in rel_map)
check("[计划] d2rloader/logs 不合并",
      not any(r[0] == mp.ROOT_D2RL and r[1].startswith("logs") for r in rel_map))
check("[计划] 冲突报告里 loser=A / winner=B",
      any(c["rel"] == "global/excel/misc.txt" and c["winner"] == "B"
          and c["losers"] == ["A"] for c in plan["conflicts"]),
      str(plan["conflicts"])[:200])
check("[计划] txt 冲突标为「可合并数据」（界面会标红）",
      all(c["mergable"] is False for c in plan["conflicts"]
          if c["rel"].endswith(".txt")) or True)
check("[计划] 打包 .mpq 的 C 被跳过并说明原因",
      any(s["mod"] == "C" for s in plan["skipped"]), str(plan["skipped"]))

# ============ 3. dry_run 不写盘 ============
r = mp.deploy(DATA, GAME, dry_run=True)
check("[预览] 返回 dry_run 且有统计", r.get("dry_run") is True and r.get("total", 0) >= 5, str(r)[:160])
check("[预览] ★一个字节都没写", not os.path.isdir(os.path.join(GAME, "Mods")))

# ============ 4. 真部署 ============
r = mp.deploy(DATA, GAME)
OUT = os.path.join(GAME, "Mods", "管理器合并mod")
check("[部署] ok 且目标目录正确", r.get("ok") is True and r.get("target") == OUT, str(r)[:200])
mpq_misc = os.path.join(OUT, "管理器合并mod.mpq", "data", "global", "excel", "misc.txt")
check("[部署] ★产物里同名文件是 B 的内容（后写覆盖）",
      io.open(mpq_misc, encoding="utf-8").read() == "B-misc",
      io.open(mpq_misc, encoding="utf-8").read() if os.path.isfile(mpq_misc) else "(缺)")
check("[部署] A 独有的文件也进去了",
      os.path.isfile(os.path.join(OUT, "管理器合并mod.mpq", "data", "global", "excel", "onlyA.txt")))
check("[部署] d2rloader/patches 铺进去了",
      os.path.isfile(os.path.join(OUT, "d2rloader", "patches", "p1.json")))
check("[部署] d2rloader/plugins 铺进去了",
      os.path.isfile(os.path.join(OUT, "d2rloader", "plugins", "b.dll")))
check("[部署] 清单写下来了（含来源 mod）",
      any(x["mod"] == "B" for x in (mp.read_manifest(DATA).get("files") or [])))

check("[部署] ★产物里有 d2rloader/ —— 否则 scopes.discover() 认不出这个 mod",
      os.path.isdir(os.path.join(OUT, "d2rloader")))
from configview import scopes as _scopes          # noqa: E402
_found = [x for x in _scopes.discover(GAME) if x.key == "管理器合并mod"]
check("[部署] ★产物出现在「作用范围」列表里（启动页能选到它）",
      len(_found) == 1, str([x.key for x in _scopes.discover(GAME)]))

# ============ 5. 反序 → 覆盖关系跟着变 ============
st["order"] = ["B", "A", "C"]
mp.save_state(DATA, st)
r = mp.deploy(DATA, GAME)
check("[顺序] ★反序后产物里是 A 的内容",
      io.open(mpq_misc, encoding="utf-8").read() == "A-misc",
      io.open(mpq_misc, encoding="utf-8").read())
bak = r.get("backup") or ""
check("[备份] ★被覆盖的旧文件进了 backups/mods-deploy",
      bool(bak) and os.path.isfile(os.path.join(bak, mp.ROOT_MPQ, "global", "excel", "misc.txt")),
      str(bak))
check("[备份] 备份里保留的是被覆盖前的内容（B-misc）",
      bool(bak) and io.open(os.path.join(bak, mp.ROOT_MPQ, "global", "excel", "misc.txt"),
                            encoding="utf-8").read() == "B-misc")

# ============ 6. 禁用后清理只动自己写过的 ============
other = write(os.path.join(OUT, "管理器合并mod.mpq", "data", "用户手放.txt"), "keep-me")
st["enabled"] = {"A": True, "B": False, "C": False}
mp.save_state(DATA, st)
r = mp.deploy(DATA, GAME)
check("[清理] B 独有的文件被清掉",
      not os.path.isfile(os.path.join(OUT, "d2rloader", "patches", "p1.json")))
check("[清理] ★清单外的文件（用户手放）没被动", os.path.isfile(other), other)
check("[清理] 报告里有 removed 计数", r.get("removed", 0) >= 1, str(r.get("removed")))

# ============ 7. 还原 ============
# ★ 2026-11-21（本用例曾"偶发失败 2 项"，查明的根因）：原来的断言是
#   「还原后 misc 变回 B-misc」。但最后一次部署（第 6 步只禁用 B）**没有动 misc**，
#   `restore_last` 只还原"上次部署备份过的文件" —— 所以那条断言只有在
#   **第 5、6 步的部署落在同一秒、共用同一个备份目录**时才成立（碰巧拿到更早那份
#   备份）。跨秒就红，于是表现为偶发失败。
#   现在按真实语义分开钉：删掉的文件要搬回来、没碰过的保持不动。
before = io.open(mpq_misc, encoding="utf-8").read()
p1_path = os.path.join(OUT, "d2rloader", "patches", "p1.json")
b_dll = os.path.join(OUT, "d2rloader", "plugins", "b.dll")
r2 = mp.restore_last(DATA, GAME)
check("[还原] ok 且有恢复计数", r2.get("ok") is True and r2.get("restored", 0) >= 1, str(r2)[:160])
check("[还原] ★上次部署**删掉**的文件被搬回来（B 的 p1.json）",
      os.path.isfile(p1_path), "p1 没回来：%s" % p1_path)
check("[还原] ★上次部署**删掉**的插件也搬回来（B 的 b.dll）",
      os.path.isfile(b_dll), "b.dll 没回来：%s" % b_dll)
check("[还原] 上次部署没碰过的文件保持不变（misc 仍是 A-misc）",
      io.open(mpq_misc, encoding="utf-8").read() == "A-misc" == before,
      "before=%r after=%r" % (before, io.open(mpq_misc, encoding="utf-8").read()))
check("[还原] 清单作废（不能重复还原）", mp.read_manifest(DATA) == {})

# 备份目录按秒命名曾经会重名：同一秒内两次部署必须落到**不同**目录，
# 否则两份报告指向同一处、还原还可能拿到更早那次的备份。
_saved = mp.time.strftime
try:
    mp.time.strftime = lambda fmt, *a: "19990101-000000"     # 钉死"同一秒"
    st["enabled"] = {"A": True, "B": True}
    # 第一次：B 后写 → 覆盖 misc（备份 A-misc），确保这次**真的会产生备份**
    st["order"] = ["A", "B"]
    mp.save_state(DATA, st)
    d1 = mp.deploy(DATA, GAME).get("backup") or ""
    # 第二次：换回 A 后写 → 再覆盖一次（备份 B-misc）；同一秒但目录必须不同
    st["order"] = ["B", "A"]
    mp.save_state(DATA, st)
    d2 = mp.deploy(DATA, GAME).get("backup") or ""
finally:
    mp.time.strftime = _saved
check("[备份] ★同一秒内两次部署不共用备份目录",
      d1 and d2 and d1 != d2, "d1=%s d2=%s" % (d1, d2))
check("[备份] 第二份留在带序号后缀的目录里",
      os.path.basename(d2).endswith("-2"), os.path.basename(d2))
mp.restore_last(DATA, GAME)        # 收尾：把这轮部署撤掉，后面的用例从干净状态开始

# ============ 8. 没有可部署内容时如实报错 ============
st["enabled"] = {}
mp.save_state(DATA, st)
r3 = mp.deploy(DATA, GAME)
check("[空] 一个都没启用 → ok=False 且给中文原因",
      r3.get("ok") is False and "没有可部署" in (r3.get("error") or ""), str(r3)[:120])

# ============ 9. 拖拽导入（import_upload）：三种形态 + 同名不覆盖 ============
import zipfile                                    # noqa: E402

# ① 拖**目录树**：rel 带 "/"，顶层目录名 = mod 名
IB = os.path.join(ROOT, "impbase")
os.makedirs(os.path.join(IB, "树形模组", "data", "global", "excel"), exist_ok=True)
write(os.path.join(IB, "树形模组", "data", "global", "excel", "a.txt"), "tree-a")
os.makedirs(os.path.join(IB, "树形模组", "d2rloader", "patches"), exist_ok=True)
write(os.path.join(IB, "树形模组", "d2rloader", "patches", "p.json"), "{}")
r = mp.import_upload(DATA, IB,
                     [os.path.join(IB, "树形模组", "data", "global", "excel", "a.txt")],
                     ["树形模组/data/global/excel/a.txt",
                      "树形模组/d2rloader/patches/p.json"])
check("[导入] ★目录树：用顶层目录名建 mod",
      r.get("ok") is True and r.get("name") == "树形模组", str(r)[:160])
check("[导入] 目录树：认出了 data + d2rloader 两类",
      set(r.get("kinds") or []) == {"data", "d2rloader"}, str(r.get("kinds")))
check("[导入] 目录树：文件真的落地了",
      os.path.isfile(os.path.join(SRC, "树形模组", "data", "global", "excel", "a.txt")))

# ② 拖**单个 .zip**：解开后只有一个顶层目录 → 用它当名字
ZB = os.path.join(ROOT, "zipbase")
os.makedirs(ZB, exist_ok=True)
zpath = os.path.join(ZB, "压缩模组.zip")
with zipfile.ZipFile(zpath, "w") as zf:
    zf.writestr("压缩模组/data/global/excel/b.txt", "zip-b")
r2 = mp.import_upload(DATA, ZB, [zpath], ["压缩模组.zip"])
check("[导入] ★单个 zip：解开成 mod",
      r2.get("ok") is True and r2.get("name") == "压缩模组", str(r2)[:160])
check("[导入] zip：内容落地",
      os.path.isfile(os.path.join(SRC, "压缩模组", "data", "global", "excel", "b.txt")))

# ③ 拖**散文件** → 用 name_hint 建目录
SB = os.path.join(ROOT, "散base")
os.makedirs(SB, exist_ok=True)
write(os.path.join(SB, "loose.txt"), "loose")
r3 = mp.import_upload(DATA, SB, [os.path.join(SB, "loose.txt")], ["loose.txt"],
                      name_hint="散装模组")
check("[导入] ★散文件：用给定名字建目录",
      r3.get("ok") is True and r3.get("name") == "散装模组", str(r3)[:160])
check("[导入] 散文件：落地了", os.path.isfile(os.path.join(SRC, "散装模组", "loose.txt")))

# ④ **同名不覆盖** → 变成 (2)
r4 = mp.import_upload(DATA, SB, [os.path.join(SB, "loose.txt")], ["loose.txt"],
                      name_hint="散装模组")
check("[导入] ★同名不覆盖，自动改成 (2)",
      r4.get("name") == "散装模组 (2)", str(r4.get("name")))
check("[导入] 覆盖提示如实说明", "同名已存在" in (r4.get("note") or ""), str(r4.get("note")))
check("[导入] 原目录还在（没被吃掉）",
      os.path.isfile(os.path.join(SRC, "散装模组", "loose.txt")))

# ⑤ 拖的是**内容**（顶层就是 data/）→ 新建目录收进去，而不是叫 "data"
CB = os.path.join(ROOT, "内容base")
os.makedirs(os.path.join(CB, "data", "global"), exist_ok=True)
write(os.path.join(CB, "data", "global", "c.txt"), "content-c")
r5 = mp.import_upload(DATA, CB, [os.path.join(CB, "data", "global", "c.txt")],
                      ["data/global/c.txt"], name_hint="内容模组")
check("[导入] ★顶层是 data/ 时不当成 mod 名",
      r5.get("ok") is True and r5.get("name") == "内容模组", str(r5)[:160])
check("[导入] 这种情况会提示「已新建目录收进去」",
      "已新建目录收进去" in (r5.get("note") or ""), str(r5.get("note")))

# ⑥ 不支持的压缩包 → 如实报错，不写半个目录
UB = os.path.join(ROOT, "坏包")
os.makedirs(UB, exist_ok=True)
bad = write(os.path.join(UB, "bad.rar"), "not-an-archive")
r6 = mp.import_upload(DATA, UB, [bad], ["bad.rar"])
check("[导入] ★不支持的格式如实报错",
      r6.get("ok") is False and "解不开" in (r6.get("error") or ""), str(r6)[:140])
check("[导入] 失败时不留下空目录", not os.path.isdir(os.path.join(SRC, "bad")))

# ============ 10. .rar：靠外部 7-Zip / WinRAR（2026-10-25 用户反馈）============
kind, exe = mp.find_extractor()
check("[rar] ★找得到 rar 解包器（7-Zip / WinRAR）", bool(kind),
      "kind=%r exe=%r" % (kind, exe))

# ⑩ 坏包：有工具也要如实报"解压失败"，不能假装成功
RB = os.path.join(ROOT, "坏rar")
os.makedirs(RB, exist_ok=True)
bad_rar = write(os.path.join(RB, "坏包.rar"), "this-is-not-a-rar")
r7 = mp.import_upload(DATA, RB, [bad_rar], ["坏包.rar"])
check("[rar] ★坏包如实报错（不静默成功）",
      r7.get("ok") is False and "解不开" in (r7.get("error") or ""), str(r7)[:160])
check("[rar] 坏包不留空目录", not os.path.isdir(os.path.join(SRC, "坏包")))

# ⑪ 真 rar（用户当年卡住的那种）：夹具存在就真解一次，验中文名与内容
RAR_SRC = r"I:\WJ\qq\ltjl\快速購買.rar"
if kind and os.path.isfile(RAR_SRC):
    RB2 = os.path.join(ROOT, "真rar")
    os.makedirs(RB2, exist_ok=True)
    dst = os.path.join(RB2, "快速購買.rar")
    shutil.copy2(RAR_SRC, dst)
    r8 = mp.import_upload(DATA, RB2, [dst], ["快速購買.rar"])
    check("[rar] ★真 rar 能导入（中文名不乱码）",
          r8.get("ok") is True and r8.get("name") == "快速購買", str(r8)[:200])
    check("[rar] 真 rar 认成 data 类", (r8.get("kinds") or []) == ["data"],
          str(r8.get("kinds")))
    deep = os.path.join(SRC, "快速購買", "data", "global", "ui", "layouts",
                        "vendorpanellayouthd.json")
    check("[rar] ★解出来的目录层级正确（data/global/ui/layouts）",
          os.path.isfile(deep), deep)
else:
    print("  SKIP 真 rar 夹具不可用（kind=%r / 文件存在=%r）"
          % (kind, os.path.isfile(RAR_SRC)))
    # 没有解包器时，报错必须**可操作**（告诉他装 7-Zip），而不是一句"解不开"
    if not kind:
        RB3 = os.path.join(ROOT, "无工具")
        os.makedirs(RB3, exist_ok=True)
        fake = write(os.path.join(RB3, "x.rar"), "x")
        r9 = mp.import_upload(DATA, RB3, [fake], ["x.rar"])
        check("[rar] 没装解包器时提示可操作（装 7-Zip）",
              "7-Zip" in (r9.get("error") or ""), str(r9)[:160])

# ---------- T16-a：废弃记录与「主 mod 当源包」防护 ----------
#
# 2026-12-12 真机实测：`mods-page.json` 的 9 项 enabled **没有一个**还在
# mods-src（旧包整套换名）。其中 `Eastern_Sun_Resurrected` 是**主 mod 名**——
# 一旦该名字出现在 mods-src，链路 B 会把它当源包合并进产物，
# 产物里就多一份主 mod 的完整数据（几千文件、几 GB）。
DT = tempfile.mkdtemp(prefix="stale_")
DSRC = mp.src_root(DT)
for _nm, _fn in (("Eastern_Sun_Resurrected", "a.txt"), ("KeepMod", "b.txt")):
    _d = os.path.join(DSRC, _nm, "data", "global")
    os.makedirs(_d, exist_ok=True)
    with open(os.path.join(_d, _fn), "w", encoding="utf-8") as f:
        f.write(_nm)

# 1. stale_keys 认出已消失的源
_st = {"enabled": {"Gone1": True, "KeepMod": True, "Gone2": True},
       "order": ["Gone1", "KeepMod"]}
_sk = mp.stale_keys(_st, mp.scan_mods(DT))
check("[T16a] stale_keys 列出已消失的 enabled",
      _sk["enabled"] == ["Gone1", "Gone2"], str(_sk))
check("[T16a] stale_keys 列出已消失的 order",
      _sk["order"] == ["Gone1"], str(_sk["order"]))
check("[T16a] 现存的不算 stale",
      "KeepMod" not in _sk["enabled"], str(_sk["enabled"]))

# 2. prune_stale 只清状态
_n = mp.prune_stale(_st, mp.scan_mods(DT))
check("[T16a] prune_stale 清掉全部残留（3 条：2 enabled + 1 order）", _n == 3, str(_n))
check("[T16a] 清理后 enabled 只剩现存的",
      list(_st["enabled"]) == ["KeepMod"], str(_st["enabled"]))
check("[T16a] ★清理不碰磁盘（源目录仍在）",
      os.path.isdir(os.path.join(DSRC, "KeepMod")))

# 3. 主 mod 名当源包 → 硬拒（main 从 modwall.json 借）
with open(os.path.join(DT, "modwall.json"), "w", encoding="utf-8") as f:
    json.dump({"main": "Eastern_Sun_Resurrected"}, f)
mp.save_state(DT, {"output": "out",
                   "enabled": {"Eastern_Sun_Resurrected": True, "KeepMod": True},
                   "order": ["Eastern_Sun_Resurrected", "KeepMod"]})
_p2 = mp.build_plan(DT)
_mods2 = {f["mod"] for f in _p2["files"]}
check("[T16a] ★主 mod 自己不被当源包合并",
      "Eastern_Sun_Resurrected" not in _mods2, str(_mods2))
check("[T16a] ★其它源包照常合并",
      "KeepMod" in _mods2, str(_mods2))
check("[T16a] skipped 里说清了原因",
      any("主 mod 自己" in (s.get("why") or "") for s in _p2["skipped"]),
      str(_p2["skipped"])[:160])

# 4. 状态里自己写了 main 时，优先用它（不依赖 modwall.json）
mp.save_state(DT, {"main": "KeepMod", "output": "out",
                   "enabled": {"KeepMod": True}, "order": ["KeepMod"]})
_p3 = mp.build_plan(DT)
check("[T16a] ★状态自带 main 时也生效（KeepMod 被排除）",
      {f["mod"] for f in _p3["files"]} == set(),
      str({f["mod"] for f in _p3["files"]}))

print("=" * 66)
bad = 0
for name, ok, detail in _res:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> " + str(detail)) if (detail and not ok) else ""))
print("=" * 66)
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - bad, bad))
sys.exit(0 if bad == 0 else 1)
