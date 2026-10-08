# -*- coding: utf-8 -*-
"""D1/D2（2026-10-07）：修`BUFF显示.zip` 暴露的两个导入缺陷。

## 缺陷 ①mpq 内部的 `.json` 被判成「补丁」，mpq 本身被跳过

用户截图现象：识别结果里`插件 1 · 配置 0 · 补丁 1 · 未识别 1`。

实测包结构（`d2rl-buff-panel.dll` + `d2rl-buff-panel.mpq` 目录形态）：

    d2rl-buff-panel.mpq/data/global/excel/d2rloader/buff-panel/buff-hud.txt
    d2rl-buff-panel.mpq/data/global/ui/layouts/buff-panel/BuffHudhd.json

根因：`importer._member_kind` 拿不到目录线索就按扩展名兜底，
而 **D2R 的 UI 布局文件本来就是 `.json`** → mpq 里的布局文件全被当 patches，
`unrecognized` 里则躺着 2 个 mpq 内部文件（mpq 目录本身没被识别为可装项）。

修法：新增 `_inside_mpq(member)` —— 路径任一层（除末段）以 `.mpq` 结尾，
则该成员是**插件资源**（跟mpq 整体走），不是独立补丁。

## 缺陷 ② 附属物被放进独立的 `extras/<stem>/`，与本体 `pkgs/<stem>/` 分家

用户截图现象：库里 `pkgs\\d2rl-buff-panel\\` 里**只有 dll**，看不到 mpq。

根因：`api._import_one_package` 把附属物拷到 `lib.extras_dir/<stem>/`，
而本体在 `lib.pkgs_dir/<stem>/` —— 「一个插件的文件」被拆到**两个目录**，
违背B1「一个插件一个文件夹」的约定。

修法：附属物落到 `lib.pkg_dir(stem)`，与本体同放。
"""
import io
import os
import shutil
import sys
import tempfile
import zipfile
import atexit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import importer, plugin_rules, plugin_package, plugin_library  # noqa: E402
from web import api                                              # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="d1_mpq_")
atexit.register(shutil.rmtree, TMP, True)

# ---- 造一个与用户 BUFF显示.zip 同构的包 ----
ZIP_PATH = os.path.join(TMP, "buff.zip")
_buf = io.BytesIO(b"")
_buf.write(b"MZ" + b"\x00" * 200)          # dll 头（只需存在即可）
_buf.seek(0)
with zipfile.ZipFile(ZIP_PATH, "w") as z:
    z.writestr("d2rl-buff-panel.dll", b"MZ" + b"\x00" * 512)
    z.writestr("d2rl-buff-panel.mpq/data/global/excel/d2rloader/"
               "buff-panel/buff-hud.txt", "excel")
    z.writestr("d2rl-buff-panel.mpq/data/global/ui/layouts/"
               "buff-panel/BuffHudhd.json", "{}")

MPQ_JSON = ("d2rl-buff-panel.mpq/data/global/ui/layouts/"
            "buff-panel/BuffHudhd.json")
MPQ_TXT = ("d2rl-buff-panel.mpq/data/global/excel/d2rloader/"
           "buff-panel/buff-hud.txt")

# =============== 1. `_inside_mpq` 本身 ===============
check("[D1] mpq 内的 json 被认出",
      importer._inside_mpq(MPQ_JSON) is True)
check("[D1] mpq 内的 txt 被认出",
      importer._inside_mpq(MPQ_TXT) is True)
check("[D1] ★mpq 目录本身**不算**「在 mpq 里」（它就是 mpq）",
      importer._inside_mpq("d2rl-buff-panel.mpq") is False)
check("[D1] 顶层的 json 不算在 mpq 里",
      importer._inside_mpq("some-patch.json") is False)
check("[D1] ★路径里名字含 mpq 但不是目录层不算",
      importer._inside_mpq("data/x.mpq.txt") is False)

# =============== 2. `_member_kind` / `_classify_member` ===============
check("[D1] ★mpq 内的 json 归为插件资源（不是补丁）",
      importer._member_kind(MPQ_JSON) == ("plugin", True),
      str(importer._member_kind(MPQ_JSON)))
check("[D1] mpq 内的 txt 归为插件资源",
      importer._member_kind(MPQ_TXT) == ("plugin", True),
      str(importer._member_kind(MPQ_TXT)))
check("[D1] ★顶层 json 仍归补丁（别把真补丁也改掉）",
      importer._member_kind("patches/foo.json") == ("patch", False),
      str(importer._member_kind("patches/foo.json")))
check("[D1] ★无目录线索的顶层 json 仍归补丁（旧行为不能变）",
      importer._member_kind("loose.json") == ("patch", False),
      str(importer._member_kind("loose.json")))
check("[D1] mpq 内的 json 目标目录是 plugins",
      importer._classify_member(MPQ_JSON) == importer.PLUGIN_DIRNAME,
      str(importer._classify_member(MPQ_JSON)))

# =============== 3. 端到端：analyze 认不认得全 ===============
plan = importer.analyze(ZIP_PATH, None)
# plan 的各个 list 里是 dict（{'member','name','size'}），不是纯路径字符串
plug = [x.get("name") for x in (plan.get("plugins") or [])]
check("[D1] ★★analyze 把 dll 认成插件", "d2rl-buff-panel.dll" in plug, str(plug))
check("[D1] ★★analyze 把 mpq 里的 json 认成插件资源",
      "BuffHudhd.json" in plug, str(plug))
check("[D1] ★★analyze 把 mpq 里的 txt 认成插件资源",
      "buff-hud.txt" in plug, str(plug))
check("[D1] ★★一个都不该落进 patches",
      not (plan.get("patches") or []), str(plan.get("patches")))
check("[D1] ★★unrecognized 为空（截图里的「未识别 1」消失）",
      not (plan.get("unrecognized") or []),
      str([x.get("name") for x in (plan.get("unrecognized") or [])]))

# =============== 4. 入库：附属物必须与本体同目录 ===============
LIB = os.path.join(TMP, "lib")
os.makedirs(LIB)
lib = plugin_library.PluginLibrary(LIB)
rules = plugin_rules.load_modules(os.path.join(ROOT, "configview", "rules"))["rules"]
pkg_dir = os.path.join(TMP, "pkg")
zipfile.ZipFile(ZIP_PATH).extractall(pkg_dir)
res = plugin_package.scan_package(pkg_dir, rules)
check("[D1] scan_package 认出 1 个包", len(res["packages"]) == 1, str(res))
api._import_one_package(lib, pkg_dir, res["packages"][0], "")

stem = "d2rl-buff-panel"
pdir = lib.pkg_dir(stem)
names = sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []
check("[D2] ★★库里文件夹里 dll 与 mpq **同在**",
      "d2rl-buff-panel.dll" in names and "d2rl-buff-panel.mpq" in names,
      str(names))
check("[D2] ★★mpq 目录里有内部文件（不是空壳）",
      os.path.isdir(os.path.join(pdir, "d2rl-buff-panel.mpq")) and
      sum(len(f) for _, _, f in os.walk(
          os.path.join(pdir, "d2rl-buff-panel.mpq"))) == 2,
      str(names))
check("[D2] ★★附属物**不再**落到独立的 extras/<stem>/",
      not os.path.isdir(os.path.join(LIB, "extras", stem)) or
      not os.listdir(os.path.join(LIB, "extras", stem)),
      str(os.listdir(os.path.join(LIB, "extras", stem))
          if os.path.isdir(os.path.join(LIB, "extras", stem)) else "无"))

# 条目里要记着 mpq（否则勾选启用时不会跟着搬）
idx = lib.load_index()
ent = [e for e in idx["entries"] if e.get("stem") == stem]
check("[D2] 条目里记着 mpq 附属物",
      bool(ent) and any(x.get("name", "").endswith(".mpq")
                        for x in (ent[0].get("extras") or [])),
      str(ent[0].get("extras") if ent else None))
check("[D2] mpq 附属物 shape 标为 dir",
      bool(ent) and any(x.get("name", "").endswith(".mpq")
                        and x.get("shape") == "dir"
                        for x in (ent[0].get("extras") or [])),
      str(ent[0].get("extras") if ent else None))

# =============== 5. 回归：原有行为不能被改坏 ===============
# 真补丁仍在 patches、metadata.json 仍不被当补丁
check("[D1] 回归：patches/ 目录下的 json 仍是补丁",
      importer._member_kind("patches/x.json")[0] == "patch")
check("[D1] 回归：metadata.json 仍被认出是元信息",
      importer._member_kind("metadata.json")[0] == "metadata")
check("[D1] 回归：README 仍是文档",
      importer._member_kind("README.md")[0] == "doc")

# =============== 汇总 ===============
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)