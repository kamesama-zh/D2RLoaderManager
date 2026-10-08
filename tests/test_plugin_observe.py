# -*- coding: utf-8 -*-
"""插件日志观测模块的测试（第 3 节第 4/5/6 条的数据来源）。

全部用**自建沙盒日志**，不读用户真实日志目录。
真实日志样本在注释里标注了出处（2026-10-06 实测）。

运行：.venv/Scripts/python.exe tests/test_plugin_observe.py
"""
import atexit
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from configview import plugin_observe as po  # noqa: E402

RESULTS = []
ROOT = tempfile.mkdtemp(prefix="observe_test_")
# 用 atexit 而非 try/finally：抛异常或提前 return 时 finally 不会执行，
# 沙盒就留在磁盘上累积。
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def write_log(name, lines, bom=False):
    d = os.path.join(ROOT, "logs")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, name)
    enc = "utf-8-sig" if bom else "utf-8"
    with open(p, "w", encoding=enc) as f:
        f.write("\n".join(lines) + "\n")
    return p


LOGS = os.path.join(ROOT, "logs")


# ================= 1. 逐行解析 =================

# 真实样本：item-quality-backgrounds.log 第一行（2026-10-06 实测）
LINE_ERR = ("[2026-10-06 21:10:06.259] [ERROR] [Plugin:item-quality-backgrounds] "
            "Plugin safety-check patch failed at RVA 0x2F5020: "
            "game bytes did not match what the plugin expected")
# 真实样本：同文件第二行，措辞里带 differs
LINE_WARN = ("[2026-10-06 21:10:06.268] [WARN] [Plugin:item-quality-backgrounds] "
             "Item Quality Backgrounds: GetUnitStat differs under D2RCore 1.3.0; "
             "continuing.")
# 真实样本：auto-organize 的收尾行
LINE_OK = ("[2026-10-06 21:10:06.251] [INFO] [Plugin:d2rl-auto-organize] "
           "AutoOrganize: loaded.")
# 需求稿 1.1.2 记录的历史样本：接受
LINE_ACCEPT = ("[2026-10-06 08:20:03.101] [INFO] [Plugin:ruffneckk-extended-act-level-ids] "
               "Extended Act Level IDs 1.0.0 ... native fingerprint accepted; build=92777")
# 需求稿 1.1.2 记录的历史样本：拒绝
LINE_REFUSE = ("[2026-10-05 05:33:39.000] [ERROR] [Plugin:ruffneckk-extended-act-level-ids] "
               "拒绝：central act resolver fingerprint mismatch; plugin refused.")
# 真实样本：D2RCore 自己的 loaded（在主日志里，不能算作某个插件加载成功）
LINE_CORE = ("[2026-10-06 21:10:00.000] [INFO] "
             "D2RCore v1.3.1-beta (Release) loaded.")
# 真实样本：卸载
LINE_UNLOAD = "[2026-10-06 22:00:00.000] [INFO] D2RCore unloaded."
# 真实样本：普通描述行，无结论
LINE_PLAIN = ("[2026-10-06 21:10:06.243] [INFO] [Plugin:d2rl-auto-organize] "
              "AutoOrganize: panel open/close listener registered.")

r = po.parse_log_line(LINE_ERR)
check("★ERROR + did not match → 不能用", r["verdict"] == "broken", str(r and r["verdict"]))
check("解析出日期与时间", r["date"] == "2026-10-06" and r["time"] == "21:10:06",
      "%s %s" % (r["date"], r["time"]))
check("级别读成 ERROR", r["level"] == "ERROR", r["level"])

r = po.parse_log_line(LINE_OK)
check("★收尾的 `loaded.` → 能用（不是只有 accepted 才算能用）",
      r["verdict"] == "works", str(r and r["verdict"]))

r = po.parse_log_line(LINE_ACCEPT)
check("★`fingerprint accepted; build=92777` → 能用且读出 build",
      r["verdict"] == "works" and r["build"] == "92777",
      "%s / build=%s" % (r["verdict"], r["build"]))

r = po.parse_log_line(LINE_REFUSE)
check("★中文「拒绝：…fingerprint mismatch」→ 不能用",
      r["verdict"] == "broken", str(r and r["verdict"]))

r = po.parse_log_line(LINE_PLAIN)
check("普通描述行不给结论（verdict=None，不硬凑成「能用」）",
      r["verdict"] is None, str(r["verdict"]))

r = po.parse_log_line(LINE_CORE)
check("★D2RCore 自己的 loaded 不算某个插件加载成功",
      r["verdict"] is None, str(r["verdict"]))

r = po.parse_log_line(LINE_UNLOAD)
check("★`unloaded` 不被误判成「加载成功」（(?<!un) 生效）",
      r["verdict"] is None, str(r["verdict"]))

r = po.parse_log_line("随便一行没有时间戳的文本")
check("没有时间戳的行返回 None（不硬解）", r is None, repr(r))

# 同一行既有 mismatch 又有 accepted：必须判成拒绝
LINE_BOTH = ("[2026-10-05 05:33:39.000] [ERROR] legacy accepted interface rejected: "
             "fingerprint mismatch")
r = po.parse_log_line(LINE_BOTH)
check("★同一行既有 accepted 又有 mismatch → 判不能用（拒绝优先）",
      r["verdict"] == "broken", str(r and r["verdict"]))

# WARN 里带 differs 不等于拒绝
r = po.parse_log_line(LINE_WARN)
check("WARN 行里的 `differs` 不算拒绝（措辞不含拒绝信号）",
      r["verdict"] is None, str(r["verdict"]))


# ================= 2. 整份日志与三态判定 =================

p = write_log("bom_only_err.log", [LINE_ERR], bom=True)
recs = po.read_plugin_log(p)
check("★带 BOM 的日志第一行不被丢掉（实测踩过：丢掉唯一的 ERROR 行→误判成未知）",
      len(recs) == 1, "读到 %d 条" % len(recs))
check("带 BOM 时第一条就是那行 ERROR",
      recs and recs[0]["verdict"] == "broken",
      str(recs and recs[0]["verdict"]))

# 冗余双保险的验证：时间戳正则**没有 `^` 锚定**、读取端**用 utf-8-sig**，
# 两处任一单独存在都足以读出第一行。下面这条断言直接盯住「无锚定」这一半：
# 把带BOM 的原始字节直接喂给 parse_log_line（绕过编码层），若哪天给正则加回
# `^`，这里立刻转红。
with open(p, "rb") as f:
    _bom_line = f.read().decode("utf-8")
check("★时间戳正则不带 ^ 锚定（带 BOM 的原始行也解析得出）",
      po.parse_log_line(_bom_line) is not None,
      "parse_log_line 返回 %r" % (po.parse_log_line(_bom_line),))
check("带 BOM 的行不会被正则从中间截断（日期读得出来）",
      (po.parse_log_line(_bom_line) or {}).get("date") == "2026-10-06",
      str((po.parse_log_line(_bom_line) or {}).get("date")))

p = write_log("ok.log", [LINE_PLAIN, LINE_OK])
check("整份日志读出 2 条", len(po.read_plugin_log(p)) == 2)
check("★只有 loaded 那行给结论时，整份判成「能用」",
      po.state_from_records(po.read_plugin_log(p)) == "works")

# 时好时坏：注意时间戳必须与「谁是最后一次」一致，否则测的就不是时好时坏
# 而是排序。第一条 08:20 接受、第二条 21:10 拒绝 → 末条是拒绝。
LINE_OK_LATE = ("[2026-10-06 21:10:06.251] [INFO] [Plugin:ruffneckk-extended-act-level-ids] "
                "native fingerprint accepted; build=92777")
LINE_REFUSE_LATE = ("[2026-10-06 21:12:06.251] [ERROR] [Plugin:ruffneckk-extended-act-level-ids] "
                    "central act resolver fingerprint mismatch; plugin refused.")

p = write_log("mix.log", [LINE_OK_LATE, LINE_REFUSE_LATE])
check("★时好时坏时只看最后一条 → 不能用（最近这次才是下次会遇到的情况）",
      po.state_from_records(po.read_plugin_log(p)) == "broken")

# 顺序反过来（拒绝在前、接受在后且时间更晚）→ 判能用，验证确实按时间取末条
p = write_log("mix2.log", [LINE_REFUSE, LINE_OK_LATE])
check("同一批记录换个时间顺序 → 判能用（证明取的是时间末条而非文件末行）",
      po.state_from_records(po.read_plugin_log(p)) == "works")

p = write_log("out_of_order.log", [LINE_ACCEPT, LINE_REFUSE_LATE])
check("文件行序与时间不一致时按时间排（乱序也能取对）",
      po.state_from_records(po.read_plugin_log(p)) == "broken")

p = write_log("all_ok.log", [LINE_ACCEPT, LINE_ACCEPT, LINE_ACCEPT])
check("连续三次接受 → 能用",
      po.state_from_records(po.read_plugin_log(p)) == "works")

p = write_log("plain_only.log", [LINE_PLAIN, LINE_PLAIN])
check("★全是描述行、没有任何结论 → 还不知道（不是「不能用」）",
      po.state_from_records(po.read_plugin_log(p)) == "unknown")

check("★空记录 → 还不知道（绝不判成不能用）",
      po.state_from_records([]) == "unknown")
check("None 记录 → 还不知道", po.state_from_records(None) == "unknown")

check("读不存在的日志返回空列表而不是抛异常",
      po.read_plugin_log(os.path.join(LOGS, "nope.log")) == [])
check("日志路径为 None 返回空列表", po.read_plugin_log(None) == [])

check("三态标签是中文且互不混淆",
      po.state_label("works") == "能用" and po.state_label("broken") == "不能用"
      and po.state_label("unknown") == "还不知道", po.state_label("unknown"))
check("非法状态值回落到「还不知道」而不是「不能用」",
      po.state_label("bogus") == "还不知道")


# ================= 3. 主日志全局信息 =================

os.makedirs(LOGS, exist_ok=True)
with open(os.path.join(LOGS, "d2rloader.log"), "w", encoding="utf-8-sig") as f:
    f.write("\n".join([
        "[2026-10-06 21:09:50.000] [INFO] D2RLoader v1.3.1-beta (Release, Release) started.",
        "[2026-10-06 21:09:50.100] [INFO] D2R version: 3.3.93787.",
        "[2026-10-06 21:09:51.086]           ├ [PLUGIN]     Gold Pickup Range 1.2.0 by yinyin333333 [mod]",
        "[2026-10-06 21:09:51.203]           ├ [PLUGIN]     Stash Search 1.10.14 by yinyin333333 [mod]",
        "[2026-10-06 21:10:06.412]           └ [DONE]       69 plugins loaded; 24 memory patches applied.",
    ]) + "\n")

s = po.summarize_scope_log(LOGS)
check("★从主日志读出 loader 版本 1.3.1-beta",
      s["loader_version"] == "1.3.1-beta", str(s["loader_version"]))
check("读出游戏版本 3.3.93787（尾点已去掉）",
      s["game_version"] == "3.3.93787", str(s["game_version"]))
check("读出本次加载插件数 69", s["plugins_loaded"] == 69, str(s["plugins_loaded"]))
check("★读出每条插件来自 mod 层还是 global 层",
      s["layer_of"].get("Gold Pickup Range") == "mod"
      and s["layer_of"].get("Stash Search") == "mod",
      str(s["layer_of"]))
check("读出日志时间", (s["loaded_at"] or 0) > 0, str(s["loaded_at"]))

s2 = po.summarize_scope_log(os.path.join(ROOT, "no_such_dir"))
check("没有日志目录时全部为空而不是崩",
      s2["loader_version"] is None and s2["plugins_loaded"] is None
      and s2["layer_of"] == {}, str(s2))
check("logs_dir 为 None 时不崩", po.summarize_scope_log(None)["loader_version"] is None)


# ================= 4. 三维度回填 =================

write_log("d2rl-auto-organize.log", [LINE_PLAIN, LINE_OK])
obs = po.observed_dimensions(LOGS, "d2rl-auto-organize.log")
check("observed_dimensions 回填状态=能用", obs["state"] == "works", obs["state_label"])
check("回填 loader 版本（来自主日志）",
      obs["loader_version"] == "1.3.1-beta", str(obs["loader_version"]))
check("回填本次运行的游戏版本",
      obs["game_build_of_run"] == "3.3.93787", str(obs["game_build_of_run"]))
check("统计有结论的记录条数", obs["runs"] == 1, str(obs["runs"]))

obs_empty = po.observed_dimensions(LOGS, "nope.log")
check("没有日志时状态=还不知道、runs=0",
      obs_empty["state"] == "unknown" and obs_empty["runs"] == 0,
      "%s / %d" % (obs_empty["state"], obs_empty["runs"]))

entry = {"game_build": "", "loader_version": "", "mod_scope": "", "manual_state": None}
m = po.merge_manual(entry, obs)
check("无手动值时用观测值，来源标为 observed",
      m["game_build_source"] == "none" and m["loader_version"] == "1.3.1-beta"
      and m["loader_version_source"] == "observed",
      "%s / %s" % (m["loader_version"], m["loader_version_source"]))
check("观测不到游戏版本时留空（不编造）",
      m["game_build"] == "" and m["game_build_source"] == "none", repr(m["game_build"]))

entry2 = {"game_build": "build 92777", "loader_version": "", "mod_scope": "",
          "manual_state": "works"}
m2 = po.merge_manual(entry2, obs_empty)
check("★手动填的游戏版本优先于观测值",
      m2["game_build"] == "build 92777" and m2["game_build_source"] == "manual",
      "%s / %s" % (m2["game_build"], m2["game_build_source"]))
check("★手动填的状态优先于日志判定",
      m2["state"] == "works" and m2["state_source"] == "manual",
      "%s / %s" % (m2["state"], m2["state_source"]))

entry3 = {"game_build": "   ", "loader_version": None, "mod_scope": " Eastern_Sun ",
          "manual_state": "bogus"}
m3 = po.merge_manual(entry3, obs)
check("只填空白的手动值视同没填（回落到观测）",
      m3["game_build_source"] == "none", m3["game_build_source"])
check("非法的手动状态视同没填（回落到观测）",
      m3["state_source"] == "observed", m3["state_source"])
check("模组名首尾空白被去掉", m3["mod_scope"] == "Eastern_Sun", repr(m3["mod_scope"]))

print("\n=== 手填原值不能被观测值覆盖掉 ===")
# `game_build` 是「最终显示什么」，手填原值另存为 `manual_game_build`。
# 少了后者，界面编辑框只能拿显示值回填 —— 于是「看一眼就把观测值
# 固化成手填值」，用户再也改不回「跟随日志」。
check("★手填游戏版本原值单独保留",
      m2["manual_game_build"] == "build 92777", repr(m2["manual_game_build"]))
check("★没手填时原值是空串（不是 None，前端好判）",
      m["manual_game_build"] == "" and m["manual_loader_version"] == "",
      "%r / %r" % (m["manual_game_build"], m["manual_loader_version"]))
check("★手填模组原值保留",
      m3["manual_mod_scope"] == "Eastern_Sun", repr(m3["manual_mod_scope"]))
# 反例：手填 loader 为空时，显示值来自日志，但原值必须仍是空
m4 = po.merge_manual({"game_build": "", "loader_version": "", "mod_scope": "",
                      "manual_state": None}, obs)
check("★显示值取自日志时，手填原值仍为空",
      m4["loader_version"] == "1.3.1-beta" and m4["manual_loader_version"] == "",
      "%r vs 原值 %r" % (m4["loader_version"], m4["manual_loader_version"]))


def main():
    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
