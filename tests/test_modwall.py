# -*- coding: utf-8 -*-
"""modwall（主 mod + 从 mod 就地叠加）测试（2026-11-01，改进项 3）。

## 为什么这些断言必须存在

这是**会改玩家真实 mod 文件**的功能。只要撤销/还原有一处算错，
玩家的 4GB 主 mod 就被改坏了（而且他很可能没备份）。
所以这里逐条钉住：

1. 叠加：主 mod 原本没有 → create；有 → replace 且**原文件进备份**；
2. 幂等：同一组勾选再部署 = 0 个动作（不重复写盘、不重复备份）；
3. 撤销单个从 mod：该 mod 独占的文件被删/还原，其它 mod 的文件不受影响；
4. 跨层覆盖：两个 mod 抢同一路径 → 顺序在后的赢；取消后落回前一个；
5. 全部还原：主 mod 目录与**初始快照逐文件 md5 全等**；
6. 缺源文件如实报（不能「部署成功」但内容没变）；
7. 备份目录里有 manifest.json 与 说明.txt（用户明确要求）；
8. `plan` 纯计算，不写盘。

用临时目录造「主 mod + 两个从 mod」，全程不碰真实游戏目录。
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import modwall  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(root):
    """整棵树的 {相对路径: md5}，用于「还原后逐字节一致」的判定。"""
    out = {}
    for rel, full in modwall.iter_tree(root):
        out[rel] = _md5(full)
    return out


tmp = tempfile.mkdtemp(prefix="modwall_")
try:
    game = os.path.join(tmp, "game")
    data = os.path.join(tmp, "data_dir")
    os.makedirs(data, exist_ok=True)
    main = "MainMod"
    main_dir = os.path.join(game, "Mods", main)
    mroot = os.path.join(main_dir, "%s.mpq" % main, "data")
    _w(os.path.join(main_dir, "%s.mpq" % main, "modinfo.json"),
       '{"name": "MainMod", "version": "1.0.0"}')
    # 主 mod 原始内容：两个文件，稍后会被不同从 mod 覆盖/新增
    _w(os.path.join(mroot, "global", "excel", "skills.txt"), "ORIGINAL-SKILLS")
    _w(os.path.join(mroot, "local", "lng", "strings", "item.json"), "ORIGINAL-ITEM")
    base_snap = snapshot(mroot)

    # 从 mod A：覆盖 skills.txt + 新增 a.txt
    a_dir = os.path.join(tmp, "fromA")
    _w(os.path.join(a_dir, "data", "global", "excel", "skills.txt"), "A-SKILLS")
    _w(os.path.join(a_dir, "data", "from", "a.txt"), "A-FILE")
    # 从 mod B：也覆盖 skills.txt（跨层）+ 覆盖 item.json + 新增 b.txt
    b_dir = os.path.join(tmp, "fromB")
    _w(os.path.join(b_dir, "data", "global", "excel", "skills.txt"), "B-SKILLS")
    _w(os.path.join(b_dir, "data", "local", "lng", "strings", "item.json"), "B-ITEM")
    _w(os.path.join(b_dir, "data", "from", "b.txt"), "B-FILE")

    st = modwall.load_state(data)
    st["main"] = main
    ok, recA = modwall.add_from(st, a_dir, "A")
    check("添加从 mod A", ok is True, str(recA))
    ok, recB = modwall.add_from(st, b_dir, "B")
    check("添加从 mod B", ok is True, str(recB))
    check("同一个目录重复添加会被拒", modwall.add_from(st, a_dir, "A2")[0] is False)
    check("没有 data 的目录会被拒",
          modwall.add_from(st, os.path.join(tmp, "nope"))[0] is False)

    # ---------- 1. plan 是纯计算 ----------
    for r in st["from"]:
        r["enabled"] = True
    # 注意：deploy() 是**从磁盘读账本**的（真实运行时每次请求都是新进程/新读），
    # 所以内存里改完必须先落盘，否则 deploy 看到的还是空账本（实测踩过）。
    modwall.save_state(data, st)
    p0 = modwall.plan(st, game)
    check("plan 报出动作（不写盘）",
          p0["total"] > 0 and snapshot(mroot) == base_snap,
          "total=%s" % p0["total"])
    types = [a["type"] for a in p0["actions"]]
    check("skills.txt 判为 replace（主 mod 有同名）",
          any(a["rel"].endswith("skills.txt") and a["type"] == "replace"
              for a in p0["actions"]), str(types))
    check("a.txt 判为 create（主 mod 没有）",
          any(a["rel"].endswith("a.txt") and a["type"] == "create"
              for a in p0["actions"]), str(types))
    check("跨层覆盖：skills.txt 的赢家是 B（顺序在后）",
          any(a["rel"].endswith("skills.txt") and a.get("mod") == "B"
              for a in p0["actions"]), str(p0["actions"])[:200])

    # ---------- 2. 部署 ----------
    r1 = modwall.deploy(data, game)
    check("部署成功", r1["ok"] is True, str(r1.get("failed"))[:200])
    sk = os.path.join(mroot, "global", "excel", "skills.txt")
    check("skills.txt 变成 B 的内容", open(sk, encoding="utf-8").read() == "B-SKILLS")
    it = os.path.join(mroot, "local", "lng", "strings", "item.json")
    check("item.json 变成 B 的内容", open(it, encoding="utf-8").read() == "B-ITEM")
    check("新增文件 a.txt 存在且内容对",
          open(os.path.join(mroot, "from", "a.txt"), encoding="utf-8").read()
          == "A-FILE")
    bdir = r1.get("backup_dir") or ""
    check("备份目录建在 <Mods>\\_launcher_backups\\<主mod>\\ 下",
          modwall.is_under(bdir, os.path.join(game, "Mods", modwall.BACKUP_DIRNAME))
          and os.path.basename(os.path.dirname(bdir)) == main, bdir)
    bak_sk = os.path.join(bdir, modwall.BACKUP_FILES,
                          "global", "excel", "skills.txt")
    check("被替换的原文件在备份里且内容与部署前一致",
          os.path.isfile(bak_sk)
          and open(bak_sk, encoding="utf-8").read() == "ORIGINAL-SKILLS")
    check("备份目录有 manifest.json", os.path.isfile(
        os.path.join(bdir, modwall.MANIFEST_NAME)))
    note = os.path.join(bdir, modwall.NOTE_NAME)
    check("备份目录有中文说明文件", os.path.isfile(note))
    if os.path.isfile(note):
        t = open(note, encoding="utf-8").read()
        check("说明文件里点了「替换 N 个」", "替换" in t)
        check("说明文件里列了被替换的文件名", "skills.txt" in t)
        check("说明文件里列了新增文件", "a.txt" in t)

    # ---------- 3. 幂等 ----------
    r2 = modwall.deploy(data, game)
    check("同一组勾选再部署 = 0 个动作", r2["ok"] is True and r2["total"] == 0
          if "total" in r2 else r2.get("counts") in ({}, None), str(r2.get("counts")))
    check("幂等时不会再建新备份目录",
          r2.get("backup_dir") in (None, ""), str(r2.get("backup_dir")))

    # ---------- 4. 取消 B（跨层回落）----------
    st = modwall.load_state(data)
    for rec in st["from"]:
        if rec["name"] == "B":
            rec["enabled"] = False
    modwall.save_state(data, st)
    p2 = modwall.plan(st, game)
    check("取消 B 后 skills.txt 要换回 A（switch）",
          any(a["rel"].endswith("skills.txt") and a["type"] == "switch"
              and a["mod"] == "A" for a in p2["actions"]), str(p2["actions"])[:220])
    check("取消 B 后 b.txt 要删除",
          any(a["rel"].endswith("b.txt") and a["type"] == "delete"
              for a in p2["actions"]))
    r3 = modwall.deploy(data, game)
    check("取消 B 的部署成功", r3["ok"] is True, str(r3.get("failed"))[:160])
    check("skills.txt 回到 A 的内容",
          open(sk, encoding="utf-8").read() == "A-SKILLS")
    check("item.json 还原成主 mod 原内容（B 独占覆盖）",
          open(it, encoding="utf-8").read() == "ORIGINAL-ITEM")
    check("b.txt 已删除", not os.path.isfile(
        os.path.join(mroot, "from", "b.txt")))
    check("A 的 a.txt 仍在（不该被牵连）",
          open(os.path.join(mroot, "from", "a.txt"), encoding="utf-8").read()
          == "A-FILE")

    # ---------- 5. 全部还原 → 与初始快照逐文件全等 ----------
    r4 = modwall.restore_all(data, game)
    check("全部还原成功", r4["ok"] is True, str(r4.get("failed"))[:160])
    check("还原计数 > 0", (r4.get("restored") or 0) + (r4.get("deleted") or 0) > 0,
          str(r4))
    after = snapshot(mroot)
    check("★ 还原后与部署前逐文件 md5 全等", after == base_snap,
          "差集=%s" % sorted(set(after.items()) ^ set(base_snap.items()))[:4])
    check("还原后账本清空", modwall.load_state(data).get("files") == {})
    check("还原后从 mod 勾选复位", all(
        not x.get("enabled") for x in modwall.load_state(data).get("from") or []))

    # ---------- 6. 整个从 mod 目录不可用（拔盘 / 目录被移走）----------
    # 这是最容易造成「数据丢失」的场景：如果按「目标里没有它」就删文件，
    # 外接盘没插时点一次部署，上次部署进去的内容会被整体清掉。
    # 正确行为：**保持现状**，只报 warning。
    st = modwall.load_state(data)
    for rec in st["from"]:
        rec["enabled"] = True
    modwall.save_state(data, st)
    modwall.deploy(data, game)
    a_txt = os.path.join(mroot, "from", "a.txt")
    check("前置：A 的文件已部署到位", os.path.isfile(a_txt))
    shutil.move(a_dir, a_dir + "_gone")
    p6 = modwall.plan(modwall.load_state(data), game)
    check("从 mod 目录不可用 → 不产生删除/还原动作（防数据丢失）",
          not any(x["rel"].endswith("a.txt") and x["type"] in ("delete", "restore")
                  for x in p6["actions"]), str(p6["actions"])[:200])
    check("并把「不可用」报成 warning",
          any(w.get("mod") == "A" for w in p6["warnings"]),
          str(p6["warnings"])[:160])
    r5 = modwall.deploy(data, game)
    check("这种情况下部署不删文件", os.path.isfile(a_txt) and r5.get("ok") is True,
          "%s / %s" % (r5.get("ok"), str(r5.get("failed"))[:120]))
    shutil.move(a_dir + "_gone", a_dir)

    # ---------- 7. 状态文件损坏要能自愈 ----------
    with open(modwall.state_path(data), "w", encoding="utf-8") as f:
        f.write("{ this is not json")
    st_bad = modwall.load_state(data)
    check("账本损坏 → 退回空账本（不抛异常）",
          st_bad.get("files") == {} and st_bad.get("main") == "")

    # ---------- 8. Mods 清单 / 自动认主 mod ----------
    mods = modwall.list_mods_in(game)
    check("list_mods_in 能列出主 mod 且识别 data",
          any(m["name"] == main and m["has_data"] for m in mods), str(mods)[:200])
    st2 = modwall.load_state(data)
    got = modwall.auto_main(st2, game, default_mod=main)
    check("auto_main 认出 default_mod", got == main, got)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
