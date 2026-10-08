# -*- coding: utf-8 -*-
"""上限验证：`MAX_UPLOAD_FILES = 10000` 这道闸门**本身**要站得住（2026-10-08）。

## 为什么单独测「上限本身」

前几道缺陷（G1/G2/G3）都在修「行为」，唯独上限是个**数字**：数字写大了
（框架先拒）或写小了（用户被误拦）都看不出来。用户明确要求：**造 10000 个
文件走一次真实上传**，断言不崩 / 不超时 / 落盘数量正确 / 第 10001 个被
**明确拒绝并说清数值**。

## 关键发现（差点让整条验证空转）

`files: list[UploadFile] = File(...)` 底层是 Starlette `MultiPartParser`，
其 `max_files` 默认 **1000**。也就是说改造前，10000 这个上限**根本到不了**：
    10000 -> 400 "Too many files. Maximum number of files is 1000."
于是 `/api/import/upload` 改成**手动解析表单**并抬 `max_files` /
`max_part_size`（见 `web/api.py` 的 `_read_upload_form`）。本文件里
「1001 个能过」那条断言，就是**钉住这次 bypass 的**：撤销手动解析、
退回 `File(...)`，它立刻转红。

## 断言纪律
- 断言打**真实调用链**（`TestClient` POST `/api/import/upload`），不直连内部；
- 「落盘数量正确」数**真实文件**，不数返回值；
- 拒绝类断言**同时**核对「说清了数值」且**没有漏英文框架原文**；
- 时延给足余量（只断「没有离谱地卡死」，不断死具体秒数）。
"""
import atexit
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)
sys.path.insert(0, PROJECT_ROOT)

from fastapi.testclient import TestClient            # noqa: E402
from web import api                                  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_uplimit_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

# 测试隔离：数据目录 / 上传临时目录全部指到沙盒
api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_upload")
api.TMP_IMPORT_DIR = os.path.join(api.DATA_DIR, ".tmp_import")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}

client = TestClient(api.app, raise_server_exceptions=False)

N = api.MAX_UPLOAD_FILES


def mk(n, top):
    """造 n 个 1 字节文件；返回 (multipart files 列表, rel_paths 列表)。

    `top` 为顶层目录名 → 走「拖文件夹」路径（整棵树一个包）；为空 → 逐文件。
    """
    files, rel = [], []
    for i in range(n):
        nm = ("%s/f%05d.dll" % (top, i)) if top else ("f%05d.dll" % i)
        rel.append(nm)
        files.append(("files", (nm.split("/")[-1], b"A",
                                "application/octet-stream")))
    return files, rel


def count_under(path):
    """递归数 `path` 下的真实文件数。"""
    if not os.path.isdir(path):
        return 0
    return sum(len(f) for _dp, _dn, f in os.walk(path))


def fresh_tmp():
    """换一个全新的上传临时目录（每个子场景独立计数，避免互相污染）。"""
    api.TMP_UPLOAD_DIR = os.path.join(api.DATA_DIR, ".tmp_%s" % len(_results))
    os.makedirs(api.TMP_UPLOAD_DIR, exist_ok=True)
    return api.TMP_UPLOAD_DIR


# ==========================================================================
# 0. 口径固定：上限就是 10000 文件 / 1 GB（不然一切白测）
# ==========================================================================
check("[上限] MAX_UPLOAD_FILES = 10000", N == 10000, str(N))
check("[上限] MAX_UPLOAD_BYTES = 1 GB",
      api.MAX_UPLOAD_BYTES == 1024 * 1024 * 1024,
      str(api.MAX_UPLOAD_BYTES))

# ==========================================================================
# 1. ★ 1001 个能过 —— 证明「框架 1000 文件闸门」已被手动解析绕过
#
#    这是整份验证的**地基**：撤销 `_read_upload_form`、退回
#    `files: list[UploadFile] = File(...)` 时，这一条会 400 转红。
# ==========================================================================
fresh_tmp()
f101, rel101 = mk(1001, "p101")
r_101 = client.post("/api/import/upload",
                    data={"rel_paths": json.dumps(rel101)}, files=f101)
check("[上限] ★1001 个文件能通过（已绕过 Starlette 默认 1000 闸门）",
      r_101.status_code == 200, "%s %s" % (r_101.status_code, r_101.text[:120]))
_b101 = os.listdir(api.TMP_UPLOAD_DIR)
check("[上限] 1001 个都落到唯一请求子目录里的 p101/ 下",
      len(_b101) == 1
      and count_under(os.path.join(api.TMP_UPLOAD_DIR, _b101[0], "p101")) == 1001,
      "子目录=%s 落盘=%d" % (_b101, count_under(
          os.path.join(api.TMP_UPLOAD_DIR, _b101[0], "p101")) if _b101 else 0))

# ==========================================================================
# 2. ★ 恰好 10000 个：真实上传，不崩 / 不超时 / 落盘数量正确
# ==========================================================================
base_dir = fresh_tmp()
f10k, rel10k = mk(10000, "bigplug")
t0 = time.time()
r_10k = client.post("/api/import/upload",
                    data={"rel_paths": json.dumps(rel10k)}, files=f10k)
dt = time.time() - t0
check("[上限] ★10000 个文件真实上传不崩（HTTP 200）",
      r_10k.status_code == 200, "%s %s" % (r_10k.status_code, r_10k.text[:120]))
check("[上限] ★10000 个文件上传没有离谱地卡死（< 180s，实测 %.1fs）" % dt,
      dt < 180, "耗时 %.2fs" % dt)

_subdirs = [d for d in os.listdir(base_dir)
            if os.path.isdir(os.path.join(base_dir, d))]
check("[上限] 10000 个请求落在唯一子目录里",
      len(_subdirs) == 1, str(_subdirs))
_landed = count_under(os.path.join(base_dir, _subdirs[0], "bigplug")) \
    if _subdirs else 0
check("[上限] ★落盘数量精确 = 10000（数真实文件，不数返回值）",
      _landed == 10000, "落盘 %d" % _landed)

_body = r_10k.json() if r_10k.status_code == 200 else {}
_plans = _body.get("plans", [])
check("[上限] 整棵树被当成 1 个包解析（不是 10000 个碎片 plan）",
      len(_plans) == 1, "plans=%d" % len(_plans))
_plug = len(_plans[0].get("plugins", [])) if _plans else -1
check("[上限] ★包内插件数 = 10000（一个不丢）", _plug == 10000, "plugins=%d" % _plug)

# ==========================================================================
# 3. ★ 第 10001 个：明确拒绝 + 说清两个数值（且不漏英文框架原文）
# ==========================================================================
fresh_tmp()
f1more, rel1more = mk(10001, "toobig")
r_more = client.post("/api/import/upload",
                     data={"rel_paths": json.dumps(rel1more)}, files=f1more)
check("[上限] ★第 10001 个被拒绝（HTTP 400）",
      r_more.status_code == 400, "%s %s" % (r_more.status_code, r_more.text[:120]))
try:
    _detail = str((r_more.json() or {}).get("detail", ""))
except Exception:
    _detail = r_more.text
check("[上限] ★拒绝原因说清「本次 10001」",
      "10001" in _detail, _detail[:160])
check("[上限] ★拒绝原因说清「上限 10000」",
      "10000" in _detail, _detail[:160])
check("[上限] ★拒绝的是**我们自己**的闸门，不是框架英文原文",
      "Maximum number of files" not in _detail, _detail[:160])
check("[上限] ★超限时不留半个文件（整体拒绝）",
      count_under(api.TMP_UPLOAD_DIR) == 0,
      str([n for n in os.listdir(api.TMP_UPLOAD_DIR)]))

# ==========================================================================
# 4. 静态：`/api/import/upload` 必须走手动解析（防止将来改回 File(...)）
# ==========================================================================
def code_only(src):
    """剥掉注释与文档字符串，只留真正的代码行。

    `import_upload` 的文档字符串里**故意**写了 `File(...)`（说明「为什么不用它」），
    直接 `in` 匹配会把说明当成实现、恒假红。所以要比对的是**代码**。
    """
    out, in_doc = [], False
    for line in src.splitlines():
        st = line.strip()
        if in_doc:
            if st.endswith('"""') or st.endswith("'''"):
                in_doc = False
            continue
        if st.startswith('"""') or st.startswith("'''"):
            if not (st.endswith('"""') and len(st) > 3) and \
               not (st.endswith("'''") and len(st) > 3):
                in_doc = True
            continue
        if st.startswith("#"):
            continue
        out.append(line.split("  #")[0])
    return "\n".join(out)


with open(os.path.join(PROJECT_ROOT, "web", "api.py"), "r",
          encoding="utf-8") as f:
    API_SRC = f.read()

_i = API_SRC.find("async def import_upload(")
_j = API_SRC.find("@app.post(\"/api/import/install\")", _i)
_region = API_SRC[_i:_j] if (_i >= 0 and _j > _i) else ""
_body = code_only(_region)
check("[上限] ★/api/import/upload 手动解析表单（改调 _read_upload_form）",
      "_read_upload_form(request)" in _body, _body[:200])
check("[上限] ★不再用 File(...) 绑定 files（会被框架 1000 闸门卡死）",
      "File(...)" not in _body, _body[:200])
check("[上限] 手动解析里抬了 max_files（否则 10000 到不了）",
      "max_files=" in code_only(API_SRC[
          API_SRC.find("async def _read_upload_form("):
          API_SRC.find("async def import_upload(")]),
      "未抬 max_files")
check("[上限] 上传上限常量与前端 MAX_DROP_FILES 同口径（10000）",
      "MAX_UPLOAD_FILES = 10000" in API_SRC, "api.py 未设 10000 上限")


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
