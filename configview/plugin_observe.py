# -*- coding: utf-8 -*-
"""从运行日志里读出插件的「实测表现」（第 3 节第 4/5/6 条的数据来源）。

## 这个模块解决什么

需求稿第 3 节第 4 条要显示三个版本维度、第 5 条要分「能用 / 不能用 /
还不知道」三态。实测结论（第 1.1.2 节）决定了这三态**不能自动可靠判定**：

> 同一个 `extended-act-level-ids` 在同一套游戏 + 同一套 loader 下，
> 换个模组就从「接受」变成「拒绝」。插件**从不声明**自己适配哪个版本。

所以本模块**只做观察，不做判断**。它把日志里能读到的事实按条记下来：

- 某次运行、某个模组下，这个插件**被接受**了（`build=92777` 之类自报信息）
- 或者**被拒绝**了（`fingerprint mismatch; plugin refused`）

判定规则由调用方或界面决定，本模块只给`records`。这样「判定口径变了」
不用动解析逻辑。

## 日志格式（实测样本，2026-10-06）

接受：
```
[2026-10-06 08:20:03.101] [INFO] Extended Act Level IDs 1.0.0 ... native fingerprint accepted; build=92777
```

拒绝：
```
[2026-10-05 05:33:39.000] [ERROR] 拒绝：central act resolver fingerprint mismatch; plugin refused.
```

两种措辞都见过（英文 / 中文），所以正则都收。

## 为什么「没有日志」必须是第三态而不是「不能用」

把「没测过」显示成「不能用」，用户会以为插件坏了而删掉它 —— 不可逆。
所以 `state_from_records()` 对空记录返回 `unknown`，且 `ST_UNKNOWN` 是
`import_file` 的默认值。
"""
import os
import re

# ---------- 状态三态（与 plugin_library 共用同一套字面量） ----------
ST_WORKS = "works"
ST_BROKEN = "broken"
ST_UNKNOWN = "unknown"

STATE_LABELS = {ST_WORKS: "能用", ST_BROKEN: "不能用", ST_UNKNOWN: "还不知道"}

# ---------- 日志行格式 ----------

#: 一行日志的时间戳：`[2026-10-06 08:20:03.101]`
#:
#: **不用 `^` 锚定**，因为实测日志带 UTF-8 BOM（`ef bb bf`），第一行开头是
#: `\ufeff[2026-...`，锚定会让**整份日志的第一行被丢掉**。实测踩过：
#: `item-quality-backgrounds.log` 的第一行正是唯一的 ERROR 拒绝记录，
#: 丢了它整个插件被判成「还不知道」——把明确的失败说成未知，比误报
#: 「不能用」还糟（用户不会去查，问题就一直挂着）。
_TS_RE = re.compile(r"\[(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})")

#: 级别。实测接受是 INFO、拒绝是 ERROR，但也有插件把自己的拒绝写成 WARNING，
#: 所以判定不只看级别，**以关键字为准**。
_LEVEL_RE = re.compile(r"\]\s*\[(INFO|WARN|WARNING|ERROR|CRITICAL)\]", re.I)

#: 接受。实测有**两种**措辞，缺一不可：
#:
#:   ... native fingerprint accepted; build=92777        （做字节指纹校验的插件）
#:   AutoOrganize: loaded.                （不校验指纹的插件，2026-10-06 实测）
#:
#: 后者容易漏：`auto-organize` 全程 6 行日志都是 INFO 描述，收尾才一句
#: `loaded.`，只认 `accepted` 会把它判成「还不知道」——而它其实加载成功了。
_ACCEPT_RE = re.compile(r"\baccepted\b|接受", re.I)

#: 「加载完成」的第二种措辞。三个约束缺一不可，否则会误判：
#:   ① `\bloaded\b` 不能被 `unloaded` 命中 → 用 `(?<!un)loaded`
#:   ② `D2RCore v1.3.1-beta (Release) loaded.` 说的是 loader 自己不是插件 → 排除
#:   ③ `safety-check ... failed` 之类已经在拒绝正则里，这里不重复管
_ACCEPT_LOADED_RE = re.compile(r"(?<!un)\bloaded\b", re.I)
_NOT_PLUGIN_RE = re.compile(r"D2RCore", re.I)

#: 拒绝。实测样本：
#:   central act resolver fingerprint mismatch; plugin refused.
#:   拒绝：...
#: 注意 `refused` 与 `mismatch` 是**两个独立信号**—— 有的插件只写
#: `fingerprint mismatch` 不写 `refused`，有的反过来。任一命中即算拒绝。
_REJECT_RE = re.compile(r"\brefused\b|\breject(?:ed|ing)?\b|拒绝|"
                        r"fingerprint\s+mismatch|did\s+not\s+match", re.I)

#: 插件自报的游戏构建号：`build=92777` / `build-name=92777`
_BUILD_RE = re.compile(r"build(?:-name)?\s*[=:]\s*(\d+)", re.I)

#: 插件自报的游戏版本：`version=3.2.0` / `D2R version: 3.2.0`
_GAMEVER_RE = re.compile(r"\bversion\s*[=:]\s*(\d+(?:\.\d+)+)", re.I)

#: 主日志里 D2R 本体自报：`D2R version: 3.3.93787.`
_GAME_LOGIN_RE = re.compile(r"D2R\s+version\s*[=:]\s*([0-9.]+)", re.I)

#: 主日志里 loader 自报：`D2RLoader v1.3.1-beta`
_LOADER_RE = re.compile(r"D2RLoader\s+v?([0-9][0-9A-Za-z.\-]*)", re.I)

#: 主日志里的插件清单位置：`69 plugins loaded`
_LOADED_COUNT_RE = re.compile(r"(\d+)\s+plugins\s+loaded", re.I)

#: 主日志里的单条插件记录：`[PLUGIN]     Gold Pickup Range 1.2.0 by yinyin333333 [mod]`
#: 末尾的 `[mod]` / `[global]` 说明这条来自哪一层 —— 这是**唯一能直接读出
#: 模组归属**的地方，比从目录名反推可靠。
_PLUGIN_LINE_RE = re.compile(
    r"\[PLUGIN\]\s+(?P<name>.+?)\s+(?P<ver>\d+(?:\.\d+)*)"
    r"(?:\s+by\s+(?P<author>\S+))?"
    r"(?:\s+\[(?P<layer>mod|global)\])?\s*$", re.I)


def parse_log_line(line):
    """解析一行日志，返回一条记录 dict；这行不含版本/接受拒绝信息则返回 None。

    返回的 dict：
    ```
    {"date": "2026-10-06", "time": "08:20:03", "ts": 1759...,
     "level": "INFO", "verdict": "works"|"broken",
     "build": "92777"|None, "game_version": "3.2.0"|None,
     "text": 原始行}
    ```
    `verdict` 为 None 表示这行既没说接受也没说拒绝。
    """
    if not line:
        return None
    m = _TS_RE.search(line)
    if not m:
        return None
    lm = _LEVEL_RE.search(line)
    level = (lm.group(1).upper() if lm else "")
    # 判定顺序很重要：**先查拒绝**。实测有插件在同一行里既写
    # `fingerprint mismatch` 又出现 `accepted` 字样（例如
    # "rejected: legacy accepted interface"），先查接受会把它误判成能用。
    if _REJECT_RE.search(line):
        verdict = ST_BROKEN
    elif _ACCEPT_RE.search(line):
        verdict = ST_WORKS
    elif _ACCEPT_LOADED_RE.search(line) and not _NOT_PLUGIN_RE.search(line):
        verdict = ST_WORKS
    else:
        verdict = None
    bm = _BUILD_RE.search(line)
    gv = _GAMEVER_RE.search(line)
    return {
        "date": m.group(1),
        "time": m.group(2),
        "ts": _epoch(m.group(1), m.group(2)),
        "level": level,
        "verdict": verdict,
        "build": bm.group(1) if bm else None,
        "game_version": gv.group(1) if gv else None,
        "text": line.strip()[:400],
    }


def _epoch(date_str, time_str):
    """`2026-10-06` + `08:20:03` → Unix 秒。解析不了返回 0。

    **不能用 `datetime.strptime` 的 locale 无关假设**：它对非法日期会抛
    异常，而日志是被外部程序写的、格式不保证。解析不了就当 0，让排序
    退化成「文件顺序」，而不是让整个函数崩掉。
    """
    try:
        import calendar
        import time as _t
        y, mo, d = (int(x) for x in date_str.split("-"))
        hh, mm, ss = (int(x) for x in time_str.split(":"))
        return int(_t.mktime((y, mo, d, hh, mm, ss, 0, 0, -1)))
    except Exception:
        return 0


def read_plugin_log(log_path):
    """读单个插件日志，返回按时间排好的记录列表（无时间戳的行丢弃）。

    读不出来（文件不存在 / 不是文件 / 权限）返回 `[]`，**不抛异常** ——
    观测失败不该让整个列表接口挂掉。
    """
    if not log_path or not os.path.isfile(log_path):
        return []
    out = []
    try:
        # `utf-8-sig`：实测日志带 BOM（`ef bb bf`）。用 `utf-8` 会把 BOM
        # 当成正文的一部分留在行首，配合 `^` 锚定就会丢第一行。
        # `utf-8-sig` 在有 BOM 时剥掉、没有时按 utf-8 处理，两种都对。
        with open(log_path, "r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                rec = parse_log_line(line)
                if rec is not None:
                    out.append(rec)
    except OSError:
        return []
    out.sort(key=lambda r: r["ts"])
    return out


def state_from_records(records):
    """按记录判定三态。**只看最后一条有结论的记录**。

    - 无任何结论 → `unknown`（还不知道）。**不是** `broken`。
    - 最后一条是接受 → `works`
    - 最后一条是拒绝 → `broken`

    「只看最后一条」而不是「多数投票」：实测同一个插件在同一套环境下
    反复出现「接受、接受、拒绝、接受」，多数投票会掩盖最近这次失败
    —— 而最近这次才是用户下次启动会遇到的情况。
    """
    verdict = None
    for r in records or []:
        v = r.get("verdict") if isinstance(r, dict) else None
        if v in (ST_WORKS, ST_BROKEN):
            verdict = v
    return verdict or ST_UNKNOWN


def state_label(state):
    return STATE_LABELS.get(state or ST_UNKNOWN, STATE_LABELS[ST_UNKNOWN])


def summarize_scope_log(logs_dir):
    """从**主日志**（`d2rloader.log`）读本次运行的全局信息。

    返回：
    ```
    {"loader_version": "1.3.1-beta"|None,
     "game_version": "3.3.93787"|None,
     "plugins_loaded": 69|None,
     "layer_of": {"<插件显示名>": "mod"|"global"},
     "loaded_at": int|None}
    ```
    `layer_of` 的键是主日志里 `[PLUGIN]` 行显示的名字，值是该条来自
    模组层还是全局层 —— 这是日志里唯一直接标出「归属」的字段。
    """
    info = {"loader_version": None, "game_version": None,
            "plugins_loaded": None, "layer_of": {}, "loaded_at": None}
    p = os.path.join(logs_dir or "", "d2rloader.log")
    if not logs_dir or not os.path.isfile(p):
        return info
    last_ts = 0
    try:
        with open(p, "r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                lm = _LOADER_RE.search(line)
                if lm and info["loader_version"] is None:
                    info["loader_version"] = lm.group(1)
                gm = _GAME_LOGIN_RE.search(line)
                if gm:
                    info["game_version"] = gm.group(1).rstrip(".")
                cm = _LOADED_COUNT_RE.search(line)
                if cm:
                    info["plugins_loaded"] = int(cm.group(1))
                pm = _PLUGIN_LINE_RE.search(line)
                if pm:
                    info["layer_of"][pm.group("name").strip()] = \
                        (pm.group("layer") or "").lower()
                ts = _TS_RE.search(line)
                if ts:
                    t = _epoch(ts.group(1), ts.group(2))
                    if t > last_ts:
                        last_ts = t
    except OSError:
        return info
    info["loaded_at"] = last_ts or None
    return info


def observed_dimensions(logs_dir, plugin_log_name):
    """读某个插件在一个scope 下的实测表现，回填三维度里能读到的部分。

    `plugin_log_name` 是日志文件名（通常就是 plugin id + `.log`）。

    返回：
    ```
    {"state": "works"|"broken"|"unknown",
     "state_label": "能用"|...,
     "records": [...],
     "observed_build": "92777"|None,      # 插件自报的 build
     "observed_game_version": "3.2.0"|None,
     "loader_version": "1.3.1-beta"|None, # 来自主日志
     "game_build_of_run": "3.3.93787"|None,
     "runs": int}                          # 有结论的记录条数
    ```
    """
    records = read_plugin_log(
        os.path.join(logs_dir or "", plugin_log_name or ""))
    runs = sum(1 for r in records if r.get("verdict"))
    st = state_from_records(records)
    scope = summarize_scope_log(logs_dir)
    build = None
    gver = None
    for r in records:
        if r.get("build"):
            build = r["build"]
        if r.get("game_version"):
            gver = r["game_version"]
    return {
        "state": st,
        "state_label": state_label(st),
        "records": records[-12:],
        "observed_build": build,
        "observed_game_version": gver,
        "loader_version": scope["loader_version"],
        "game_build_of_run": scope["game_version"],
        "runs": runs,
    }


def merge_manual(entry, observed):
    """把「手动填的值」与「日志观测」合成一条最终要显示的记录。

    规则（需求稿第 6 条：**手动填的优先于**日志读出来的）：
    - 状态：`manual_state` 优先；没有则用观测的
    - 三个维度：手动填了非空值就用它，否则显示观测到的

    返回的 dict 每一项都带 `_src` 后缀标明来源（`manual` / `observed` /
    `none`），界面上可以据此提示「这个值是你手填的，不是读出来的」。
    """
    def pick(manual, obs):
        m = (manual or "").strip()
        if m:
            return m, "manual"
        o = (obs or "").strip()
        if o:
            return o, "observed"
        return "", "none"

    ms = entry.get("manual_state")
    m_state = ms if ms in (ST_WORKS, ST_BROKEN, ST_UNKNOWN) else None
    if m_state:
        state, state_src = m_state, "manual"
    else:
        state, state_src = observed.get("state") or ST_UNKNOWN, "observed"

    gv, gv_src = pick(entry.get("game_build"), observed.get("observed_build"))
    lv, lv_src = pick(entry.get("loader_version"),
                      observed.get("loader_version"))
    mod = (entry.get("mod_scope") or "").strip()
    return {
        "state": state,
        "state_label": state_label(state),
        "state_source": state_src,
        "game_build": gv, "game_build_source": gv_src,
        "loader_version": lv, "loader_version_source": lv_src,
        "mod_scope": mod,
        "mod_scope_source": "manual" if mod else "none",
        # **手填原值**（`manual_*` 三个）。上面那三项是「最终显示什么」，
        # 已被观测值回填过，原来的手填值就被覆盖掉了 —— 界面编辑框要回填
        # 的是手填原值，没有这几个字段就只能拿显示值当手填值保存，
        # 等于「看一眼就把观测值固化成手填值」。
        "manual_game_build": (entry.get("game_build") or "").strip(),
        "manual_loader_version": (entry.get("loader_version") or "").strip(),
        "manual_mod_scope": mod,
        "runs": observed.get("runs", 0),
    }
