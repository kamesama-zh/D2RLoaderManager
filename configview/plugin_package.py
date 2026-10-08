# -*- coding: utf-8 -*-
"""插件包识别：把一个包（文件夹 / zip 解出来的目录）按规则归组成条目。

对应需求确认稿第 8 节 A3 / A6 / A7。这是「导入」的核心：
旧实现只接受**单个 dll 文件**，文件夹和 zip 都不支持（A12 的根因）。

## 包形态（实测 `for d2rloader` 43 个样本）

**① 平铺**（多数）：dll / mpq / toml / README 直接放一层。
```
item-quality-backgrounds/
    d2rl-item-quality-backgrounds.dll
    d2rl-item-quality-backgrounds.mpq/     ← mpq 目录形态
    README.txt
```

**② 自带目录树**（如`Regression`）：顶层是`plugins/` 与 `config/`。
```
Regression/
    plugins/d2rl-regression.dll
    plugins/d2rl-regression.mpq/data/...    ← 目录再往下是资源，不进
    config/regression.toml
```

**递归上限两层**（用户 2026-10-07 拍板）：实测最深的包就是 ②；
再往下是 mpq / sprite 内部资源，递归进去只会把上百个 sprite 当「文件」。

## 归组主键

去掉 `d2rl-` 前缀、去分隔符后的词干（`plugin_rules.normalize_stem`），
所以 `chronicle ground flag/` 里的 `d2rl-chronicle-ground-flag.dll` 能配上
（实测 39/43，剩 4 个靠规则模块补映射）。

## 不猜

任何条目如果规则表匹配不上，`kind` 就是 `None` / `json` / `txt` 这类
「待判定」值，**如实报给用户**，不按猜测分配去向。
"""
import os

from .plugin_manager import is_plugin_file
from .plugin_rules import (KIND_ATTACHED, KIND_CONFIG, KIND_DOC,
                           KIND_PRIMARY, MAX_DEPTH, classify_file,
                           normalize_stem, rule_for)

#: 包里要忽略的东西：备份、隐藏文件、说明文档之外的杂项
IGNORE_NAMES = {"__MACOSX", ".DS_Store", "Thumbs.db"}

#: 剥「外壳目录」的最大层数（防呆；正常包最多一两层外壳）。
MAX_WRAPPER_STRIP = 8


def _is_mz(path):
    """文件头两字节是不是 `MZ`（真 PE / dll）。纯函数，不抛。"""
    try:
        with open(path, "rb") as f:
            return f.read(2) == b"MZ"
    except OSError:
        return False


def _wrapper_root(pkg_dir):
    """剥掉「外壳目录」：包根下**只有唯一一个子目录**时，那层目录没有语义，
    真正的包根在它里面。循环下剥，可处理 `A/B/config/x.toml` 这种两层外壳。

    ## 为什么需要（2026-10-08 monsterdisplay.zip 实测）

    解压后临时目录下只有 `monsterdisplay/` 一个目录，往里才是 `plugins/`
    与 `config/`。扫描从临时目录起步：depth=1 遇到 `monsterdisplay/`，
    depth=2 遇到 `plugins/` 与 `config/` —— 但此处 `depth < max_depth`
    （`2 < 2`）为假，**不再下钻**，于是 dll / toml 一个都没进 items，
    `packages` 与 `unmatched` 双空，界面显示「导入 0 个文件」。

    剥一层外壳 = 把有限的深度预算花在**有语义的层**（plugins/config）上，
    而不是打包时顺手多套的那层。

    ## 为什么剥外壳不会误伤

    - 只在「本层唯一子项、是目录、且不是 mpq 目录」时才下剥。正常包本层都
      有多个条目（平铺的 dll+mpq+README；自带目录树的 plugins+config），
      直接返回原目录，行为与修复前完全一致。
    - 目录名**不参与** target 判定（target 由每个文件的扩展名规则决定，
      见 `_build_entry`），所以下剥只增加可达深度，不会改变任何文件的归属。
    - mpq 目录形态是**附属物本体**（整目录收下、绝不下钻），必须排除在
      「外壳」之外，否则会把 mpq 当外壳吃进去。
    """
    cur = pkg_dir
    for _ in range(MAX_WRAPPER_STRIP):
        try:
            names = [n for n in sorted(os.listdir(cur))
                     if n not in IGNORE_NAMES and not n.startswith(".")]
        except OSError:
            break
        if len(names) != 1:
            break
        child = os.path.join(cur, names[0])
        if not os.path.isdir(child):
            break
        if classify_file(names[0], True)["kind"] == KIND_ATTACHED:
            # mpq 目录形态：它是附属物本体，不能当外壳吃掉
            break
        cur = child
    return cur


def scan_package(pkg_dir, rules, max_depth=MAX_DEPTH):
    """扫一个包目录，返回归组结果。

    返回：
    ```
    {
      "packages": [        # 一个包可能产出多条（自带目录树时）
        {
          "stem": "d2rl-item-quality-backgrounds",  # 归组主键
          "display_stem": "d2rl-item-quality-backgrounds.dll",  # 本体文件名
          "kind": "primary" | "primary-patches",
          "target": "plugins" | "patches",
          "items": [ {"role","path","shape","size","target"} ... ],
          "readme": "README.txt" 或 None,
          "readme_text": "...",       # 前 300 字，供界面展示
          "unmatched": [ {"name","reason"} ],   # ★ 如实报出，不猜
        }
      ],
      "unmatched": [...],   # 包级别无法归组的（如整个包没 dll 也没 json）
    }
    ```

    **不移动、不复制任何文件** —— 只读地判断该怎么摆。
    """
    result = {"packages": [], "unmatched": []}
    if not os.path.isdir(pkg_dir):
        result["unmatched"].append(
            {"name": os.path.basename(pkg_dir), "reason": "不是文件夹"})
        return result

    # ★ 剥掉打包时顺手多套的外壳目录，把深度预算留给人有语义的层。
    #   （详见 `_wrapper_root` 的文档：monsterdisplay.zip「导入 0 个文件」的根因）
    root = _wrapper_root(pkg_dir)
    items = _collect(root, max_depth)
    if not items:
        result["unmatched"].append(
            {"name": os.path.basename(pkg_dir), "reason": "包里没有可识别的文件"})
        return result

    # ---- 先把 README 摘出来（它是说明，不是插件的一部分）----
    # ★ `readme_path` 必须一起带出去：导入时要把 README **复制进库**，
    # 光有名字没用（实测：只记名字 → 导入后库里没有 README 文件）。
    readme_name = None
    readme_path = None
    readme_text = ""
    for it in items:
        if it["kind"] == KIND_DOC:
            readme_name = it["name"]
            readme_path = it["path"]
            readme_text = _read_text(it["path"])[:300]
            it["role"] = KIND_DOC
            break

    # ---- 按 stem 归组 ----
    groups = {}
    for it in items:
        if it["kind"] == KIND_DOC:
            continue
        key = it["stem"]
        groups.setdefault(key, []).append(it)

    built = []
    for stem, group in groups.items():
        pkg = _build_entry(stem, group, rules, readme_name,
                            readme_text, readme_path)
        if pkg is None:
            result["unmatched"].append({
                "name": group[0]["name"],
                "reason": "规则表里找不到匹配规则（不猜，如实报出）"})
        else:
            built.append(pkg)

    # ---- 附属组并入本体组（A7：配置名/附属物名常与插件名不同名）----
    # 实测：`AutoGoldPickup.dll` 配的是 `gold-pickup-range.toml` ——
    # 词干不同，按词干分组会被拆成两条。实测 43 个样本里多个如此。
    # 规则：**包里只有一个本体**时，所有「没有本体的附属组」都并进它；
    # 有多个本体时不并（猜不出该归谁，如实保持分开）。
    hosts = [p for p in built if p["kind"] == KIND_PRIMARY]
    auxes = [p for p in built if p["kind"] == "auxiliary"]
    if len(hosts) == 1 and auxes:
        host = hosts[0]
        for aux in auxes:
            host["items"].extend(aux["items"])
            host["unmatched"].extend(aux["unmatched"])
    result["packages"] = hosts + [p for p in built
                                 if p["kind"] not in ("primary", "auxiliary")]
    # 只有一个本体时附属组已并入 host；多个本体时附属组保持独立列出。
    if len(hosts) != 1:
        result["packages"].extend(auxes)
    return result


def _collect(pkg_dir, max_depth):
    """列出包里要处理的文件（最多 `max_depth` 层，深度 1 = 顶层）。"""
    out = []
    base_depth = pkg_dir.rstrip(os.sep).count(os.sep)

    def walk(cur, depth):
        if depth > max_depth:
            return
        try:
            names = sorted(os.listdir(cur))
        except OSError:
            return
        for fn in names:
            if fn in IGNORE_NAMES or fn.startswith("."):
                continue
            p = os.path.join(cur, fn)
            isd = os.path.isdir(p)
            c = classify_file(fn, isd)

            if isd and c["kind"] == KIND_ATTACHED:
                # mpq **目录形态**（实测存在）：本体附属物，整个目录收下，
                # **绝不下钻**（里面是上百个 sprite，钻进去是噪音）。
                pass
            elif isd:
                # 其它目录：下钻一层再看。
                # 实测包可能是 `sub/config/x.toml` 这种多一层的情况，
                # 只认固定目录名会漏掉。深度上限 `max_depth` 就是防线——
                # 不会无限递归进 mpq 内部。
                if depth < max_depth:
                    walk(p, depth + 1)
                continue
            else:
                # 无后缀文件按MZ 头判定：真 dll 就是「去掉 .dll」的形态
                if c["kind"] == "noext" and _is_mz(p):
                    c["kind"] = KIND_PRIMARY
                    c["same_stem"] = True

            it = dict(c)
            it.update({"name": fn, "path": p, "dir": p,
                       "shape": "dir" if isd else "file",
                       "size": _dir_size(p) if isd else _file_size(p)})
            out.append(it)

    walk(pkg_dir, 1)
    return out


def _build_entry(stem, group, rules, readme_name, readme_text,
                 readme_path=None):
    """把一组同 stem 的文件按规则拼成一条包记录。

    返回 `None` 表示「规则表匹配不上」——调用方要如实报出，**不猜**。
    """
    entry = {"stem": stem, "items": [], "unmatched": [],
             "readme": readme_name, "readme_text": readme_text,
             "readme_path": readme_path,
             "display_stem": None, "kind": None, "target": None}

    for it in group:
        kind = it["kind"]
        target = None
        role = None
        if kind in (KIND_PRIMARY, "json"):
            # 查规则时**必须用它自己的扩展名**，不能写死 `.json` ——
            # 否则 dll 会被当成 json 去查规则，命中 patches 模块那条，
            # 于是 dll 被判成「进 patches/」（实测踩过：`item-quality-backgrounds`
            # 的 dll 一度被判成 patches，28 个 plugins 类全变patches）。
            ext = it.get("ext") or ""
            if ext == ".json":
                # json 有两种归属：**patches 类是本体**（json 进 patches/），
                # 另一部分 json 是配置文件（进 config/）。都交给规则表定。
                r = (rule_for(rules, KIND_PRIMARY, ".json")
                     or rule_for(rules, KIND_CONFIG, ".json"))
            else:
                # 无后缀但 MZ 头确认是 dll → **按 `.dll` 查规则**。
                # 否则 ext 是空串，规则表里 `.dll`/`.json` 全对不上，
                # 本体会被判成「未匹配」（实测：`AttackSpeedUncap` 直接消失）。
                r = rule_for(rules, KIND_PRIMARY, ext or ".dll")
            if r:
                target, role = r["target"], r["role"]
                it["kind"] = r["kind"]
                if r["kind"] == KIND_PRIMARY and entry["display_stem"] is None:
                    entry["display_stem"] = it["name"]
                    entry["kind"] = KIND_PRIMARY
                    entry["target"] = target
            else:
                entry["unmatched"].append({
                    "name": it["name"],
                    "reason": ("json 既不匹配本体规则也不匹配配置规则（不猜）"
                               if ext == ".json"
                               else "本体 %s 未匹配到规则（不猜）" % ext)})
                continue
        elif kind == KIND_ATTACHED:
            r = rule_for(rules, KIND_ATTACHED, it["ext"])
            if r:
                target, role = r["target"], r["role"]
            else:
                entry["unmatched"].append(
                    {"name": it["name"],
                     "reason": "附属物 %s 未匹配到规则" % it["ext"]})
                continue
        elif kind == KIND_CONFIG:
            r = rule_for(rules, KIND_CONFIG, it["ext"])
            if r:
                target, role = r["target"], r["role"]
            else:
                entry["unmatched"].append(
                    {"name": it["name"],
                     "reason": "配置 %s 未匹配到规则" % it["ext"]})
                continue
        elif kind == "txt":
            # txt 也有两种归属（D2RLoader 配置表 / 游戏数据表 data\global\excel\）。
            # 由规则表定，**不猜**。
            r = (rule_for(rules, KIND_ATTACHED, ".txt")
                 or rule_for(rules, KIND_CONFIG, ".txt"))
            if r:
                target, role = r["target"], r["role"]
                it["kind"] = r["kind"]
            else:
                entry["unmatched"].append(
                    {"name": it["name"], "reason": "txt 未匹配到规则（不猜）"})
                continue
        else:
            # nested_zip / None：包内嵌套 zip 或认不出的东西 —— 如实报出
            entry["unmatched"].append({
                "name": it["name"],
                "reason": "规则表未能判定该文件角色（%s）" % (kind or "未知")})
            continue

        it["role"] = role
        it["target"] = target
        entry["items"].append(it)
        if kind == KIND_PRIMARY and entry["display_stem"] is None:
            entry["display_stem"] = it["name"]
            entry["kind"] = kind
            entry["target"] = target

    if entry["display_stem"] is None:
        # 没有本体 → 这组不是插件（如只有 txt 附属物）
        entry["kind"] = "auxiliary"
        entry["target"] = entry["items"][0]["target"] if entry["items"] else None
    return entry


def _read_text(path, limit=4096):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return ""


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _dir_size(path):
    total = 0
    for dp, dn, fn in os.walk(path):
        for f in fn:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total