"""游戏目录快照 / 快照比对 —— 用来证明「一次对齐到底写了哪些字节」。

为什么需要它
------------
对齐（T7）跑完之后，只有两种说法有说服力：

  ① 「报告说写了 0 个」← 这是执行器自己说的话，不能当证据；
  ② 「跑之前和跑之后，磁盘上 40,492 个文件的大小、mtime、sha256 各自是什么」← 这才是证据。

所以这个脚本只做两件事：拍快照、比快照。中间那次对齐由别的脚本去做（
`tools/_e2e_fresh_install.py` 或者真实启动器），本脚本全程只读。

为什么要 mtime，而不只比 sha256
-------------------------------
sha256 能证明「内容一样」，但证明不了「没被重写」。执行器完全可能把同样的字节
再写一遍 —— 内容没变、sha256 一样，可对一个正在跑游戏的玩家来说，重写
1.88 GB 的代价和风险是实打实的（占 IO、杀掉缓存、写一半断电就废了）。
`os.replace` 落盘必然刷新 mtime，所以 **mtime_ns 不变 = 这个文件真的没被碰过**。

40 GB 全量算 sha256 不现实（要读 40 GB），因此：
  - 全目录（40,492 个）只记 `(size, mtime_ns)` —— 纯 stat，秒级；
  - 只对 `--hash-roots` 指定的子树算 sha256 —— 受管子树 1.88 GB，十几秒。

用法
----
    # 拍快照
    python tools/_snapshot_game.py --game H:/gamess/Diablo3.3 --out /tmp/before.json \
        --hash-roots Mods/Alpha

    # 比对（只报差异，无差异时打印「零差异」并返回 0）
    python tools/_snapshot_game.py --diff /tmp/before.json /tmp/after.json

退出码：比对有差异时返回 1，零差异返回 0 —— 方便在批处理里直接当断言用。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

#: 40k 个文件里必然有这些「运行时抖动」的东西，它们改了不代表对齐写了什么。
#: 但**默认不排除**——排除项会让「零差异」这个结论变弱。只有在比对时
#: 确实出现了可解释的抖动，才用 `--ignore` 显式列出（并在报告里写明理由）。
DEFAULT_IGNORE: tuple[str, ...] = ()


def _sha256(path: str, bufsize: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(bufsize)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _norm_rel(root: str, path: str) -> str:
    return os.path.relpath(path, root).replace("\\", "/")


def take(game: str, hash_roots: list[str], ignore: list[str], progress: bool = True):
    game = os.path.abspath(game)
    if not os.path.isdir(game):
        raise SystemExit("不是目录: %s" % game)

    # 归一化 hash_roots：允许带斜杠、大小写不一致（Windows），比对时按小写前缀
    hr = [r.replace("\\", "/").strip("/").lower() for r in hash_roots if r.strip()]
    ig = [r.replace("\\", "/").strip("/").lower() for r in ignore if r.strip()]

    files: dict[str, list[int]] = {}
    hashes: dict[str, str] = {}
    n = 0
    t0 = time.time()

    for dirpath, dirnames, filenames in os.walk(game):
        dirnames.sort(key=str.casefold)
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            rel = _norm_rel(game, p)
            low = rel.lower()
            if any(low == x or low.startswith(x + "/") for x in ig):
                continue
            try:
                st = os.stat(p)
            except OSError:
                # 被独占打开（游戏在跑）或权限不足：记下来，不静默跳过
                files[rel] = [-1, -1]
                continue
            files[rel] = [st.st_size, st.st_mtime_ns]
            n += 1
            if progress and n % 10000 == 0:
                print("  … 已扫 %d 个文件" % n, flush=True)
            if any(low == x or low.startswith(x + "/") for x in hr):
                try:
                    hashes[rel] = _sha256(p)
                except OSError:
                    hashes[rel] = ""

    doc = {
        "format": 1,
        "game": game,
        "takenAt": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()),
        "elapsedSec": round(time.time() - t0, 2),
        "hashRoots": hash_roots,
        "ignore": ignore,
        "filesN": len(files),
        "bytes": sum(v[0] for v in files.values() if v[0] > 0),
        "hashedN": len(hashes),
        "files": files,
        "hashes": hashes,
    }
    return doc


def _flat(doc: dict) -> dict[str, tuple[int, int]]:
    return {k: (v[0], v[1]) for k, v in doc["files"].items()}


def compare(a: dict, b: dict):
    """返回 (差异列表, 统计字典)。差异列表为空 = 零差异。"""
    fa, fb = _flat(a), _flat(b)
    ka, kb = set(fa), set(fb)
    ha, hb = a.get("hashes") or {}, b.get("hashes") or {}

    out: list[dict] = []
    for p in sorted(ka - kb):
        out.append({"path": p, "kind": "removed", "before": fa[p]})
    for p in sorted(kb - ka):
        out.append({"path": p, "kind": "added", "after": fb[p]})
    for p in sorted(ka & kb):
        sa, ma = fa[p]
        sb, mb = fb[p]
        if sa != sb:
            out.append({"path": p, "kind": "size", "before": [sa, ma], "after": [sb, mb]})
        elif ma != mb:
            # 内容可能一样，也可能不一样 —— 有 hash 就直接说清楚
            h_a, h_b = ha.get(p), hb.get(p)
            kind = "mtime" if (h_a is None or h_b is None or h_a == h_b) else "hash"
            out.append({"path": p, "kind": kind, "before": [sa, ma], "after": [sb, mb],
                        "sha_before": (h_a or "")[:12], "sha_after": (h_b or "")[:12]})
        else:
            if p in ha and p in hb and ha[p] != hb[p]:
                out.append({"path": p, "kind": "hash", "before": [sa, ma], "after": [sb, mb],
                            "sha_before": ha[p][:12], "sha_after": hb[p][:12]})

    stat = {
        "filesBefore": len(fa), "filesAfter": len(fb),
        "added": sum(1 for d in out if d["kind"] == "added"),
        "removed": sum(1 for d in out if d["kind"] == "removed"),
        "sizeChanged": sum(1 for d in out if d["kind"] == "size"),
        "mtimeOnly": sum(1 for d in out if d["kind"] == "mtime"),
        "hashChanged": sum(1 for d in out if d["kind"] == "hash"),
        "hashedBefore": len(ha), "hashedAfter": len(hb),
    }
    return out, stat


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="游戏目录快照 / 比对")
    ap.add_argument("--game", help="要拍快照的游戏目录")
    ap.add_argument("--out", help="快照写成这个 JSON")
    ap.add_argument("--hash-roots", default="",
                    help="对这些相对路径（逗号分隔）算 sha256，其余只记 size+mtime")
    ap.add_argument("--ignore", default="", help="排除的相对路径前缀（逗号分隔），慎用")
    ap.add_argument("--diff", nargs=2, metavar=("BEFORE", "AFTER"), help="比对两份快照")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    if a.diff:
        with open(a.diff[0], encoding="utf-8") as f:
            before = json.load(f)
        with open(a.diff[1], encoding="utf-8") as f:
            after = json.load(f)
        diffs, stat = compare(before, after)
        print("--- 快照比对 ---")
        print("  游戏目录   : %s" % before.get("game"))
        print("  拍摄时间   : %s → %s" % (before.get("takenAt"), after.get("takenAt")))
        print("  文件数     : %d → %d" % (stat["filesBefore"], stat["filesAfter"]))
        print("  新增 %d / 删除 %d / 大小变 %d / 仅mtime变 %d / 内容变 %d"
              % (stat["added"], stat["removed"], stat["sizeChanged"],
                 stat["mtimeOnly"], stat["hashChanged"]))
        print("  被算哈希   : %d → %d 条" % (stat["hashedBefore"], stat["hashedAfter"]))
        if not diffs:
            print("\n  零差异：一个文件都没被添加、删除、改大小、改 mtime、改内容。")
            return 0
        print("\n  差异明细（最多 60 条）：")
        for d in diffs[:60]:
            extra = ""
            if d.get("sha_before") or d.get("sha_after"):
                extra = "  sha %s → %s" % (d.get("sha_before", ""), d.get("sha_after", ""))
            print("   [%-7s] %s%s" % (d["kind"], d["path"], extra))
        if len(diffs) > 60:
            print("   … 另有 %d 条" % (len(diffs) - 60))
        return 1

    if not a.game or not a.out:
        ap.error("拍快照需要 --game 与 --out")

    hash_roots = [x.strip() for x in a.hash_roots.split(",") if x.strip()]
    ignore = [x.strip() for x in a.ignore.split(",") if x.strip()]
    doc = take(a.game, hash_roots, ignore, progress=not a.quiet)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=0)
    if not a.quiet:
        print("\n--- 快照已写 ---")
        print("  目录   : %s" % doc["game"])
        print("  文件   : %d 个 / %.1f MB" % (doc["filesN"], doc["bytes"] / 1048576.0))
        print("  哈希   : %d 个（%s）" % (doc["hashedN"], a.hash_roots or "无"))
        print("  耗时   : %.1f 秒" % doc["elapsedSec"])
        print("  输出   : %s" % os.path.abspath(a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
