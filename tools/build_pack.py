# -*- coding: utf-8 -*-
"""把改版清单里的文件打成发布的 pack（T2）。

用法：
    .venv\\Scripts\\python.exe tools\\build_pack.py --game-dir "H:\\gamess\\Diablo3.3"
    .venv\\Scripts\\python.exe tools\\build_pack.py --game-dir ... --dry-run
    .venv\\Scripts\\python.exe tools\\build_pack.py --verify release\\pack.json
    .venv\\Scripts\\python.exe tools\\build_pack.py --game-dir ... \\
        --since release\\baseline\\manifest-1.0.0.json      # 相对上一版的增量包

三种打包形态：

| only      | 基线                     | 用途 |
|-----------|--------------------------|------|
| `all`     | 无                       | 首次安装的整包（595 MB） |
| `changed` | **官方原版**清单          | 修上游 mod 时补「被改过的官方文件」 |
| `since`   | **上一版我们的清单**      | 玩家 1.0.0 → 1.0.1 的小版本增量（本轮新增） |

★ `changed` 与 `since` 不是一回事：前者比的是「官方游戏原版」，它天然**不含新增文件**
（`delta.added`，例如我们补进去的过滤器），所以过滤器那种「我们新加的东西」永远进不了
`changed` 包；`since` 比的是「我们上一次发布」，新增与内容变化都算，才是真正的版本间增量。

做四件事，顺序固定：
1. 读 `release/manifest.json`，按 `files` 逐条定位磁盘文件（**清单是唯一真相**，
   不按目录扫，避免把清单外的残留一起打进包）；
2. 流式写 zip：边读边算 sha256，与清单不符立刻中止（不产出「看起来完整」的坏包）；
3. 按**已压缩字节**切分（GitHub 单 asset 上限 2 GiB，按未压缩体积估会切得过于保守）；
4. 产出 `release/pack.json`（含 `purpose`，D2 用途识别的第一优先依据）并回读校验。

打包规则（与 T5 对齐实现共用同一套口径）：
- 条目路径 = 清单 `path`，相对游戏根，正斜杠，逐字节对应；
- 每个 zip 内嵌一份 `pack.json` 作为第 0 个条目（玩家把压缩包拖进启动器时靠它认用途）；
  该条目不在清单里，解压时必须跳过；
- zip 用固定时间戳与固定属性写，同一份输入两次打包得到逐字节相同的文件（可复算）。

只读游戏目录，不写任何游戏内文件。
"""

import argparse
import datetime
import hashlib
import json
import os
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_manifest as rm  # noqa: E402

DEFAULT_MANIFEST = os.path.join(ROOT, "release", "manifest.json")
DEFAULT_OUT_DIR = os.path.join(ROOT, "release")

#: `purpose` 取值。D2 决策：启动器先读 pack.json 的 purpose，读不到才看包内特征文件
PURPOSES = ("modpack", "esr-body", "plugins", "filters")

#: 内嵌标记文件名（不在清单里，解压时跳过）。zip 内**永远**叫这个名
PACK_MARKER = "pack.json"

#: 增量包（--since）根目录描述文件用另一个名字，避免与整包描述互相覆盖
INC_MARKER = "pack-inc.json"

#: 固定时间戳：zip 的最小可表示时间是 1980-01-01
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)

#: 压缩级别。6 是 zlib 默认值；实测 .sprite 0.29 / .sprite_old 0.56 / .png 1.00
DEFAULT_LEVEL = 6

#: 单包默认上限（MiB）。GitHub 单 asset 上限 2 GiB，留 148 MiB 余量给头部与多包边界
DEFAULT_PART_MIB = 1900

_MIB = 1024 * 1024


class PackError(RuntimeError):
    """打包错误。带中文原因，调用方可直接展示。"""


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _json_bytes(doc):
    return (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def _part_name(name, version, index):
    base = "pack-%s-%s" % (name, version)
    if index == 1:
        return base + ".zip"
    return "%s-p%d.zip" % (base, index)


def _select_entries(doc, only=None):
    """从清单挑出本次要打包的条目。

    `only` 支持 `all`（完整包）/ `changed`（只打与官方基线不同的部分）。
    排除规则再查一遍：清单若被旧版本工具产出（未过滤日志），这里必须拦住。
    """
    files = doc.get("files")
    if not isinstance(files, list) or not files:
        raise PackError("清单里没有 files 数组或为空，无法打包")
    out = []
    excluded = []
    for f in files:
        rel = rm.validate_rel(f["path"])
        if rm.is_excluded(rel):
            excluded.append(rel)
            continue
        if not isinstance(f.get("sha256"), str) or len(f["sha256"]) != 64:
            raise PackError("清单条目缺 sha256：%s" % rel)
        out.append({"path": rel, "size": int(f["size"]), "sha256": f["sha256"].lower()})
    if not out:
        raise PackError("过滤后没有可打包的条目")
    out.sort(key=lambda x: x["path"].casefold())
    return out, excluded


class _PartWriter(object):
    """单个分包的写入器：负责条目流式写入、逐条 hash 校验、压缩字节计数。"""

    def __init__(self, dest, marker, level):
        self.dest = dest
        self.level = level
        self.entries = []
        self.uncompressed = 0
        self._fh = open(dest, "wb")
        self._zf = zipfile.ZipFile(self._fh, "w", zipfile.ZIP_DEFLATED,
                                   compresslevel=level, allowZip64=True)
        self._add_marker(marker)

    def _zipinfo(self, name):
        zi = zipfile.ZipInfo(name, date_time=_ZIP_DATE)
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.create_system = 0          # MS-DOS：避免 unix 权限位污染可复算性
        zi.external_attr = 0o644 << 16
        return zi

    def _add_marker(self, marker):
        zi = self._zipinfo(PACK_MARKER)
        with self._zf.open(zi, "w") as dst:
            dst.write(_json_bytes(marker))

    def add_file(self, entry, game_dir):
        src = os.path.join(game_dir, entry["path"].replace("/", os.sep))
        try:
            st = os.stat(src)
        except OSError as e:
            raise PackError("读不到磁盘文件：%s（%s）" % (entry["path"], e))
        # 清单与磁盘必须一致：不一致说明清单过期，继续打会把错的文件发出去
        if st.st_size != entry["size"]:
            raise PackError(
                "大小与清单不符：%s（清单 %d，磁盘 %d）——清单已过期，先重跑 build_manifest"
                % (entry["path"], entry["size"], st.st_size))
        h = hashlib.sha256()
        zi = self._zipinfo(entry["path"])
        with open(src, "rb") as fsrc, self._zf.open(zi, "w") as fdst:
            while True:
                b = fsrc.read(1 << 20)
                if not b:
                    break
                h.update(b)
                fdst.write(b)
        digest = h.hexdigest()
        if digest != entry["sha256"]:
            raise PackError("sha256 与清单不符：%s（清单 %s…，实测 %s…）"
                            % (entry["path"], entry["sha256"][:12], digest[:12]))
        self.entries.append(entry["path"])
        self.uncompressed += entry["size"]

    def written_bytes(self):
        return self._fh.tell()

    def close(self):
        self._zf.close()
        self._fh.close()
        return {
            "file": os.path.basename(self.dest),
            "bytes": os.path.getsize(self.dest),
            "sha256": _sha256_file(self.dest),
            "entries": len(self.entries),
            "uncompressedBytes": self.uncompressed,
        }


def build(game_dir, manifest_path, out_dir, *, purpose="modpack", name=None,
          only="all", part_mib=DEFAULT_PART_MIB, level=DEFAULT_LEVEL,
          dry_run=False, on_progress=None, since=None, descriptor_name=None):
    """按清单打包，返回 `pack.json` 文档（dry_run 时为预演文档，未落盘）。

    `since` 传上一版清单路径时进入「版本间增量」模式：只打
    「上一版没有」或「上一版 sha256 不同」的条目，并把基线版本写进 pack.json。

    `descriptor_name` 只改**根目录那份描述文件的文件名**（zip 内嵌条目仍叫
    `pack.json`，客户端靠它认用途）。默认：增量包写 `pack-inc.json`，
    其它写 `pack.json` —— 一次发布里整包与增量包并存时，两份描述不能互相覆盖。
    """
    if purpose not in PURPOSES:
        raise PackError("未知 purpose：%s（可选：%s）" % (purpose, " / ".join(PURPOSES)))
    game_dir = os.path.abspath(game_dir)
    if not os.path.isdir(game_dir):
        raise PackError("游戏目录不存在：%s" % game_dir)

    with open(manifest_path, "rb") as f:
        raw = f.read()
    try:
        doc = json.loads(raw.decode("utf-8"))
    except ValueError as e:
        raise PackError("清单不是合法 JSON：%s（%s）" % (manifest_path, e))

    entries, excluded = _select_entries(doc)
    base = {}
    if since:
        entries, base = _since_entries(entries, since, doc)
        only = "since"
        if not entries:
            n_del = len(base.get("deleted") or []) + len(base.get("vanished") or [])
            if n_del:
                # ★ 2026-12-13（D1）：只有删除、没有文件差异的发布。
                #   增量包的载体是分片 zip，空包在玩家侧无法区分「没东西」与
                #   「包坏了」，所以暂不支持纯删除版。这里把话说清，而不是报一句
                #   「没有差异」让人以为删除被忽略了。
                raise PackError(
                    "相对基线 %s 没有文件差异，但有 %d 项删除（deleted %d / vanished %d）。"
                    "当前增量包至少要含 1 个文件；请把这些删除随同本版的其它改动一起发，"
                    "或改发整包。"
                    % (os.path.basename(since), n_del,
                       len(base.get("deleted") or []), len(base.get("vanished") or [])))
            raise PackError("相对基线 %s 没有任何差异，不需要打增量包"
                            % os.path.basename(since))
    elif only == "changed":
        entries = [e for e in entries if _is_changed(doc, e)]
        if not entries:
            raise PackError("清单里没有与基线不同的条目，无增量可打")
    elif only != "all":
        raise PackError("未知 --only：%s（可选：all / changed）" % only)

    mod = doc.get("mod") or {}
    mod_name = mod.get("name") or ""
    version = doc.get("patchVersion") or "0.0.0"
    pack_name = name or (purpose if only == "all"
                         else purpose + ("-inc" if only == "since" else "-patch"))
    limit = int(part_mib) * _MIB

    # 每个分包内嵌的自描述条目。**只写「我是谁、第几部分」**，不写总部分数：
    # 总部分数要到收尾才知道，而 zip 不支持原地改条目；为此整包重压一遍
    # （1.9 GB 走 expand→deflate）成本比这份信息值高得多。
    # 完整分包列表只放在 release/pack.json 里。
    part_marker = {
        "formatVersion": 1,
        "purpose": purpose,
        "name": pack_name,
        "modName": mod_name,
        "esrVersion": doc.get("esrVersion") or "",
        "patchVersion": version,
        "only": only,
        # 时间戳沿用清单的 `createdUtc`，不取「当前时间」：
        # 同一份清单重复打包必须得到逐字节相同的包（否则无法用 sha256 复算，
        # 每次重打包都会让所有已经下载过的玩家手里的包 hash 对不上）。
        "createdUtc": doc.get("createdUtc") or _utc_now(),
        "manifest": {
            "file": os.path.basename(manifest_path),
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "entries": len(doc.get("files") or []),
        },
        "partIndex": 1,
        "notes": "包内 %s 是本压缩包的自描述条目，不在清单里，解压时必须跳过；"
                 "其余条目路径即清单 path（相对游戏根）；分包总数见同目录 pack.json"
                 % PACK_MARKER,
    }
    # 增量包带上基线版本（完整包没有基线，保持原样不带）
    part_marker.update(base)

    def _with_entries(preview):
        """子集包（changed / since）记下「本包含哪些条目」，verify 才能只核这些。

        完整包不记 —— 8,000 条路径会把 pack.json 从 1 KB 撑到 700 KB，
        而完整包的期望集合本来就等于清单全集，不需要重复一遍。
        """
        if only != "all":
            preview["entryList"] = [e["path"] for e in entries]
        return preview

    if dry_run:
        # 只做分组预演（按未压缩体积估），不碰磁盘写入
        parts = _plan_parts(entries, limit)
        preview = dict(part_marker)
        preview["parts"] = [
            {"file": _part_name(pack_name, version, i + 1), "entries": len(p),
             "uncompressedBytes": sum(e["size"] for e in p)}
            for i, p in enumerate(parts)]
        preview["totalEntries"] = len(entries)
        preview["totalBytes"] = sum(e["size"] for e in entries)
        preview["dryRun"] = True
        preview["excluded"] = excluded
        return _with_entries(preview)

    os.makedirs(out_dir, exist_ok=True)
    parts_meta = []
    idx = 1
    cur = _PartWriter(os.path.join(out_dir, _part_name(pack_name, version, idx)),
                      dict(part_marker, partIndex=idx), level)
    written = 0
    t0 = time.time()
    try:
        for n, entry in enumerate(entries, 1):
            cur.add_file(entry, game_dir)
            written += 1
            if on_progress and written % 200 == 0:
                on_progress(written, len(entries), cur.dest)
            # 切分阈值看**已压缩**字节：按未压缩体积估会切得过于保守
            if cur.written_bytes() >= limit and n < len(entries):
                meta = cur.close()
                meta["index"] = idx
                parts_meta.append(meta)
                idx += 1
                cur = _PartWriter(
                    os.path.join(out_dir, _part_name(pack_name, version, idx)),
                    dict(part_marker, partIndex=idx), level)
        meta = cur.close()
        meta["index"] = idx
        parts_meta.append(meta)
    except BaseException:
        try:
            cur.close()
        except Exception:
            pass
        raise

    elapsed = time.time() - t0
    pack_doc = dict(part_marker)
    # 根目录这份描述的是「整次发布」，不是某个分包，去掉单包字段避免误读
    pack_doc.pop("partIndex", None)
    pack_doc["parts"] = [
        {"file": m["file"], "bytes": m["bytes"], "sha256": m["sha256"],
         "entries": m["entries"], "uncompressedBytes": m["uncompressedBytes"],
         "index": m["index"]}
        for m in parts_meta]
    pack_doc["partCount"] = len(parts_meta)
    pack_doc["totalEntries"] = sum(m["entries"] for m in parts_meta)
    pack_doc["totalBytes"] = sum(m["uncompressedBytes"] for m in parts_meta)
    pack_doc["totalPackedBytes"] = sum(m["bytes"] for m in parts_meta)
    pack_doc["excluded"] = excluded
    pack_doc["buildSeconds"] = round(elapsed, 1)
    _with_entries(pack_doc)
    if descriptor_name is None and only == "since":
        descriptor_name = INC_MARKER
    dest = os.path.join(out_dir, descriptor_name or PACK_MARKER)
    _atomic_write(dest, _json_bytes(pack_doc))
    return pack_doc


def _since_entries(entries, since_path, doc=None):
    """相对「上一版清单」求增量：新增 + 内容变化。返回 `(entries, base)`。

    与 `_is_changed` 的区别见模块头。这里**不复用 `delta`**：`delta` 是相对官方
    原版算的，而增量发布要的是「相对我们上一次发出去的东西」，两者的集合差得很远
    （实测 1.0.0 → 本轮：官方基线 757 条，相对上一版只有 24 条过滤器 + 少量改动）。

    `base` 会写进 pack.json，客户端据此判断「我这一版能不能用这个增量包」——
    `basePatchVersion` 对不上就直接改下全量包，不用等下完 595 MB 才发现基线不对。
    """
    with open(since_path, "rb") as f:
        prev_raw = f.read()
    try:
        prev = json.loads(prev_raw.decode("utf-8"))
    except ValueError as e:
        raise PackError("基线清单不是合法 JSON：%s（%s）" % (since_path, e))
    prev_map = {}
    for f in (prev.get("files") or []):
        if isinstance(f, dict) and f.get("path"):
            prev_map[rm.norm_key(f["path"])] = f

    picked = []
    for e in entries:
        old = prev_map.get(rm.norm_key(e["path"]))
        if old is None or str(old.get("sha256") or "").lower() != e["sha256"].lower():
            picked.append(e)

    base = {
        "basePatchVersion": prev.get("patchVersion") or "",
        "baseManifest": {
            "file": os.path.basename(since_path),
            "entries": len(prev_map),
            "sha256": hashlib.sha256(prev_raw).hexdigest(),
        },
    }

    # ★ 2026-12-13（D1）：「这一版删掉了什么」也要随增量包走。
    #   以前 --since 只算「新增 + 内容变化」，删除的文件完全不见 ——
    #   下架一个插件、清掉废弃资源这类**也是版本迭代的结果**，却发不出去。
    #   这里把两种来源合并：
    #     ① 新清单的 `deleted[]`（发布方声明删除，玩家侧据此生成候选）
    #     ② 基线里有、新清单里没有的路径（真的从包里消失了）
    #   ⚠ 只在描述文件里"登记"，**不自动删玩家的文件** —— 移除仍要玩家在
    #     对齐页勾选才执行，且默认只移进隔离区（可找回）。
    prev_paths = {rm.norm_key(f["path"]) for f in (prev.get("files") or [])}
    now_paths = {rm.norm_key(e["path"]) for e in entries}
    gone = sorted(prev_map[k]["path"] for k in (prev_paths - now_paths))
    declared = []
    for item in ((doc or {}).get("deleted") or []):
        pth = (item or {}).get("path")
        if pth:
            declared.append({"path": pth, "reason": (item or {}).get("reason") or ""})
    base["deleted"] = declared
    base["vanished"] = gone
    return picked, base


def _is_changed(doc, entry):
    """是否属于「相对官方基线有改动」。

    依据是清单的 `delta.changed`（`build_manifest` 产出）。
    改版新增的 `delta.added` 不算 —— 增量包只补「官方有但内容被改」的部分，
    新增文件属于「官方清单不认识」，必须跟完整包或插件包一起发。
    """
    changed = {rm.norm_key(p) for p in ((doc.get("delta") or {}).get("changed") or [])}
    if not changed:
        raise PackError("清单里没有 delta.changed，无法按 --only changed 打包；"
                        "先重跑 build_manifest，或改用 --only all")
    return rm.norm_key(entry["path"]) in changed


def _plan_parts(entries, limit):
    """预演分组：按未压缩体积贪心切分（仅 dry-run 用）。"""
    parts, cur, acc = [], [], 0
    for e in entries:
        if cur and acc + e["size"] > limit:
            parts.append(cur)
            cur, acc = [], 0
        cur.append(e)
        acc += e["size"]
    if cur:
        parts.append(cur)
    return parts


def _atomic_write(dest, data):
    parent = os.path.dirname(os.path.abspath(dest)) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pack-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return dest


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------

def verify(pack_doc, manifest_path, out_dir, *, deep=True, on_progress=None):
    """回读校验：分包 hash / 条目集合 / 逐条 sha256 是否与清单一致。

    返回 `{ok, problems, checkedEntries, parts}`。`problems` 非空即不可发布。
    """
    problems = []
    out_dir = os.path.abspath(out_dir)
    with open(manifest_path, "rb") as f:
        raw = f.read()
    doc = json.loads(raw.decode("utf-8"))
    entries, _ = _select_entries(doc)

    digest = hashlib.sha256(raw).hexdigest()
    if pack_doc.get("manifest", {}).get("sha256") != digest:
        problems.append("pack.json 记录的清单 sha256 与当前清单不一致（清单已更新但未重打包）")

    expected = {e["path"]: e for e in entries}
    # 子集包（changed / since）只核它自己声明的那批条目：
    # 否则「清单里有 7,000 条没进任何分包」会把每个增量包都判成失败。
    listed = pack_doc.get("entryList")
    if isinstance(listed, list) and listed:
        want = {rm.norm_key(p) for p in listed}
        expected = {k: v for k, v in expected.items() if rm.norm_key(k) in want}
    seen = {}
    checked = 0
    for part in pack_doc.get("parts") or []:
        path = os.path.join(out_dir, part["file"])
        if not os.path.isfile(path):
            problems.append("分包不存在：%s" % part["file"])
            continue
        size = os.path.getsize(path)
        if size != part["bytes"]:
            problems.append("分包大小不符：%s（记录 %d，实测 %d）"
                            % (part["file"], part["bytes"], size))
        if _sha256_file(path) != part["sha256"]:
            problems.append("分包 sha256 不符：%s" % part["file"])
        try:
            zf = zipfile.ZipFile(path, "r")
        except zipfile.BadZipFile as e:
            problems.append("分包不是合法 zip：%s（%s）" % (part["file"], e))
            continue
        with zf:
            names = zf.namelist()
            if PACK_MARKER not in names:
                problems.append("分包缺少自描述条目 %s：%s" % (PACK_MARKER, part["file"]))
            extra = [n for n in names if n not in expected and n != PACK_MARKER]
            if extra:
                problems.append("分包里有清单外条目 %d 个，首条：%s（%s）"
                                % (len(extra), extra[0], part["file"]))
            for name in names:
                if name == PACK_MARKER:
                    continue
                e = expected.get(name)
                if e is None:
                    continue
                seen[name] = True
                if not deep:
                    continue
                h = hashlib.sha256()
                with zf.open(name) as f:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        h.update(b)
                if h.hexdigest() != e["sha256"]:
                    problems.append("条目内容与清单不符：%s" % name)
                checked += 1
                if on_progress and checked % 200 == 0:
                    on_progress(checked, len(expected))

    missing = [p for p in expected if p not in seen]
    if missing:
        problems.append("清单里有 %d 条没进任何分包，首条：%s" % (len(missing), missing[0]))

    return {"ok": not problems, "problems": problems,
            "checkedEntries": checked, "parts": len(pack_doc.get("parts") or [])}


def main(argv=None):
    ap = argparse.ArgumentParser(description="把改版清单打成发布 pack")
    ap.add_argument("--game-dir", help="游戏根目录（打包时必填）")
    ap.add_argument("--manifest", default=DEFAULT_MANIFEST, help="清单路径")
    ap.add_argument("--out", default=DEFAULT_OUT_DIR, help="输出目录")
    ap.add_argument("--purpose", default="modpack", choices=PURPOSES,
                    help="包用途（D2 用途识别的第一优先依据）")
    ap.add_argument("--name", default=None, help="包名前缀；默认按 purpose 取")
    ap.add_argument("--only", default="all", choices=("all", "changed"),
                    help="all=完整包（D1 首次发布的形态）/ changed=只打与官方基线不同的部分")
    ap.add_argument("--since", default=None, metavar="PREV_MANIFEST",
                    help="上一版清单；给了就按「相对上一版」打增量包（only 自动为 since）")
    ap.add_argument("--part-mib", type=int, default=DEFAULT_PART_MIB,
                    help="单包上限（MiB，按已压缩体积算）；GitHub 上限 2 GiB")
    ap.add_argument("--level", type=int, default=DEFAULT_LEVEL, help="zlib 压缩级别 0-9")
    ap.add_argument("--dry-run", action="store_true", help="只预演分组，不写文件")
    ap.add_argument("--verify", default=None, metavar="PACK_JSON",
                    help="只校验已产出的 pack.json，不重新打包")
    ap.add_argument("--skip-verify", action="store_true", help="打包后跳过回读校验")
    args = ap.parse_args(argv)

    if args.verify:
        with open(args.verify, "r", encoding="utf-8") as f:
            pack_doc = json.load(f)

        def _tick(n, total):
            sys.stdout.write("\r校验中… %d/%d" % (n, total))
            sys.stdout.flush()
        res = verify(pack_doc, args.manifest, args.out, deep=True, on_progress=_tick)
        sys.stdout.write("\r" + " " * 40 + "\r")
        print("校验结果  : %s（条目 %d / 分包 %d）"
              % ("通过" if res["ok"] else "失败", res["checkedEntries"], res["parts"]))
        for p in res["problems"]:
            print("   ! %s" % p)
        return 0 if res["ok"] else 1

    if not args.game_dir:
        raise SystemExit("打包需要 --game-dir（或用 --verify 只校验）")

    def _tick(n, total, dest=None):
        sys.stdout.write("\r打包中… %d/%d  %s" % (n, total, os.path.basename(dest or "")))
        sys.stdout.flush()

    def _tick_verify(n, total):
        sys.stdout.write("\r校验中… %d/%d" % (n, total))
        sys.stdout.flush()

    t0 = time.time()
    pack_doc = build(args.game_dir, args.manifest, args.out,
                     purpose=args.purpose, name=args.name, only=args.only,
                     part_mib=args.part_mib, level=args.level,
                     dry_run=args.dry_run, since=args.since,
                     on_progress=None if args.dry_run else _tick)
    if not args.dry_run:
        sys.stdout.write("\r" + " " * 60 + "\r")

    print("清单      : %s（%d 条）" % (args.manifest, pack_doc["manifest"]["entries"]))
    print("用途/形态 : %s / %s" % (pack_doc["purpose"], pack_doc["only"]))
    if pack_doc.get("basePatchVersion"):
        print("增量基线  : v%s（%s）" % (pack_doc["basePatchVersion"],
                                         pack_doc.get("baseManifest", {}).get("entries")))
    print("条目      : %d 条，未压缩 %.1f MB" % (pack_doc["totalEntries"],
                                                pack_doc["totalBytes"] / _MIB))
    for p in pack_doc["parts"]:
        packed = p.get("bytes", 0)
        print("   %-32s %6d 条  %8.1f MB 压后 %7.1f MB"
              % (p["file"], p["entries"], p["uncompressedBytes"] / _MIB, packed / _MIB))
    if pack_doc.get("excluded"):
        print("排除      : %d 条（备份/日志，未进包）" % len(pack_doc["excluded"]))
    if args.dry_run:
        print("\n[dry-run] 未写文件（%.1fs）。" % (time.time() - t0))
        return 0
    print("pack.json : %s" % os.path.join(args.out, PACK_MARKER))

    if args.skip_verify:
        return 0
    res = verify(pack_doc, args.manifest, args.out, deep=True, on_progress=_tick_verify)
    sys.stdout.write("\r" + " " * 60 + "\r")
    print("回读校验  : %s（逐条 sha256 核对 %d 条 / 分包 %d 个）"
          % ("通过" if res["ok"] else "失败", res["checkedEntries"], res["parts"]))
    for p in res["problems"]:
        print("   ! %s" % p)
    print("总耗时    : %.1fs" % (time.time() - t0))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
