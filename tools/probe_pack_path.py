"""只读复现（第 1 步）：导出 /api/statepacks 的真实档案路径 + 前端渲染出的内联属性。

产物 build/pack_attr.json 供 tools/probe_pack_path.js 用真实 JS 语义求值。
不写任何文件到用户目录，只读。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import statepack  # noqa: E402

DATA_DIR = os.path.join(os.environ["APPDATA"], "D2RLoader管理器")


def esc2(s):
    """与 web/static/js/app.js::esc2 完全一致。"""
    if s is None:
        return ""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


out = []
for p in statepack.list_state_packs(DATA_DIR):
    path = p.get("path")
    out.append({
        "label": p.get("label"),
        "path": path,
        "isdir": os.path.isdir(path or ""),
        # 前端真实模板： onclick="Versions.detail('${esc2(p.path)}')"
        "attr": 'onclick="Versions.detail(\'%s\')"' % esc2(path),
    })

os.makedirs("build", exist_ok=True)
with open("build/pack_attr.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(f"已写出 {len(out)} 条 -> build/pack_attr.json")
