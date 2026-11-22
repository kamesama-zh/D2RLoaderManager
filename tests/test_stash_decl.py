# -*- coding: utf-8 -*-
"""声明口径与页号校验的守卫（2026-11-21，3.3）。

## 这一层为什么值得单独钉

界面上的"能不能填"完全由声明（`player_options_builtin/*.json`）决定，而声明一旦写错，
玩家看到的不是报错，而是**一个看起来正常、其实写不进去/写错地方的输入框**：

- 金宠的 `deposit_page` 是 **0 基原生页**，`499` 是"交给模组决定"的哨兵。
  只写 `min 0 / max 999` 会放行 300 这种非法值，也会把 499 判成越界；
- 箱子页的真实上限是 `5 + add_shared_tabs`（本机 **1000**），声明里写死 999
  会把第 1000 页误判成越界；
- `d2rl-stash-quick-pages` 的 `page_count=0` 语义是"自动读共享页总数"，
  不是"按下面的按钮数量自动"——写反了玩家永远调不出正确行为；
- `deposit.target_page` 在实时配置里**根本不存在**，摆在界面上等于给一个假开关。

所以这里既钉**声明文件本身**（防被改回去），也钉**构建/校验代码**（防字段失效）。
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import player_options as po  # noqa: E402

BUILTIN = os.path.join(ROOT, "configview", "player_options_builtin")
_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))


def decl(name):
    return json.load(io.open(os.path.join(BUILTIN, name), encoding="utf-8"))


def flat(view):
    out = {}
    for g in view.get("groups") or []:
        for o in g.get("options") or []:
            out[o.get("key")] = o
    return out


# ---------------------------------------------------------------------------
# 1. 声明校验：allow / range_hint 的硬约束
# ---------------------------------------------------------------------------
def _decl_with(opt):
    return {"target": "x.toml", "title": "T",
            "groups": [{"name": "g", "options": [opt]}]}


base_opt = {"key": "k", "label": "L", "type": "number"}
check("合法 allow 通过", po.validate_decl(
    _decl_with({**base_opt, "allow": [499]})) == [])
check("★ allow 不是列表 → 拒绝",
      any("allow" in e for e in po.validate_decl(
          _decl_with({**base_opt, "allow": 499}))))
check("★ allow 空列表 → 拒绝",
      any("allow" in e for e in po.validate_decl(
          _decl_with({**base_opt, "allow": []}))))
check("★ allow 里有非整数 → 拒绝",
      any("allow" in e for e in po.validate_decl(
          _decl_with({**base_opt, "allow": [499, "x"]}))))
check("range_hint 空串 → 拒绝",
      any("range_hint" in e for e in po.validate_decl(
          _decl_with({**base_opt, "range_hint": "  "}))))
check("range_hint 正常 → 通过",
      po.validate_decl(_decl_with({**base_opt, "range_hint": "0 – 255 或 499"})) == [])

# 四份内置声明本身必须合法（坏一份就会让对应插件的配置页整页 400）
for n in ("d2rl-auto-organize.json", "ruffneckk-bulk-currency-deposit.toml.json",
          "gold-pet.toml.json", "d2rl-stash-quick-pages.toml.json"):
    errs = po.validate_decl(decl(n))
    check("内置声明合法：%s" % n, errs == [], str(errs))

# ---------------------------------------------------------------------------
# 2. 金宠 deposit_page：0–255 + 499 例外
# ---------------------------------------------------------------------------
gold_decl = decl("gold-pet.toml.json")
gold_txt = "deposit_to_stash = false\ndeposit_page = 499\n"
gold_view = flat(po.build_view(gold_txt, gold_decl))
dp = gold_view.get("deposit_page") or {}
check("★ deposit_page 是 number 且带 allow=[499]",
      dp.get("type") == "number" and dp.get("allow") == [499], str(dp.get("allow")))
check("★ deposit_page 的 max 是 255（不是 999）", dp.get("max") == 255, str(dp.get("max")))
check("deposit_page 给了 range_hint（提示里能说清「或 499」）",
      "499" in str(dp.get("range_hint") or ""), str(dp.get("range_hint")))
check("deposit_page 的 desc 说清「0 起算、不是界面页号」",
      "0 起算" in str(dp.get("desc") or "") and "界面" in str(dp.get("desc") or ""),
      str(dp.get("desc")))

# ---------------------------------------------------------------------------
# 3. 箱子页列的上限跟真实总页数走
# ---------------------------------------------------------------------------
bulk_decl = decl("ruffneckk-bulk-currency-deposit.toml.json")
bulk_txt = """[deposit]
enabled = true
sdk_page = 500
sdk_page_span = 20
page_candidates = [4]
blacklist_codes = ["x"]

[[page_rules]]
page = "505-506"
codes = ["rune"]
"""
v1000 = flat(po.build_view(bulk_txt, bulk_decl, page_total=1000))
cols = {c["key"]: c for c in (v1000.get("page_rules") or {}).get("columns") or []}
check("★ 拿到真实总数时，页号列 max = 1000（第 1000 页不再被误拒）",
      cols.get("page") or {} and cols["page"].get("max") == 1000,
      str((cols.get("page") or {}).get("max")))
v_none = flat(po.build_view(bulk_txt, bulk_decl, page_total=None))
cols_none = {c["key"]: c for c in (v_none.get("page_rules") or {}).get("columns") or []}
check("读不到总数时退回声明里的 max（不假报、也不无限放开；★ 1.25.3 页号统一规则：声明 max 已随 1..N 口径提到 1000）",
      (cols_none.get("page") or {}).get("max") == 1000,
      str((cols_none.get("page") or {}).get("max")))

sp = v1000.get("deposit.sdk_page") or {}
check("sdk_page 上限 1000 且有「共享仓库页」提示",
      sp.get("max") == 1000 and "共享仓库" in str(sp.get("range_hint") or ""),
      "%s / %s" % (sp.get("max"), sp.get("range_hint")))
pc = v1000.get("deposit.page_candidates") or {}
check("page_candidates 的说明点明「原生页 0–255、4 = 材料页」",
      "0 – 255" in str(pc.get("desc") or "") and "材料页" in str(pc.get("desc") or ""),
      str(pc.get("desc")))
bl = v1000.get("deposit.blacklist_codes") or {}
check("黑名单说明点明「与旧名单合并生效」",
      "合并" in str(bl.get("desc") or ""), str(bl.get("desc")))

# ---------------------------------------------------------------------------
# 4. 声明文件本身：删掉假键、改对页面说明
# ---------------------------------------------------------------------------
keys = [o.get("key") for g in bulk_decl.get("groups") or []
        for o in g.get("options") or []]
check("★ 声明里不再有 deposit.target_page（配置里没有这个键）",
      "deposit.target_page" not in keys, str([k for k in keys if "target" in (k or "")]))

q_decl = decl("d2rl-stash-quick-pages.toml.json")
q_view = flat(po.build_view("[stash-quick-pages]\nenabled = true\npage_count = 0\n",
                            q_decl))
qpc = q_view.get("stash-quick-pages.page_count") or {}
qdesc = str(qpc.get("desc") or "")
check("★ page_count 的说明改成「0 = 自动读共享总页数」",
      "自动读" in qdesc and "总页数" in qdesc, qdesc)
check("★ 并删掉原来那句错的「按下面的按钮数量自动」",
      "按钮数量" not in qdesc, qdesc)

# ---------------------------------------------------------------------------
# 5. 接线：前端真的读了 allow / range_hint，接口真的注入了总页数
# ---------------------------------------------------------------------------
js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
             encoding="utf-8").read()
check("前端把 allow 渲染进 DOM", 'data-allow="' in js)
check("前端把 range_hint 渲染进 DOM", 'data-hint="' in js)
check("★ 前端校验放行例外值（allow 命中就不按 min/max 拦）",
      "allow.indexOf(n) < 0" in js, "没找到例外值放行逻辑")
check("越界提示优先用 range_hint", "el.dataset.hint" in js)

api_src = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
check("★ 接口层用 d2rloader.toml 算真实总页数",
      "stash_overview.shared_page_total(" in api_src)
check("接口层把 page_total 传进 build_view", "page_total=_total" in api_src)

manual = io.open(os.path.join(ROOT, "docs", "手册-插件配置对接-2026-11-06.md"),
                 encoding="utf-8").read()
check("手册补了 allow 字段（改声明必须同步手册）", "`allow`" in manual)
check("手册补了 range_hint 字段", "`range_hint`" in manual)

bad = [r for r in _res if not r[1]]
for name, ok, detail in _res:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
