# -*- coding: utf-8 -*-
"""启动自检（web/preflight.py）守卫测试（2026-11-18）。

## 为什么必须钉住

用户报「有的人打开我们的管理器是一片空白」。根因是 pywebview 在缺
.NET 4.6.2+ / WebView2 时**静默退回 IE11**，而本项目前端是 ES6+ —— IE11
解析阶段就整体报错。这类问题一旦回归，用户得到的又是"一片空白且无提示"，
线上根本报不出线索，所以这里把三层都钉死：

1. **判定口径**：版本比较、`check()` 的结论必须与 pywebview 一致
   （我们判"有"、pywebview 判"没有" → 照样白屏）；
2. **交互编排**：缺组件时"装 / 用浏览器 / 退出"三条分支都要走通，
   且下载页该开就开（用户不会自己搜）；
3. **接线**：`web/app.py` 里真的调了自检、真的支持 `--browser`、
   真的写了 startup.log、后端没起来时真的不再开空白窗口。

离线约束：不真下载、不真弹框、不真装东西 —— 三个副作用全部可注入。
"""
import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from web import preflight as pf  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


# ---------------------------------------------------------------------------
# 1. 版本比较（pywebview 用的是同一套阈值）
# ---------------------------------------------------------------------------
check("ver_tuple 解析四段", pf.ver_tuple("157.0.4341.46") == (157, 0, 4341, 46))
check("ver_tuple 非法值不抛异常", pf.ver_tuple("") == (0,) and pf.ver_tuple(None) == (0,))
check("ver_ge 157 > 86 门槛", pf.ver_ge("157.0.4341.46", pf.WEBVIEW2_MIN_VERSION) is True)
check("ver_ge 85 不够", pf.ver_ge("85.0.0.0", pf.WEBVIEW2_MIN_VERSION) is False)
check("ver_ge 等于门槛算够", pf.ver_ge("86.0.622.0", "86.0.622.0") is True)
check("ver_ge 段数不同按补 0 比（157.0 ≥ 86.0.622.0）",
      pf.ver_ge("157.0", "86.0.622.0") is True)
check("ver_ge 反向对照（86.0.621 < 86.0.622）",
      pf.ver_ge("86.0.621.0", "86.0.622.0") is False)

# ---------------------------------------------------------------------------
# 2. check() 的结论结构
# ---------------------------------------------------------------------------
os.environ.pop("D2RL_PREFLIGHT_FORCE", None)
real = pf.check()
for k in ("ok", "problems", "dotnet", "webview2", "windows", "renderer"):
    check("check() 带字段 %s" % k, k in real, str(sorted(real.keys())))
check("ok 与 problems 自洽（ok ⇔ 没 problem）",
      bool(real["ok"]) == (not real["problems"]), str(real["problems"])[:120])
check("ok 时预计内核是 edgechromium", real["ok"] is False or
      real["renderer"] == "edgechromium", real["renderer"])
check("不 ok 时预计内核是 mshtml（= 会白屏）", real["ok"] or
      real["renderer"] == "mshtml", real["renderer"])
check("windows_info 给出 release/build", "release" in real["windows"]
      and "build" in real["windows"], str(real["windows"]))

os.environ["D2RL_PREFLIGHT_FORCE"] = "missing"
forced = pf.check()
check("★ 强制缺失时判为不 ok", forced["ok"] is False)
codes = {p["code"] for p in forced["problems"]}
check("★ 强制缺失时报出 dotnet 与 webview2",
      {"dotnet", "webview2"} <= codes, str(codes))
check("强制缺失时内核判为 mshtml", forced["renderer"] == "mshtml", forced["renderer"])
txt = pf.describe(forced)
check("话术里说清后果（会一片空白）", "空白" in txt, txt[:80])
check("话术里带 WebView2 下载页", pf.WEBVIEW2_DOWNLOAD_PAGE in txt)
check("话术里带 .NET 下载页", pf.DOTNET_DOWNLOAD_PAGE in txt)
check("话术里提浏览器模式这条路", "浏览器模式" in txt)

# 磁盘有文件但注册表没登记 → 必须提示"重装一次运行时"
saved_disk = pf.webview2_on_disk
pf.webview2_on_disk = lambda: "157.0.4341.46"
try:
    hint = pf.describe(pf.check())
finally:
    pf.webview2_on_disk = saved_disk
check("★ 磁盘有文件但未登记 → 提示重装运行时", "重装一次运行时" in hint, hint[-160:])

# ---------------------------------------------------------------------------
# 3. handle_missing：三条分支 + 下载页
# ---------------------------------------------------------------------------
def fake_res(codes):
    probs = [{"code": c, "title": c, "detail": "d", "url": "u"} for c in codes]
    return {"ok": False, "problems": probs, "dotnet": 0, "webview2": "",
            "windows": {"name": "x", "release": "", "build": ""},
            "renderer": "mshtml"}


class UI:
    """假弹框：按脚本依次返回按钮，并记录每次文案。"""

    def __init__(self, answers):
        self.answers = list(answers)
        self.texts = []

    def __call__(self, text, title, flags=0):
        self.texts.append(text)
        return self.answers.pop(0) if self.answers else pf.IDCANCEL


# a) 选"自动安装"且装成功、复检通过 → installed
ui = UI([pf.IDYES])
saved_check = pf.check
pf.check = lambda: {"ok": True, "problems": [], "dotnet": 534292,
                    "webview2": "157.0", "windows": {}, "renderer": "edgechromium"}
try:
    got = pf.handle_missing(fake_res(["webview2"]), ask=ui,
                            install=lambda: (True, "ok"), open_url=lambda u: None)
finally:
    pf.check = saved_check
check("安装成功 + 复检通过 → installed", got == "installed", got)

# b) 用户选"自动安装"但装失败 → 先看失败提示，再问浏览器 → 选是 → browser
ui = UI([pf.IDYES, pf.IDOK, pf.IDYES])
opened = []
got = pf.handle_missing(fake_res(["webview2"]), ask=ui,
                        install=lambda: (False, "权限不足"),
                        open_url=opened.append)
check("装失败 + 同意浏览器模式 → browser", got == "browser", got)
check("装失败时打开了下载页（用户不用自己搜）",
      any("webview2" in u for u in opened), str(opened))
check("装失败时弹框里带了失败原因", any("权限不足" in t for t in ui.texts),
      str(ui.texts)[:160])

# c) 装失败 + 浏览器也拒绝 → exit
ui = UI([pf.IDYES, pf.IDNO])
got = pf.handle_missing(fake_res(["webview2"]), ask=ui,
                        install=lambda: (False, "x"), open_url=lambda u: None)
check("装失败 + 拒绝浏览器 → exit", got == "exit", got)

# d) 第一次就拒绝安装、也拒绝浏览器 → exit
ui = UI([pf.IDNO, pf.IDNO])
got = pf.handle_missing(fake_res(["webview2"]), ask=ui,
                        install=lambda: (True, "不该被调用"), open_url=lambda u: None)
check("拒绝安装 + 拒绝浏览器 → exit", got == "exit", got)

# e) 只缺 .NET → 不做自动安装（装的是 WebView2 也没用），直接给下载页 + 浏览器
ui = UI([])
opened = []
got = pf.handle_missing(fake_res(["dotnet"]), ask=ui,
                        install=lambda: (True, "不该被调用"), open_url=opened.append)
check("只缺 .NET → 直接走浏览器模式", got == "browser", got)
check("只缺 .NET → 打开 .NET 下载页", opened == [pf.DOTNET_DOWNLOAD_PAGE], str(opened))

# f) 系统太旧（无 webview2 项）→ 只提示 + 浏览器模式
ui = UI([])
got = pf.handle_missing(fake_res(["windows"]), ask=ui,
                        install=lambda: (True, "不该被调用"), open_url=lambda u: None)
check("系统太旧 → 浏览器模式", got == "browser", got)

# ---------------------------------------------------------------------------
# 4. 安装器的错误路径（不联网）
# ---------------------------------------------------------------------------
ok, why = pf.run_bootstrapper(os.path.join(tempfile.gettempdir(), "__nope__.exe"))
check("安装器不存在 → 如实失败", ok is False and "不存在" in why, why)

tmp = tempfile.mkdtemp(prefix="pf_")
blocker = os.path.join(tmp, "a_file")
io.open(blocker, "w", encoding="utf-8").write("x")
ok, why = pf.download_bootstrapper(os.path.join(blocker, "sub"))
check("临时目录不可建 → 下载前就报错", ok == "" and "目录" in why, why)

# ---------------------------------------------------------------------------
# 5. startup.log
# ---------------------------------------------------------------------------
p = pf.write_log(tmp, "启动自检", real, {"端口": 17260})
check("日志写到 数据目录/startup.log", p == pf.log_path(tmp) and os.path.isfile(p), p)
body = io.open(p, encoding="utf-8").read()
check("日志含系统信息", "系统：" in body)
check("日志含 .NET 与 WebView2 字段", ".NET Framework Release" in body
      and "WebView2" in body)
check("日志含预计内核（白屏问题一眼可判）", "预计内核" in body)
check("日志含附加字段", "端口：17260" in body)

# 超限轮转：写超过阈值后应出现 .1
with io.open(p, "a", encoding="utf-8") as f:
    f.write("x" * (pf._LOG_LIMIT + 10))
pf.write_log(tmp, "再写一次")
check("日志超限轮转到 .1", os.path.isfile(p + ".1"), p + ".1")

bad = pf.write_log(os.path.join(blocker, "nodir"), "x")
check("日志写不进去也不抛异常（返回空串）", bad == "", bad)

# ---------------------------------------------------------------------------
# 6. 接线守卫：app.py 真的用了自检
# ---------------------------------------------------------------------------
app_src = io.open(os.path.join(ROOT, "web", "app.py"), encoding="utf-8").read()
check("app.py 调了 preflight.check()", "preflight.check()" in app_src)
check("app.py 缺组件时走 handle_missing", "preflight.handle_missing(" in app_src)
check("app.py 支持 --browser 逃生口", "--browser" in app_src)
check("app.py 支持 --disable-gpu", "--disable-gpu" in app_src)
check("app.py 写 startup.log", "preflight.write_log(" in app_src)
check("★ 后端没起来时不再开空白窗口", "if not ready:" in app_src
      and "return" in app_src.split("if not ready:")[1][:600],
      "找不到 ready 分支")
check("browser_mode 决定走浏览器分支（不是只看 settings）",
      "if browser_mode:" in app_src and
      'if settings.get("use_browser", False):' not in app_src)
check("窗口起不来时兜底到浏览器模式",
      "_hold_with_browser(url, server)" in app_src)
check("保留了原生 js_api（浏览器模式下前端靠它判能力）",
      "js_api=native" in app_src)

# ---------------------------------------------------------------------------
# 7. 弹框要置顶（实测：无属主的 MessageBox 会被启动器窗口压住一半）
# ---------------------------------------------------------------------------
import inspect  # noqa: E402
_flags = inspect.signature(pf.message_box).parameters["flags"].default
check("★ 弹框默认带 MB_TOPMOST（不会被别的窗口压住）",
      bool(int(_flags) & pf.MB_TOPMOST), str(_flags))

os.environ.pop("D2RL_PREFLIGHT_FORCE", None)
bad_items = [r for r in _results if not r[1]]
for name, okv, detail in _results:
    print(("  PASS " if okv else "  FAIL ") + name +
          (("：" + detail) if (detail and not okv) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad_items), len(bad_items)))
sys.exit(1 if bad_items else 0)
