# -*- coding: utf-8 -*-
"""仓库分页与存货「只读体检」守卫测试（2026-11-21）。

## 为什么这些断言必须存在

这张体检表会直接告诉玩家「你的配置有问题」，所以两类错误都不能忍：

1. **误报**：把"按钮跳到一键存入的兜底页"当成漂移、把合法页号报成越界 ——
   玩家一旦发现表在瞎报，就再也不会看第二眼；
2. **漏报**：真正会丢物品的（兜底页压住分类页、两条规则抢同一页）没报出来。

再加一条硬约束：**必须只读**。所以最后用 md5 前后比对证明一个字节都没写。

数字口径与 2026-11-21 01:13 的真实日志对齐（10 对重叠 / 5 条 span 覆盖 / 1 组双开），
真实环境的一致性由 `tools/_verify_stash_overview.py` 验，这里用自造夹具保证可复现。
"""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import stash_overview as so  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    io.open(path, "w", encoding="utf-8", newline="\n").write(text)


def _md5_dir(d):
    h = hashlib.md5()
    for n in sorted(os.listdir(d)):
        p = os.path.join(d, n)
        if os.path.isfile(p):
            h.update(n.encode())
            h.update(open(p, "rb").read())
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 1. 单独测页号解析（bulk 的四种写法）
# ---------------------------------------------------------------------------
cases = [
    ({"page": 505}, (505, 505, "int")),
    ({"page": 505, "page_end": 510}, (505, 510, "page_end")),
    ({"page": "505-509"}, (505, 509, "str")),
    ({"page": "505~509"}, (505, 509, "str")),
    ({"page": "505..509"}, (505, 509, "str")),
    ({"page": "505,507,509"}, (505, 509, "str")),
    ({"pages": [505, 506, 507]}, (505, 507, "pages")),
]
for rule, (a, b, form) in cases:
    got = so.parse_page_spec(rule)
    check("解析 %r → %d..%d（%s）" % (rule, a, b, form),
          got["start"] == a and got["end"] == b and got["form"] == form, str(got))

check("逗号列表被标成不连续",
      so.parse_page_spec({"page": "505,507,509"})["non_contiguous"] is True)
check("连续区间不标不连续",
      so.parse_page_spec({"page": "505-509"})["non_contiguous"] is False)
check("★ page + page_end 优先（与插件一致）",
      so.parse_page_spec({"page": "505,507,509", "page_end": 510})["form"] == "page_end")
check("多种写法并存 → ambiguous",
      so.parse_page_spec({"page": "505-509", "page_end": 510})["ambiguous"] is True)
check("认不出的写法不抛异常", so.parse_page_spec({"page": "？？"})["start"] is None)

# ---------------------------------------------------------------------------
# 2. 造一份夹具（结构与真实配置同形，数字缩小以便手算）
# ---------------------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix="stash_ov_")
cfg = os.path.join(tmp, "config")


def write_fixture(**opt):
    """写四份配置 + d2rloader.toml。`opt` 用来做单点变异。"""
    os.makedirs(cfg, exist_ok=True)
    _w(os.path.join(cfg, "d2rloader.toml"),
       '[d2rcore.stash]\nadd_shared_tabs = %d\n' % opt.get("add_shared_tabs", 995))
    auto = {
        "enabled": True, "strategy": "category", "uiPageOffset": -1,
        "depositAfterOrganize": opt.get("auto_deposit", True),
        "depositMaterialsFirst": True, "depositMaxItems": 300,
        "blacklistSources": ["own"],
        "blacklist": ["a", "b", "c"],
        "categoryPages": opt.get("category_pages") or [
            {"key": "rune", "first": 10, "last": 19},
            {"key": "material", "first": 15, "last": 25},
            {"key": "gem", "first": 30, "last": 35},
        ],
    }
    _w(os.path.join(cfg, "d2rl-auto-organize.json"),
       json.dumps(auto, ensure_ascii=False, indent=1))
    rules = opt.get("rules") or ['page = "102-103"', 'page = "200"']
    bulk = ["[deposit]",
            "enabled = %s" % ("true" if opt.get("bulk_on", True) else "false"),
            "sdk_page = %d" % opt.get("sdk_page", 100),
            "sdk_page_span = %d" % opt.get("sdk_span", 5),
            "sdk_fallback = true",
            "page_candidates = %s" % json.dumps(opt.get("candidates", [4])),
            "blacklist_codes = [\"x\", \"y\", \"z\"]",
            "use_goldpet_filter = false",
            ""]
    for r in rules:
        bulk.append("[[page_rules]]")
        bulk.append(r)
        bulk.append('codes = ["rune"]')
        bulk.append("")
    _w(os.path.join(cfg, "ruffneckk-bulk-currency-deposit.toml"), "\n".join(bulk))
    gold = ['deposit_to_stash = %s' % ("true" if opt.get("gold_on") else "false"),
            "deposit_page = %d" % opt.get("gold_page", 499),
            'deposit_blacklist = "t13,key"',
            "use_filter = true",
            'deposit_blacklist_codes = ["cx1"]']
    _w(os.path.join(cfg, "gold-pet.toml"), "\n".join(gold) + "\n")
    quick = ["[stash-quick-pages]", "enabled = true", "page_count = 0", "",
             "[buttons.0]", 'label = "符文"', "page = 10", "",
             "[buttons.1]", 'label = "药水"', "page = %d" % opt.get("drift_page", 77)]
    _w(os.path.join(cfg, "d2rl-stash-quick-pages.toml"), "\n".join(quick) + "\n")


write_fixture()
before = _md5_dir(cfg)
res = so.overview(cfg)
after = _md5_dir(cfg)

check("★ 体检全程只读（目录 md5 前后一致）", before == after)
check("页数从 d2rloader.toml 读出来", res["page_space"]["total"] == 1000,
      str(res["page_space"]))
check("页数来源可追溯", "add_shared_tabs" in res["page_space"]["source"],
      res["page_space"]["source"])
check("四份文件都读到了",
      all(m["exists"] for m in res["files"].values()), str(res["files"]))
check("auto 分类 3 条", len(res["plugins"]["auto"]["pages"]) == 3)
check("quick 按钮 2 个（TOML 嵌套表被正确展开）",
      len(res["plugins"]["quick"]["buttons"]) == 2,
      str(res["plugins"]["quick"]["buttons"]))
check("bulk 规则 2 条且解析出区间",
      [r["span"]["start"] for r in res["plugins"]["bulk"]["rules"]] == [102, 200],
      str([r["span"] for r in res["plugins"]["bulk"]["rules"]]))

# 冲突
check("★ auto 自重叠 = 1 对（rune 10-19 × material 15-25）",
      res["counts"].get("auto_overlap") == 1, str(res["counts"]))
check("★ 兜底页压住规则 = 1 条（100..104 盖住 102-103）",
      res["counts"].get("bulk_span_over_rules") == 1, str(res["counts"]))
check("★ 两条存货链路同时开着 = 1 条", res["counts"].get("deposit_chain_dual") == 1,
      str(res["counts"]))
check("按钮漂移 = 1 条（药水→77 不是任何分类起点）",
      res["counts"].get("quick_drift") == 1, str(res["counts"]))
check("自动整理与一键存入页段不重叠（10-35 vs 100+）→ 不误报",
      "page_overlap_cross" not in res["counts"], str(res["counts"]))
check("页号都在范围内 → 没有越界报错",
      "page_out_of_range" not in res["counts"], str(res["counts"]))
check("黑名单对账：bulk own=0 legacy=3 effective=3",
      res["blacklist"]["bulk"] == {"own": 0, "legacy": 3, "local": 0, "effective": 3},
      str(res["blacklist"]["bulk"]))
check("黑名单对账：auto local=3（永不整理的那份单独计入 effective）",
      res["blacklist"]["auto"]["local"] == 3
      and res["blacklist"]["auto"]["effective"] == 3, str(res["blacklist"]["auto"]))
check("黑名单对账：gold own=1 legacy=2 effective=3",
      res["blacklist"]["gold"]["own"] == 1
      and res["blacklist"]["gold"]["legacy"] == 2
      and res["blacklist"]["gold"]["effective"] == 3, str(res["blacklist"]["gold"]))

# ---------------------------------------------------------------------------
# 3. 单点变异：每改一处，只应该多/少对应的那一条
# ---------------------------------------------------------------------------
# 3.1 按钮指向 bulk 兜底页 = 有意为之，不能报漂移
write_fixture(drift_page=103)
r2 = so.overview(cfg)
check("★ 按钮指向 bulk 规则页 → 不报漂移", "quick_drift" not in r2["counts"],
      str(r2["counts"]))

# 3.2 原生页越界（gold 300 / candidates 300）
write_fixture(gold_page=300)
r3 = so.overview(cfg)
check("★ gold deposit_page=300 报原生页越界",
      r3["counts"].get("native_out_of_range") == 1, str(r3["counts"]))
write_fixture(candidates=[4, 300])
r3b = so.overview(cfg)
check("★ page_candidates 里 300 报原生页越界",
      r3b["counts"].get("native_out_of_range") == 1, str(r3b["counts"]))
write_fixture(gold_page=499)
check("499 哨兵不算越界", "native_out_of_range" not in so.overview(cfg)["counts"])

# 3.3 共享页越界（页数已知时）
write_fixture(category_pages=[{"key": "rune", "first": 10, "last": 1001},
                              {"key": "gem", "first": 30, "last": 35}])
r4 = so.overview(cfg)
check("★ 页号 1001 > 1000 报越界（error 级）",
      r4["counts"].get("page_out_of_range") == 1
      and any(c["level"] == "error" for c in r4["conflicts"]), str(r4["counts"]))

# 3.4 页数未知时不假报越界
write_fixture(category_pages=[{"key": "rune", "first": 10, "last": 1001}])
os.remove(os.path.join(cfg, "d2rloader.toml"))
r5 = so.overview(cfg)
check("页数读不到 → total=None 且 total_known=False",
      r5["page_space"]["total"] is None and r5["page_space"]["total_known"] is False,
      str(r5["page_space"]))
check("★ 页数未知时不做越界判定（不假报）",
      "page_out_of_range" not in r5["counts"], str(r5["counts"]))

# 3.5 写法歧义（一条规则里两种写法并存 → 用多行字符串表示"同一条规则"）
write_fixture(rules=['page = "105-109"\npage_end = 110'])
r6 = so.overview(cfg)
check("★ 同一条规则两种写法 → ambiguous 警告",
      r6["counts"].get("ambiguous_page_spec") == 1, str(r6["counts"]))

# 3.6 三条链路全开
write_fixture(gold_on=True)
r7 = so.overview(cfg)
dual = [c for c in r7["conflicts"] if c["code"] == "deposit_chain_dual"]
check("★ 三条链路全开 → 报 3 条链路", dual and "金宠" in dual[0]["detail"],
      str(dual)[:160])

# 3.7 只开一条 → 不报
write_fixture(auto_deposit=False, bulk_on=False)
check("只开金宠…（关掉另外两条）→ 不报双开",
      "deposit_chain_dual" not in so.overview(cfg)["counts"])

# ---------------------------------------------------------------------------
# 4. 坏输入：坏文件 / 缺文件都不能抛异常
# ---------------------------------------------------------------------------
write_fixture()
io.open(os.path.join(cfg, "d2rl-auto-organize.json"), "w", encoding="utf-8").write(
    "{ 这不是 json")
r8 = so.overview(cfg)
check("★ 坏 JSON → file_broken（不抛异常）",
      r8["counts"].get("file_broken") == 1, str(r8["counts"]))
write_fixture()                       # 恢复成好的，单独测"缺文件"
os.remove(os.path.join(cfg, "gold-pet.toml"))
r9 = so.overview(cfg)
check("缺文件 → file_missing", r9["counts"].get("file_missing") == 1,
      str(r9["counts"]))
check("缺文件时其余三份仍能体检（不整份失败）",
      len(r9["plugins"]["auto"]["pages"]) == 3)

# BOM 容错：带 BOM 的 TOML 也要能读
write_fixture()
p = os.path.join(cfg, "gold-pet.toml")
raw = open(p, "rb").read()
io.open(p, "wb").write(b"\xef\xbb\xbf" + raw)
r10 = so.overview(cfg)
check("带 BOM 的 TOML 也能读（file_broken 不出现）",
      "file_broken" not in r10["counts"], str(r10["counts"]))

# ---------------------------------------------------------------------------
# 5. 接线守卫：端点真的存在，而且真的调了这个模块
# ---------------------------------------------------------------------------
api_src = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
check("api.py 有 /api/player/stash-overview 端点",
      '"/api/player/stash-overview"' in api_src)
check("端点调 stash_overview.overview",
      "stash_overview.overview(" in api_src)
check("端点没有写盘调用（只读）",
      "stash_overview" in api_src and "save_state" not in
      api_src.split("def player_stash_overview")[1].split("@app.")[0])
check("模块里没有 import 写盘相关的 api/state（避免循环依赖）",
      "from web" not in io.open(os.path.join(
          ROOT, "configview", "stash_overview.py"), encoding="utf-8").read())

shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
