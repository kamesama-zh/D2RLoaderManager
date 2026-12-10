# -*- coding: utf-8 -*-
"""T6 下载层的**真实网络**验证（不需要自己的 release 已上传）。

## 为什么要有这个探针

单测把三条续传分支都打桩验过了，但打桩证明不了两件只有真实网络才会暴露的事：

1. **`assets/{id}` + `Accept: application/octet-stream` 真的会 302 到
   `objects.githubusercontent.com` 并给出字节** —— `browser_download_url`
   在本机是 `000` 超时，这条通道必须实测。
2. **跳转后 `Range` 仍然有效（206）** —— 如果 urllib 把 Range 洗成 200，
   续传会静默变成「每次从 0 重下」，功能看着正常、实际白费几 GB 流量。

做法：拿官方 ESR release 的**任意公开资产**（默认 `manifest.json`，2.4 MB）当靶子，
先用 `Fetcher` 下完整一份，再**人工造一份半截 `.part` + meta**，第二次调用应当
命中 206 续写分支。响应码由探针包一层 `_urlopen` 亲自记录，不靠推断。

## 用法

```
python tools/probe_remote_fetch.py
python tools/probe_remote_fetch.py --asset pack-3.3.04.zip --tag 3.3.04
python tools/probe_remote_fetch.py --owner X --repo Y --tag Z --asset N
```

退出码：0 = 两条都成立；1 = 有一条不成立（逐条打印原因）。
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import remote_fetch as rf  # noqa: E402


def _spy_opener(sink):
    """包一层真实 `_urlopen`，把 (状态码, Range 头) 记下来。"""
    real = rf._urlopen

    def opener(req, timeout=None):
        resp = real(req, timeout)
        rng = None
        for k, v in (req.headers or {}).items():
            if k.lower() == "range":
                rng = v
        sink.append({"status": int(getattr(resp, "status", 0) or 0), "range": rng,
                     "url": req.full_url})
        return resp

    return opener


def main(argv=None):
    ap = argparse.ArgumentParser(description="T6 下载层真实网络验证")
    ap.add_argument("--owner", default="CelestialRayOne")
    ap.add_argument("--repo", default="Eastern_Sun_Resurrected")
    ap.add_argument("--tag", default="3.3.04")
    ap.add_argument("--asset", default="manifest.json")
    ap.add_argument("--keep", action="store_true", help="保留临时目录便于排查")
    args = ap.parse_args(argv)

    work = tempfile.mkdtemp(prefix="fetchprobe-")
    checks = []
    try:
        # ---- 1. 取资产 id（不用 browser_download_url）----
        f = rf.Fetcher()
        listing = f.list_release_assets(args.owner, args.repo, args.tag)
        target = listing["byName"].get(args.asset.casefold())
        print("release %s/%s @ %s：资产 %d 个" % (args.owner, args.repo, args.tag,
                                                listing["count"]))
        if target is None:
            print("  ✗ 找不到资产 %s；现有：%s"
                  % (args.asset, ", ".join(a["name"] for a in listing["assets"])))
            return 1
        print("  选中 %s（id=%d, %d 字节）"
              % (target["name"], target["id"], target["size"]))
        checks.append(("list_release_assets 拿到 asset id", True))

        # ---- 2. 完整下一次：验证端点 + 302 + 字节 ----
        dest = os.path.join(work, target["name"])
        sink = []
        f1 = rf.Fetcher(urlopen=_spy_opener(sink), max_attempts=2)
        r1 = f1.download(args.owner, args.repo, target["id"], dest,
                         expect_bytes=target["size"])
        print("  完整下载：status=%s bytes=%d sha256=%s… attempts=%d"
              % (r1["status"], r1["bytes"], r1["sha256"][:16], r1["attempts"]))
        print("  首条响应的状态码 = %d（无 Range 时为 200；302 表示被跟随）"
              % (sink[0]["status"] if sink else 0))
        ok_size = r1["bytes"] == target["size"]
        checks.append(("整包字节数 == release 声明的 %d" % target["size"], ok_size))

        # ---- 3. 造半截 .part + meta，第二次必须走 206 ----
        paths = rf.part_paths(dest)
        with open(dest, "rb") as fh:
            head = fh.read(max(1024, target["size"] // 4))
        os.remove(dest)                    # 撤掉成品，模拟「上次只下到 1/4」
        with open(paths["part"], "wb") as fh:
            fh.write(head)
        with open(paths["meta"], "w", encoding="utf-8") as fh:
            json.dump({"formatVersion": 1, "assetId": target["id"],
                       "url": f.asset_url(args.owner, args.repo, target["id"]),
                       "expectedSha256": r1["sha256"],
                       "expectedBytes": target["size"],
                       "bytesOnDisk": len(head)}, fh)

        sink2 = []
        f2 = rf.Fetcher(urlopen=_spy_opener(sink2), max_attempts=2)
        r2 = f2.download(args.owner, args.repo, target["id"], dest,
                         expect_sha256=r1["sha256"], expect_bytes=target["size"])
        print("  续传：status=%s resumedFrom=%d bytes=%d"
              % (r2["status"], r2["resumedFrom"], r2["bytes"]))
        print("  首条响应：状态码=%d Range=%s"
              % (sink2[0]["status"] if sink2 else 0,
                 sink2[0]["range"] if sink2 else None))
        ok_206 = bool(sink2) and sink2[0]["status"] == 206
        ok_resume = r2["status"] == "resumed" and r2["resumedFrom"] == len(head)
        ok_hash = r2["sha256"] == r1["sha256"]
        checks.append(("续传请求带 Range=bytes=%d-" % len(head), ok_206))
        checks.append(("续传命中 206 并从断点续写", ok_resume))
        checks.append(("续传后整份 sha256 与整包一致", ok_hash))
        checks.append(("续传后不残留 .part / meta",
                       not os.path.exists(paths["part"])
                       and not os.path.exists(paths["meta"])))
    except rf.FetchError as e:
        print("  ✗ 下载层错误：%s" % e)
        checks.append(("下载层无错误", False))
    finally:
        if args.keep:
            print("  临时目录保留：%s" % work)
        else:
            shutil.rmtree(work, ignore_errors=True)

    print("\n" + "=" * 66)
    bad = 0
    for name, ok in checks:
        print(("  [ ok ] " if ok else "  [FAIL] ") + name)
        if not ok:
            bad += 1
    print("共 %d 项：通过 %d，失败 %d" % (len(checks), len(checks) - bad, bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
