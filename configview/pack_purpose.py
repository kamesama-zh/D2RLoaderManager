# -*- coding: utf-8 -*-
"""包级用途分类器（T3，D2 决策「双轨：标记优先，其次内容」）。

## 解决什么问题

拖进来的一个压缩包，启动器必须回答「它是干什么的」——装错地方比不装更糟：

- 整合包（modpack）→ 走「整合包」页的对齐链路
- ESR 本体（esr-body）→ 走 loader 安装/升级链路
- 插件包（plugins）→ 走「插件」页导入链路
- 过滤器包（filters）→ 走「过滤器」页导入链路

此前只有**成员级**分类（`importer._member_kind`：这个文件是插件还是配置），
**包级用途**靠玩家拖到哪个页面来定 —— 拖错页就装错地方，而界面从不拦。

## D2 决策的三层判定

| 顺序 | 依据 | 行为 |
|---|---|---|
| 1 | 包内 `pack.json` 的 `purpose` 字段 | **直接按声明执行**，不再推断 |
| 2 | 包内特征文件（`modinfo.json` / `esr_launcher_manifest.json` / `plugins/*.dll` / `LootFilters/sources.json`） | 按特征判定；结果与拖入页不一致时提示一次 |
| 3 | 都失败 | 弹窗列可选目标，玩家手选 |

第 2 层的判定规则**可解释**：每个用途对应一组特征锚点，结果里带回
「凭什么这么判」（`evidence`），确认弹窗直接展示，玩家不是对着一个黑盒结论点确定。

`purpose` 取值与 `tools/build_pack.PURPOSES` 对齐：
`modpack` / `esr-body` / `plugins` / `filters` / `unknown`。
"""
import json
import os

#: 与 tools/build_pack.PURPOSES 一致（那边打包、这边识别，必须同一套词表）
PURPOSES = ("modpack", "esr-body", "plugins", "filters")
UNKNOWN = "unknown"

#: 包内自描述标记（build_pack 打包时写进第 0 个 zip 条目）
MARKER_NAME = "pack.json"

#: 各用途的**内容特征锚点**（D2 第 2 层）。
#: 每条 = (特征文件相对路径前缀/名字, 置信度权重)。
#: 权重用于多特征同时命中时挑证据最强的一个，不参与"是否命中"的判断。
SIGNALS = {
    "modpack": (
        ("manifest.json", 3),        # 整合包清单（发布包必有）
        ("mods/", 1),                # 受管 mod 子树
        ("d2rloader/config/", 1),    # 根级配置子树
    ),
    "esr-body": (
        ("D2RLoader.exe", 3),        # loader 本体三件套（官方包特征）
        ("D2RCore.dll", 3),
        ("d2rloader.mpq", 2),
    ),
    "plugins": (
        ("d2rloader/plugins/", 3),   # 插件目录
        ("config/", 1),              # 配套 toml 常在 config/
        ("patches/", 1),
    ),
    "filters": (
        ("LootFilters/sources.json", 3),   # 过滤器清单
        ("LootFilters/", 2),
    ),
}

#: 特征锚点之外，包级还可以引用 modinfo.json（mod 自描述，属于 modpack 侧）
MODINFO_NAME = "modinfo.json"


class classify_result(dict):
    """只是给返回值一个可读类型名；结构见 `classify()`。"""


def _norm(name):
    return str(name or "").replace("\\", "/")


def _scan_purpose_from_doc(doc):
    """从已解析的 pack.json 提 purpose。非法值返回 (None, 原值)。"""
    if not isinstance(doc, dict):
        return None, None
    v = doc.get("purpose")
    if isinstance(v, str) and v.strip().lower() in PURPOSES:
        return v.strip().lower(), v
    return None, v


def classify_from_names(names, *, marker_doc=None, drag_page=None):
    """按**包内相对路径列表**做用途判定（纯函数，zip/目录两态共用）。

    - `names`：包内全部成员的相对路径（`/` 分隔）。
    - `marker_doc`：`pack.json` 已解析内容（None = 包里没有）。
    - `drag_page`：玩家拖到了哪个页面（`plugins` / `filters` / `align` /
      `mods` / ...，None = 程序化调用）。只用于**不一致提示**，不参与判定。

    返回::

        {
          "purpose": "plugins" | ... | "unknown",
          "how": "marker" | "content" | "none",
          "evidence": "d2rloader/plugins/…",   # how=content 时给出最强证据
          "markerPurpose": "…",                # 包里写了但非法时的原值
          "conflict": "…",                     # 与拖入页不一致时的一句话说明
        }
    """
    names = [_norm(n) for n in (names or []) if _norm(n)]
    low = [n.lower() for n in names]
    name_set = set(low)

    # ---- 第 1 层：标记优先 ----
    if marker_doc is not None:
        purpose, raw = _scan_purpose_from_doc(marker_doc)
        if purpose:
            out = classify_result(purpose=purpose, how="marker",
                                  evidence=MARKER_NAME,
                                  markerPurpose=purpose, conflict="")
            # ★ 按声明执行 = 不看拖到哪（D2 第 1 层语义），不挂冲突提示
            return out
        # 有标记但值非法 → 记下来，继续走内容判定
        marker_invalid = raw
    else:
        marker_invalid = None

    # ---- 第 2 层：内容特征 ----
    best, best_score, best_ev = None, 0, ""
    for purpose, sigs in SIGNALS.items():
        score, ev = 0, ""
        for anchor, w in sigs:
            hit = False
            if anchor.endswith("/"):
                hit = any(n.startswith(anchor) for n in low)
            else:
                # 特征文件：按**完整相对路径或文件名**匹配（zip 根部）
                hit = anchor.lower() in name_set or \
                    any(n.split("/")[-1] == anchor.lower() and "/" not in
                        n[:len(n) - len(anchor)] for n in low)
            if hit:
                score += w
                if w > 0 and (not ev or len(anchor) > len(ev)):
                    ev = anchor
        if score > best_score:
            best, best_score, best_ev = purpose, score, ev
    # modinfo.json 是 modpack 侧的强特征（独立于上面的小循环，避免
    # 「score==0 才加」的分支把已命中的 modpack 覆盖掉）。
    # ★ 任意深度都算：modinfo.json 跟着 mod 目录走（`mods/X/modinfo.json`），
    #   只认根部会漏掉所有真实的整合包/单独 mod 包。
    if best_score < 3:
        has_modinfo = any(n.split("/")[-1] == MODINFO_NAME for n in low)
        if has_modinfo:
            # 有 modinfo 但别的特征更强（≥3）→ 尊重更强证据；否则判 modpack
            if best is None or best == "modpack" or best_score < 2:
                best, best_score, best_ev = "modpack", max(best_score, 2) + 1, \
                    MODINFO_NAME if best != "modpack" else best_ev
    if best and best_score >= 2:
        out = classify_result(purpose=best, how="content",
                              evidence=best_ev or best_score,
                              markerPurpose=marker_invalid, conflict="")
        return _attach_conflict(out, drag_page)

    # ---- 第 3 层：都失败 ----
    out = classify_result(purpose=UNKNOWN, how="none", evidence="",
                          markerPurpose=marker_invalid, conflict="")
    return _attach_conflict(out, drag_page)


def _attach_conflict(out, drag_page):
    """拖入页与判定结果不一致 → 给一句话提示（D2：提示一次，不静默）。"""
    page = str(drag_page or "").strip().lower()
    if not page or out["purpose"] == UNKNOWN:
        return out
    # scope key 形如 `plugin:<mod>` / `global` / `mod:<name>` —— 取冒号前
    # 的前缀判页别；`global` 属于插件页（全局插件），`mod:` 是模组页。
    page_head = page.split(":", 1)[0]
    page_map = {
        "plugins": "plugins", "plugin": "plugins", "global": "plugins",
        "filters": "filters", "lootfilters": "filters", "filter": "filters",
        "align": "modpack", "remote": "modpack", "pack": "modpack",
        "mods": None, "mod": None,     # 模组页收多种包，不判冲突
        "import": None, "home": None,
    }
    want = page_map.get(page_head, page_map.get(page))
    if want is None or want == out["purpose"]:
        return out
    zh = {"modpack": "整合包", "esr-body": "ESR 本体", "plugins": "插件",
          "filters": "过滤器"}
    out["conflict"] = ("这个包按内容看是%s包，但你拖到了%s页 —— "
                       "装到哪以这里的选择为准。"
                       % (zh.get(out["purpose"], out["purpose"]),
                          zh.get(want, page)))
    return out


def classify_from_zip(zip_path, *, drag_page=None):
    """对一个 zip 包做用途判定（7z/rar 走不了 zipfile，由调用方先解包）。"""
    import zipfile
    marker_doc = None
    names = []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            n = _norm(info.filename)
            if n.endswith("/"):
                continue
            names.append(n)
        if MARKER_NAME in set(n.lower() for n in names):
            try:
                with z.open(MARKER_NAME) as f:
                    marker_doc = json.load(f)
            except (OSError, ValueError, KeyError):
                marker_doc = None
    return classify_from_names(names, marker_doc=marker_doc,
                               drag_page=drag_page)


def classify_from_dir(dir_path, *, drag_page=None):
    """对一个已解包目录做用途判定（7z/rar 解包后的临时目录）。"""
    marker_doc = None
    marker = os.path.join(dir_path, MARKER_NAME)
    if os.path.isfile(marker):
        try:
            with open(marker, "r", encoding="utf-8") as f:
                marker_doc = json.load(f)
        except (OSError, ValueError):
            marker_doc = None
    names = []
    for base, _dirs, files in os.walk(dir_path):
        for fn in files:
            rel = os.path.relpath(os.path.join(base, fn), dir_path)
            names.append(_norm(rel))
    return classify_from_names(names, marker_doc=marker_doc,
                               drag_page=drag_page)
