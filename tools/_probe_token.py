# -*- coding: utf-8 -*-
"""传包前的凭据体检：token 是谁的、能碰这个仓库吗、v1.0.0 是否已存在。

**只读**，不发任何写请求 —— 建 release 之前先把这三件事确认掉，
免得 595 MB 传了一半才发现权限不对。

## 凭据

从环境变量 `GITHUB_TOKEN` / `GH_TOKEN` 或 `gh auth token` 取（与
`_publish_release.py` 一致），**不打印、不落盘**。

## 用法

    :: 直接跑（凭据已在用户级环境变量里）
    .venv/Scripts/python.exe tools/_probe_token.py

    :: 或在 PowerShell 里显式带进去
    $env:GITHUB_TOKEN = [Environment]::GetEnvironmentVariable("GITHUB_TOKEN","User")
    .venv/Scripts/python.exe tools/_probe_token.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

API = "https://api.github.com"
OWNER, REPO = "kamesama-zh", "D2RLoaderManager"
UA = "D2RLoaderManager-release-tool/1"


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


def get(tok, url):
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + tok,
        "User-Agent": UA,
        "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(body) if body.strip() else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, {"raw": body[:300]}
    except Exception as e:                             # noqa: BLE001
        return 0, {"error": str(e)}


def main():
    tok, how = token()
    if not tok:
        print("没有凭据（GITHUB_TOKEN / GH_TOKEN / gh auth token 都没有）")
        return 3
    print("凭据来源：%s · 长度 %d · 前缀 %s…"
          % (how, len(tok), tok[:7]))

    bad = 0

    # 1. token 是谁的、有哪些 scope
    code, u = get(tok, API + "/user")
    if code == 200:
        print("[1] token 身份  -> %s" % u.get("login"))
    else:
        print("[1] token 身份  -> HTTP %s  %s" % (code, str(u)[:200]))
        bad += 1

    code, s = get(tok, API + "/user/installations")
    # classic PAT 查不到 scopes，用响应头里的 X-OAuth-Scopes（urllib 这里省了），
    # 所以改成直接试「对仓库有没有写权限」—— 这是真正要确认的事。

    # 2. 仓库可见性与写权限
    code, r = get(tok, "%s/repos/%s/%s" % (API, OWNER, REPO))
    if code == 200:
        perm = r.get("permissions") or {}
        print("[2] 仓库        -> %s  private=%s" % (r.get("full_name"), r.get("private")))
        print("    权限        -> push=%s admin=%s maintain=%s"
              % (perm.get("push"), perm.get("admin"), perm.get("maintain")))
        if not (perm.get("push") or perm.get("admin")):
            print("    ✗ 没有写权限：classic PAT 需要勾 repo 整组；"
                  "fine-grained 需要 Contents: Read and write")
            bad += 1
    elif code == 404:
        print("[2] 仓库        -> 404（token 看不到这个私有库 ⇒ 没给 repo 权限，或不是这个账号）")
        bad += 1
    else:
        print("[2] 仓库        -> HTTP %s  %s" % (code, str(r)[:200]))
        bad += 1

    # 3. 现有 release 与 v1.0.0 是否已占位
    code, lst = get(tok, "%s/repos/%s/%s/releases?per_page=10" % (API, OWNER, REPO))
    if code == 200 and isinstance(lst, list):
        print("[3] 现有 release -> %d 个" % len(lst))
        for x in lst[:8]:
            print("    - tag=%-12s draft=%-5s assets=%d"
                  % (x.get("tag_name"), x.get("draft"), len(x.get("assets") or [])))
    else:
        print("[3] 现有 release -> HTTP %s  %s" % (code, str(lst)[:200]))
        bad += 1

    code, t = get(tok, "%s/repos/%s/%s/releases/tags/v1.0.0" % (API, OWNER, REPO))
    if code == 404:
        print("[4] v1.0.0      -> 还不存在（将新建草稿，符合预期）")
    elif code == 200:
        print("[4] v1.0.0      -> 已存在 id=%s draft=%s assets=%s"
              % (t.get("id"), t.get("draft"),
                 [a.get("name") for a in (t.get("assets") or [])]))
        print("    （脚本会复用它，同名 asset 跳过上传，不会重复传 595 MB）")
    else:
        print("[4] v1.0.0      -> HTTP %s" % code)
        bad += 1

    print()
    if bad:
        print("体检不通过：%d 项有问题，先别传。" % bad)
        return 1
    print("体检通过：身份 / 写权限 / release 状态都对，可以开传。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
