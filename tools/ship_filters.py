# -*- coding: utf-8 -*-
"""把过滤器内容「补入」整合包（放进 mod 的 LootFilters 目录）。

用法：

    # 先看会做什么（不写盘）
    .venv\\Scripts\\python.exe tools\\ship_filters.py --dry-run

    # 真的补进去
    .venv\\Scripts\\python.exe tools\\ship_filters.py

    # 指定来源 / 目标
    .venv\\Scripts\\python.exe tools\\ship_filters.py --src "<玩家 LootFilters>" \
        --game-dir "H:\\gamess\\Diablo3.3" --mod Eastern_Sun_Resurrected

## 为什么要这个工具

过滤器有两种存在形式，界面上分得很清楚：

| 位置 | 界面标记 | 谁维护 |
|---|---|---|
| `<游戏>/Mods/<mod>/LootFilters/` | **随 mod 发布** | 我们（随整合包 + 增量包发） |
| `<存档>/mods/<mod>/LootFilters/` | **YOURS** | 玩家自己 |
| `<存档>/mods/<mod>/LootFilters/<仓库名>/` | **LIVE** | GitHub 仓库实时拉 |

实测（2026-12-13）：整合包里的 `LootFilters/` **只有** `ESR Loot Filter Guide.pdf`
与 `sources.json` —— 一份过滤器都没带。玩家看到的简中过滤器其实长在
「存档」那一侧（YOURS），换个玩家就没了。

本工具把「已经调好的过滤器」从存档侧搬到 mod 侧，从此它进清单 → 进 pack →
`delta.changed` 自动跟踪 → 增量包会带上。这样我们更新过滤器，玩家对齐一次就收到。

## 两条硬规则

1. **不碰 `selection.json` / `sources.json`**：前者是玩家当前选择（每人不同），
   后者是来源清单（另有维护口径）。搬过去等于把「我的选择」发给所有人。
2. **`sounds/` 目录名归一**：ESR 只认 `sounds/`。实测玩家侧有个 `soundssss/`
   （多打了几个 s），里面的 mp3 游戏根本读不到 —— 补入时归一到 `sounds/`。
"""
import argparse
import io
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

#: 不能随包发的文件名（见文件头规则 1）
SKIP_JSON = ("selection.json", "sources.json")
#: 资源子目录：源目录里的名字 → 目标目录里的名字（ESR 只认规范名）
ASSET_DIRS = {"icons": "icons", "sounds": "sounds",
              "soundssss": "sounds", "sound": "sounds"}
#: 资源扩展名（只搬这些，别的算垃圾）
ASSET_EXTS = (".sprite", ".mp3", ".wav", ".flac", ".ogg", ".png", ".json")


class ShipError(RuntimeError):
    pass


def default_paths(game_dir, mod):
    """从数据目录的设置里推游戏目录；推不出来就用环境变量兜底。"""
    if not game_dir:
        game_dir = os.environ.get("D2RL_GAME_DIR", "")
    if not game_dir:
        raise SystemExit("没给 --game-dir，也没有 D2RL_GAME_DIR 环境变量")
    mod = mod or os.environ.get("D2RL_MOD", "Eastern_Sun_Resurrected")
    return os.path.abspath(game_dir), mod


def default_src(mod):
    """玩家侧过滤器目录（Saved Games）。"""
    home = os.path.expanduser("~")
    return os.path.join(home, "Saved Games", "Diablo II Resurrected",
                        "mods", mod, "LootFilters")


def plan(src, dst):
    """算出要搬什么：`(files, dirs, skipped)`。

    `files` 是 `(源绝对路径, 目标相对路径)` 的列表；`dirs` 是需要在目标里
    建出来的子目录（`icons/`、`sounds/`）。
    """
    if not os.path.isdir(src):
        raise ShipError("来源目录不存在：%s" % src)
    files, dirs, skipped = [], [], []
    for name in sorted(os.listdir(src)):
        ap = os.path.join(src, name)
        low = name.lower()
        if os.path.isdir(ap):
            tgt_dir = ASSET_DIRS.get(low)
            if not tgt_dir:
                # 子目录只有 LIVE 仓库目录（该跳过）与拼错的 sounds 变体
                if os.path.isfile(os.path.join(ap, ".esr-repo.json")):
                    skipped.append((name, "LIVE 仓库目录（属于玩家侧，不随包发）"))
                else:
                    skipped.append((name, "未识别的子目录"))
                continue
            dirs.append(tgt_dir)
            for root, _subdirs, names in os.walk(ap):
                for fn in sorted(names):
                    if not fn.lower().endswith(ASSET_EXTS):
                        skipped.append((os.path.join(name, fn), "不是资源文件"))
                        continue
                    rel = os.path.relpath(os.path.join(root, fn), ap)
                    files.append((os.path.join(root, fn),
                                  os.path.join(tgt_dir, rel.replace(os.sep, "/"))))
            continue
        if not low.endswith(".json"):
            skipped.append((name, "不是 json"))
            continue
        if low in SKIP_JSON:
            skipped.append((name, "玩家私有（选择状态 / 来源清单）"))
            continue
        files.append((ap, name))
    return files, sorted(set(dirs)), skipped


def _assets_of(src):
    """只取资源子目录里的文件（`--only` 时配合 json 一起搬）。"""
    files, _dirs, _skipped = plan(src, os.path.join(src, ".noop"))
    return [f for f in files if "/" in f[1].replace("\\", "/")
            and not f[1].lower().endswith(".json")]


def describe(src_path):
    """读过滤器 json 的关键字段（给确认清单用）。解析失败不拦，只标注。"""
    try:
        with io.open(src_path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return {"title": "(解析失败：%s)" % e, "author": "", "rules": 0}
    if not isinstance(d, dict):
        return {"title": "(不是对象)", "author": "", "rules": 0}
    return {"title": str(d.get("title") or "(无标题)"),
            "author": str(d.get("author") or ""),
            "rules": len(d.get("rules") or [])}


def run(src, dst, dry_run=False, force=False, only=()):
    files, dirs, skipped = plan(src, dst)
    if only:
        # `--only` 只筛 **json**（按文件名）；资源目录跟着被选中的 json 一起搬
        # —— 不能拿它去筛 `.sprite` / `.mp3`，那些本来就不该单独出现在参数里。
        keep = {n.strip().lower() for n in only if n.strip()}
        kept = [f for f in files
                if "/" not in f[1].replace("\\", "/")
                and os.path.basename(f[1]).lower() in keep]
        assets = [f for f in files if "/" in f[1].replace("\\", "/")]
        for f in files:
            if "/" not in f[1].replace("\\", "/") and f not in kept:
                skipped.append((os.path.basename(f[1]), "未在 --only 里指定"))
        files = (kept + assets) if kept else []
    if not files:
        raise ShipError("来源目录里没有可发的过滤器（只找到 %d 个排除项）"
                        % len(skipped))
    print("来源：%s" % src)
    print("目标：%s" % dst)
    print()
    print("将补入 %d 个文件（%d 个资源子目录）：" % (len(files), len(dirs)))
    total = 0
    for ap, rel in files:
        size = os.path.getsize(ap)
        total += size
        extra = ""
        if rel.lower().endswith(".json") and "/" not in rel:
            info = describe(ap)
            extra = "  ← %s%s，%d 条规则" % (
                info["title"], ("（by %s）" % info["author"]) if info["author"] else "",
                info["rules"])
        exists = os.path.isfile(os.path.join(dst, rel))
        print("  %-28s %8.1f KB%s%s" % (rel, size / 1024.0, extra,
                                        "  [覆盖]" if exists else ""))
    print("合计 %.1f MB" % (total / 1048576.0))
    if skipped:
        print()
        print("跳过 %d 项：" % len(skipped))
        for name, why in skipped[:10]:
            print("  %-28s %s" % (name, why))
        if len(skipped) > 10:
            print("  …（其余 %d 项同类）" % (len(skipped) - 10))
    if dry_run:
        print()
        print("（--dry-run：没有写任何文件）")
        return {"files": len(files), "bytes": total, "dryRun": True}

    # 游戏在跑时禁止写入（与项目其它写盘路径同一条守卫）
    try:
        from configview import gameproc
        gameproc.assert_not_running("补入过滤器")
    except Exception as e:                              # noqa: BLE001
        raise ShipError("游戏正在运行，先关掉再补入：%s" % e)

    written, replaced = 0, 0
    for ap, rel in files:
        dest = os.path.join(dst, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(dest) or dst, exist_ok=True)
        if os.path.isfile(dest) and not force:
            # 已存在且内容一样 → 跳过（幂等）；不一样 → 覆盖（我们统一发布）
            if os.path.getsize(dest) == os.path.getsize(ap):
                import filecmp
                if filecmp.cmp(dest, ap, shallow=False):
                    continue
            replaced += 1
        shutil.copy2(ap, dest)
        written += 1
    print()
    print("已写入 %d 个文件（其中覆盖 %d 个）" % (written, replaced))
    return {"files": written, "replaced": replaced, "bytes": total}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="", help="来源 LootFilters 目录（默认：存档侧同名 mod）")
    ap.add_argument("--game-dir", default="", help="游戏根目录")
    ap.add_argument("--mod", default="", help="主 mod 名")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="即使大小相同也重写")
    ap.add_argument("--only", action="append", default=[],
                    help="只补入这些 json（可重复）；资源子目录跟着一起搬")
    a = ap.parse_args()
    game, mod = default_paths(a.game_dir, a.mod)
    src = a.src or default_src(mod)
    dst = os.path.join(game, "Mods", mod, "LootFilters")
    try:
        run(src, dst, dry_run=a.dry_run, force=a.force, only=a.only)
    except ShipError as e:
        print("失败：%s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
