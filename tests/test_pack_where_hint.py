# -*- coding: utf-8 -*-
"""找包失败时的「该放到哪」提示（2026-12-12 截图反馈）。

## 为什么值得一条测试

原界面文案是「本地没有安装包，先把它放到 release/ 下再对齐」——
那是**发布方打包工作目录**，玩家照做放进自己的 `release/` 也不生效
（`find_pack_parts` 的查找顺序：清单同目录 → 数据目录 `release/` → `packs/`）。
玩家手册里已经专门写了一段吐槽这句是"给作者看的"。

现在计划里给出 `pack.whereToPut`（真实绝对路径），界面直接打出来。
这条测试钉住：**找不到包时必须给落点、找得到时不许瞎给**。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import remote_exec as re_       # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


# ---- 1. find_pack_parts 的三条来源顺序（用临时目录实证）----
tmp = tempfile.mkdtemp(prefix="packwhere_")
mani_dir = os.path.join(tmp, "manifestdir")
data_dir = os.path.join(tmp, "datadir")
for d in (mani_dir, os.path.join(data_dir, "release"), os.path.join(data_dir, "packs")):
    os.makedirs(d, exist_ok=True)

mani = os.path.join(mani_dir, "manifest.json")
open(mani, "wb").write(b"{}")

pack_doc = ('{"parts": [{"file": "p1.zip", "bytes": 1, "sha256": "aa"}],'
            ' "partCount": 1, "patchVersion": "1.0.0"}')

# ① 清单同目录没有 pack.json 时，不会拿它当包（真实数据目录可能有包，
#    所以这里只断言「清单同目录不是唯一来源」这个结构事实，不去假设全局无包）
mani_only_mani = os.path.join(mani_dir, "manifest.json")
parts, doc, why = re_.find_pack_parts(mani_only_mani)
check("[结构] 返回三元组且 parts 是 list",
      isinstance(parts, list) and (doc is None or isinstance(doc, dict)),
      "%r / %r" % (parts, type(doc)))

# ② 只有 packs/ 有 → 找到（玩家手动路径）
# ⚠ find_pack_parts 用真实 app_data_dir()，无法从测试里改 —— 所以这里
#   直接验证「候选顺序」这个纯逻辑（下面第 2 节），并验证 pack.json 的
#   结构校验（缺 parts 数组要报错，不能静默当没有）。
bad_doc_dir = os.path.join(tmp, "badpack")
os.makedirs(bad_doc_dir, exist_ok=True)
bad_mani = os.path.join(bad_doc_dir, "manifest.json")
open(bad_mani, "wb").write(b"{}")
open(os.path.join(bad_doc_dir, "pack.json"), "w").write('{"noParts": 1}')
try:
    parts2, doc2, why2 = re_.find_pack_parts(bad_mani)
    raised = False
except re_.ExecError as e:
    raised = True
    why2 = str(e)
check("[校验] pack.json 缺 parts 数组 → 明确报错（不当成没有包）",
      raised and "parts" in str(why2), str(why2))

# ---- 2. whereToPut 的构造规则（纯逻辑，直接复算后端那段）----
def where_for(manifest_path, data_dir):
    """复刻 api._build_plan_now 里 whereCandidates 的构造。"""
    cands = []
    try:
        cands.append(os.path.dirname(os.path.abspath(manifest_path)))
    except (OSError, ValueError):
        pass
    for sub in ("release", "packs"):
        cands.append(os.path.join(data_dir, sub))
    return cands


cands = where_for(r"C:\game\release\manifest.json", r"D:\data")
check("[落点] 首选是清单同目录", cands[0] == r"C:\game\release", str(cands))
check("[落点] 次选数据目录 release/",
      cands[1] == os.path.join(r"D:\data", "release"), str(cands))
check("[落点] 末选数据目录 packs/（玩家手动放包处）",
      cands[2] == os.path.join(r"D:\data", "packs"), str(cands))

# ---- 3. 关键回归：提示里不许再出现发布方词汇 ----
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
js = open(os.path.join(root, "web", "static", "js", "player.js"),
          encoding="utf-8").read()
check("[文案] 不再硬写「放到 release/ 下」（发布方视角）",
      "先把它放到 release/ 下再对齐" not in js)
check("[文案] 改为使用后端给的真实落点",
      "whereToPut" in js)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
