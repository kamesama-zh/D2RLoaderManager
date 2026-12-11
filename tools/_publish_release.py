# -*- coding: utf-8 -*-
"""把 `release/` 里的清单与分片发成 GitHub Release（T2 收尾）。

## 为什么不用连接器 / 不用 HTTPS 推仓库

- GitHub 连接器对**私有库**没有 release 权限（实测 404），只能走 REST；
- 本机 `github.com:443` 被重置，`git push` 走的是 SSH（另一条路），
  但「建 release / 传 asset」没有 SSH 通道，只能 `api.github.com` + `uploads.github.com`
  （实测这两个都通：api 200 / uploads 302）。

## 凭据：两条路，优先第一条

1. **环境变量** `GITHUB_TOKEN`（或 `GH_TOKEN`）里有 PAT —— 脚本只读环境，不落盘、不打印；
2. `gh auth token` 能取到（即你已经 `gh auth login` 过）—— 同样不打印。

两样都没有就**直接报错退出**，不猜、不提示你在这里粘 token。

## 发布顺序（先草稿，后公开）

    ① 校验产物（调 tools/_verify_release.py，12 项全过才继续）
    ② 建 draft release（tag / 标题 / 说明）
    ③ 传 asset（不覆盖：同名已存在则复用，避免重复上传 595 MB）
    ④ 校验 asset 大小与 digest（GitHub 会回 `digest: sha256:...`）
    ⑤ 通过 `--publish` 才把草稿转公开

这样任何一步失败，留下的是**草稿**而不是一个半公开的坏 release。

## 用法

    :: 先看清要做什么
    .venv/Scripts/python.exe tools/_publish_release.py --dry-run

    :: 真发（草稿）
    .venv/Scripts/python.exe tools/_publish_release.py --notes docs/发布说明-1.0.0.md

    :: 校验通过后公开
    .venv/Scripts/python.exe tools/_publish_release.py --notes docs/发布说明-1.0.0.md --publish

    :: 只查已传的 asset 是否存在
    .venv/Scripts/python.exe tools/_publish_release.py --status
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

API = "https://api.github.com"
UPLOAD = "https://uploads.github.com"
OWNER, REPO = "kamesama-zh", "D2RLoaderManager"
UA = "D2RLoaderManager-release-tool/1"


# --------------------------------------------------------------------------
# 凭据：只从环境或 gh 取，绝不打印
# --------------------------------------------------------------------------
def token():
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        v = (os.environ.get(name) or "").strip()
        if v:
            return v, "环境变量 %s" % name
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True,
                             text=True, timeout=20)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip(), "gh auth token"
    except Exception:                                  # noqa: BLE001
        pass
    return "", ""


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _req(url, tok, method="GET", data=None, headers=None, timeout=60):
    h = {"Accept": "application/vnd.github+json",
         "Authorization": "Bearer " + tok,
         "User-Agent": UA,
         "X-GitHub-Api-Version": "2022-11-28"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, {"raw": body[:400]}
    except Exception as e:                             # noqa: BLE001
        return 0, {"error": str(e)}


# --------------------------------------------------------------------------
# 步骤
# --------------------------------------------------------------------------
def verify(rel_dir):
    print("[1/5] 校验产物 …")
    r = subprocess.run([sys.executable, os.path.join(HERE, "_verify_release.py"),
                        "--release-dir", rel_dir], capture_output=True, text=True)
    tail = [x for x in (r.stdout or "").splitlines() if x.strip()][-3:]
    for line in tail:
        print("      " + line)
    if r.returncode != 0:
        print("      ✗ 产物校验没过，不上传")
        return None
    with io.open(os.path.join(rel_dir, "pack.json"), encoding="utf-8") as f:
        return json.load(f)


def ensure_release(tok, tag, name, notes, draft):
    print("[2/5] 查/建 release %s …" % tag)
    code, doc = _req("%s/repos/%s/%s/releases/tags/%s" % (API, OWNER, REPO, tag), tok)
    if code == 200:
        print("      已存在：id=%s draft=%s（复用，不新建）" % (doc.get("id"), doc.get("draft")))
        if not doc.get("draft") and draft:
            print("      注意：这个 release 已经公开，改不回草稿")
        return doc
    if code not in (404, 0):
        print("      ✗ 查询失败 HTTP %s：%s" % (code, str(doc)[:300]))
        return None
    if code == 0:
        print("      ✗ 网络不通：%s" % doc.get("error"))
        return None
    payload = {"tag_name": tag, "name": name, "body": notes,
               "draft": bool(draft), "prerelease": False}
    code, doc = _req("%s/repos/%s/%s/releases" % (API, OWNER, REPO), tok,
                     method="POST", data=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
    if code not in (200, 201):
        print("      ✗ 建 release 失败 HTTP %s：%s" % (code, str(doc)[:400]))
        return None
    print("      已建：id=%s draft=%s" % (doc.get("id"), doc.get("draft")))
    return doc


def existing_assets(tok, rid):
    code, doc = _req("%s/repos/%s/%s/releases/%s/assets" % (API, OWNER, REPO, rid), tok)
    if code != 200 or not isinstance(doc, list):
        return {}
    return {a.get("name"): a for a in doc}


def upload(tok, rid, path):
    name = os.path.basename(path)
    size = os.path.getsize(path)
    print("[3/5] 传 asset %s（%.1f MB）…" % (name, size / 1048576.0))
    url = "%s/repos/%s/%s/releases/%s/assets?name=%s" % (
        UPLOAD, OWNER, REPO, rid, urllib.parse.quote(name))
    with open(path, "rb") as f:
        h = {"Content-Type": "application/octet-stream",
             "Content-Length": str(size)}
        # 595 MB 单次 POST；给足超时（大文件按 10 分钟量级估）
        code, doc = _req(url, tok, method="POST", data=f, headers=h, timeout=1800)
    if code not in (200, 201):
        print("      ✗ 上传失败 HTTP %s：%s" % (code, str(doc)[:400]))
        return None
    print("      已上传：id=%s state=%s" % (doc.get("id"), doc.get("state")))
    return doc


def check_asset(tok, rid, name, local_size, local_sha):
    print("[4/5] 校验 asset 大小与 digest …")
    a = existing_assets(tok, rid).get(name)
    if not a:
        print("      ✗ release 里没有 %s" % name)
        return False
    ok = True
    print("      大小 %s / 本地 %s" % (a.get("size"), local_size))
    if int(a.get("size") or 0) != local_size:
        print("      ✗ 大小不一致")
        ok = False
    dig = str(a.get("digest") or "")
    if dig.startswith("sha256:"):
        print("      digest %s" % dig[:23])
        if dig[7:].lower() != local_sha.lower():
            print("      ✗ digest 与本地 sha256 不一致")
            ok = False
    else:
        print("      （GitHub 未回 digest，跳过；以本地校验为准）")
    if a.get("state") and a.get("state") != "uploaded":
        print("      ✗ state=%s（应 uploaded）" % a.get("state"))
        ok = False
    return ok


def publish(tok, rid):
    print("[5/5] 草稿转公开 …")
    code, doc = _req("%s/repos/%s/%s/releases/%s" % (API, OWNER, REPO, rid), tok,
                     method="PATCH", data=json.dumps({"draft": False}).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
    if code != 200:
        print("      ✗ 转公开失败 HTTP %s：%s" % (code, str(doc)[:300]))
        return False
    print("      已公开：%s" % doc.get("html_url"))
    return True


def _assets(pack, rel):
    """要挂到 release 上的附件：`(名字, 本地路径, 期望 sha256)`。

    `pack.json` 排第一 —— 它小、玩家必需，先传它，万一 595 MB 传挂了，
    至少「包在哪、每个分片该是多少字节」这份说明书已经在上面。
    """
    out = []
    pj = os.path.join(rel, "pack.json")
    if os.path.isfile(pj):
        out.append(("pack.json", pj, sha256_of(pj).lower()))
    for p in (pack.get("parts") or []):
        nm = os.path.basename(str(p.get("file") or "").replace("/", os.sep))
        ap = os.path.join(rel, str(p.get("file") or "").replace("/", os.sep))
        if nm and os.path.isfile(ap):
            out.append((nm, ap, str(p.get("sha256") or "").lower()))
    return out


def release_url(tok, rid):
    code, doc = _req("%s/repos/%s/%s/releases/%s" % (API, OWNER, REPO, rid), tok)
    return doc.get("html_url") if code == 200 else ""


def main(argv):
    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--release-dir", default=os.path.join(ROOT, "release"))
    ap.add_argument("--tag", default="")
    ap.add_argument("--name", default="")
    ap.add_argument("--notes", default="", help="发布说明 md 路径")
    ap.add_argument("--publish", action="store_true", help="传完把草稿转公开")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--status", action="store_true", help="只查已传情况")
    a = ap.parse_args(argv)

    rel = os.path.abspath(a.release_dir)
    tok, how = token()

    # 先做本地校验（不需要凭据），再谈凭据 —— 这样 `--dry-run` 在没 token
    # 的时候也能跑，能先看清「会传什么、多少字节」，不必等凭据到位。
    pack = verify(rel)
    if not pack:
        return 1
    tag = a.tag or ("v%s" % (pack.get("patchVersion") or "0"))
    name = a.name or ("D2R 改版整合包 %s（ESR %s）"
                      % (pack.get("patchVersion"), pack.get("esrVersion")))
    notes = ""
    if a.notes and os.path.isfile(a.notes):
        with io.open(a.notes, encoding="utf-8") as f:
            notes = f.read()

    # ★ 附件是「pack.json + 全部分片」，不是只有分片。
    #   玩家手册第一节要求 `packs\` 里同时有这两个文件，而 pack.json 只有
    #   949 字节 —— 只传 595 MB 的 zip 的话，玩家拿到手还是不知道该怎么放。
    #   分片按 parts[] 全传（当前 partCount=1，将来拆包不用改脚本）。
    wanted = []
    for nm, ap, sha in _assets(pack, rel):
        wanted.append((ap, nm, os.path.getsize(ap), sha))

    if a.dry_run:
        print("\n[dry-run] 将执行：tag=%s / 附件 %d 个 / 共 %.1f MB / draft → %s"
              % (tag, len(wanted), sum(s for _p, _n, s, _h in wanted) / 1048576.0,
                 "公开" if a.publish else "草稿"))
        for ap, nm, size, sha in wanted:
            print("          %-34s %12d  sha256 %s…" % (nm, size, (sha or "?")[:16]))
        print("[dry-run] 说明 %s 字符" % len(notes))
        print("[dry-run] 凭据：%s" % (how or "没有（真跑会 exit 3）"))
        return 0

    if not tok:
        print("没有 GitHub 凭据。两条路选一条：")
        print("  A) 你自己在终端跑一次 `gh auth login`（token 不会进对话，桌面/浏览器授权即可）")
        print("  B) 把 classic PAT 放进环境变量 GITHUB_TOKEN 再跑本脚本")
        return 3
    print("凭据来源：%s" % how)

    if a.status:
        rid_code, rdoc = _req("%s/repos/%s/%s/releases/tags/%s" % (API, OWNER, REPO, tag), tok)
        if rid_code != 200:
            print("release %s 还不存在（HTTP %s）" % (tag, rid_code))
            return 1
        print("release id=%s draft=%s url=%s" % (rdoc.get("id"), rdoc.get("draft"),
                                                rdoc.get("html_url")))
        for nm, obj in existing_assets(tok, rdoc.get("id")).items():
            print("  asset %-32s %12s bytes  %s" % (nm, obj.get("size"),
                                                    str(obj.get("digest") or "")[:21]))
        return 0

    doc = ensure_release(tok, tag, name, notes, draft=True)
    if not doc:
        return 1
    rid = doc.get("id")

    have = existing_assets(tok, rid)
    for ap, nm, size, sha in wanted:
        if nm in have:
            print("[3/5] %s 已在（%s bytes），跳过上传" % (nm, have[nm].get("size")))
            continue
        if not upload(tok, rid, ap):
            return 1

    bad = []
    for ap, nm, size, sha in wanted:
        if not check_asset(tok, rid, nm, size, sha):
            bad.append(nm)
    if bad:
        print("\n上传了但校验没过（%s）—— release 仍是草稿，别公开。" % "、".join(bad))
        return 1

    pub = release_url(tok, rid)
    if a.publish:
        if not publish(tok, rid):
            return 1
    else:
        print("\n完成（草稿）。确认无误后加 --publish 公开，"
              "或去网页点 Publish release。")
        if pub:
            print("草稿预览：%s" % pub)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
