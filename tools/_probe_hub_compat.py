# -*- coding: utf-8 -*-
"""Feasibility probe: run OUR analyzer against REAL hub packages.

Downloads a few packages from d2rloader.net hub and runs configview.importer.analyze()
+ plugin_package.scan_package() on them, to see whether the hub zip layout is
already understood by our import rules.
"""
import json
import os
import sys
import tempfile
import urllib.request
import zipfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.stdout.reconfigure(encoding="utf-8")

from configview import importer, plugin_rules, plugin_package  # noqa: E402

API = "https://d2rloader.net/api/v1"

def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "D2RL-Review/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def main():
    data = json.loads(fetch(API + "/hub/plugins?sort=downloads&page=1").decode())
    picks = data["items"][:3]
    tmp = tempfile.mkdtemp(prefix="hub_probe_")
    rules = plugin_rules.load_modules(os.path.join(_ROOT, "configview", "rules"))["rules"]
    print("rules loaded:", len(rules), "modules")
    for it in picks:
        lr = it.get("latestRelease") or {}
        rid = lr.get("id")
        if not rid:
            continue
        blob = fetch(f"{API}/hub/releases/{rid}/download")
        zp = os.path.join(tmp, lr.get("fileName") or (it["slug"] + ".zip"))
        with open(zp, "wb") as f:
            f.write(blob)
        print("\n" + "=" * 70)
        print("PKG:", it["name"], "| type:", it["type"], "| ver:", lr.get("version"),
              "| declared loader:", lr.get("loaderVersion"), "| size:", len(blob))
        with zipfile.ZipFile(zp) as z:
            names = z.namelist()
        print("  zip members:", names[:12], ("...+" + str(len(names) - 12) if len(names) > 12 else ""))
        try:
            plan = importer.analyze(zp)
        except Exception as e:
            print("  analyze() RAISED:", type(e).__name__, e)
            continue
        print("  analyze() kind:", plan.get("kind"), "| scopes:", plan.get("scopes"))
        for m in (plan.get("members") or [])[:10]:
            print("    member:", {k: m.get(k) for k in ("name", "kind", "target", "shape") if k in m})
        print("  keys:", sorted(plan.keys()))
        # unpack and run scan_package too
        d = os.path.join(tmp, it["slug"])
        os.makedirs(d, exist_ok=True)
        with zipfile.ZipFile(zp) as z:
            z.extractall(d)
        try:
            sc = plugin_package.scan_package(d, rules)
            print("  scan_package ->", json.dumps(sc, ensure_ascii=False)[:500])
        except Exception as e:
            print("  scan_package RAISED:", type(e).__name__, e)

if __name__ == "__main__":
    main()
