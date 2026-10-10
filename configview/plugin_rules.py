# -*- coding: utf-8 -*-
"""插件包导入规则：模块化的规则表（可拼接、可扩展）。

## 为什么是「模块 + 规则」而不是代码里的 if-else

需求确认稿第8 节定的方案：**猜的那一步交给离线 AI，运行时只做确定性匹配**。

- 运行时**不读README 去猜**「这插件的文件该放哪」—— 猜错会静默把插件
  装坏（游戏能启动但界面全花），比「没装进去」更难排查。
- 规则由**离线 AI 读技能**生成本模块里的 JSON，运行时读它做匹配。
  以后出现新的导入方式，只需让 AI 生成一个新模块丢进 `rules/` 目录，
  **不改一行代码** 就能支持 —— 这就是「可拼接」的含义。

## 模块格式（`rules/*.json`）

```json
{
  "module": "d2rl-standard",
  "version": 1,
  "priority": 10,
  "description": "标准 D2RLoader 插件包：dll 进 plugins/，mpq 跟随，配置独立命名",
  "evidence": "README 原文：Copy xxx.dll and the xxx.mpq folder into: <game>\\d2rloader\\plugins\\",
  "rules": [
    {"kind": "primary", "match": {"ext": ".dll"},
     "target": "plugins", "role": "本体",
     "evidence": "第 1 步：Copy xxx.dll ... into <game>\\d2rloader\\plugins\\"},
    {"kind": "attached", "match": {"ext": ".mpq", "same_stem": true},
     "target": "plugins", "role": "附属物",
     "evidence": "第 2 步：and the xxx.mpq folder"},
    {"kind": "config", "match": {"ext": ".toml"},
     "target": "config", "role": "配置",
     "evidence": "第 3 步：d2rloader\\config\\xxx.toml"}
  ]
}
```

**硬约束（防止 AI 生成没依据的规则混进来）**：
每条规则**必须**有非空的 `evidence`（README 原文出处）——
没有就**拒绝加载该模块**并报出是哪一条。理由：规则一旦生效就会
自动搬文件，没依据的规则等于让程序闷声做错事。

## 拼接规则

- 同目录所有 `.json` 都加载，**按`priority` 升序**（小的先加载）。
- 同一 `module` 名重复出现 → 视为版本更新，**取priority 更大的**，
  并在 `merged_from` 里记下来源文件名。
- 不同 module 的规则**按顺序追加**，不覆盖 —— 这样「通用规则 + 特例规则」
  可以共存（后加载的特例规则排在后面，匹配时先命中先用）。
- 任何单条规则非法 → **整个模块拒绝加载**，不做「部分加载」——
  半套规则比没有规则更危险。

## 运行时怎么用

`plan_package()` 拿到一个包（文件夹 / zip 解出来的目录），
对每个顶层条目查规则表决定它是什么、该去哪。**匹配不到就如实报
「未识别」，绝不按猜测处理。**
"""
import json
import os

from .plugin_manager import normalize_name

# 规则的 kind（角色）
KIND_PRIMARY = "primary"      # 本体：dll，决定插件启停
KIND_ATTACHED = "attached"    # 附属物：mpq，跟随本体同进同出
KIND_CONFIG = "config"        # 配置：toml / json，进 config/
KIND_DOC = "doc"              # 说明：README 等，不搬但要读
KINDS = (KIND_PRIMARY, KIND_ATTACHED, KIND_CONFIG, KIND_DOC)

# 说明文档的**已知文件名前缀**（A5，2026-10-10）
#
# ⚠️ 以前只认 `readme` 一个前缀，于是中文名说明**根本进不了库** —— 实测
# `自动拾取入库插件.zip` 里的 `使用说明.md` 被判成 unmatched（`readme: null`），
# 用户在插件库里看不到这个包的中文说明。
#
# 下列名字**全部有真实样本出处**（不是猜的）：
#   readme      ← `实验用插件包\for d2rloader\*\readme.txt`（37 个包）
#   readme-中文 ← FloatingDamage-1.5.2-esr2-ESR.zip 的 `README-中文.md`（已被前缀覆盖）
#   使用说明    ← 自动拾取入库插件.zip `使用说明.md`、物品信息扫描导出插件.zip `使用说明.txt`
#
# ★ 为什么**不**改成「所有 .md/.txt 都算说明」（看着更通用，实测会错）：
#   同批样本里 `自动填充腰带auto-belt-refill-main.zip` 带着 `CMakeLists.txt`
#   （构建脚本），一刀切会把它当成说明；`lvlprest.txt` / `wwctc.txt` 这类
#   **游戏数据表**也会被误吞（它们是 data 目标，不是文档）。
#   所以宁可只认清单里的名字，认不出就如实报「未识别」。
DOC_NAME_PREFIXES = (
    "readme",       # README.md / readme.txt / README-中文.md
    "使用说明",      # 使用说明.md / 使用说明.txt
    "安装说明",
    "使用手册",
    "说明",         # 说明.txt / 说明文档.md
    "读我",
)


def _is_doc_name(low):
    """文件名（已转小写、含扩展名）是不是一份已知说明文档。"""
    return any(low.startswith(p) for p in DOC_NAME_PREFIXES)

# 已知的目标子目录（与 `importer.py` 的常量保持一致）
TARGET_PLUGINS = "plugins"
TARGET_CONFIG = "config"
TARGET_PATCHES = "patches"
#: 游戏**根目录**下的 data/ —— 不是 d2rloader 里的子目录。
#: 实测依据：`whirlwindctcchance/readme.txt` 写 'txt' + 'data\global\excel\wwctc.txt'，
#: 即插件要读的游戏数据表，放在游戏根下而非 d2rloader 下。
TARGET_DATA = "data"
TARGETS = (TARGET_PLUGINS, TARGET_CONFIG, TARGET_PATCHES, TARGET_DATA)

# 递归深度上限：顶层 + 顶层子目录 = 两层（用户 2026-10-07 拍板）。
# 实测样本里最深的包是 `Regression`（顶层下有 plugins/ 与 config/），两层刚好够用；
# 再往下是 mpq / sprite 的内部资源，递归进去只会把上百个 sprite 当「文件」抓进来。
MAX_DEPTH = 2


class RuleError(ValueError):
    """规则模块非法。**整个模块拒绝加载**，不做部分加载。"""


# --------------------------------------------------------------------------
# 纯函数：判定单个文件是什么
# --------------------------------------------------------------------------

def normalize_stem(name):
    """文件名去分隔符后的归一词干，用于「同名不同写法」归组。

    **复用 `plugin_manager.normalize_name`**（去 `d2rl-` 前缀 + 只留小写
    字母数字），再剥掉扩展名。三个动作都要，缺一个就配不上：

    - 去分隔符：`chronicle ground flag` ↔ `chronicle-ground-flag`
    - 去 `d2rl-` 前缀：`d2rl-chronicle-ground-flag.dll` ↔ `chronicle ground flag`
      —— 实测 43 个样本里有 4 个是这种加前缀的变体（`StashSearch` /
      `chronicle ground flag` / `item-quality-backgrounds` /
      `mercenary drop on hire`）
    - 剥扩展名：`normalize_name` 会把扩展名一起留下（`autogoldpickupdll`），
      不剥的话 dll 与同名 mpq 配不上

    实测覆盖 39/43，剩下 4 个靠规则模块补映射（见需求稿 8.8 第 2 条）。
    """
    s = normalize_name(name)
    # `normalize_name` 不剥扩展名，这里按去扩展名后的词干重算一次
    stem = os.path.splitext(os.path.basename(name))[0]
    return normalize_name(stem) or s


def classify_file(name, is_dir=False):
    """不看内容、只按名字判断这个顶层条目属于哪一类。

    纯函数，便于单测直接断言。返回 dict：
    `{kind, ext, stem, same_stem}`；认不出时 `kind=None`。

    ⚠️ **无扩展名的 dll 也要认**（2026-10-07 实测）：D2RLoader 停用插件的
    方式就是去掉 `.dll` 后缀，所以包里出现「无后缀但 MZ 头」的文件是常态。
    这里靠调用方传入的 `probe` 判定（见 `package.py`），本函数只管名字。
    """
    base = os.path.basename(name)
    if is_dir:
        low = base.lower()
        if low.endswith(".mpq"):
            # mpq **目录形态**（实测两个都存在，这是真事）
            return {"kind": KIND_ATTACHED, "ext": ".mpq",
                    "stem": normalize_stem(base), "same_stem": True,
                    "shape": "dir"}
        # 已知的目标目录名（自带目录树的包）
        if low in TARGETS:
            return {"kind": "container", "ext": "", "stem": low,
                    "same_stem": False, "shape": "dir"}
        return {"kind": None, "ext": "", "stem": normalize_stem(base),
                "same_stem": False, "shape": "dir"}
    low = base.lower()
    ext = os.path.splitext(low)[1]
    stem = normalize_stem(base)
    if _is_doc_name(low):
        return {"kind": KIND_DOC, "ext": ext or ".txt", "stem": stem,
                "same_stem": False, "shape": "file"}
    if ext == ".dll":
        return {"kind": KIND_PRIMARY, "ext": ".dll", "stem": stem,
                "same_stem": True, "shape": "file"}
    if ext == ".mpq":
        # mpq **文件形态**
        return {"kind": KIND_ATTACHED, "ext": ".mpq", "stem": stem,
                "same_stem": True, "shape": "file"}
    if ext in (".toml",):
        return {"kind": KIND_CONFIG, "ext": ".toml", "stem": stem,
                "same_stem": False, "shape": "file"}
    if ext == ".json":
        # json 有两种归属：patches 类是本体、配置类归 config。
        # 交给规则模块区分，这里不猜。
        return {"kind": "json", "ext": ".json", "stem": stem,
                "same_stem": False, "shape": "file"}
    if ext == ".txt":
        # txt 有两种归属（实测）：D2RLoader 配置表，或插件读的游戏数据表
        # （`data\global\excel\*.txt`）。**交给规则模块区分，这里不猜**。
        return {"kind": "txt", "ext": ".txt", "stem": stem,
                "same_stem": False, "shape": "file"}
    if ext == ".zip":
        # 包内嵌套 zip：不是插件本体，如 `MultiMercenary Act IV.zip`
        return {"kind": "nested_zip", "ext": ".zip", "stem": stem,
                "same_stem": False, "shape": "file"}
    if ext == "":
        # 无扩展名：**可能是**「去掉 .dll 的停用态 dll」，但也可能什么都不是。
        # 是否真是 dll 由调用方按 `MZ` 头判定后回填，本函数只管名字。
        return {"kind": "noext", "ext": "", "stem": stem,
                "same_stem": False, "shape": "file"}
    return {"kind": None, "ext": ext, "stem": stem,
            "same_stem": False, "shape": "file"}


# --------------------------------------------------------------------------
# 规则模块的加载与合并
# --------------------------------------------------------------------------

def validate_module(data, filename="<内存>"):
    """校验一个模块的合法性。**不合法就抛 `RuleError`**（不返回布尔）。

    校验项：
    1. 顶层必须有 `rules` 列表
    2. 每条规则的 `kind` 必须是已知角色
    3. 每条规则的 `target` 必须落在已知子目录里
    4. **每条规则必须有非空 `evidence`** —— 硬约束，见模块文档
    """
    if not isinstance(data, dict):
        raise RuleError("%s：顶层必须是对象" % filename)
    rules = data.get("rules")
    if not isinstance(rules, list) or not rules:
        raise RuleError("%s：rules 必须是非空数组" % filename)
    name = data.get("module") or os.path.splitext(os.path.basename(filename))[0]
    for i, r in enumerate(rules):
        tag = "%s#rules[%d]" % (name, i)
        if not isinstance(r, dict):
            raise RuleError("%s：规则必须是对象" % tag)
        kind = r.get("kind")
        if kind not in KINDS:
            raise RuleError("%s：kind=%r 不在已知角色 %s 内"
                            % (tag, kind, list(KINDS)))
        target = r.get("target")
        if target not in TARGETS:
            raise RuleError("%s：target=%r 不在已知子目录 %s 内"
                            % (tag, target, list(TARGETS)))
        if not (r.get("evidence") or "").strip():
            # 没有出处 = 没依据 = 可能让程序闷声搬错文件。拒绝。
            raise RuleError("%s：缺少 evidence（README 原文出处）" % tag)
    return {"module": name, "version": data.get("version", 1),
            "priority": int(data.get("priority", 100)),
            "description": data.get("description", ""),
            "evidence": data.get("evidence", ""),
            "rules": rules}


def load_modules(rules_dir):
    """加载 `rules_dir` 下所有 `.json` 模块，合并成一份规则表。

    **不抛异常**：单个模块非法就跳过它并记进 `skipped`，
    其余模块照常生效 —— 一个坏文件不该让整个功能不可用。
    调用方应把 `skipped` 如实显示给用户（看不见就等于没发生过）。

    返回 `{modules, rules, skipped}`。
    """
    modules, skipped = [], []
    if not os.path.isdir(rules_dir):
        return {"modules": [], "rules": [], "skipped": []}
    for fn in sorted(os.listdir(rules_dir)):
        if not fn.lower().endswith(".json"):
            continue
        path = os.path.join(rules_dir, fn)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            skipped.append({"file": fn, "error": "读取失败：%s" % e})
            continue
        try:
            m = validate_module(data, fn)
        except RuleError as e:
            skipped.append({"file": fn, "error": str(e)})
            continue
        m["file"] = fn
        modules.append(m)

    # 同名 module 取 priority 大的（版本更新），记录被覆盖的来源
    by_name = {}
    for m in modules:
        old = by_name.get(m["module"])
        if old is None or m["priority"] >= old["priority"]:
            if old is not None:
                m["merged_from"] = old.get("merged_from", []) + [old["file"]]
            by_name[m["module"]] = m
        else:
            old.setdefault("merged_from", []).append(m["file"])
    ordered = sorted(by_name.values(), key=lambda m: (m["priority"], m["module"]))

    rules = []
    for m in ordered:
        for r in m["rules"]:
            rr = dict(r)
            rr["_module"] = m["module"]
            rules.append(rr)
    return {"modules": ordered, "rules": rules, "skipped": skipped}


def rule_for(rules, kind, ext=None, target=None):
    """在规则表里找一条匹配给定角色/扩展名的规则。

    **找不到就返回 `None`，绝不猜。** 调用方必须如实报「未识别」——
    这是整套方案的核心承诺（详见模块文档开头）。
    """
    for r in rules:
        if r.get("kind") != kind:
            continue
        m = r.get("match") or {}
        if ext is not None and m.get("ext") and m["ext"].lower() != ext.lower():
            continue
        if target is not None and r.get("target") != target:
            continue
        return r
    return None