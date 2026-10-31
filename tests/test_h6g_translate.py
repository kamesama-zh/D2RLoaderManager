# -*- coding: utf-8 -*-
"""H6g 回归（2026-10-08）：配置页「翻译文件名」按钮 + 段名按需翻译。

H6f 已经把「配置名 / 分组头显示翻译」做完了，但那两处**只读缓存、不主动翻**
（`_cached_name_tr` 明写「绝不触发网络翻译」）。所以没翻过的仍显示英文名。
这一步补上"主动翻译"的入口 —— 用户原话：「加一个按钮，想翻的时候点一下」。

## ① 端点`POST /api/files/translate-names` 的判据
- **入参由前端点名**（不是后端遍历全部文件）：`names` 空 → 400 且原因可读；
  超上限 → 400 且原因可读（"请先用搜索框筛"），不是静默截断。
- **★写回缓存必须验**：翻完之后 `translator.cached()` 查得到 ——
  否则这次翻的结果下次就没了，等于白翻。这是最容易漏的一步。
- 全部已缓存 → `translated=0` / `skipped=N`，**不再打扰引擎**。
- 部分需翻 → `translated` 只数新翻的那几个。
- 翻译器不可用 → 如实带`error` 回来、**不阻断**（界面照常显示原名）。
- **隔离**：全程临时 `cache_path` + 内存 `cache={}`，绝不能碰用户真实的
  `translate_cache.json`（本项目踩过：测试隔离要连缓存一起做）。

## ② 段名按需翻译的判据
- 打开配置时**未缓存才翻**、**已缓存不重复翻**（不发请求）。
- **不阻塞首屏**：`render()` 里**不 await** 它（先按原名画出来）。
- **同一文件不重复触发**：`_secTried` 标记（纯内存、不写盘）。
- 失败**不阻断**：段名继续显示原文。

## 为什么要打桩而不是真调引擎
沙盒里没配百度 APPID/密钥，真调必然抛 `EngineError`。所以 `translate_batch`
被打桩成"返回固定结果"，**但桩不写缓存** —— 这样「端点自己写回了缓存」
这一条才是真的被验到（若靠 `translate_batch` 内部那次写，桩一换就测不出来了）。

> 前端断言是**静态断言**：钉住"调用链没被改回去"，不等于行为证据。
> 真实 DOM 效果由 `tests/e2e_ui.py` 覆盖 —— 别拿静态当行为证据。
"""
import atexit
import io
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient                 # noqa: E402
from web import api                                       # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_h6g_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


# ---- 隔离三重（同 test_h_fixes）----
api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_upload")
api.TMP_IMPORT_DIR = os.path.join(api.DATA_DIR, ".tmp_import")
#★ 缓存路径必须指向临时目录 —— 否则这个测试会往用户真实的
#   translate_cache.json 里写垃圾译文（项目踩过：隔离要连缓存一起做）。
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""

client = TestClient(api.app, raise_server_exceptions=False)

EDITOR_JS = io.open(os.path.join(PROJECT_ROOT, "web", "static", "js",
                                  "editor.js"), encoding="utf-8").read()
APP_JS = io.open(os.path.join(PROJECT_ROOT, "web", "static", "js",
                              "app.js"), encoding="utf-8").read()
STYLE_CSS = io.open(os.path.join(PROJECT_ROOT, "web", "static", "css",
                                 "style.css"), encoding="utf-8").read()


def fn_braces(src, header):
    """按**花括号配对**截出 `header` 开头的那一块（含 header）。

    为什么不用「找下一个 `\\n  },`」：本文件里有函数是
    `async translateSectionsOnDemand(tabId) { ... }` —— 它的结尾是
    `\\n  }`（后面跟逗号与否取决于它是不是最后一个成员），
    而函数体**内部**也有 `\\n  },`（例如内嵌对象/回调），
    实测会提前截断 → 后面的断言拿函数体外的代码当函数体，**假绿**。
    数花括号稳。
    """
    i = src.find(header)
    if i < 0:
        return ""
    start = src.find("{", i + len(header) - 1)
    depth, j, n = 0, start, len(src)
    while j < n:
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
        j += 1
    return src[i:]


def fn_body(src, header, end="\n  },"):
    """旧写法（按标记截）。**已知会截不准**，只为对照，本文件不靠它断言。"""
    i = src.find(header)
    if i < 0:
        return ""
    j = src.find(end, i)
    return src[i:] if j < 0 else src[i:j]


def build_game(tmp):
    game = os.path.join(tmp, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "patches", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        w(os.path.join(game, n), "MZ fake loader")
    w(os.path.join(dl, "d2rloader.toml"), "[general]\n")
    return game


GAME = build_game(ROOT)
api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": GAME,
                      "current_scope": "global", "theme": "light"}
api.state.translator.settings = api.state.settings
api.state._pm_cache.clear()

TR = api.state.translator
ENG, TGT = "baidu", "zh"
api.state.settings["engine"] = ENG
api.state.settings["target_lang"] = TGT

# ==========================================================================
# 打桩引擎：translate_batch 返回固定结果，**但不写缓存**
# --------------------------------------------------------------------------
# 故意不写缓存 —— 这样「端点自己put_cache 了」这条断言才是真的被验到。
# 若靠 translate_batch 内部那次写，桩一换就测不出来了（假绿）。
# ==========================================================================
CALLS = []          # [(texts,)] 记录每次真的送进引擎的清单
_real_batch = TR.translate_batch


def fake_batch(texts, engine=None, target=None, on_progress=None, cancel=None):
    CALLS.append(list(texts))
    out = {}
    for t in texts:
        out[t] = "译[" + str(t) + "]"
        if on_progress:
            on_progress(len(out), len(texts))
    return out                          # ★ 不碰 TR.cache


TR.translate_batch = fake_batch

# ---------- 起点：文件清单里有这几份配置 ----------
CFG_DIR = os.path.join(GAME, "d2rloader", "config")
N_A = w(os.path.join(CFG_DIR, "alpha.toml"), "# a\nk = 1\n")
N_B = w(os.path.join(CFG_DIR, "beta.toml"), "# b\nk = 2\n")
N_C = w(os.path.join(CFG_DIR, "gamma.toml"), "# c\nk = 3\n")
api.state._pm_cache.clear()

# ==========================================================================
# ① 端点：入参为空 → 400，原因可读
# ==========================================================================
for _label, _payload in (("空数组", []),
                         ("全是空白", ["", "   ", "\t"]),
                         ("全是非字符串", [None, 123, {}])):
    _r = client.post("/api/files/translate-names", json={"names": _payload})
    _j = _r.json() if _r.headers.get("content-type", "").startswith(
        "application/json") else {}
    _detail = str((_j or {}).get("detail", _r.text))
    check("[H6g-①] 入参%s → 400，且原因可读（说清要什么）" % _label,
          _r.status_code == 400 and ("没有要翻译的名字" in _detail),
          "%s %s" % (_r.status_code, _detail[:160]))

_r = client.post("/api/files/translate-names", json={})
check("[H6g-①] ★完全不传 names → 400（不是静默成功）",
      _r.status_code == 400, "%s %s" % (_r.status_code, _r.text[:160]))

# ==========================================================================
# ① 端点：超上限 → 400，原因可读（不是静默截断）
# ==========================================================================
_r = client.post("/api/files/translate-names",
                 json={"names": ["n%d" % i for i in range(api.MAX_TRANSLATE_NAMES + 1)]})
_detail = str((_r.json() or {}).get("detail", _r.text))
check("[H6g-①] ★超上限 → 400，且原因可读（让人知道怎么减少）",
      _r.status_code == 400 and ("最多" in _detail and "搜索框" in _detail),
      "%s %s" % (_r.status_code, _detail[:200]))
check("[H6g-①] ★超限时不发请求给引擎（拦在翻译之前）",
      CALLS == [], str(CALLS[-1:]))

# ==========================================================================
# ① 端点：部分需翻 → translated 只数新翻的
# ==========================================================================
TR.cache[TR.cache_key(ENG, TGT, "beta")] = "乙"     # 预先造一条缓存
CALLS.clear()
_r = client.post("/api/files/translate-names",
                 json={"names": ["alpha", "beta", "gamma"]})
_j = _r.json()
check("[H6g-①] 起点：部分需翻 → 200",
      _r.status_code == 200, "%s %s" % (_r.status_code, _r.text[:200]))
check("[H6g-①] ★translated=2（新翻两个：alpha/gamma）",
      _j.get("translated") == 2, str(_j.get("translated")))
check("[H6g-①] ★skipped=1（beta 已有缓存，不重复翻）",
      _j.get("skipped") == 1, str(_j.get("skipped")))
check("[H6g-①] ★已缓存的那条**没送进引擎**（省额度）",
      CALLS == [["alpha", "gamma"]], str(CALLS))
check("[H6g-①] ★返回 names_tr：三条都有译文（含已缓存那条）",
      (_j.get("names_tr") or {}).get("alpha") == "译[alpha]"
      and (_j.get("names_tr") or {}).get("beta") == "乙",
      str(_j.get("names_tr")))
check("[H6g-①] 成功时 error 为空串（不是 None，前端不用判两种）",
      _j.get("error") == "", repr(_j.get("error")))

# ==========================================================================
# ① ★★写回缓存：翻完之后 translator.cached() 查得到
#    （桩不写缓存 → 这一条验的是**端点自己**写的那次）
# ==========================================================================
check("[H6g-①] ★★alpha 翻完已进缓存（下次不用再翻）",
      TR.cached(ENG, TGT, "alpha") == "译[alpha]",
      repr(TR.cached(ENG, TGT, "alpha")))
check("[H6g-①] ★★gamma 翻完已进缓存",
      TR.cached(ENG, TGT, "gamma") == "译[gamma]",
      repr(TR.cached(ENG, TGT, "gamma")))
check("[H6g-①] ★★缓存**确实落盘**到临时 cache.json（不是只在内存里）",
      os.path.isfile(api.state.translator.cache_path)
      and "alpha" in json.dumps(json.load(io.open(
          api.state.translator.cache_path, encoding="utf-8"))),
      api.state.translator.cache_path)

# 写回缓存的**实际效果**：/api/files 现在能读出 name_tr 了
api.state._pm_cache.clear()
_d = client.get("/api/files", params={"scope": "global"}).json()
_by_name = {f.get("name"): f for f in (_d.get("files") or [])}
check("[H6g-①] ★★端到端：翻完再拉 /api/files，alpha.toml 的 name_tr 是译文",
      (_by_name.get("alpha.toml") or {}).get("name_tr") == "译[alpha]",
      str((_by_name.get("alpha.toml") or {}).get("name_tr")))
check("[H6g-①] ★★翻译输入口径 = 去扩展名（alpha.toml → alpha，命中同一键）",
      (_by_name.get("alpha.toml") or {}).get("name_tr") == TR.cached(ENG, TGT, "alpha"),
      "name_tr=%r cache=%r" % ((_by_name.get("alpha.toml") or {}).get("name_tr"),
                                TR.cached(ENG, TGT, "alpha")))

# ==========================================================================
# ① 端点：全部已缓存 → translated=0，且不再打扰引擎
# ==========================================================================
CALLS.clear()
_r = client.post("/api/files/translate-names", json={"names": ["alpha", "beta", "gamma"]})
_j = _r.json()
check("[H6g-①] ★全部已缓存 → translated=0",
      _j.get("translated") == 0, str(_j.get("translated")))
check("[H6g-①] ★全部已缓存 → skipped=3",
      _j.get("skipped") == 3, str(_j.get("skipped")))
check("[H6g-①] ★全部已缓存 → **一个请求都不发**给引擎",
      CALLS == [], str(CALLS))
check("[H6g-①] ★全部已缓存 → 仍返回 names_tr（前端不必再拼一次）",
      (_j.get("names_tr") or {}).get("alpha") == "译[alpha]",
      str(_j.get("names_tr")))

# ==========================================================================
# ① 端点：去重（同名在多个范围出现，重复翻只是白等引擎）
# ==========================================================================
TR.cache.clear()
CALLS.clear()
_r = client.post("/api/files/translate-names",
                 json={"names": ["dup", "dup", " dup ", "other"]})
_j = _r.json()
check("[H6g-①] ★同名去重（只送一份给引擎）",
      CALLS == [["dup", "other"]], str(CALLS))
check("[H6g-①] ★去重后 translated=2（不是 3/4）",
      _j.get("translated") == 2, str(_j.get("translated")))
check("[H6g-①] ★被丢掉的重复项如实报数（前端能显示「合并了 N 个」）",
      _j.get("dropped") == 2, str(_j.get("dropped")))

# ==========================================================================
# ① 端点：翻译器不可用 → 如实带 error、**不阻断**（不抛 500）
# ==========================================================================
from configview.translator import EngineError                     # noqa: E402


def boom_batch(texts, engine=None, target=None, on_progress=None, cancel=None):
    CALLS.append(list(texts))
    raise EngineError("未配置百度翻译 APPID/密钥")


TR.translate_batch = boom_batch
TR.cache.clear()
CALLS.clear()
_r = client.post("/api/files/translate-names", json={"names": ["x1", "x2"]})
_j = _r.json()
check("[H6g-①] ★翻译器不可用 → **不抛 500**（失败不阻断，界面照常显示原名）",
      _r.status_code == 200, "%s %s" % (_r.status_code, _r.text[:200]))
check("[H6g-①] ★翻译器不可用 → ok=false 且带**可读**原因",
      _j.get("ok") is False and "APPID" in str(_j.get("error")),
      str(_j.get("error")))
check("[H6g-①] ★翻译器不可用 → translated=0（不谎报翻好了几个）",
      _j.get("translated") == 0, str(_j.get("translated")))
check("[H6g-①] ★翻译器不可用 → names_tr 为空（前端回退原名，不显示空白）",
      not _j.get("names_tr"), str(_j.get("names_tr")))


# 引擎抛**非 EngineError** 的异常：也不能 500，要带原因
def crash_batch(texts, engine=None, target=None, on_progress=None, cancel=None):
    raise ValueError("网络炸了")


TR.translate_batch = crash_batch
_r = client.post("/api/files/translate-names", json={"names": ["y1"]})
_j = _r.json()
check("[H6g-①] ★引擎抛普通异常 → 也不 500，且原因带异常类型",
      _r.status_code == 200 and _j.get("ok") is False
      and "ValueError" in str(_j.get("error")),
      "%s %s" % (_r.status_code, str(_j.get("error"))[:160]))

# ==========================================================================
# ① ★失败**不阻断**已有缓存：引擎炸了，但已缓存的译文仍要返回
#    （否则点一次按钮，界面上已有的中文会被清掉）
# ==========================================================================
TR.cache.clear()
TR.cache[TR.cache_key(ENG, TGT, "cached_ok")] = "已缓存的"
_r = client.post("/api/files/translate-names",
                 json={"names": ["cached_ok", "brand_new"]})
_j = _r.json()
check("[H6g-①] ★引擎炸了也不丢已有译文（names_tr 仍带那条）",
      (_j.get("names_tr") or {}).get("cached_ok") == "已缓存的",
      str(_j.get("names_tr")))
check("[H6g-①] ★引擎炸了 → skipped=1（那条本来就在缓存里）",
      _j.get("skipped") == 1, str(_j.get("skipped")))

TR.translate_batch = fake_batch

# ==========================================================================
# ② 段名按需翻译：未缓存才翻 / 已缓存不重复翻
# ==========================================================================
SEC_FILE = w(os.path.join(CFG_DIR, "sectrg.toml"),
             "# s\n[hitsec]\nk = 1\n\n[misssec]\nj = 2\n")
api.state._pm_cache.clear()

_r = client.post("/api/open", params={"path": SEC_FILE, "scope": "global"})
_tab_id = (_r.json() or {}).get("tab_id")
check("[H6g-②] 起点：/api/open 成功开了这份 TOML",
      _r.status_code == 200 and bool(_tab_id), _r.text[:200])

if _tab_id:
    # 预置：hitsec 已有译文、misssec 没有
    TR.cache.clear()
    TR.cache[TR.cache_key(ENG, TGT, "hitsec")] = "命中段"
    _td = client.get("/api/tab/%s" % _tab_id).json()
    _by_sec = {g.get("section"): g for g in ((_td.get("data") or {}).get("groups") or [])}
    check("[H6g-②] 起点：段名有缓存 → section_tr 是译文；没有 → 空串",
          (_by_sec.get("[hitsec]") or {}).get("section_tr") == "命中段"
          and (_by_sec.get("[misssec]") or {}).get("section_tr") == "",
          str([(k, v.get("section_tr")) for k, v in _by_sec.items()]))

    # 模拟前端「只把 section_tr 为空的段名送去翻」
    CALLS.clear()
    _pending = [s for s in ("hitsec", "misssec")
                if not (_by_sec.get("[%s]" % s) or {}).get("section_tr")]
    check("[H6g-②] ★未缓存才翻：待翻清单只有 misssec（不含 hitsec）",
          _pending == ["misssec"], str(_pending))

    _r2 = client.post("/api/files/translate-names", json={"names": _pending})
    _j2 = _r2.json()
    check("[H6g-②] ★段名翻译成功 → translated=1、只送 misssec",
          _j2.get("translated") == 1 and CALLS == [["misssec"]],
          "translated=%s calls=%s" % (_j2.get("translated"), CALLS))
    check("[H6g-②] ★段名翻译输入 = 去掉方括号的内层名（misssec，不带 []）",
          CALLS == [["misssec"]], str(CALLS))

    # 译完之后再拉 /api/tab：section_tr 该有译文了（与按钮同一套缓存）
    TR.cache[TR.cache_key(ENG, TGT, "misssec")] = _j2["names_tr"]["misssec"]
    _td2 = client.get("/api/tab/%s" % _tab_id).json()
    _by_sec2 = {g.get("section"): g for g in ((_td2.get("data") or {}).get("groups") or [])}
    check("[H6g-②] ★★译完再拉 /api/tab，misssec 的 section_tr 有译文了",
          bool((_by_sec2.get("[misssec]") or {}).get("section_tr")),
          str((_by_sec2.get("[misssec]") or {}).get("section_tr")))

    # 全部已缓存 → 前端压根不发请求（护栏：不该重复翻）
    CALLS.clear()
    _all_cached = [s for s in ("hitsec", "misssec")
                   if not (_by_sec2.get("[%s]" % s) or {}).get("section_tr")]
    check("[H6g-②] ★全部已缓存 → 前端待翻清单为空（连请求都不发）",
          _all_cached == [], str(_all_cached))

    try:
        client.post("/api/tab/%s/force-close" % _tab_id)
    except Exception:
        pass

# ==========================================================================
# ② 前端口径（静态断言：钉住调用链没被改回去）
# ==========================================================================
_fn_ondemand = fn_braces(EDITOR_JS, "async translateSectionsOnDemand(tabId) {")
check("[H6g-②] 前端有 translateSectionsOnDemand（打开配置才翻那一个文件的段名）",
      bool(_fn_ondemand), "缺函数")
check("[H6g-②] ★三态标记齐（_secFlying 在飞 / _secTried 成功过），且**只在内存**",
      "_secFlying" in _fn_ondemand and "_secTried" in _fn_ondemand
      and "localStorage" not in _fn_ondemand
      and "sessionStorage" not in _fn_ondemand,
      _fn_ondemand[:200])
check("[H6g-②] ★成功过就不再请求",
      "if (this._secTried.has(tabId)) return;" in _fn_ondemand
      and _fn_ondemand.find("this._secTried.has(tabId)")
      < _fn_ondemand.find("await API.translateNames"),
      _fn_ondemand[:400])
check("[H6g-②] ★请求在飞时不重复发（另一个 Set 防这个）",
      "if (this._secFlying.has(tabId)) return;" in _fn_ondemand
      and "this._secFlying.add(tabId);" in _fn_ondemand,
      _fn_ondemand[:400])
check("[H6g-②] ★「在飞」标记打在 await **之前**（否则来回切会重复发）",
      _fn_ondemand.find("this._secFlying.add(tabId);")
      < _fn_ondemand.find("await API.translateNames"),
      "add 应在发请求之前")
# ★三态的核心：成功才进 _tried，失败只从 _flying 撤走（允许下次重试）
_try_add = _fn_ondemand.find("this._secTried.add(tabId)")
_await = _fn_ondemand.find("await API.translateNames")
check("[H6g-②] ★★成功才进 _tried（add 在 await 之后 = 只在成功分支里）",
      _try_add > _await, "add(%d) 应在 await(%d) 之后" % (_try_add, _await))
check("[H6g-②] ★★进 _tried 前先判成功（r && r.ok !== false）",
      "if (r && r.ok !== false) {" in _fn_ondemand
      and _fn_ondemand.find("r && r.ok !== false") < _try_add,
      _fn_ondemand[:600])
_catch = _fn_ondemand.split("} catch (e) {")[-1]
check("[H6g-②] ★★失败时从 _flying 撤走（否则 key 永远卡在「在飞」，重试发不出去）",
      "this._secFlying.delete(tabId);" in _catch, _catch[:200])
check("[H6g-②] ★★失败时**不进** _tried（引擎配好后要能自动补翻）",
      "_secTried" not in _catch, _catch[:200])
# ★成功路径也必须 delete：`_secFlying` 每次 add 都要配一次 delete。
#   漏了不会立刻看出问题（成功过的文件在 `_secTried` 就return 了，
#   那个残留条目永远不会被读到），但它**每次成功泄漏一个条目** ——
#   用户翻过 200 个配置，Set 里就永久躺着 200 个死条目，页面开着不关就一直占着。
_check_ok = _fn_ondemand.split("} catch (e) {")[0]
check("[H6g-②] ★成功路径也delete _flying（否则每次成功泄漏一个死条目）",
      _check_ok.count("this._secFlying.delete(tabId);") == 1
      and _check_ok.find("this._secFlying.delete(tabId);") > _await,
      "成功路径的 delete 次数=%d，位置=%d（应在 await 之后）"
      % (_check_ok.count("this._secFlying.delete(tabId);"),
         _check_ok.find("this._secFlying.delete(tabId);")))
check("[H6g-②] ★缓存命中就跳过（只翻 section_tr 为空的段）",
      'if (String(g.section_tr || "").trim()) continue;' in _fn_ondemand,
      _fn_ondemand[:400])
check("[H6g-②] ★全都有译文时连请求都不发",
      "if (!pending.length) return;" in _fn_ondemand, _fn_ondemand[:400])
check("[H6g-②] ★译文回来才重画（不阻塞首屏）",
      "if (hit) this.rerender();" in _fn_ondemand, _fn_ondemand[-400:])
check("[H6g-②] ★等的过程中已切到别的文件 → 不把译文写错文件",
      "if (!isCurrent()) return;" in _fn_ondemand
      and "this.currentData.data === data" in _fn_ondemand,
      _fn_ondemand[-500:])
check("[H6g-②] ★失败不阻断：catch 里不抛、不弹错误框（原文继续显示）",
      "catch (e) {" in _fn_ondemand and "toast(" not in _catch,
      _catch[:200])
check("[H6g-②] ★段名输入去方括号（与后端 section_tr 同口径）",
      'this.sectionStem(g.section)' in _fn_ondemand
      and "sectionStem(section) {" in EDITOR_JS, _fn_ondemand[:300])

# ★不阻塞：render() 里**不 await** 它
_fn_render = fn_braces(EDITOR_JS, "render(tabData) {")
check("[H6g-②] ★★不阻塞首屏：render() 不 await 段名翻译",
      "this.translateSectionsOnDemand(" in _fn_render
      and "await this.translateSectionsOnDemand" not in _fn_render,
      _fn_render[-320:])
check("[H6g-②] ★首屏先按原名渲染完（renderGroups 在翻译调用**之前**）",
      _fn_render.find("this.renderGroups(data);")
      < _fn_render.find("this.translateSectionsOnDemand("),
      "renderGroups 应在前")
check("[H6g-②] 段名翻译带上 tab_id（后端按标签页取数据）",
      "this.translateSectionsOnDemand(tabData.tab_id)" in _fn_render,
      _fn_render[-320:])

# ==========================================================================
# ① 前端口径（静态断言）
# ==========================================================================
_fn_names = fn_braces(EDITOR_JS, "async translateNames() {")
check("[H6g-①] 前端有 translateNames（点一下才翻）", bool(_fn_names), "缺函数")
check("[H6g-①] ★翻的是「当前列表可见 + 缓存里没有」的",
      "this.namesNeedingTranslation()" in _fn_names
      and "namesNeedingTranslation() {" in EDITOR_JS, _fn_names[:300])
_fn_need = fn_braces(EDITOR_JS, "namesNeedingTranslation() {")
check("[H6g-①] ★受搜索框过滤影响（走 filterFiles(this.fileFilter)）",
      "this.filterFiles(this.fileFilter)" in _fn_need, _fn_need[:300])
check("[H6g-①] ★已有译文的跳过（不白等引擎）",
      'if (String(f.name_tr || "").trim()) continue;' in _fn_need,
      _fn_need[:300])
check("[H6g-①] ★翻译输入去扩展名（与 name_tr 同口径，否则命中不了同一批缓存）",
      "this.nameStem(f.name)" in _fn_need and "nameStem(name) {" in EDITOR_JS,
      _fn_need[:300])
check("[H6g-①] ★去重（同名文件在多个范围出现，重复翻白等引擎）",
      "seen.has(stem)" in _fn_need and "seen.add(stem)" in _fn_need,
      _fn_need[:300])
check("[H6g-①] ★全部已缓存 → toast「这些名字都已有翻译」且**不 disable** 按钮",
      'toast("这些名字都已有翻译"' in _fn_names
      and _fn_names.find('toast("这些名字都已有翻译"')
      < _fn_names.find("btn.disabled = true"), _fn_names[:500])
check("[H6g-①] ★点击后按钮 disabled + 文案变「翻译中…」",
      "btn.disabled = true" in _fn_names and "翻译中…" in _fn_names,
      _fn_names[:400])
# ★ 2026-10-10：图标统一后复原改成 innerHTML（要连图标一起复原，
#   用 textContent 会把 SVG 抹掉）。**断的是「文案复原」这件事**，
#   所以断言文字内容 + 用 innerHTML，别再钉死写法。
check("[H6g-①] ★按钮文案用完复原（否则永远显示「翻译中…」）",
      "翻译文件名" in _fn_names
      and re.search(r"btn\.innerHTML\s*=\s*`[^`]*翻译文件名", _fn_names),
      _fn_names[-400:])
check("[H6g-①] ★完成后 toast「已翻译 N 个」并重画列表（loadTree(true)）",
      '"已翻译 " + (r.translated || 0) + " 个"' in _fn_names
      and "this.loadTree(true)" in _fn_names, _fn_names[:600])
check("[H6g-①] ★翻完重读清单而不是就地改内存（口径只由后端一处说了算）",
      _fn_names.find("this.loadTree(true)") < _fn_names.find("已翻译"),
      _fn_names[:600])
# ★ 2026-10-31（UI 审核 #50）：级别从 error 改成 **warn** ——
#   "引擎未配置/不可达"是用户能在设置里解决的配置问题，不是系统失败；
#   全红一片会让真正严重的错误被脱敏。详见 docs/提示分级约定-2026-10-31.md。
check("[H6g-①] ★失败沿用库页措辞「翻译引擎未配置或不可达」",
      'toast("翻译引擎未配置或不可达", "warn")' in _fn_names,
      _fn_names[:800])
check("[H6g-①] ★失败不阻断（不 throw，只是 toast 后返回）",
      'toast("翻译引擎未配置或不可达", "warn");\n        return;' in _fn_names,
      _fn_names[:800])

# nameStem 与后端 splitext 同口径
_fn_stem = fn_braces(EDITOR_JS, "nameStem(name) {")
check("[H6g-①] ★nameStem 去扩展名（i>0 才切，`.gitignore` 不切）",
      "lastIndexOf(\".\")" in _fn_stem and "i > 0" in _fn_stem, _fn_stem[:300])
check("[H6g-①] ★nameStem 与后端 os.path.splitext(name)[0] 同口径",
      "s.slice(0, i) : s" in _fn_stem, _fn_stem[:300])

# 按钮位置：左侧列表顶部、搜索框旁边
_fn_search = fn_braces(EDITOR_JS, "fileSearchHtml() {")
check("[H6g-①] ★按钮在搜索框那一行（file-search-row 里，不是塞进 .file-search）",
      "file-search-row" in _fn_search
      and 'class="search-box file-search"' in _fn_search
      and 'id="btn-translate-names"' in _fn_search, _fn_search[:500])
check("[H6g-①] ★按钮文案是「翻译文件名」",
      "翻译文件名</button>" in _fn_search, _fn_search[:500])
check("[H6g-①] ★按钮用索引/无参调用（名字绝不进内联事件属性）",
      'onclick="Editor.translateNames()"' in _fn_search
      and "${" not in _fn_search.split("onclick=")[1].split(">")[0],
      _fn_search[:500])
check("[H6g-①] ★CSS：.file-search-row 横排，按钮不许换行/压扁",
      ".editor-side .file-search-row {" in STYLE_CSS
      and "flex: 0 0 auto; white-space: nowrap;" in STYLE_CSS,
      "")
check("[H6g-①] ★CSS：.file-search-row 里的 .file-search 去掉自己的 margin",
      ".editor-side .file-search-row .file-search { flex: 1; margin: 0; }" in STYLE_CSS,
      "")
check("[H6g-①] ★API 客户端有 translateNames（POST 到新端点）",
      "translateNames(names)" in APP_JS
      and '"/api/files/translate-names"' in APP_JS, "")
check("[H6g-①] ★API 客户端传的是 names（前端点名，后端不遍历）",
      "return this.post(\"/api/files/translate-names\", {names: names || []});" in APP_JS,
      "")

# ==========================================================================
# ★★ 隔离：绝不能碰用户真实的 translate_cache.json
# ==========================================================================
REAL_CACHE = os.path.join(PROJECT_ROOT, "translate_cache.json")
_before = (os.path.getsize(REAL_CACHE), os.path.getmtime(REAL_CACHE)) \
    if os.path.isfile(REAL_CACHE) else None
# 再跑一遍会写缓存的路径，然后比对
client.post("/api/files/translate-names", json={"names": ["isolation-probe"]})
_after = (os.path.getsize(REAL_CACHE), os.path.getmtime(REAL_CACHE)) \
    if os.path.isfile(REAL_CACHE) else None
check("[隔离] ★测试用的 cache_path 指向临时目录（不是项目根那个）",
      api.state.translator.cache_path.startswith(ROOT), api.state.translator.cache_path)
check("[隔离] ★★用户真实 translate_cache.json 未被改动（大小+mtime 不变）",
      _before == _after, "%s -> %s" % (_before, _after))

# ==========================================================================
# 汇总
# ==========================================================================
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)