# -*- coding: utf-8 -*-
"""集中编辑的写盘逻辑守卫（`configview/stash_edit.py`，2026-11-21）。

## 钉什么

1. **保真**：`jsonconf.set_value` 是区间替换，实测"原样回写逐字节一致"——
   这条是整件事的地基，必须每次跑一遍（否则哪天 `value_token` 改了排版，
   玩家改一个分类会看到整个文件被重排）；
2. **只动那一条**：加/删一个分类后，其余条目的文本必须一字不差；
3. **拒绝而不是猜**：重复分类、下标与页段对不上（文件被插件改过）都要报错；
4. **`excludedPages`**：去重升序、越界丢弃、空列表删键、键不存在也能加；
5. **写不坏**：任何返回的新文本都必须能 `json.loads`（函数内部已复验，这里再兜一层）。
"""
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import stash_edit as se  # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))


BASE = {
    "enabled": True,
    "sortKeys": ["type", "name"],
    "categoryPages": [
        {"key": "rune", "first": 10, "last": 19},
        {"key": "gem", "first": 30, "last": 35},
    ],
}
TEXT = json.dumps(BASE, ensure_ascii=False, indent=2) + "\n"

# ---------------------------------------------------------------------------
# 1. 保真：原样回写必须逐字节一致
# ---------------------------------------------------------------------------
from configview import jsonconf  # noqa: E402

doc = jsonconf.parse(TEXT)
check("★ 整文件原样回写逐字节一致（区间替换的地基）",
      jsonconf.set_value(doc, (), doc.root) == TEXT)
check("★ 单个数组原样回写逐字节一致",
      jsonconf.set_value(doc, ("categoryPages",), doc.root["categoryPages"]) == TEXT)

# ---------------------------------------------------------------------------
# 2. 加一条：只多那一条，其余字节不变
# ---------------------------------------------------------------------------
out, err = se.add_category(TEXT, "jewel", 40, 45)
check("加分类：无错误", out != TEXT and err == "", err)
data = json.loads(out)
check("★ 加分类：条目 +1 且内容正确",
      len(data["categoryPages"]) == 3
      and data["categoryPages"][2] == {"key": "jewel", "first": 40, "last": 45},
      str(data["categoryPages"][-1]))
check("加分类：其它键与条目逐字段不变",
      data["sortKeys"] == BASE["sortKeys"]
      and data["categoryPages"][:2] == BASE["categoryPages"])
# 逐字节：只该有"新增条目那几行 + 上一条补了个逗号"这一处改动，其余行一字不差
import difflib  # noqa: E402
_diff = [x for x in difflib.unified_diff(TEXT.split("\n"), out.split("\n"),
                                         lineterm="", n=0)
         if x[:1] in "+-" and not x.startswith(("+++", "---"))]
_added = [x for x in _diff if x.startswith("+")]
_removed = [x for x in _diff if x.startswith("-")]
check("★ 加分类：只多了新条目（未重排其它行）",
      len(_added) >= 3 and len(_removed) <= 1,
      "added=%d removed=%d %s" % (len(_added), len(_removed), _removed[:2]))
check("★ 加分类：唯一被改的行是上一条补逗号",
      all('"last": 35' in x for x in _removed), str(_removed))

check("重复添加同一个分类 → 拒绝且原文不动",
      se.add_category(out, "jewel", 40, 45) == (out, "这个分类已经在这一页了"))
check("空分类 → 拒绝", se.add_category(TEXT, "  ", 1, 2)[1] == "分类不能为空")
check("页号反着填自动纠正", json.loads(se.add_category(TEXT, "k", 45, 40)[0])
      ["categoryPages"][-1] == {"key": "k", "first": 40, "last": 45})

# ---------------------------------------------------------------------------
# 3. 删一条：下标与页段都要对得上
# ---------------------------------------------------------------------------
out2, err2 = se.del_category(TEXT, 0, 10, 19)
check("删分类：无错误", err2 == "" and out2 != TEXT, err2)
check("★ 删分类：只剩另一条",
      json.loads(out2)["categoryPages"] == [{"key": "gem", "first": 30, "last": 35}])
bad, berr = se.del_category(TEXT, 0, 30, 35)
check("★ 下标与页段对不上 → 拒绝（文件被插件改过时不误删）",
      bad == TEXT and "已经变了" in berr, berr)
check("下标越界 → 拒绝", se.del_category(TEXT, 9, 10, 19) == (TEXT, "条号越界（只有 2 条）"))

# ---------------------------------------------------------------------------
# 4. excludedPages：去重 / 排序 / 越界 / 空则删键 / 键不存在也能加
# ---------------------------------------------------------------------------
out3, err3 = se.set_excluded_pages(TEXT, [51, "50", 50, 3000], total=1000)
check("excludedPages：无错误", err3 == "", err3)
check("★ 去重升序 + 越界丢弃", json.loads(out3)["excludedPages"] == [50, 51],
      str(json.loads(out3).get("excludedPages")))
check("excludedPages：其它键不变",
      json.loads(out3)["categoryPages"] == BASE["categoryPages"])

out4, _ = se.set_excluded_pages(out3, [])
check("★ 传空列表 → 这个键被删掉（缺省即空）",
      "excludedPages" not in json.loads(out4) and out4 == TEXT,
      "删键后应与原文一致")
check("非数字 → 拒绝", se.set_excluded_pages(TEXT, ["x"])[1] == "页号里混进了非数字")

# 原本没有这个键，加一组 → 键出现在末尾附近、文件仍合法
doc_no = json.dumps({"enabled": False}, ensure_ascii=False, indent=2) + "\n"
out5, err5 = se.set_excluded_pages(doc_no, [7], total=1000)
check("★ 键不存在时也能加进去", err5 == "" and json.loads(out5)["excludedPages"] == [7],
      err5)
check("加新键后原有内容不变", json.loads(out5)["enabled"] is False)

# ---------------------------------------------------------------------------
# 5. 真实文件（只读）上跑一遍：保真 + 加删各一次都能还原
# ---------------------------------------------------------------------------
real = r"H:\gamess\Diablo3.3\d2rloader\config\d2rl-auto-organize.json"
if os.path.isfile(real):
    real_text = io.open(real, encoding="utf-8").read()
    real_doc = jsonconf.parse(real_text)
    check("★ 真实 auto 配置：原样回写逐字节一致",
          jsonconf.set_value(real_doc, (), real_doc.root) == real_text)
    arr = real_doc.root["categoryPages"]
    added, aerr = se.add_category(real_text, "__probe__", 999, 999)
    check("真实配置加一条：成功且条目 +1",
          aerr == "" and len(json.loads(added)["categoryPages"]) == len(arr) + 1, aerr)
    back, derr = se.del_category(added, len(arr), 999, 999)
    check("★ 再加同一条再删掉 → 逐字节回到原文件", derr == "" and back == real_text,
          derr)
else:
    print("（跳过真实文件校验：%s 不存在）" % real)

# ---------------------------------------------------------------------------
# 6. 接线守卫：接口真的接上了，且没有绕过白名单/游戏守卫
# ---------------------------------------------------------------------------
api_src = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
check("接口 /api/player/stash/category 存在",
      '"/api/player/stash/category"' in api_src)
check("接口 /api/player/stash/excluded-pages 存在",
      '"/api/player/stash/excluded-pages"' in api_src)
check("三个写口都走 _stash_write（白名单+游戏守卫+备份）",
      api_src.count("bdir = _stash_write(path, new_text)") == 3,
      str(api_src.count("bdir = _stash_write(path, new_text)")))
check("接口 /api/player/stash/rule 存在（整条规则增删）",
      '"/api/player/stash/rule"' in api_src)
check("备份目录带唯一化后缀（同秒不共用）", "while os.path.exists(bdir)" in api_src)

# ---------------------------------------------------------------------------
# 6.5 一个分类只能占一个页段（2026-11-21 用户要求）
#     插件按数组顺序"先命中者生效"，同一 key 分到两个页段时第二条永远轮不到 ——
#     加进去就是一条死规则，界面上却照样显示。
# ---------------------------------------------------------------------------
from configview import stash_edit as _se  # noqa: E402

_out, _err = _se.add_category(TEXT, "rune", 900, 901)
check("★ 同一分类挪到别的页段 → 拒绝", bool(_err) and "只能占一个页段" in _err, str(_err))
check("被拒时原文一字未动", _out == TEXT)
check("拒绝信息里有原来的页段（10–19）",
      bool(_err) and "10" in _err and "19" in _err, str(_err))
_out2, _err2 = _se.add_category(TEXT, "jewel", 900, 901)
check("换个没用过的分类 → 正常加进去", not _err2, str(_err2))
check("新分类确实追加到了末尾",
      not _err2 and json.loads(_out2)["categoryPages"][-1] ==
      {"key": "jewel", "first": 900, "last": 901})

# ---------------------------------------------------------------------------
# 7. 接口层：游戏运行中必须拒绝，且**一个字节都不写**（2026-11-21 事故后补）
#    教训：验证守卫时曾直接对真实配置发 POST —— 守卫当时判定"未运行"，
#    请求真的写进去了（靠自动备份才还原）。正确做法：只把守卫指向"运行中"，
#    在**沙箱**上验。
# ---------------------------------------------------------------------------
import hashlib as _hashlib  # noqa: E402
import shutil as _shutil    # noqa: E402
import tempfile as _tempfile  # noqa: E402

_src = r"H:\gamess\Diablo3.3\d2rloader\config"
if os.path.isdir(_src) and os.path.isfile(os.path.join(_src, "d2rl-auto-organize.json")):
    import web.api as _api  # noqa: E402
    from fastapi.testclient import TestClient  # noqa: E402
    _tmp = _tempfile.mkdtemp(prefix="guard_")
    _game = os.path.join(_tmp, "game")
    _cfg = os.path.join(_game, "d2rloader", "config")
    os.makedirs(_cfg)
    for _n in ("d2rloader.toml", "d2rl-auto-organize.json"):
        if os.path.isfile(os.path.join(_src, _n)):
            _shutil.copy2(os.path.join(_src, _n), os.path.join(_cfg, _n))
    _before = dict(_api.state.settings)
    _api.state.settings["game_dir"] = _game
    _api.state.settings["d2r_root"] = ""
    _api.state._pm_cache.clear()
    _data_before = _api.DATA_DIR
    _api.DATA_DIR = os.path.join(_tmp, "data")
    os.makedirs(_api.DATA_DIR, exist_ok=True)
    _saved_guard = _api._game_on
    _api._game_on = lambda: True          # 只改守卫，不真发请求到真实文件
    try:
        _f = os.path.join(_cfg, "d2rl-auto-organize.json")
        _h0 = _hashlib.md5(open(_f, "rb").read()).hexdigest()
        _c = TestClient(_api.app)
        _r1 = _c.post("/api/player/stash/excluded-pages", json={"pages": [50]})
        _r2 = _c.post("/api/player/stash/category",
                      json={"op": "add", "key": "jewel", "start": 1, "end": 1})
        check("★ 游戏运行中：excluded-pages 拒绝（409）", _r1.status_code == 409,
              str(_r1.status_code))
        # 2026-11-21：分类池护栏后，「分类已分配」这类**业务校验**可能先于
        # 守卫返回 400 —— 都是拒绝、文件都不会写，语义等价。
        check("★ 游戏运行中：category 拒绝（400/409）",
              _r2.status_code in (400, 409), str(_r2.status_code))
        check("★ 被拒时文件一个字节没动",
              _hashlib.md5(open(_f, "rb").read()).hexdigest() == _h0)
        check("被拒时不创建备份目录", not os.path.isdir(
            os.path.join(_api.DATA_DIR, "backups")))
    finally:
        _api._game_on = _saved_guard
        _api.DATA_DIR = _data_before
        _api.state.settings.clear()
        _api.state.settings.update(_before)
        _api.state._pm_cache.clear()
        _shutil.rmtree(_tmp, ignore_errors=True)
else:
    print("（跳过接口守卫校验：真实配置目录不存在）")

bad = [r for r in _res if not r[1]]
for name, ok, detail in _res:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
