# -*- coding: utf-8 -*-
"""自动识别游戏目录 + 版本号读取（2026-11-01 改进项 2）。

## 为什么单独测这一层

「全新环境什么都不填就能用」全靠这里：找错目录 → 后面插件/模组全空；
版本读错 → 顶栏显示假信息。全是纯路径推理，用临时目录造布局就能测死。

覆盖的真实布局（本机实测过的两种）：
1. exe 与游戏同目录；
2. exe 在游戏目录的**子文件夹**里（`…\\Diablo3.3\\D2RLoader管理器\\`）。

以及版本读取的三种真实情况：
- `Mods\\<mod>\\<mod>.mpq\\modinfo.json` 有 version（Eastern_Sun = 3.2.01）
- 同上但**没有** version 字段（D2RMM）
- 根本没有 modinfo.json
"""
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import env_probe  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _wb(path, data=b"MZ"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def make_game(root, mods=("TestMod",), with_d2r=True, with_loader=True):
    """造一个最小游戏目录。"""
    if with_d2r:
        _wb(os.path.join(root, "D2R.exe"))
    if with_loader:
        _wb(os.path.join(root, "D2RLoader.exe"))
    os.makedirs(os.path.join(root, "d2rloader", "config"), exist_ok=True)
    for m in mods:
        _w(os.path.join(root, "Mods", m, "%s.mpq" % m, "modinfo.json"),
           '{"name": "%s", "version": "3.2.24"}' % m)
        os.makedirs(os.path.join(root, "Mods", m, "%s.mpq" % m, "data"),
                    exist_ok=True)
    return root


tmp = tempfile.mkdtemp(prefix="envprobe_")
try:
    # ---------- 1. 判定：必须同时有 exe 与标记目录 ----------
    a = os.path.join(tmp, "only_exe")
    os.makedirs(a, exist_ok=True)
    _wb(os.path.join(a, "D2R.exe"))
    check("只有 D2R.exe 不算游戏目录", env_probe.is_game_dir(a) is False)

    b = os.path.join(tmp, "only_marker")
    os.makedirs(os.path.join(b, "Mods"), exist_ok=True)
    check("只有 Mods 不算游戏目录", env_probe.is_game_dir(b) is False)

    g1 = make_game(os.path.join(tmp, "game1"))
    check("exe + d2rloader + Mods 算游戏目录", env_probe.is_game_dir(g1) is True)
    check("空路径不算", env_probe.is_game_dir("") is False)

    # ---------- 2. 布局一：exe 与游戏同目录 ----------
    hit = env_probe.detect(exe_path=os.path.join(g1, "D2R.exe"), cwd=tmp)
    check("exe 同目录能认出来", hit["ok"] is True and
          os.path.normcase(hit["path"]) == os.path.normcase(g1), str(hit.get("path")))
    check("同目录得分 ≥ 8（exe+loader+Mods+d2rloader+ok）",
          hit["score"] >= 8, str(hit["score"]))
    check("候选里带候选清单（可解释为什么选它）",
          isinstance(hit.get("candidates"), list) and len(hit["candidates"]) >= 1)

    # ---------- 3. 布局二：exe 在游戏目录的子文件夹里 ----------
    g2 = make_game(os.path.join(tmp, "game2"))
    sub = os.path.join(g2, "D2RLoader管理器")
    os.makedirs(sub, exist_ok=True)
    _wb(os.path.join(sub, "D2RLoader管理器.exe"))
    hit2 = env_probe.detect(exe_path=os.path.join(sub, "D2RLoader管理器.exe"), cwd=tmp)
    check("exe 在子文件夹 → 认到父目录（本机真实布局）",
          hit2["ok"] is True and
          os.path.normcase(hit2["path"]) == os.path.normcase(g2),
          str(hit2.get("path")))

    # ---------- 4. 找不到时不许瞎猜 ----------
    empty = os.path.join(tmp, "nothing")
    os.makedirs(empty, exist_ok=True)
    hit3 = env_probe.detect(exe_path=os.path.join(empty, "x.exe"), cwd=empty)
    check("找不到 → ok=False 且 path 为空（不猜）",
          hit3["ok"] is False and hit3["path"] == "", str(hit3))

    # ---------- 5. 两个都像时取分数高的 ----------
    # 候选规则（见 env_probe.candidates）：exe 目录 / 父目录 / **exe 目录的子目录一层** / cwd。
    # 所以这里把两个游戏放成 exe 目录的子目录，才是真实会遇到的场景
    # （比如 `D:\Games\` 下放了两个 D2R 版本）。
    top = os.path.join(tmp, "two")
    os.makedirs(top, exist_ok=True)
    _wb(os.path.join(top, "launcher.exe"))
    g3 = make_game(os.path.join(top, "game_full"))            # D2R + Loader
    g4 = make_game(os.path.join(top, "game_loader_only"), with_d2r=False)  # 只有 Loader
    hit4 = env_probe.detect(exe_path=os.path.join(top, "launcher.exe"), cwd=tmp)
    check("多个候选时取分数最高（D2R.exe + Loader 的那个）",
          hit4["ok"] is True and
          os.path.normcase(hit4["path"]) == os.path.normcase(g3),
          "%s score=%s" % (hit4.get("path"), hit4.get("score")))
    check("低分候选也被记录（可解释）",
          any(os.path.normcase(c["path"]) == os.path.normcase(g4)
              for c in hit4.get("candidates", [])), "")

    # ---------- 6. 版本号：modinfo.json ----------
    mv = env_probe.mod_version(g1, "TestMod")
    check("能读到 modinfo.json 的 version", mv["found"] is True and
          mv["version"] == "3.2.24", str(mv))
    check("mod 版本来源写清是 modinfo.json", mv["source"] == "modinfo.json")

    # 没有 version 字段（D2RMM 的真实情况）
    g5 = make_game(os.path.join(tmp, "game5"), mods=())
    _w(os.path.join(g5, "Mods", "NoVer", "NoVer.mpq", "modinfo.json"),
       '{"name": "NoVer", "savepath": "NoVer"}')
    mv2 = env_probe.mod_version(g5, "NoVer")
    check("modinfo.json 没有 version → found=False 但能指出文件在",
          mv2["found"] is False and bool(mv2["path"]), str(mv2))
    check("无 version 时 source 说明原因",
          "无 version" in (mv2["source"] or ""), mv2["source"])

    # 完全没有 modinfo.json
    mv3 = env_probe.mod_version(g5, "MissingMod")
    check("mod 不存在 → found=False 且 path 为空",
          mv3["found"] is False and mv3["path"] == "")

    # 松散布局：<mod>\modinfo.json（不带 .mpq 目录）
    _w(os.path.join(g5, "Mods", "Loose", "modinfo.json"),
       '{"version": "1.0.9"}')
    mv4 = env_probe.mod_version(g5, "Loose")
    check("松散布局 <mod>\\modinfo.json 也能读",
          mv4["found"] is True and mv4["version"] == "1.0.9", str(mv4))

    # ---------- 7. 汇总结构 ----------
    s = env_probe.env_summary(g1, "TestMod")
    check("env_summary 带三段字段",
          all(k in s for k in ("game_dir", "d2r_version", "loader_version", "mod")))
    check("configured=True", s["configured"] is True)
    check("mod 段带 name/version",
          s["mod"]["name"] == "TestMod" and s["mod"]["version"] == "3.2.24")
    # 假 exe 没有 PE 版本资源 → 版本为空字符串，但不能抛异常
    check("读不到 PE 版本时返回空串（不抛）",
          s["d2r_version"] == "" and s["loader_version"] == "", str(s))

    s2 = env_probe.env_summary("", None)
    check("未配置时 configured=False 且不抛", s2["configured"] is False)

    # ---------- 8. T4：loader 三要素判定 ----------
    # 真实 modinfo 的 version 字段这里直接造（不依赖真机）
    def make_toml(gdir, dm):
        _w(os.path.join(gdir, "d2rloader", "config", "d2rloader.toml"),
           '# Example: default_mod = "My Mod"\n'
           'default_mod = "%s"\n' % dm)

    g8 = make_game(os.path.join(tmp, "game8"), mods=("AlphaMod",))
    make_toml(g8, "AlphaMod")
    r8 = env_probe.loader_readiness(g8)
    check("三要素齐全 ready=True", r8["ready"] is True, str(r8["elements"]))
    check("elements 逐项 bool 全 True",
          all(r8["elements"].values()), str(r8["elements"]))
    check("default_mod 读到且不受注释行干扰（# Example 行先于真赋值）",
          r8["default_mod"] == "AlphaMod", str(r8["default_mod"]))
    check("default_mod 指向的 Mods 目录在 → present=True",
          r8["default_mod_present"] is True)
    check("loader_toml 给的是绝对路径",
          os.path.isfile(r8["loader_toml"] or os.sep), r8["loader_toml"])

    # 缺 toml：两个 exe 在但三要素不齐
    g8b = make_game(os.path.join(tmp, "game8b"), mods=("AlphaMod",))
    r8b = env_probe.loader_readiness(g8b)
    check("缺 toml → ready=False", r8b["ready"] is False)
    check("缺 toml → elements.loader_toml=False",
          r8b["elements"]["loader_toml"] is False)
    check("toml 缺时 default_mod=None（不猜）", r8b["default_mod"] is None)

    # 注释陷阱：只有被注释掉的 default_mod → None
    g8c = make_game(os.path.join(tmp, "game8c"), mods=("AlphaMod",))
    _w(os.path.join(g8c, "d2rloader", "config", "d2rloader.toml"),
       '# default_mod = "GhostMod"\n')
    r8c = env_probe.loader_readiness(g8c)
    check("只有注释行 → default_mod=None（不能读到 GhostMod）",
          r8c["default_mod"] is None, str(r8c["default_mod"]))

    # default_mod 指向不存在的 mod：present=False（要单独报，不算三要素失败）
    make_toml(g8c, "GhostMod")
    r8c2 = env_probe.loader_readiness(g8c)
    check("default_mod 指向不存在的 mod → present=False 但 ready 仍 True",
          r8c2["ready"] is True and r8c2["default_mod_present"] is False)

    # 多版本：Mods/ 下同名前缀兄弟目录（本机真实布局：
    # Eastern_Sun_Resurrected / …3.3.02 / …3.3.03 / …V7.2 四个并存）
    g8d = make_game(os.path.join(tmp, "game8d"), mods=("AlphaMod",))
    for extra in ("AlphaMod3.3.02", "AlphaMod3.3.03", "AlphaModV7.2"):
        _w(os.path.join(g8d, "Mods", extra, "%s.mpq" % extra, "modinfo.json"),
           '{"name": "%s", "version": "%s"}' % (extra, extra[-5:]))
    make_toml(g8d, "AlphaMod")
    r8d = env_probe.loader_readiness(g8d)
    vs = r8d["mods_versions"]
    check("多版本：精确名排第一且 exact=True",
          vs and vs[0]["name"] == "AlphaMod" and vs[0]["exact"] is True,
          str([v["name"] for v in vs]))
    check("多版本：3 个前缀兄弟全被列出",
          len(vs) == 4 and sum(1 for v in vs if not v["exact"]) == 3,
          str(len(vs)))
    check("多版本：兄弟目录的 version 也能读",
          all(v["version_found"] for v in vs if not v["exact"]),
          str([(v["name"], v["version"]) for v in vs if not v["exact"]]))
    check("default_mod 没写时 versions 为空（不扫 Mods）",
          r8["mods_versions"] != [] and
          env_probe.loader_readiness(g8b)["mods_versions"] == [])

    # ---------- 9. T4：数据目录树内判定（datadir_migrate） ----------
    from configview import datadir_migrate as dm_m
    game9 = os.path.join(tmp, "game9")
    os.makedirs(os.path.join(game9, "inner"), exist_ok=True)
    check("树内（直接子目录）→ True",
          dm_m.inside_game_tree(os.path.join(game9, "inner"), game9) is True)
    check("更深层子目录 → True",
          dm_m.inside_game_tree(os.path.join(game9, "inner", "deep"), game9) is True)
    check("树外兄弟目录 → False",
          dm_m.inside_game_tree(os.path.join(tmp, "outside"), game9) is False)
    check("跨盘符 → False（commonpath 抛 ValueError）",
          dm_m.inside_game_tree("C:" + os.sep + "x", game9) is False)
    check("空参数 → False",
          dm_m.inside_game_tree("", game9) is False)

    # 建议目标：游戏目录父目录下的同名兄弟
    cand = dm_m.suggest_migration_target(
        os.path.join(game9, "inner"), game9)
    check("建议目标 = 父目录/同名",
          os.path.normcase(cand) == os.path.normcase(
              os.path.join(tmp, "inner")), cand)
    # 建议位置已存在且非空 → 不建议（返回空，不编造）
    os.makedirs(os.path.join(tmp, "inner", "occupied"), exist_ok=True)
    cand2 = dm_m.suggest_migration_target(
        os.path.join(game9, "inner"), game9)
    check("建议位置已非空 → 返回空", cand2 == "", cand2)
    # 游戏目录在盘根 → 无兄弟位置
    check("游戏目录在盘根 → 返回空",
          dm_m.suggest_migration_target(
              os.path.join(game9, "inner"), "C:" + os.sep) == "")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
