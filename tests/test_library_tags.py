# -*- coding: utf-8 -*-
"""F2/F3/F4（2026-10-07）：标签自定义增删 + 已加载/未加载 + 手动标记作者。

## 用户反馈

「插件库标签搜索做成自定义增删，加上已加载和未加载标签，没能成功自动识别到
作者就加个手动标记作者的功能」

## 三件事

**F2 标签自定义增删**：`PRESET_TAGS` 原来是**写死的常量** ——
标签是使用者自己的分类习惯，写死意味着永远只能在别人规定的 8 个筐里放东西。
现在标签存进**库索引**（`index.json` 的顶层 `tags` 字段）：
- 没设置过 → 返回内置默认，**不写盘**（写盘会把"默认"变成"用户确实编辑过"，
  从此再也回不到默认）
- 一旦增删过 → 以索引为准，**空列表也是合法值**（用户可以故意全删光）

**F3 已加载/未加载**：与「三态」是**两个维度**，不能合并 ——
三态说的是"装了能不能跑"（读自日志），这里是"装没装"（看使用目录）。
后端给 `stats.not_installed` 计数。

**F4 手动标记作者**：`detect_authors()` 认不出来时条目归「未知作者」
（用户截图里 30 个）。`LibMetaReq` 加 `author` 字段，
`group_by_author()` 已优先用条目上的 `author`。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import atexit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import plugin_library as pl          # noqa: E402
from web import api                                   # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


TMP = tempfile.mkdtemp(prefix="f234_")
atexit.register(shutil.rmtree, TMP, True)

LIB = os.path.join(TMP, "plugin-library")
os.makedirs(LIB)
lib = pl.PluginLibrary(LIB)

# ================= F2：标签自定义增删 =================

# ---- 1. 未设置过 → 内置默认，且**不写盘** ----
check("[F2] 没设置过时返回内置默认",
      lib.get_tags() == pl.PRESET_TAGS, str(lib.get_tags()))
idx_raw = lib.load_index()
check("[F2] ★默认值**不写盘**（写盘会让用户再也回不到默认）",
      "tags" not in idx_raw, str(list(idx_raw.keys())))

# ---- 2. 设过之后以索引为准 ----
lib.set_tags(["我的分类", "另一个"])
check("[F2] 设置后读回来一致", lib.get_tags() == ["我的分类", "另一个"],
      str(lib.get_tags()))
check("[F2] ★确实落盘了",
      "tags" in lib.load_index(),
      str(list(lib.load_index().keys())))

# ---- 3. ★空列表是合法值（用户可以全删光）----
lib.set_tags([])
check("[F2] ★★空列表设置后读回空列表（不退回默认）",
      lib.get_tags() == [], str(lib.get_tags()))

# ---- 4. 去重保序、去空白 ----
lib.set_tags(["  A  ", "B", "A", "", "  ", "C", "B"])
check("[F2] 去重保序 + 去首尾空白",
      lib.get_tags() == ["A", "B", "C"], str(lib.get_tags()))

# ---- 5. ★含特殊字符的标签能原样存取（前端索引寻址的前提）----
WEIRD = ["a'b", 'c"d', "e\\f", "g</span>", "中文/带-符号"]
lib.set_tags(WEIRD)
check("[F2] ★★含引号/反斜杠/尖括号的标签原样往返",
      lib.get_tags() == WEIRD, str(lib.get_tags()))
# 落盘后重新读（确认 JSON 序列化不炸）
lib2 = pl.PluginLibrary(LIB)
check("[F2] ★重新打开库后特殊标签仍在",
      lib2.get_tags() == WEIRD, str(lib2.get_tags()))

# ---- 6. 损坏数据不抛，退回默认 ----
p = lib.index_path
orig = io.open(p, encoding="utf-8").read()
try:
    bad = json.loads(orig)
    bad["tags"] = "不是列表"
    io.open(p, "w", encoding="utf-8").write(json.dumps(bad, ensure_ascii=False))
    check("[F2] ★tags 是脏数据时退回默认而不抛",
          lib.get_tags() == pl.PRESET_TAGS, str(lib.get_tags()))
finally:
    io.open(p, "w", encoding="utf-8").write(orig)
lib.set_tags(WEIRD)

# ================= API 层 =================

api.DATA_DIR = TMP
api._library = lambda: lib
from fastapi.testclient import TestClient                    # noqa: E402
client = TestClient(api.app)

r = client.get("/api/library/tags").json()
check("[F2] GET /api/library/tags 返回当前标签", r.get("tags") == WEIRD, str(r)[:120])

r = client.post("/api/library/tags", json={"tags": ["X", "Y"]}).json()
check("[F2] POST 整表替换", r.get("tags") == ["X", "Y"], str(r)[:120])
check("[F2] POST 后确实生效", lib.get_tags() == ["X", "Y"])

r = client.post("/api/library/tags", json={"tags": []}).json()
check("[F2] ★API 也允许清空为 []", r.get("tags") == [], str(r)[:120])

# ================= F4：手动标记作者 =================

lib.set_tags(["t"])
# 造一个条目
d = os.path.join(LIB, "pkgs", "d2rl-unknown-thing")
os.makedirs(d, exist_ok=True)
with io.open(os.path.join(d, "d2rl-unknown-thing.dll"), "wb") as f:
    f.write(b"MZ" + b"\0" * 64)
idx = lib.load_index()
idx["entries"] = [{
    "lib_name": "d2rl-unknown-thing.dll", "stem": "d2rl-unknown-thing",
    "pkg_dir": "d2rl-unknown-thing", "author": "", "tags": [],
}]
lib.save_index(idx)

r = client.post("/api/library/meta", json={
    "lib_name": "d2rl-unknown-thing.dll", "author": "某作者"}).json()
check("[F4] 保存作者成功", r.get("ok") is True, str(r)[:120])
check("[F4] ★作者真的写进条目",
      (r.get("entry") or {}).get("author") == "某作者",
      str((r.get("entry") or {}).get("author")))

# ★ 关键：group_by_author 必须优先用手填的作者
# `group_by_author` 返回 {作者: [条目]} 的 dict（不是 list of dict）
groups = lib.group_by_author(lib.list_entries())
names = list(groups.keys())
check("[F4] ★★手填作者在分组里生效（不再归「未知作者」）",
      "某作者" in names, str(names))

# 清空 = 改回自动识别
r = client.post("/api/library/meta", json={
    "lib_name": "d2rl-unknown-thing.dll", "author": ""}).json()
check("[F4] ★空串可清空手填作者", (r.get("entry") or {}).get("author") == "",
      str((r.get("entry") or {}).get("author")))
groups2 = lib.group_by_author(lib.list_entries())
check("[F4] 清空后回到自动识别（不再显示手填名）",
      "某作者" not in list(groups2.keys()),
      str(list(groups2.keys())))

# 不改作者时不能把已有作者抹掉（字段是 Optional，不传=不动）
client.post("/api/library/meta", json={
    "lib_name": "d2rl-unknown-thing.dll", "author": "保留我"})
r = client.post("/api/library/meta", json={
    "lib_name": "d2rl-unknown-thing.dll", "tags": "t1"}).json()
check("[F4] ★不传 author 时已有作者不被抹掉",
      (r.get("entry") or {}).get("author") == "保留我",
      str((r.get("entry") or {}).get("author")))

# ================= F3：stats.not_installed =================

real_lib = pl.PluginLibrary(os.path.join(TMP, "lib3"))
os.makedirs(os.path.join(TMP, "lib3"), exist_ok=True)
idx3 = real_lib.load_index()
idx3["entries"] = [
    {"lib_name": "a.dll", "stem": "a"},
    {"lib_name": "b.dll", "stem": "b"},
    {"lib_name": "c.dll", "stem": "c"},
]
real_lib.save_index(idx3)

# ⚠️ 必须造**真实的使用目录**：`list_entries(plugins_dir)` 会调 `sync_scope`
#   按目录里的**真实文件**重算 installed —— 索引里写的 installed **不作数**
#   （这是对的：以实际文件为准，不信陈旧记录）。
#   我第一版只在索引里写 installed 字段 → 全被重算成未装 → 断言红了。
#   那是**测试的假设错**，不是实现错。
PLUG3 = os.path.join(TMP, "use3", "plugins")
os.makedirs(os.path.join(PLUG3, "disabled"), exist_ok=True)
with io.open(os.path.join(PLUG3, "a.dll"), "wb") as f:      # 顶层带 .dll → 启用
    f.write(b"MZ" + bytes(64))
with io.open(os.path.join(PLUG3, "disabled", "b.dll"), "wb") as f:  # 在 disabled/ → 停用
    f.write(b"MZ" + bytes(64))
# c 哪里都没有 → 未装（none）
api._lib_scope_paths = lambda scope=None: (PLUG3, None)
api._library = lambda: real_lib
r = client.get("/api/library").json()
st = r.get("stats") or {}
check("[F3] ★stats.installed 数正确（只有 1 个 enabled）",
      st.get("installed") == 1, str(st))
check("[F3] ★stats.not_installed 数正确（disabled + none = 2）",
      st.get("not_installed") == 2, str(st))
check("[F3] ★两个计数加起来等于总数",
      (st.get("installed") or 0) + (st.get("not_installed") or 0)
      == st.get("total"), str(st))
check("[F3] 返回里有 tags 字段（新）", "tags" in r, str(list(r.keys()))[:120])
check("[F3] default_tags 供「恢复默认」用",
      r.get("default_tags") == pl.PRESET_TAGS, str(r.get("default_tags")))

# ================= 汇总 =================
print("=" * 60)
ok = sum(1 for _, c, _ in _results if c)
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  <- " + detail) if (detail and not cond) else ""))
print("=" * 60)
print("共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(_results) - ok))
sys.exit(0 if ok == len(_results) else 1)