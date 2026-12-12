# -*- coding: utf-8 -*-
"""生成客户端升级用的 `release/client.json`，并把 exe 复制成发布用的固定名。

用法：

    .venv\\Scripts\\python.exe tools\\build_client_json.py            # 用 dist/ 里最新的 exe
    .venv\\Scripts\\python.exe tools\\build_client_json.py --dry-run   # 只打印，不写盘
    .venv\\Scripts\\python.exe tools\\build_client_json.py --exe dist\\其他.exe --version 26.12.3.00

产出（都在 `release/`）：

    client.json                 ← 挂到 GitHub Release 的资产，客户端读它判断要不要升级
    D2RLoaderManager.exe        ← 发布用的固定文件名（GitHub 资产名不能带中文，
                                   否则 URL 要二次编码，脚本与客户端都容易出错）

为什么资产名要固定成 `D2RLoaderManager.exe`：客户端升级是「下载一个 exe 覆盖自己」，
文件名一旦随版本变，`client_update.apply_pending` 就得从 URL 猜该叫什么，
而 Windows 上留下 `xxx-26.12.2.03.exe.old-时间戳` 这类文件会让玩家以为装错了东西。
固定名 + `client.json` 里记版本，是这类 updater 的标准形态。

`client.json` 结构（客户端 `configview/client_update.py` 按它解析）：

    {
      "version":    "26.12.2.03",     // 这一版的版本号（assets/VERSION 的内容）
      "minVersion": "26.12.0.00",     // 低于它的版本必须整包重装（本轮不用，留位）
      "url":  "https://.../D2RLoaderManager.exe",
      "sha256": "<64 hex>",
      "bytes": 23702602,
      "notes": "多行说明，客户端按行拆成列表显示",
      "builtUtc": "2026-12-13T04:00:00Z"
    }

⚠ `url` 默认填**永久直链**（`releases/latest/download/D2RLoaderManager.exe`）：
资产名固定，所以每个新 Release 自动就是最新链接，发版后不需要回填。
只有想指向别处（比如临时 prerelease）时才用 `--url` 覆盖。
"""
import argparse
import glob
import hashlib
import io
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
REL = os.path.join(ROOT, "release")
VERSION_FILE = os.path.join(ROOT, "assets", "VERSION")
#: 发布用的固定资产名（原因见文件头）
ASSET_NAME = "D2RLoaderManager.exe"
CLIENT_JSON = "client.json"

#: 仓库坐标：**从客户端模块取**，不在这里写死第二份。
#: 写死两份的下场是「发布传到 A 仓、升级检查查 B 仓」，客户端永远看不到新版。
from configview import client_update as _cu  # noqa: E402

REPO = _cu.DEFAULT_REPO

#: 永久直链：资产名固定 → 每个新 Release 自动就是最新，不用发版后回填 URL
DEFAULT_URL = "https://github.com/%s/releases/latest/download/%s" % (REPO, ASSET_NAME)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_version(path=VERSION_FILE):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def newest_exe(dist=None):
    """`dist/` 下最新的 .exe（打包产物）。没有就返回空串。"""
    d = dist or os.path.join(ROOT, "dist")
    cands = [p for p in glob.glob(os.path.join(d, "*.exe"))
             if not p.lower().endswith(".old") and ".old-" not in p.lower()]
    if not cands:
        return ""
    return max(cands, key=os.path.getmtime)


def build(exe, version, url="", notes="", min_version="", dry_run=False):
    if not exe or not os.path.isfile(exe):
        raise SystemExit("找不到 exe：%s" % (exe or "(空)"))
    version = (version or read_version()).strip()
    if not version:
        raise SystemExit("读不到版本号（assets/VERSION 为空，且没给 --version）")
    size = os.path.getsize(exe)
    digest = sha256_of(exe)
    doc = {
        "version": version,
        "minVersion": min_version or "",
        "url": url or "",
        "sha256": digest,
        "bytes": size,
        "notes": notes or "",
        "builtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if dry_run:
        print(json.dumps(doc, ensure_ascii=False, indent=1))
        return doc
    os.makedirs(REL, exist_ok=True)
    # ① 固定名的 exe（跨盘用 copy2；同盘也照拷，发布目录独立于 dist/）
    dest_exe = os.path.join(REL, ASSET_NAME)
    shutil.copy2(exe, dest_exe)
    if sha256_of(dest_exe) != digest:
        raise SystemExit("复制到 release/ 后校验不一致，已中止")
    # ② client.json（原子写）
    p = os.path.join(REL, CLIENT_JSON)
    tmp = p + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    print("已生成：")
    print("  %s  (%d B, sha256=%s…)" % (dest_exe, size, digest[:12]))
    print("  %s  version=%s" % (p, version))
    if not url:
        print()
        print("⚠ url 为空 —— 客户端会显示「这版没有提供自动下载」。")
        print("  发布后把资产直链回填：")
        print("    python tools/build_client_json.py --exe \"%s\" --url <资产直链>" % exe)
    return doc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default="", help="要发布的 exe；省略时取 dist/ 下最新的")
    ap.add_argument("--version", default="", help="版本号；省略时读 assets/VERSION")
    ap.add_argument("--url", default=DEFAULT_URL,
                    help="资产直链；默认用 releases/latest/download 的永久直链")
    ap.add_argument("--min-version", default="", help="低于它必须整包重装")
    ap.add_argument("--notes", default="", help="更新说明，\\n 分行")
    ap.add_argument("--notes-file", default="", help="从文件读更新说明")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    notes = a.notes
    if a.notes_file and os.path.isfile(a.notes_file):
        with io.open(a.notes_file, "r", encoding="utf-8") as f:
            notes = f.read().strip()
    exe = a.exe or newest_exe()
    build(exe, a.version, url=a.url, notes=notes,
          min_version=a.min_version, dry_run=a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
