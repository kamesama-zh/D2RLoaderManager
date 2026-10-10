# -*- coding: utf-8 -*-
"""导入缺陷回归（2026-10-08）：三条用户报的缺陷。

- **G1** 导入弹窗内容超长时不能滚动，底部按钮点不到；
- **G2** 拖文件夹进导入窗口 → `Failed to fetch`；
- **G3** `monsterdisplay.zip`（顶层只有一个包装目录）入库显示「导入 0 个文件」。

真实样本：`for d2rloader/monsterdisplay.zip`（99.5 KB，48 个成员）。

## 断言纪律（本项目累计踩坑 9 次）
- 断言打**真实调用链**（HTTP 端点 / `scan_package` / `library_import`），不直连内部小函数了事；
- 拒绝类断言**同时检查拒绝原因**；
- fixture 必须**真能进那个分支**（dll 与配置配对，别造单文件空转）；
- 「状态被重新产生」类断言**先清空再触发**。
"""
import asyncio
import atexit
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient            # noqa: E402
from configview.plugin_package import scan_package, _wrapper_root  # noqa: E402
from configview.plugin_rules import load_modules     # noqa: E402
from web import api                                  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_import_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

# ⚠️ 2026-10-09：样本早被挪进 `实验用插件包\for d2rloader\`（旧路径 `for
#    d2rloader\` 已不存在），测试因此一直带着 FileNotFoundError 崩。
#    ⚠️ 别再写成拼接常量后又不动它 —— 缺样本时这条测试直接 traceback，
#    看不到任何 FAIL，容易被当成「没失败」。
SAMPLE_ZIP = os.path.join(PROJECT_ROOT, "实验用插件包", "for d2rloader",
                          "monsterdisplay.zip")
if not os.path.isfile(SAMPLE_ZIP):
    raise SystemExit("样本不存在：%s（把 实验用插件包 放回项目根）" % SAMPLE_ZIP)

DLL = b"MZ" + b"\x00" * 100
RULES = load_modules(os.path.join(PROJECT_ROOT, "configview", "rules"))["rules"]

# ---- 测试隔离：数据目录 / 上传临时目录全部指到沙盒 ----
api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_upload")
api.TMP_IMPORT_DIR = os.path.join(api.DATA_DIR, ".tmp_import")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}

client = TestClient(api.app, raise_server_exceptions=False)


def mkpkg(name, files):
    """造一个包目录。`files` 里 `(相对路径, 内容)`，str 自动 utf-8。"""
    p = os.path.join(ROOT, "pkgs", name)
    os.makedirs(p, exist_ok=True)
    for rel, data in files:
        fp = os.path.join(p, rel)
        d = os.path.dirname(fp)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(fp, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
    return p


def all_items(res):
    """把 scan_package 结果里所有（含附属组的）item 摊平，便于断言。"""
    out = []
    for p in res.get("packages", []):
        out.extend(p.get("items", []))
    return out


def upload_dirs():
    """`TMP_UPLOAD_DIR` 下当前的「每请求唯一子目录」集合。"""
    root = api.TMP_UPLOAD_DIR
    if not os.path.isdir(root):
        return set()
    return set(n for n in os.listdir(root)
               if os.path.isdir(os.path.join(root, n)))


def find_named(root, target):
    """在 `root` 下递归找一个名为 `target` 的文件，返回全部命中路径。"""
    hits = []
    for dp, _dn, fns in os.walk(root):
        for f in fns:
            if f == target:
                hits.append(os.path.join(dp, f))
    return hits


def idx_of(src, needle):
    """纯 indexOf 取值（**不用正则**：反斜杠会被两层转义吃掉，已踩过）。"""
    return src.find(needle)


# ==========================================================================
# G3-1：monsterdisplay.zip —— 剥包装层后认得全（真实样本）
# ==========================================================================
EXTRACT = os.path.join(ROOT, "md_extract")
shutil.rmtree(EXTRACT, ignore_errors=True)     # 先清空再触发（纪律）
os.makedirs(EXTRACT, exist_ok=True)
with zipfile.ZipFile(SAMPLE_ZIP) as z:
    z.extractall(EXTRACT)
    MPQ_TRUTH = len([n for n in z.namelist()
                     if "/d2rl-monsterdisplay.mpq/" in n and not n.endswith("/")])

# 解压后的根目录下**只有一个** `monsterdisplay/` 目录（正是缺陷场景）
top_entries = os.listdir(EXTRACT)
check("[G3] 解压后顶层只有一个包装目录（复现前提）",
      top_entries == ["monsterdisplay"], str(top_entries))

res = scan_package(EXTRACT, RULES)
check("[G3] ★剥包装后认出 1 个包（修复前是 0）",
      len(res["packages"]) == 1,
      "packages=%d unmatched=%s" % (len(res["packages"]), res["unmatched"]))

host = res["packages"][0] if res["packages"] else {}
check("[G3] ★本体是 d2rl-monsterdisplay.dll",
      host.get("display_stem") == "d2rl-monsterdisplay.dll",
      str(host.get("display_stem")))
check("[G3] ★本体目标目录 plugins/",
      host.get("target") == "plugins", str(host.get("target")))
check("[G3] README 被认出来",
      host.get("readme") == "readme.txt", str(host.get("readme")))

items = host.get("items", [])
check("[G3] ★items 恰好 3 个（dll + mpq + toml）",
      len(items) == 3, "items=%s" % [i.get("name") for i in items])

kinds = {}
for it in items:
    kinds[it.get("kind")] = kinds.get(it.get("kind"), 0) + 1
check("[G3] ★本体 1 个 / 附属物 1 个 / 配置 1 个（数量精确）",
      kinds.get("primary") == 1 and kinds.get("attached") == 1
      and kinds.get("config") == 1, str(kinds))

toml_item = [i for i in items if i.get("ext") == ".toml"]
check("[G3] ★配置进 config/",
      bool(toml_item) and toml_item[0].get("target") == "config",
      str([(i.get("name"), i.get("target")) for i in items]))

# ==========================================================================
# G3-2：mpq 内部文件数「修复前后一致」（不能被剥包装层弄丢 / 或下钻进去）
# ==========================================================================
mpq_items = [i for i in items if i.get("ext") == ".mpq"]
check("[G3] ★mpq 被当成一个整体目录收下（shape=dir）",
      len(mpq_items) == 1 and mpq_items[0].get("shape") == "dir",
      str([(i.get("name"), i.get("shape")) for i in mpq_items]))

# 下钻 mpq 会把里面 20 个 sprite/json 当 item 抓进来 —— 明确禁止
check("[G3] ★剥包装层没有破坏「mpq 目录绝不下钻」",
      not any(str(i.get("name", "")).endswith(".sprite") for i in items)
      and not any("/" in str(i.get("name", "")) for i in items),
      str([i.get("name") for i in items]))

# 盘上 mpq 内部文件数 == zip 里的真值（扫描只读，不改动结构）
max_on_disk = 0
if mpq_items and os.path.isdir(mpq_items[0]["path"]):
    max_on_disk = sum(len(f) for _, _, f in os.walk(mpq_items[0]["path"]))
check("[G3] ★mpq 内部文件数 = 样本真值 20（一个不丢）",
      MPQ_TRUTH == 20 and max_on_disk == MPQ_TRUTH,
      "truth=%d on_disk=%d" % (MPQ_TRUTH, max_on_disk))

# 交叉核对：importer.analyze() 对同一个 zip 的判定（zip 入口与文件夹入口应一致）
from configview import importer                        # noqa: E402
plan = importer.analyze(SAMPLE_ZIP, None)
check("[G3] ★zip 入口也能认出配置 1 个 / 文档 1 个",
      len(plan["configs"]) == 1 and len(plan["docs"]) == 1,
      "configs=%d docs=%d" % (len(plan["configs"]), len(plan["docs"])))

# ==========================================================================
# G3-3：剥包装层不误伤「顶层直接放文件」的正常包
# ==========================================================================
flat = mkpkg("flat", [
    ("d2rl-foo.dll", DLL),
    ("d2rl-foo.mpq/data/x.sprite", b"SPR"),
    ("README.txt", "plugins\n"),
])
rf = scan_package(flat, RULES)
check("[G3] ★顶层直接放 dll 的包仍认成 1 条（未被剥错）",
      len(rf["packages"]) == 1
      and rf["packages"][0]["display_stem"] == "d2rl-foo.dll",
      str([p["display_stem"] for p in rf["packages"]]))

tree = mkpkg("tree", [
    ("plugins/d2rl-bar.dll", DLL),
    ("config/bar.toml", "k = 1\n"),
])
rt = scan_package(tree, RULES)
check("[G3] ★自带 plugins/ + config/ 目录树的包仍认成 1 条",
      len(rt["packages"]) == 1
      and rt["packages"][0]["display_stem"] == "d2rl-bar.dll",
      str([p["display_stem"] for p in rt["packages"]]))

# mpq 目录不是「外壳」：单子项是 mpq 目录时**绝不能**被吃进去
mpqshell = mkpkg("mpqshell", [("d2rl-zap.mpq/a.sprite", b"S")])
check("[G3] ★唯一子项是 mpq 目录时，_wrapper_root 不剥（mpq 是附属物本体）",
      _wrapper_root(mpqshell) == mpqshell, _wrapper_root(mpqshell))
rs = scan_package(mpqshell, RULES)
si = all_items(rs)
check("[G3] ★mpq 目录仍被整体收下（内含 sprite 未被当插件文件）",
      any(i.get("ext") == ".mpq" and i.get("shape") == "dir" for i in si)
      and not any(i.get("name") == "a.sprite" for i in si),
      str([(i.get("name"), i.get("shape")) for i in si]))

# ==========================================================================
# G3-4：两层包装（A/B/config/x.toml）—— 如实记录行为
# ==========================================================================
two = mkpkg("twowrap", [
    ("A/B/plugins/d2rl-deep.dll", DLL),
    ("A/B/config/deep.toml", "k = 1\n"),
])
r2 = scan_package(two, RULES)
# 循环下剥：A→B 都是无意义外壳，剥到 B 后 plugins/config 落在第 1/2 层 → 认得
check("[G3] ★两层外层包装（A/B/...）也能认出（循环下剥做到）",
      len(r2["packages"]) == 1
      and r2["packages"][0]["display_stem"] == "d2rl-deep.dll",
      str([p["display_stem"] for p in r2["packages"]]) + " / " + str(r2["unmatched"]))

# ==========================================================================
# G3-5：端到端 —— library_import 真实样本，added 必须是 1（用户可见的「0 个」修复）
# ==========================================================================
api.state._pm_cache.clear()
api.state.tabs.clear()
r_lib = asyncio.run(api.library_import(
    api.LibImportReq(paths=[SAMPLE_ZIP], tags="", enable=False)))
check("[G3] ★端到端：monsterdisplay.zip 入库 added=1（不再「导入 0 个」）",
      len(r_lib["added"]) == 1, str(r_lib.get("failed")) + str(r_lib.get("notes")))
if r_lib["added"]:
    a = r_lib["added"][0]
    check("[G3] ★入库条目 stem 正确",
          a["stem"] == "d2rl-monsterdisplay", str(a["stem"]))
    lib = api._library()
    pdir = lib.pkg_dir(a["stem"])
    names = sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []
    check("[G3] ★库里同时有 dll 与 mpq（附属物跟着入库）",
          "d2rl-monsterdisplay.dll" in names
          and "d2rl-monsterdisplay.mpq" in names, str(names))

# ==========================================================================
# G2-1：服务端按相对路径重建目录结构（真实端点，不走内部小函数）
# ==========================================================================
tree_files = [
    ("files", ("d2rl-foo.dll", DLL, "application/octet-stream")),
    ("files", ("foo.toml", b"k = 1\n", "application/octet-stream")),
]
rel = ["pkg/plugins/d2rl-foo.dll", "pkg/config/foo.toml"]
_dirs_before = upload_dirs()                       # 先记录，再触发（纪律）
r_up = client.post("/api/import/upload",
                   data={"rel_paths": json.dumps(rel)},
                   files=tree_files)
_new_dirs = sorted(upload_dirs() - _dirs_before)
check("[G2] 上传文件夹不再 500 / Failed to fetch",
      r_up.status_code == 200, "%s %s" % (r_up.status_code, r_up.text[:120]))
check("[G2] ★每次上传落在唯一子目录里（落点隔离）",
      len(_new_dirs) == 1, "新目录=%s" % _new_dirs)
up_base = (os.path.join(api.TMP_UPLOAD_DIR, _new_dirs[0])
           if len(_new_dirs) == 1 else "")
check("[G2] ★服务端按相对路径重建了目录结构",
      bool(up_base)
      and os.path.isfile(os.path.join(up_base, "pkg", "plugins", "d2rl-foo.dll"))
      and os.path.isfile(os.path.join(up_base, "pkg", "config", "foo.toml")),
      "落点：%s" % (sorted(os.listdir(up_base)) if up_base
                    and os.path.isdir(up_base) else []))

body = r_up.json() if r_up.status_code == 200 else {}
plans = body.get("plans", [])
check("[G2] ★文件夹被当成「一个包」解析（不是每个文件一包）",
      len(plans) == 1, "plans=%d" % len(plans))
if plans:
    pl = plans[0]
    plug_names = [x.get("name") for x in (pl.get("plugins") or [])]
    check("[G2] ★整棵树解析出了 dll 插件",
          "d2rl-foo.dll" in plug_names, str(plug_names))
    check("[G2] ★解析用的 source 是临时打包出来的 zip",
          str(pl.get("source", "")).lower().endswith(".zip"),
          str(pl.get("source")))

# 单文件（无目录分隔符的 rel_paths）仍走原「逐文件解析」路径（回归）
single = client.post("/api/import/upload",
                     data={"rel_paths": json.dumps(["solo.dll"])},
                     files=[("files", ("solo.dll", DLL,
                                       "application/octet-stream"))])
check("[G2] 单文件上传仍可用（回归）",
      single.status_code == 200 and len(single.json().get("plans", [])) == 1,
      "%s %s" % (single.status_code, single.text[:120]))

# ★ 落点隔离的真实收益：同名文件夹二次上传（内容变少）不能看到上次残留。
#   旧实现（共用 TMP_UPLOAD_DIR）下，第二次会把上次多出的 b.dll 也打进包里。
_two = client.post("/api/import/upload",
                   data={"rel_paths": json.dumps(
                       ["iso/plugins/a.dll", "iso/plugins/b.dll"])},
                   files=[("files", ("a.dll", DLL, "application/octet-stream")),
                          ("files", ("b.dll", DLL, "application/octet-stream"))])
_n_first = len(_two.json()["plans"][0]["plugins"]) if _two.json().get("plans") else -1
_one = client.post("/api/import/upload",
                   data={"rel_paths": json.dumps(["iso/plugins/a.dll"])},
                   files=[("files", ("a.dll", DLL, "application/octet-stream"))])
_plans_one = _one.json().get("plans", [])
_n_second = len(_plans_one[0]["plugins"]) if _plans_one else -1
check("[G2] ★二次上传同一文件夹（内容变少）只看到本次内容（无上次残留）",
      _n_first == 2 and _n_second == 1,
      "first=%d second=%d（期望 2 / 1）" % (_n_first, _n_second))

# 每请求子目录仍正常产生（供按天整体清理）
check("[G2] ★每次上传都产生一个唯一子目录（可被按天清理）",
      len(upload_dirs()) >= 3, str(sorted(upload_dirs())))

# ==========================================================================
# G2-2：安全 —— 路径穿越必须被拒绝，且原因可读
# ==========================================================================
def post_evil(rel_name):
    return client.post("/api/import/upload",
                       data={"rel_paths": json.dumps([rel_name])},
                       files=[("files", ("evil.dll", DLL,
                                         "application/octet-stream"))])

for evil in ("../evil.dll", "..\\evil.dll", "C:\\evil.dll", "/etc/passwd",
             "pkg/../../evil.dll"):
    r_ev = post_evil(evil)
    detail = ""
    try:
        detail = str(r_ev.json().get("detail", ""))
    except Exception:
        detail = r_ev.text
    check("[G2] ★拒绝路径穿越 %r（HTTP 400）" % evil,
          r_ev.status_code == 400, "%s %s" % (r_ev.status_code, detail[:80]))
    check("[G2] ★拒绝原因可读：点名「路径穿越」（%r）" % evil,
          "路径穿越" in detail, detail[:120])

# 越界文件绝不能被写出去（上报前先确认没落地）
check("[G2] ★越界文件没有被写到上传目录之外",
      not os.path.isfile(os.path.join(ROOT, "evil.dll"))
      and not os.path.isfile(os.path.join(ROOT, "data", "evil.dll")),
      "越界文件被写出来了！")

# 同一请求里「合法 + 越界」混合时，整体拒绝、不留半个文件（先整体校验）
api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_upload_mix")
mixed = client.post("/api/import/upload",
                    data={"rel_paths": json.dumps(["ok.dll", "../bad.dll"])},
                    files=[("files", ("ok.dll", DLL, "application/octet-stream")),
                           ("files", ("bad.dll", DLL, "application/octet-stream"))])
check("[G2] ★混合请求整体拒绝（400）", mixed.status_code == 400,
      "%s %s" % (mixed.status_code, mixed.text[:80]))
check("[G2] ★整体拒绝时不留半个文件（合法项也没落盘、空目录已清）",
      not find_named(api.TMP_UPLOAD_DIR, "ok.dll")
      and not upload_dirs(),
      "合法项被提前写盘 / 留下空请求目录：%s" % find_named(api.TMP_UPLOAD_DIR, "ok.dll"))
api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_upload")


# ==========================================================================
# G1：showPlans 必须开启弹窗滚动（静态检查 import.js 的真实调用）
# ==========================================================================
def fn_body(src, header, end="\n  },"):
    i = idx_of(src, header)
    if i < 0:
        return ""
    j = idx_of(src[i:], end)
    return src[i:] if j < 0 else src[i:i + j]


with open(os.path.join(PROJECT_ROOT, "web", "static", "js", "import.js"),
          "r", encoding="utf-8") as f:
    IMPORT_JS = f.read()
with open(os.path.join(PROJECT_ROOT, "web", "static", "js", "app.js"),
          "r", encoding="utf-8") as f:
    APP_JS = f.read()
with open(os.path.join(PROJECT_ROOT, "web", "static", "css", "style.css"),
          "r", encoding="utf-8") as f:
    STYLE_CSS = f.read()

sp = fn_body(IMPORT_JS, "showPlans(plans) {")
check("[G1] ★showPlans 的 showModal 传了第 3 个参数 scroll=true",
      ", true, true);" in sp, sp[-120:] if sp else "找不到 showPlans")
check("[G1] showError 的 showModal 也开了 scroll（错误文本不可控）",
      ", true, true);" in fn_body(IMPORT_JS, "showError(msg) {"))

# 修复依赖的 CSS 与 showModal 签名都得在
check("[G1] CSS 里 .modal-scroll 规则存在（内容区滚动 + footer 固定）",
      ".modal-box.modal-scroll" in STYLE_CSS
      and "modal-scroll .modal-footer" in STYLE_CSS, "style.css 缺少 .modal-scroll")
check("[G1] showModal 第三参会加 modal-scroll 类",
      "modal-scroll" in APP_JS and "scroll ?" in APP_JS, "app.js showModal 签名不对")

# ==========================================================================
# G2 前端：真正实现了拖文件夹（webkitGetAsEntry 递归 + 相对路径上传）
# ==========================================================================
check("[G2] ★前端用 webkitGetAsEntry 判断文件 / 目录",
      "webkitGetAsEntry" in IMPORT_JS, "import.js 未使用 webkitGetAsEntry")
check("[G2] ★readEntries 循环读到空为止（一次不一定读完的坑）",
      "readEntries" in IMPORT_JS and "if (!batch || !batch.length)" in IMPORT_JS,
      "import.js 未处理 readEntries 分页")
check("[G2] ★上传时带上相对路径字段 rel_paths（app.js 的 uploadImport）",
      "rel_paths" in APP_JS and 'fd.append("rel_paths"' in APP_JS,
      "app.js 未发送 rel_paths")
check("[G2] ★前端按相对路径收集文件（path 由目录前缀拼出）",
      "path: prefix + entry.name" in IMPORT_JS, "import.js 未构造相对路径")
check("[G2] ★大文件夹有上限，且上限可读",
      "MAX_DROP_FILES" in IMPORT_JS and "MAX_DROP_BYTES" in IMPORT_JS,
      "import.js 未设拖拽上限")
check("[G2] ★上限值为约定的 10000 文件 / 1 GB（够装带贴图的插件）",
      "MAX_DROP_FILES = 10000" in IMPORT_JS
      and "MAX_DROP_BYTES = 1024 * 1024 * 1024" in IMPORT_JS,
      "上限值不是 10000 / 1GB")
check("[G2] ★超限提示说清「已读数 / 上限」两个数值（不静默失败）",
      "已读数 " in IMPORT_JS and "超过上限 " in IMPORT_JS, "提示未给出具体数值")


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
