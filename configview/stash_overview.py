# -*- coding: utf-8 -*-
"""仓库分页与存货：**只读体检**（2026-11-21）。

## 为什么要这个模块

四个插件各自记「东西放第几页 / 哪些不要动」，但**四套页号坐标并存**：

| 插件 | 键 | 坐标 |
|---|---|---|
| auto-organize | `categoryPages[].first/last` | 共享仓库页，**1 起**、含端点 |
| stash-quick-pages | `buttons.N.page` | 共享仓库页，1 起 |
| bulk-currency-deposit | `page_rules[].page` / `sdk_page` | 共享仓库页（32 位） |
| bulk-currency-deposit | `page_candidates` | **原生页 0..255** |
| gold-pet | `deposit_page` | **原生页 0 起**；`499` = 交给模组决定的哨兵 |

于是玩家改一个页号要先猜自己在哪套坐标里；而三件事**没有任何插件会报**：
跨插件共用同一页段、快捷按钮的页号跟分类页脱节、黑名单散在四处只有两份生效。

这里把四份配置读进来**统一换算成"共享仓库第 N 页"**，把冲突算清楚，交给界面显示。
纯函数、**只读**（`overview()` 前后不写任何文件，测试里有 md5 前后比对）。

## 与插件自检的分工（重要）

插件侧已经有 `page-space` / `CONFLICT:` / `deposit-check`，但：

- `deposit-check` 是**游戏内控制台命令**，启动器没有通道去调；
- `page-space` 那行只写日志，而且实测在本机打出 `pages=unknown`（配置明明可解析）。

所以**启动器自己算**，不读日志、不调命令。插件日志只用来当"期望值"对账
（`tests/test_stash_overview.py` 里的 10 对 / 5 条就是取自 2026-11-21 01:13 的真实日志）。

## 页数来源

`config/d2rloader.toml` 的 `5 + [d2rcore.stash] add_shared_tabs`（本机 995+5=1000）。
读不到就返回 `total=None`：**不阻止编辑、也不假报越界**（界面显示"页数未知"）。
"""
import json
import os

#: 四个插件在 `config/` 下的配置文件名。
#: 改名前请同步 `configview/player_options_builtin/` 里的 `target`
#: （测试会校验这两处一致，防止某天悄悄对不上）。
PLUGIN_FILES = {
    "auto": "d2rl-auto-organize.json",
    "bulk": "ruffneckk-bulk-currency-deposit.toml",
    "gold": "gold-pet.toml",
    "quick": "d2rl-stash-quick-pages.toml",
}

#: 原生页上限（`page_candidates` / `deposit_page` 用）
NATIVE_MAX = 255
#: gold-pet 的"交给模组决定"哨兵值
GOLD_SENTINEL = 499

#: 冲突等级 → 给界面用的措辞（与 `docs/提示分级约定-2026-10-31.md` 的三档对应：
#: 写坏/非法 = error（重试也没用，必须改）；重叠/跨界/双开 = warn（玩家自己就能改）；
#: 未同步 = warn（措辞用"可能"）。
LEVEL_ERROR = "error"
LEVEL_WARN = "warn"
LEVEL_INFO = "info"


# ---------------------------------------------------------------------------
# 读文件（带 BOM 容错；任何读失败都变成一条 error 冲突，不抛异常）
# ---------------------------------------------------------------------------
def _read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw[:3] == b"\xef\xbb\xbf":       # 带 BOM 的 TOML/json 会让解析器直接失败
        raw = raw[3:]
    return raw.decode("utf-8", "replace")


def _load_json(path):
    return json.loads(_read_text(path))


def _load_toml(path):
    """用标准库 tomllib（Python 3.11+）。旧版无 tomllib 时抛错由调用方兜住。"""
    import tomllib
    return tomllib.loads(_read_text(path))


def file_meta(path):
    try:
        st = os.stat(path)
    except OSError:
        return {"path": path, "exists": False, "size": 0, "mtime": ""}
    import time
    return {"path": path, "exists": True, "size": st.st_size,
            "mtime": time.strftime("%Y-%m-%d %H:%M:%S",
                                   time.localtime(st.st_mtime))}


# ---------------------------------------------------------------------------
# 共享页总数
# ---------------------------------------------------------------------------
def shared_page_total(d2rloader_toml):
    """`5 + [d2rcore.stash] add_shared_tabs`。返回 `(total|None, 说明)`。

    读不到/值不合法就返回 `None` —— 上层据此**跳过越界校验**，而不是拿一个
    猜出来的数字去报"越界"（假报比不报更糟）。
    """
    if not d2rloader_toml or not os.path.isfile(d2rloader_toml):
        return None, "d2rloader.toml 不存在"
    try:
        doc = _load_toml(d2rloader_toml)
    except Exception as e:               # noqa: BLE001  解析失败按"未知"处理
        return None, "d2rloader.toml 解析失败：%s" % e
    try:
        n = int(((doc.get("d2rcore") or {}).get("stash") or {})
                .get("add_shared_tabs"))
    except (TypeError, ValueError):
        return None, "没有 [d2rcore.stash] add_shared_tabs"
    if n < 0 or n > 100000:
        return None, "add_shared_tabs 值不合理：%r" % n
    return 5 + n, "5 + add_shared_tabs(%d)" % n


# ---------------------------------------------------------------------------
# 页号解析（bulk 的四种写法都认，与插件一致）
# ---------------------------------------------------------------------------
def _ints(text):
    """从一段文本里按出现顺序取出所有整数（"505,507,509" → [505,507,509]）。"""
    out, cur = [], ""
    for ch in str(text):
        if ch.isdigit():
            cur += ch
        elif cur:
            out.append(int(cur))
            cur = ""
    if cur:
        out.append(int(cur))
    return out


def _span(vals):
    """一组页号 → `(start, end, non_contiguous)`；空返回 `(None, None, False)`。

    ⚠ 只用来处理"列出来的页号"（`pages=[...]` / `"505,507,509"`）。
    **纯区间写法 `"505-509"` 不能走这里** —— 它字符串里只有两个端点数字，
    按"个数是否等于跨度"判会得出"不连续"的错误结论（5 页被当成 2 页）。
    """
    if not vals:
        return None, None, False
    lo, hi = min(vals), max(vals)
    non_contig = len(set(vals)) != (hi - lo + 1)
    return lo, hi, bool(non_contig)


def _is_pure_range(text):
    """`"505-509"` / `"505~509"` / `"505..509"`（只有两个端点、用区间符号连）→ True。"""
    import re
    return bool(re.match(r"^\s*\d+\s*(?:-|–|—|~|\.\.)+\s*\d+\s*$", str(text or "")))


def _str_span(text):
    vals = _ints(text)
    if not vals:
        return None, None, False
    if len(vals) == 1:
        return vals[0], vals[0], False
    if _is_pure_range(text) and len(vals) == 2:
        return min(vals), max(vals), False      # 纯区间：本来就是连续的
    return _span(vals)                          # 逗号列表：按实际列出判断


def parse_page_spec(rule):
    """把一条规则里的页号写法解析成区间。

    四种写法（与 bulk 1.25 一致）：
      - `page = 505`              → 单页
      - `page + page_end`         → 区间（**并存时优先**，与插件一致）
      - `page = "505-509"` 等     → 字符串区间（已 deprecated，但行为不变）
      - `pages = [505,506]`       → 直接列页号

    返回 `{start, end, form, non_contiguous, raw, ambiguous}`；认不出 start/end 为 None。
    `ambiguous=True` 表示"同时存在多种写法"，界面要提示玩家（写回时容易互相覆盖）。
    """
    if not isinstance(rule, dict):
        return {"start": None, "end": None, "form": "bad", "non_contiguous": False,
                "raw": "", "ambiguous": False}
    page, page_end, pages = rule.get("page"), rule.get("page_end"), rule.get("pages")
    forms = []
    if page is not None:
        forms.append("int" if isinstance(page, int) else "str")
    if page_end is not None:
        forms.append("page_end")
    if pages is not None:
        forms.append("pages")
    ambiguous = len(forms) > 1

    # ① page + page_end：插件里"两个数字键"优先级最高（page 是字符串时取它的首个页号）
    if isinstance(page_end, int) and page is not None:
        if isinstance(page, int):
            a, b = page, page_end
        else:
            vals = _ints(page)
            a, b = (vals[0] if vals else page_end), page_end
        return {"start": min(a, b), "end": max(a, b), "form": "page_end",
                "non_contiguous": False, "raw": "%s..%d" % (page, page_end),
                "ambiguous": ambiguous}
    # ② pages 数组（不连续时如实标出来：界面不能把它当连续区间画）
    if isinstance(pages, list) and pages:
        vals = [x for x in pages if isinstance(x, int)]
        a, b, nc = _span(vals)
        return {"start": a, "end": b, "form": "pages", "non_contiguous": nc,
                "raw": str(pages), "ambiguous": ambiguous}
    # ③ page 单独（数字=单页；字符串=区间/列表，插件已标 deprecated）
    if isinstance(page, int):
        return {"start": page, "end": page, "form": "int", "non_contiguous": False,
                "raw": str(page), "ambiguous": ambiguous}
    if page is not None:
        a, b, nc = _str_span(page)
        return {"start": a, "end": b, "form": "str", "non_contiguous": nc,
                "raw": str(page), "ambiguous": ambiguous}
    return {"start": None, "end": None, "form": "none", "non_contiguous": False,
            "raw": "", "ambiguous": ambiguous}


def _overlap(a1, b1, a2, b2):
    """两个闭区间是否有交集。任一端 None 视为"不确定"，不参与判定。"""
    if None in (a1, b1, a2, b2):
        return False
    return max(a1, a2) <= min(b1, b2)


def _shared(span):
    """区间 → 给玩家看的文字（共享仓库坐标系）。"""
    a, b = span.get("start"), span.get("end")
    if a is None:
        return "（无页号）"
    if a == b:
        return "第 %d 页" % a
    return "%d–%d 页" % (a, b)


# ---------------------------------------------------------------------------
# 四份配置 → 归一化结构
# ---------------------------------------------------------------------------
def _auto_view(cfg):
    pages = []
    for i, c in enumerate(cfg.get("categoryPages") or [] if isinstance(
            cfg.get("categoryPages"), list) else []):
        if not isinstance(c, dict):
            continue
        a, b = c.get("first"), c.get("last")
        if not (isinstance(a, int) and isinstance(b, int)):
            continue
        pages.append({"i": i, "key": str(c.get("key") or ""),
                      "start": min(a, b), "end": max(a, b)})
    sources = cfg.get("blacklistSources")
    # 页级黑名单（auto 1.91.0 新增）：整页退出整理。缺省=空=旧行为。
    excluded = [x for x in (cfg.get("excludedPages") or []) if isinstance(x, int)]
    return {
        "enabled": bool(cfg.get("enabled")),
        "excluded_pages": excluded,
        "strategy": cfg.get("strategy") or "",
        "page_offset": cfg.get("uiPageOffset"),
        "pages": pages,
        "deposit_on": bool(cfg.get("depositAfterOrganize")),
        "deposit_max": cfg.get("depositMaxItems"),
        "blacklist_own": [str(x) for x in (cfg.get("deposit_blacklist_codes") or [])],
        "blacklist_local": [str(x) for x in (cfg.get("blacklist") or [])],
        "blacklist_sources": [str(x) for x in (sources or [])]
        if isinstance(sources, list) else [],
    }


def _bulk_view(cfg):
    dep = cfg.get("deposit") if isinstance(cfg.get("deposit"), dict) else {}
    rules = []
    for i, r in enumerate(cfg.get("page_rules") or [] if isinstance(
            cfg.get("page_rules"), list) else []):
        span = parse_page_spec(r)
        rules.append({"i": i, "span": span,
                      "codes": len((r or {}).get("codes") or []) if isinstance(r, dict) else 0,
                      "patterns": len((r or {}).get("patterns") or [])
                      if isinstance(r, dict) else 0})
    return {
        "enabled": bool(dep.get("enabled")),
        "target_page": dep.get("target_page"),
        "sdk_page": dep.get("sdk_page"),
        "sdk_span": dep.get("sdk_page_span"),
        "sdk_fallback": bool(dep.get("sdk_fallback")),
        "candidates": [x for x in (dep.get("page_candidates") or []) if isinstance(x, int)],
        "rules": rules,
        "use_goldpet_filter": bool(dep.get("use_goldpet_filter")),
        "whitelist_mode": bool(dep.get("whitelist_mode")),
        # 统一键两种落点都认（插件侧文档对路径表述不一致，见可用性评估 C1）
        "blacklist_own": [str(x) for x in (dep.get("deposit_blacklist_codes")
                                           or cfg.get("deposit_blacklist_codes") or [])],
        "blacklist_legacy": [str(x) for x in (dep.get("blacklist_codes") or [])],
    }


def _gold_view(cfg):
    return {
        "enabled": bool(cfg.get("use_filter", True)),
        "deposit_on": bool(cfg.get("deposit_to_stash")),
        "deposit_page": cfg.get("deposit_page"),
        "step_delay": cfg.get("deposit_step_delay_ms"),
        "blacklist_own": [str(x) for x in (cfg.get("deposit_blacklist_codes") or [])],
        "blacklist_legacy": [x.strip() for x in
                             str(cfg.get("deposit_blacklist") or "").split(",")
                             if x.strip()],
    }


def _quick_view(cfg):
    """按钮：TOML 里 `[buttons.0]` 解析出来是**嵌套表** `{"buttons": {"0": {...}}}`，
    不是扁平键 `"buttons.0"`；另兼容 `[[buttons]]` 数组表写法。"""
    buttons = []
    sec = cfg.get("stash-quick-pages") if isinstance(
        cfg.get("stash-quick-pages"), dict) else {}
    raw = cfg.get("buttons")
    pairs = []
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                pairs.append((int(k), v))
            except (TypeError, ValueError):
                continue
    elif isinstance(raw, list):
        pairs = [(i, v) for i, v in enumerate(raw)]
    for idx, v in pairs:
        if not isinstance(v, dict):
            continue
        page = v.get("page")
        buttons.append({"i": idx, "label": str(v.get("label") or ""),
                        "page": page if isinstance(page, int) else None,
                        "color": v.get("color") or ""})
    buttons.sort(key=lambda b: b["i"])
    return {"enabled": bool(sec.get("enabled")),
            "page_count": sec.get("page_count"),
            "buttons": buttons}


# ---------------------------------------------------------------------------
# 黑名单对账（own / legacy / effective）
# ---------------------------------------------------------------------------
def _recon(own, legacy, local=None):
    """黑名单对账。`effective` = own ∪ legacy ∪ local 的去重条数。

    为什么要带 `local`：auto 的 `blacklist`（"永不整理"）跟"不存仓库"不同口径，
    **不能**并进存库名单，但它确实是生效中的整理黑名单 —— 所以单独计数并计入
    `effective`，这样启动器显示的数字才能跟插件日志里的 `effective=81` 对上。
    """
    own, legacy, local = list(own or []), list(legacy or []), list(local or [])
    eff = {x.lower() for x in own} | {x.lower() for x in legacy} \
        | {x.lower() for x in local}
    return {"own": len(own), "legacy": len(legacy), "local": len(local),
            "effective": len(eff)}


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
_MUTEX_NAME = "D2RRL-Deposit-Owner"      # 互斥版插件（auto ≥1.90.1 / bulk ≥1.25.1）内置


def _dll_file_version(path):
    """读 DLL 的 FileVersion → `"1.25.1"`；读不到返回 None（纯标准库 ctypes）。"""
    try:
        import ctypes
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buf):
            return None
        val = ctypes.c_void_p()
        ln = ctypes.c_uint()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(val), ctypes.byref(ln)):
            return None
        dw = ctypes.cast(val, ctypes.POINTER(ctypes.c_uint32 * 13)).contents
        # VS_FIXEDFILEINFO：[2]=dwFileVersionMS、[3]=dwFileVersionLS
        ms, ls = int(dw[2]), int(dw[3])
        return "%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16)
    except Exception:                    # noqa: BLE001  版本读不到不该挡体检
        return None


def plugin_versions(config_dir):
    """三个插件 DLL 的版本 + **互斥标记**（2026-11-21，给存货卡的徽标用）。

    互斥标记 = DLL 二进制里能搜到 UTF-16 的互斥名 `D2RRL-Deposit-Owner`
    （存货互斥与重试熔断那次加的）。auto ≥1.90.1 / bulk ≥1.25.1 都带；
    gold 不参与互斥（它是旁观者），恒为 False。
    """
    pdir = os.path.join(os.path.dirname(os.path.abspath(config_dir or "")),
                        "plugins")
    out = {}
    needle = _MUTEX_NAME.encode("utf-16-le")
    for role, fn in (("auto", "d2rl-auto-organize.dll"),
                     ("bulk", "d2rl-ruffneckk-bulk-currency-deposit.dll"),
                     ("gold", "d2rl-gold-pet.dll")):
        p = os.path.join(pdir, fn)
        installed = os.path.isfile(p)
        ver = _dll_file_version(p) if installed else None
        mutex = False
        if installed and role in ("auto", "bulk"):
            try:
                with open(p, "rb") as f:
                    mutex = needle in f.read()
            except OSError:
                pass
        out[role] = {"version": ver, "installed": installed, "mutex": mutex}
    return out


def overview(config_dir, d2rloader_toml=None, plugin_files=None):
    """读四份配置 + d2rloader.toml，返回归一化视图与冲突清单（**只读**）。

    `config_dir`：`<scope>/config`（即 `scopes.Scope.config_dir`）。
    `d2rloader_toml`：共享页总数来源；不传就用 `config_dir/d2rloader.toml`。
    """
    files = dict(PLUGIN_FILES if plugin_files is None else plugin_files)
    if not d2rloader_toml:
        d2rloader_toml = os.path.join(config_dir or "", "d2rloader.toml")

    total, total_src = shared_page_total(d2rloader_toml)
    conflicts = []
    meta = {}
    raw = {}

    def _err(code, level, title, detail, **extra):
        item = {"code": code, "level": level, "title": title, "detail": detail}
        item.update(extra)
        conflicts.append(item)

    for role, name in files.items():
        path = os.path.join(config_dir or "", name)
        meta[role] = file_meta(path)
        if not meta[role]["exists"]:
            _err("file_missing", LEVEL_ERROR, "找不到配置文件：%s" % name,
                 "%s 不存在，这个插件的数据无法核对。" % path, plugin=role)
            raw[role] = {}
            continue
        try:
            raw[role] = (_load_json(path) if name.lower().endswith(".json")
                         else _load_toml(path))
        except Exception as e:           # noqa: BLE001  坏文件要如实报
            _err("file_broken", LEVEL_ERROR, "配置文件读不出来：%s" % name,
                 "%s —— 插件也会读不出来，请先用文件编辑器检查。" % e, plugin=role)
            raw[role] = {}

    auto = _auto_view(raw.get("auto") or {})
    bulk = _bulk_view(raw.get("bulk") or {})
    gold = _gold_view(raw.get("gold") or {})
    quick = _quick_view(raw.get("quick") or {})

    # ---- ★ 2026-11-22：auto 1.93/1.94 的混页模式（allowMixedPages）----
    # 配置里显式开启、且 DLL 版本 ≥1.93.0（老版本不认识这个键，写了也不生效）
    # 才算混页真的开着。
    def _ver_ge(v, want):
        try:
            got = tuple(int(x) for x in str(v or "").split("."))
            return got >= want
        except (ValueError, TypeError):
            return False
    auto_ver = (plugin_versions(config_dir).get("auto") or {}).get("version") or ""
    mixed_on = bool((raw.get("auto") or {}).get("allowMixedPages")) and         _ver_ge(auto_ver, (1, 93, 0))
    # ★ 1.94.0 的页允许集合判定：物品的目标区间覆盖当前页就保留 ——
    #   **多分类共用同一页段在 1.94 下是合法共存**（不再"先命中者生效"）。
    #   配置里连键都还没有的 1.94 用户（默认行为即如此）也按共存算。
    auto_194 = _ver_ge(auto_ver, (1, 94, 0))

    # ---- ① auto 自身区间重叠（插件只 WARN，先命中者生效）----
    # ★ 1.93.0 混页模式：区间组互斥被旁路 —— 重叠区间是**有意共存**，
    #   "先命中者生效/白配"的警告不再成立，降为 info 并说明语义。
    pages = auto["pages"]
    for i in range(len(pages)):
        for j in range(i + 1, len(pages)):
            p, q = pages[i], pages[j]
            if _overlap(p["start"], p["end"], q["start"], q["end"]):
                shared_lo = max(p["start"], q["start"])
                shared_hi = min(p["end"], q["end"])
                if mixed_on:
                    _err("auto_overlap", LEVEL_INFO,
                         "自动整理：分类页区间重叠（混页模式下共存）",
                         "%s（第 %d–%d 页）与 %s（第 %d–%d 页）共用第 %d–%d 页。"
                         "混页模式（allowMixedPages）开启时允许一页存多类型，"
                         "多条规则按尺寸降序压实，互不驱逐。想恢复独占语义就关掉混页。"
                         % (p["key"], p["start"], p["end"], q["key"], q["start"], q["end"],
                            shared_lo, shared_hi),
                         refs=[{"plugin": "auto", "i": p["i"]},
                               {"plugin": "auto", "i": q["i"]}])
                elif auto_194:
                    _err("auto_overlap", LEVEL_INFO,
                         "自动整理：多分类共用同一页段（1.94 支持）",
                         "%s（第 %d–%d 页）与 %s（第 %d–%d 页）共用第 %d–%d 页。"
                         "1.94.0 起一页可以共存多个分类（页允许集合判定：物品的目标"
                         "区间覆盖该页就保留，不覆盖才驱逐），不再是旧版的"
                         "「先命中者生效」。想明确声明这个行为，可在配置页打开"
                         "「混页模式」。"
                         % (p["key"], p["start"], p["end"], q["key"], q["start"], q["end"],
                            shared_lo, shared_hi),
                         refs=[{"plugin": "auto", "i": p["i"]},
                               {"plugin": "auto", "i": q["i"]}])
                else:
                    _err("auto_overlap", LEVEL_WARN, "自动整理：分类页区间重叠",
                         "%s（第 %d–%d 页）与 %s（第 %d–%d 页）共用第 %d–%d 页，"
                         "排序时**先命中者生效**，后面那条等于白配。"
                         % (p["key"], p["start"], p["end"], q["key"], q["start"], q["end"],
                            shared_lo, shared_hi),
                         refs=[{"plugin": "auto", "i": p["i"]},
                               {"plugin": "auto", "i": q["i"]}])

    # ---- ①b 混页模式状态说明（开启才提示，info 级）----
    if mixed_on:
        _err("mixed_mode", LEVEL_INFO, "自动整理：混页模式开启（allowMixedPages）",
             "1.93.0：允许一页存多类型，区间组互斥旁路，多类型按尺寸降序压实，"
             "普通组（typeId 组）之间仍独占页池。"
             "1.94.0：驱逐改为页允许集合判定 —— 物品的目标区间覆盖当前页就保留"
             "（页允许集合 = 所有覆盖该页的区间规则），不覆盖才驱逐；"
             "未识别物品统一归 other 页段（未配置则原地保留）。")

    # ---- ② bulk 兜底页横跨分类规则页 ----
    if isinstance(bulk["sdk_page"], int) and isinstance(bulk["sdk_span"], int) \
            and bulk["sdk_span"] > 0:
        lo = bulk["sdk_page"]
        hi = bulk["sdk_page"] + bulk["sdk_span"] - 1
        for r in bulk["rules"]:
            s = r["span"]
            if _overlap(lo, hi, s.get("start"), s.get("end")):
                a, b = max(lo, s["start"]), min(hi, s["end"])
                _err("bulk_span_over_rules", LEVEL_WARN, "一键存入：兜底页压住了分类页",
                     "兜底页 %d–%d 覆盖了第 %d 条规则（%s）的第 %d–%d 页，"
                     "没命中规则的物品会挤进分类页。" %
                     (lo, hi, r["i"] + 1, _shared(s), a, b),
                     refs=[{"plugin": "bulk", "i": r["i"]}])

    # ---- ③ bulk 规则之间重叠 ----
    rules = bulk["rules"]
    for i in range(len(rules)):
        for j in range(i + 1, len(rules)):
            s1, s2 = rules[i]["span"], rules[j]["span"]
            if _overlap(s1.get("start"), s1.get("end"), s2.get("start"), s2.get("end")):
                _err("bulk_rules_overlap", LEVEL_WARN, "一键存入：两条规则抢同一页",
                     "规则 #%d（%s）与 #%d（%s）有重叠，先命中的那条赢。"
                     % (i + 1, _shared(s1), j + 1, _shared(s2)))

    # ---- ④ 存货链路多家同时开启 ----
    chains = []
    if auto["deposit_on"]:
        chains.append("自动整理（整理后吸额）")
    if bulk["enabled"]:
        chains.append("一键存入（SHIFT+D）")
    if gold["deposit_on"]:
        chains.append("金宠（捡完自动存）")
    if len(chains) >= 2:
        # ★ 2026-11-21 更正：原来这里写「历史上真的打架过（200ms 重试死循环）」，那是把
        #   gold-pet × bulk 的那次事故错记到了 auto × bulk 头上。实证是：
        #   两家**都从背包取、都把游戏原生材料仓库当第一落点**（auto 吸额 /
        #   bulk `page_candidates=[4]` → 分类页 → 兜底页），互不知情时才可能重复尝试。
        #   所以这里只陈述事实，不劝玩家"只留一条"——互斥该由插件侧加。
        # ★ 2026-11-22（bulk 1.25.3 对接备忘）：两处文案更新——
        #   ① auto 的吸额搬的是**共享仓库**材料（不碰背包），目的地相同（原生材料仓库）；
        #   ② 1.25.1 起两家已有命名互斥协作（Local\D2RRL-Deposit-Owner，批级持有 +
        #      按 code 重试熔断 + 每批对账日志），同批物品不会被重复搬运。
        _err("deposit_chain_dual", LEVEL_WARN, "%d 条存货链路同时开启" % len(chains),
             "同时开着：%s。bulk（一键存入 SHIFT+D）搬的是**背包**里的材料；"
             "自动整理的吸额阶段搬的是**共享仓库**里的材料 —— 两者的目的地相同"
             "（游戏原生材料仓库）。两条链路已有互斥协作（1.25.1+，互斥对象 "
             "Local\\D2RRL-Deposit-Owner，批级持有 + 重试熔断），同一批物品不会被"
             "重复搬运；同时开启只影响搬运顺序，不影响正确性。" % "、".join(chains),
             chains=chains)

    # ---- ⑤ 快捷按钮页号与 auto 分类页脱节 ----
    # 「合法落点」不只 auto 的起始页：按钮指向一键存入的兜底页（本机 500）或某条规则页
    # 也是**有意为之**（那是跳到 bulk 的地盘），不能报成漂移 —— 误报会让玩家不信这张表。
    anchors = {p["start"] for p in pages}
    anchors |= {r["span"].get("start") for r in rules if r["span"].get("start") is not None}
    if isinstance(bulk["sdk_page"], int):
        anchors.add(bulk["sdk_page"])
    spans = [(p["start"], p["end"]) for p in pages]
    # 落在一键存入某条规则的**区间内**（不必正好是起始页）也是有意为之
    spans += [(r["span"].get("start"), r["span"].get("end")) for r in rules
              if r["span"].get("start") is not None]
    if isinstance(bulk["sdk_page"], int) and isinstance(bulk["sdk_span"], int) \
            and bulk["sdk_span"] > 0:
        spans.append((bulk["sdk_page"], bulk["sdk_page"] + bulk["sdk_span"] - 1))
    drift = []
    for b in quick["buttons"]:
        if b["page"] is None or b["page"] in anchors:
            continue
        # 落在某个已知页段**内部**（不是起点）也算有意为之 —— 多页区间里挑中间一页
        # 当按钮是常见做法，报出来会把这张表变成噪音。
        if any(_overlap(b["page"], b["page"], lo, hi) for lo, hi in spans):
            continue
        drift.append({"i": b["i"], "label": b["label"], "page": b["page"]})
    if drift:
        names = "、".join("%s→第 %d 页" % (d["label"] or ("按钮%d" % (d["i"] + 1)),
                                          d["page"]) for d in drift[:6])
        more = "（还有 %d 个）" % (len(drift) - 6) if len(drift) > 6 else ""
        _err("quick_drift", LEVEL_WARN, "仓库快捷按钮：页号跟分类页对不上",
             "这 %d 个按钮的页号不是任何分类的起始页：%s%s。"
             "按钮是手抄分类页的，改了分类就忘了改按钮时会出现"
             "「写着珠宝、点进去是药水」。" % (len(drift), names, more),
             buttons=drift)

    # ---- ⑥ 页号越界（只在总数已知时报；原生页单独按 0..255 判）----
    def _range_check(label, value, plugin, key):
        if total and isinstance(value, int) and not (1 <= value <= total):
            _err("page_out_of_range", LEVEL_ERROR, "%s 超出共享仓库页数" % label,
                 "%s = %d，而共享仓库共 %d 页（来源：%s）。插件侧会跳过这一项。"
                 % (key, value, total, total_src), plugin=plugin)

    for p in pages:
        _range_check("自动整理分类页", p["start"], "auto", "categoryPages[%d].first" % p["i"])
        _range_check("自动整理分类页", p["end"], "auto", "categoryPages[%d].last" % p["i"])
    for r in rules:
        _range_check("一键存入分类页", r["span"].get("start"), "bulk",
                     "page_rules[%d].page" % r["i"])
        _range_check("一键存入分类页", r["span"].get("end"), "bulk",
                     "page_rules[%d].page" % r["i"])
    _range_check("一键存入兜底页", bulk["sdk_page"], "bulk", "sdk_page")
    for b in quick["buttons"]:
        _range_check("快捷按钮页号", b["page"], "quick", "buttons.%d.page" % b["i"])

    for x in bulk["candidates"]:
        if not (0 <= x <= NATIVE_MAX):
            _err("native_out_of_range", LEVEL_ERROR, "候选页超出原生页范围",
                 "page_candidates 里有 %d，原生页只有 0–255（4 = 材料页）。" % x,
                 plugin="bulk")
    gp = gold["deposit_page"]
    if isinstance(gp, int) and gp != GOLD_SENTINEL and not (0 <= gp <= NATIVE_MAX):
        _err("native_out_of_range", LEVEL_ERROR, "金宠存库页号超出原生页范围",
             "deposit_page = %d：原生页只有 0–255（2 = 材料页），"
             "499 才是「交给模组决定」。" % gp, plugin="gold")

    # ---- ⑦ 写法歧义（多种写法并存 → 写回时容易互相覆盖）----
    for r in rules:
        s = r["span"]
        if s.get("ambiguous"):
            _err("ambiguous_page_spec", LEVEL_WARN, "一键存入：同一条规则有多种页号写法",
                 "规则 #%d 同时写了 %s。插件按 page+page_end 优先，"
                 "但另一套写法还留在文件里，改动时容易只改到一半。"
                 % (r["i"] + 1, s.get("raw")), plugin="bulk")

    # ---- ⑧ 跨插件共用同一页段（两个插件都不报，只有这里能看到）----
    for p in pages:
        for r in rules:
            s = r["span"]
            if _overlap(p["start"], p["end"], s.get("start"), s.get("end")):
                _err("page_overlap_cross", LEVEL_WARN, "自动整理与一键存入共用同一页",
                     "自动整理分类 %s（第 %d–%d 页）与一键存入规则 #%d（%s）重叠，"
                     "两边都会往这几页写东西。" % (p["key"], p["start"], p["end"],
                                                  r["i"] + 1, _shared(s)))

    # ---- 黑名单对账（不是冲突，是"你到底有几份在生效"）----
    auto_legacy = []
    if "deposit" in auto["blacklist_sources"]:
        auto_legacy = bulk["blacklist_legacy"]
    blacklist = {
        "auto": _recon(auto["blacklist_own"], auto_legacy,
                       auto["blacklist_local"]),
        "bulk": _recon(bulk["blacklist_own"], bulk["blacklist_legacy"]),
        "gold": _recon(gold["blacklist_own"], gold["blacklist_legacy"]),
        "notes": {
            "auto": "own = 本配置 deposit_blacklist_codes；legacy = 从一键存入继承"
                    "（blacklistSources 含 deposit 才生效）；local = 本配置 blacklist"
                    "（永不整理，与存库不同口径，仅计入 effective）",
            "bulk": "own = 统一键 deposit_blacklist_codes；legacy = 原键 blacklist_codes",
            "gold": "own = deposit_blacklist_codes 数组；legacy = deposit_blacklist 逗号串",
        },
    }

    counts = {}
    for c in conflicts:
        counts[c["code"]] = counts.get(c["code"], 0) + 1

    return {
        "ok": True,
        "config_dir": config_dir or "",
        "page_space": {"total": total, "total_known": total is not None,
                       "source": total_src},
        "files": meta,
        "plugins": {"auto": auto, "bulk": bulk, "gold": gold, "quick": quick},
        "blacklist": blacklist,
        "plugin_versions": plugin_versions(config_dir),
        "conflicts": conflicts,
        "counts": counts,
        "total_conflicts": len(conflicts),
    }
