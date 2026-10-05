"""最小 ASAR 解包器（只读索引 + 按需导出文件），用于分析 D2RMM Custom 的页面结构。

ASAR 布局：4 段 little-endian uint32 头部 → JSON 索引 → 数据区。
本脚本不依赖任何第三方库，只做「列清单」和「导出指定文件」。
"""
import json
import os
import struct
import sys


def read_index(asar_path):
    with open(asar_path, "rb") as f:
        head = f.read(16)
        _sz4, _hdr_padded, _hdr_size, json_size = struct.unpack("<4I", head)
        index = json.loads(f.read(json_size).decode("utf-8"))
        data_offset = 16 + _hdr_padded
    return index, data_offset


def walk(node, prefix=""):
    """深度优先产出 (相对路径, {size, offset}) 或目录项。"""
    for name, meta in (node.get("files") or {}).items():
        p = f"{prefix}/{name}" if prefix else name
        if "files" in meta:
            yield from walk(meta, p)
        else:
            yield p, meta


def main():
    asar_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "list"
    index, data_offset = read_index(asar_path)
    entries = list(walk(index))
    if mode == "list":
        for p, m in sorted(entries):
            print(f"{m.get('size', 0):>10}  {p}")
        return
    if mode == "grep":
        pat = sys.argv[3].lower()
        for p, m in sorted(entries):
            if pat in p.lower():
                print(f"{m.get('size', 0):>10}  {p}")
        return
    if mode == "extract":
        want = sys.argv[3].replace("\\", "/")
        out = sys.argv[4]
        for p, m in entries:
            if p == want:
                with open(asar_path, "rb") as f:
                    f.seek(data_offset + int(m["offset"]))
                    blob = f.read(int(m["size"]))
                os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
                with open(out, "wb") as g:
                    g.write(blob)
                print(f"已导出 {want} -> {out} ({len(blob)} B)")
                return
        print(f"未找到：{want}")
        return
    raise SystemExit(f"未知模式：{mode}")


if __name__ == "__main__":
    main()
