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
import time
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
        print("      [FAIL] 产物校验没过，不上传")
        return None
    with io.open(os.path.join(rel_dir, "pack.json"), encoding="utf-8") as f:
        return json.load(f)


def ensure_release(tok, tag, name, notes, draft):
    print("[2/5] 查/建 release %s …" % tag)
    doc = find_release(tok, tag)
    if doc:
        print("      已存在：id=%s draft=%s（复用，不新建）" % (doc.get("id"), doc.get("draft")))
        if not doc.get("draft") and draft:
            print("      注意：这个 release 已经公开，改不回草稿")
        return doc
    payload = {"tag_name": tag, "name": name, "body": notes,
               "draft": bool(draft), "prerelease": False}
    code, doc = _req("%s/repos/%s/%s/releases" % (API, OWNER, REPO), tok,
                     method="POST", data=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
    if code not in (200, 201):
        print("      [FAIL] 建 release 失败 HTTP %s：%s" % (code, str(doc)[:400]))
        return None
    print("      已建：id=%s draft=%s" % (doc.get("id"), doc.get("draft")))
    return doc


def existing_assets(tok, rid):
    code, doc = _req("%s/repos/%s/%s/releases/%s/assets" % (API, OWNER, REPO, rid), tok)
    if code != 200 or not isinstance(doc, list):
        return {}
    return {a.get("name"): a for a in doc}


#: 已被证伪的方案：GitHub REST **不支持**「先建空资产再 Content-Range 分块」——
#: 空 body 的 POST 直接 422（2026-12-13 实测，换新 release 也一样）。
#: 现在靠「单次 POST + 整件重试 + 包切小（--part-mib）」保稳。


def delete_asset(tok, rid, asset_id):
    """删掉一个资产（清掉上次上传失败留下的 starter）。"""
    code, _ = _req("%s/repos/%s/%s/releases/assets/%s" % (API, OWNER, REPO, asset_id),
                   tok, method="DELETE")
    return code in (200, 204)


def upload(tok, rid, path, tries=3):
    """上传一个资产；整件重试（失败先删残留再来）。

    ★ 2026-12-13 结论：**GitHub REST 不支持「先建空资产再 Content-Range 分块」** ——
      实测空 body 的 POST 直接 422 Validation Failed（换新 release 也一样）。
      官方只有「一次 POST 带全部字节」。
    所以靠两件事保稳：
      1. 整件重试（每次先删掉残留的 starter）；
      2. 包本身**切小**（`build_pack --part-mib`）—— 单块 200 MB 左右比 600 MB
         一次跑完的成功率高得多，且玩家侧 206 续传也按块算。
    """
    name = os.path.basename(path)
    size = os.path.getsize(path)
    print("[3/5] 传 asset %s（%.1f MB）…" % (name, size / 1048576.0))
    for attempt in range(1, max(1, tries) + 1):
        old = existing_assets(tok, rid).get(name)
        if old:
            delete_asset(tok, rid, old.get("id"))
            time.sleep(2)      # GitHub 删后名字释放有延迟
        url = "%s/repos/%s/%s/releases/%s/assets?name=%s" % (
            UPLOAD, OWNER, REPO, rid, urllib.parse.quote(name))
        with open(path, "rb") as f:
            h = {"Content-Type": "application/octet-stream",
                 "Content-Length": str(size)}
            code, doc = _req(url, tok, method="POST", data=f, headers=h,
                             timeout=3600)
        if code in (200, 201) and (doc or {}).get("state") == "uploaded":
            print("      已上传：id=%s state=%s" % (doc.get("id"), doc.get("state")))
            return doc
        print("      [第 %d/%d 次] 失败 HTTP %s：%s"
              % (attempt, tries, code, str(doc)[:200]))
        if attempt < tries:
            time.sleep(5)
    print("      [FAIL] 上传失败（已重试 %d 次）" % tries)
    return None


def check_asset(tok, rid, name, local_size, local_sha):
    print("[4/5] 校验 asset 大小与 digest …")
    a = existing_assets(tok, rid).get(name)
    if not a:
        print("      [FAIL] release 里没有 %s" % name)
        return False
    ok = True
    print("      大小 %s / 本地 %s" % (a.get("size"), local_size))
    if int(a.get("size") or 0) != local_size:
        print("      [FAIL] 大小不一致")
        ok = False
    dig = str(a.get("digest") or "")
    if dig.startswith("sha256:"):
        print("      digest %s" % dig[:23])
        if dig[7:].lower() != local_sha.lower():
            print("      [FAIL] digest 与本地 sha256 不一致")
            ok = False
    else:
        print("      （GitHub 未回 digest，跳过；以本地校验为准）")
    if a.get("state") and a.get("state") != "uploaded":
        print("      [FAIL] state=%s（应 uploaded）" % a.get("state"))
        ok = False
    return ok


def publish(tok, rid):
    print("[5/5] 草稿转公开 …")
    code, doc = _req("%s/repos/%s/%s/releases/%s" % (API, OWNER, REPO, rid), tok,
                     method="PATCH", data=json.dumps({"draft": False}).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
    if code != 200:
        print("      [FAIL] 转公开失败 HTTP %s：%s" % (code, str(doc)[:300]))
        return False
    print("      已公开：%s" % doc.get("html_url"))
    return True


def _assets(pack, rel):
    """要挂到 release 上的附件：`(名字, 本地路径, 期望 sha256)`。

    `pack.json` 排第一 —— 它小、玩家必需，先传它，万一 595 MB 传挂了，
    至少「包在哪、每个分片该是多少字节」这份说明书已经在上面。

    ★ 2026-12-13：`client.json` 与启动器 exe 也要挂上来 —— 这是
    「客户端自身升级」的通道（见 `configview/client_update.py`）。
    顺序放在整包分片**之前**：它们小（23 MB vs 596 MB），先传完，
    这样即使大包传挂，玩家的客户端升级通道也已经是通的。
    """
    out = []
    pj = os.path.join(rel, "pack.json")
    if os.path.isfile(pj):
        out.append(("pack.json", pj, sha256_of(pj).lower()))
    # 增量包（--since 产出）有自己的描述文件与分片：一起挂上来，
    # 客户端按 basePatchVersion 决定下整包还是增量包（见 tools/build_pack.py）。
    ij = os.path.join(rel, "pack-inc.json")
    if os.path.isfile(ij):
        out.append(("pack-inc.json", ij, sha256_of(ij).lower()))
        try:
            with io.open(ij, "r", encoding="utf-8") as f:
                inc = json.load(f)
        except Exception:                   # noqa: BLE001  增量描述坏了不影响整包发布
            inc = {}
        for p in (inc.get("parts") or []):
            nm = os.path.basename(str(p.get("file") or "").replace("/", os.sep))
            ap = os.path.join(rel, str(p.get("file") or "").replace("/", os.sep))
            if nm and os.path.isfile(ap):
                out.append((nm, ap, str(p.get("sha256") or "").lower()))
    # 清单本身也要挂上来：`pack.json` 只记了它的 sha256 与字节数，
    # 客户端做对齐时需要这份文件本体（2 MB）。少了它，"包里有什么"说得清，
    # "该写哪些"算不了。
    mj = os.path.join(rel, "manifest.json")
    if os.path.isfile(mj):
        out.append(("manifest.json", mj, sha256_of(mj).lower()))
    # 客户端升级：说明文件 + exe 本体。两个都**可选** —— 老的发布流程
    # 不带它们也照常能发（只是玩家收不到客户端升级）。
    cj = os.path.join(rel, "client.json")
    if os.path.isfile(cj):
        out.append(("client.json", cj, sha256_of(cj).lower()))
    cexe = os.path.join(rel, "D2RLoaderManager.exe")
    if os.path.isfile(cexe):
        out.append(("D2RLoaderManager.exe", cexe, sha256_of(cexe).lower()))
    for p in (pack.get("parts") or []):
        nm = os.path.basename(str(p.get("file") or "").replace("/", os.sep))
        ap = os.path.join(rel, str(p.get("file") or "").replace("/", os.sep))
        if nm and os.path.isfile(ap):
            out.append((nm, ap, str(p.get("sha256") or "").lower()))
    return out


def find_release(tok, tag):
    """按 tag 找 release，**草稿也要能找到**。

    `/releases/tags/<tag>` 对草稿会返回 404 —— 草稿的 tag 还没真正建立引用。
    所以先试 tags 端点，404 再翻 `/releases` 列表按 `tag_name` 匹配。
    只看 tags 端点的话，「传完了但查不到」会把人吓一跳（真实踩到过）。
    """
    code, doc = _req("%s/repos/%s/%s/releases/tags/%s" % (API, OWNER, REPO, tag), tok)
    if code == 200:
        return doc
    code2, lst = _req("%s/repos/%s/%s/releases?per_page=30" % (API, OWNER, REPO), tok)
    if code2 == 200 and isinstance(lst, list):
        for x in lst:
            if x.get("tag_name") == tag:
                return x
    return None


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
    ap.add_argument("--patch-only", action="store_true",
                    help="只发增量：跳过整包 pack.json 与整包分片（整包沿用上一版）")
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
    # ★ 2026-12-13 `--patch-only`：只发增量（整包沿用上一版发布）。
    #   必须**保留** client.json 与 exe —— `releases/latest` 上缺 client.json 的话，
    #   所有玩家的升级检查都会报「远端没有 client.json」（这条踩过）。
    #   跳过的只有 pack.json 与整包分片：它大（596 MB），且内容与上一版一致。
    skip_names = set()
    if a.patch_only:
        skip_names.add("pack.json")
        for p in (pack.get("parts") or []):
            skip_names.add(os.path.basename(str(p.get("file") or "")))

    wanted = []
    for nm, ap, sha in _assets(pack, rel):
        if nm.casefold() in {x.casefold() for x in skip_names}:
            continue
        # 元组顺序是 (path, name, size, sha)；下面 upload/check_asset 都按这个解包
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

    # 中文 Windows 控制台是 cp936（GBK），希腊/对钩类符号编码不进去会直接
    # UnicodeEncodeError 崩掉。这里统一用 ASCII 标记 —— 被墙的是符号，
    # 不是脚本逻辑，但崩在「自查」这一步最容易让人误判成上传失败。
    def _mark(ok):
        return "[OK]  " if ok else "[FAIL]"

    if not tok:
        print("没有 GitHub 凭据。两条路选一条：")
        print("  A) 你自己在终端跑一次 `gh auth login`（token 不会进对话，桌面/浏览器授权即可）")
        print("  B) 把 classic PAT 放进环境变量 GITHUB_TOKEN 再跑本脚本")
        return 3
    print("凭据来源：%s" % how)

    if a.status:
        rdoc = find_release(tok, tag)
        if not rdoc:
            print("release %s 还不存在（tags 端点与列表里都没有）" % tag)
            return 1
        print("release id=%s tag=%s draft=%s"
              % (rdoc.get("id"), rdoc.get("tag_name"), rdoc.get("draft")))
        print("  url %s" % rdoc.get("html_url"))
        have = existing_assets(tok, rdoc.get("id"))
        bad = 0
        for _ap, nm, size, sha in wanted:
            obj = have.get(nm)
            if not obj:
                print("  %s asset %-34s 还没传" % (_mark(False), nm))
                bad += 1
                continue
            ok_size = int(obj.get("size") or 0) == size
            dig = str(obj.get("digest") or "")
            ok_dig = (dig[7:].lower() == (sha or "").lower()) if dig.startswith("sha256:") else None
            good = ok_size and ok_dig is not False and obj.get("state") == "uploaded"
            print("  %s asset %-34s %12s bytes  state=%s  sha256=%s"
                  % (_mark(good), nm, obj.get("size"), obj.get("state"),
                     "一致" if ok_dig else ("未回填" if ok_dig is None else "不一致")))
            if not good:
                bad += 1
        return 1 if bad else 0

    doc = ensure_release(tok, tag, name, notes, draft=True)
    if not doc:
        return 1
    rid = doc.get("id")

    have = existing_assets(tok, rid)
    for ap, nm, size, sha in wanted:
        if nm in have:
            # ★ 2026-12-13：只有 state=uploaded 才算"已在"。
            #   上一次分块上传把字节传完了、但 GitHub 那边停在 starter，
            #   只看大小会误判成"已上传"并跳过 —— 然后校验阶段才发现 state 不对。
            st = (have[nm].get("state") or "").lower()
            if st == "uploaded" and have[nm].get("size") == size:
                print("[3/5] %s 已在（%s bytes, uploaded），跳过上传"
                      % (nm, have[nm].get("size")))
                continue
            print("[3/5] %s 存在但未完成（state=%s），重传" % (nm, st or "?"))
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
    if not a.publish:
        print("\n完成（草稿）。确认无误后加 --publish 公开，"
              "或去网页点 Publish release。")
        if pub:
            # 草稿的 html_url 可能还是 `untagged-…`，点开能预览但不好认
            print("草稿预览（需登录）：%s" % pub)
        return 0

    if not publish(tok, rid):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
