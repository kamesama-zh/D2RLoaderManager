"""统计真实库里各 target 的分布（只读，不改任何文件）。"""
import os, sys, collections
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview import plugin_library as plib

lib = plib.PluginLibrary(plib.library_dir(os.environ.get("APPDATA") and os.path.join(os.environ["APPDATA"], "D2RLoader管理器") or ""))
idx = lib.load_index()
cnt = collections.Counter()
nodll = []
for e in idx["entries"]:
    tgts = set()
    for it in (e.get("extras") or []):
        tgts.add(it.get("target") or "plugins")
    ln = (e.get("lib_name") or "")
    tgts.add("plugins" if ln.lower().endswith(".dll") else "<非dll本体>")
    for t in tgts:
        cnt[t] += 1
    if not ln.lower().endswith(".dll"):
        nodll.append(ln)
print("总条目:", len(idx["entries"]))
print("各目标命中条目数:", dict(cnt))
print("非 dll 本体条目数:", len(nodll))
for n in nodll[:10]:
    print("   ", n)
