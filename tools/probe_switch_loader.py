"""探针：restore_loader 的替换机制本身是否有效（隔离「机制坏」与「档案内容错」）。

结论用途：判断「切换版本后 loader 版本没变」到底是
  (A) 还原机制不работа（代码缺陷），还是
  (B) 档案里的三件套与当前完全相同（导入时取错了来源）。
全程在临时沙盒里做，不触碰真实游戏目录。
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import statepack, versioning  # noqa: E402

n = 0


def check(name, ok, extra=""):
    global n
    n += 1
    print(("  [PASS] " if ok else "  [FAIL] ") + name + (f"  {extra}" if extra else ""))
    return ok


def main():
    root = tempfile.mkdtemp(prefix="probe_switch_")
    try:
        game = os.path.join(root, "game")
        pack = os.path.join(root, "pack_loader")
        os.makedirs(game)
        os.makedirs(pack)

        files = list(versioning.LOADER_FILES)
        print(f"三件套清单（versioning.LOADER_FILES）: {files}")

        # 沙盒游戏目录里放「旧」三件套
        for fn in files:
            with open(os.path.join(game, fn), "wb") as f:
                f.write(b"OLD-" + fn.encode())
        # 档案里放「新」三件套
        for fn in files:
            with open(os.path.join(pack, fn), "wb") as f:
                f.write(b"NEW-" + fn.encode())

        print("\n=== 1. restore_loader 机制本身 ===")
        r = statepack.restore_loader(pack, game)
        check("返回 ok", r.get("ok") is True, str(r.get("errors")))
        check("三件套全部被替换", sorted(r.get("restored") or []) == sorted(files),
              str(r.get("restored")))
        got = {}
        for fn in files:
            with open(os.path.join(game, fn), "rb") as f:
                got[fn] = f.read()
        check("内容确实变成档案里的新内容",
              all(v == b"NEW-" + k.encode() for k, v in got.items()),
              str({k: v[:12] for k, v in got.items()}))

        print("\n=== 2. 档案里 loader 目录存在但为空（第 8 轮发现的真实缺陷）===")
        empty = os.path.join(root, "empty_loader")
        os.makedirs(empty)
        r2 = statepack.restore_loader(empty, game)
        # 现状：目录存在 → 不会被拦；三个文件都不在 → 全部 continue；
        # 于是 restored=[] 且 errors=[] → ok=True。**一个文件没换却报成功**。
        check("[现状·缺陷] 空目录被当成成功（ok=True）",
              r2.get("ok") is True and not r2.get("errors"),
              f"ok={r2.get('ok')} restored={r2.get('restored')} errors={r2.get('errors')}")
        check("[现状·缺陷] 一个文件都没还原",
              r2.get("restored") == [], str(r2.get("restored")))
        with open(os.path.join(game, files[0]), "rb") as f:
            still = f.read()
        check("好在未破坏已装文件", still == b"NEW-" + files[0].encode(), str(still[:12]))
        print("  → 待修：三件套一个都没找到时必须报错，不能静默返回成功。")

        print("\n=== 3. 结论 ===")
        print("  还原机制有效 → 「切换后版本没变」的原因只能是**档案里的三件套")
        print("  与当前已安装的完全相同**（切换 = 换成了它自己）。")
        print("  另：空 loader 目录会静默假成功，属独立健壮性缺陷，一并修。")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"\n合计 {n} 项断言")


if __name__ == "__main__":
    main()
