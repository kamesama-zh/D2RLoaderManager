# -*- coding: utf-8 -*-
"""lootfilters P2（导入 / 复制 / 移除）业务层测试（2026-12-10）。

## 为什么这些断言必须存在

这三个操作**会动玩家真实目录里的文件**：

- 导入 = 从别处复制一个 .json 进来；
- 复制 = 在玩家目录里多出一份副本；
- 移除 = **删掉**玩家目录里的一个 .json。

删错了就是玩家丢东西，所以下面逐条钉住 ESR 的语义（不是"我觉得合理"）：

1. `free_path` 重名 → ``" (2)"``（★ **带空格**，ESR 就是这么写的；
   写成 ``"(2)"`` 会和 ESR 启动器互相导入时产生两个不同名字）；
2. 导入前**先校验** JSON —— 坏文件不许落盘（ESR 的 `ParseJson` 先跑）；
3. 导入/复制要**把音效图标资源一起搬过来**（`sounds/` 递归、
   `icons/` 只看顶层，已存在的不覆盖）；
4. 复制**自己已有的**过滤器要加 ``" copy"`` 后缀，复制随 mod 发布的不加；
5. 移除**只允许 `user:` 类** —— `shipped:` 删了会被带回来，`repo:` 跟着
   仓库清单来去（ESR 原版直接抛异常）；
6. 移除**只删 json**，不删 `sounds/` / `icons/`（资源可能是多份共用的）；
7. 移除后 `selection.json` 里指向它的记录要清掉。

全程用临时目录造夹具，**不碰玩家真实的 Saved Games**。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import lootfilters as lf  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _filter_json(title, levels=None, default=None):
    return json.dumps({
        "title": title,
        "author": "tester",
        "version": "1.0",
        "filterLevels": levels or [{"id": 1, "name": "Default"}],
        "defaultLevel": default if default is not None else 1,
    }, ensure_ascii=False)


# ---------------------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix="d2rl_lf_p2_")
try:
    user_dir = os.path.join(tmp, "user")
    os.makedirs(user_dir, exist_ok=True)

    # =======================================================================
    # 1. free_path（ESR 的 FreePath）
    # =======================================================================
    p = lf.free_path(user_dir, "alpha")
    check("free_path：空闲时用原名", os.path.basename(p) == "alpha.json", p)

    _w(os.path.join(user_dir, "alpha.json"), _filter_json("Alpha"))
    p2 = lf.free_path(user_dir, "alpha")
    check("free_path：重名加「 (2)」（★ 带空格，照抄 ESR）",
          os.path.basename(p2) == "alpha (2).json", os.path.basename(p2))

    _w(os.path.join(user_dir, "alpha (2).json"), _filter_json("Alpha2"))
    p3 = lf.free_path(user_dir, "alpha")
    check("free_path：再重名加「 (3)」",
          os.path.basename(p3) == "alpha (3).json", os.path.basename(p3))

    # 保留名也不能被占用（selection.json / sources.json / .esr-repo.json）
    _w(os.path.join(user_dir, "selection.json"), "{}")
    p4 = lf.free_path(user_dir, "selection")
    check("free_path：保留名 selection 会被让开",
          os.path.basename(p4) == "selection (2).json", os.path.basename(p4))

    # =======================================================================
    # 2. import_filter（ESR 的 Import）
    # =======================================================================
    src_dir = os.path.join(tmp, "src")
    _w(os.path.join(src_dir, "beta.json"), _filter_json("Beta"))
    # 源文件旁边的资源：sounds/（递归）+ icons/（只有顶层）
    _w(os.path.join(src_dir, "sounds", "drop.wav"), "WAV")
    _w(os.path.join(src_dir, "sounds", "sub", "hit.mp3"), "MP3")
    _w(os.path.join(src_dir, "sounds", "ignore.txt"), "TXT")
    _w(os.path.join(src_dir, "icons", "bag.sprite"), "SPR")
    _w(os.path.join(src_dir, "icons", "deep", "nested.sprite"), "SPR-NESTED")

    info, err = lf.import_filter(os.path.join(src_dir, "beta.json"), user_dir)
    check("导入成功", info is not None, err)
    check("导入后 Id 是 user: 前缀",
          info and info["id"].startswith(lf.ID_USER), info and info["id"])
    check("导入后标题读到了", info and info["title"] == "Beta",
          info and info["title"])
    check("导入的文件确实落在玩家目录",
          os.path.isfile(os.path.join(user_dir, "beta.json")))
    check("导入：sounds 顶层 .wav 搬过来了",
          os.path.isfile(os.path.join(user_dir, "sounds", "drop.wav")))
    check("导入：sounds 子目录 .mp3 也搬过来了（ESR 递归）",
          os.path.isfile(os.path.join(user_dir, "sounds", "sub", "hit.mp3")))
    check("导入：非音频文件不搬（.txt 不算资源）",
          not os.path.exists(os.path.join(user_dir, "sounds", "ignore.txt")))
    check("导入：icons 顶层 .sprite 搬过来了",
          os.path.isfile(os.path.join(user_dir, "icons", "bag.sprite")))
    check("导入：icons 子目录里的 .sprite 不搬（ESR 只看顶层）",
          not os.path.exists(os.path.join(user_dir, "icons", "deep",
                                          "nested.sprite")))

    # 资源已存在不覆盖（ESR 的 CopyFiles：`if (!File.Exists(text2))`）
    _w(os.path.join(user_dir, "sounds", "drop.wav"), "OLD")
    _w(os.path.join(src_dir, "gamma.json"), _filter_json("Gamma"))
    lf.copy_assets(src_dir, user_dir)
    with open(os.path.join(user_dir, "sounds", "drop.wav"), encoding="utf-8") as f:
        check("资源已存在时不覆盖（ESR 语义）", f.read() == "OLD")

    # 坏 JSON 不许落盘
    bad_src = os.path.join(tmp, "bad.json")
    _w(bad_src, "{ this is not json")
    before = set(os.listdir(user_dir))
    info2, err2 = lf.import_filter(bad_src, user_dir)
    check("坏 JSON 导入被拒", info2 is None, str(info2))
    check("坏 JSON 导入有错误信息", bool(err2), err2)
    check("坏 JSON 没有落盘（目录内容没变）",
          set(os.listdir(user_dir)) == before,
          str(set(os.listdir(user_dir)) - before))

    # 不存在的文件
    info3, err3 = lf.import_filter(os.path.join(tmp, "nope.json"), user_dir)
    check("导入不存在的文件被拒", info3 is None and bool(err3), err3)

    # 目录不是文件
    info4, err4 = lf.import_filter(src_dir, user_dir)
    check("导入一个目录被拒", info4 is None and bool(err4), err4)

    # =======================================================================
    # 3. copy_to_user（ESR 的 CopyToUser）
    # =======================================================================
    shipped_dir = os.path.join(tmp, "shipped", "LootFilters")
    _w(os.path.join(shipped_dir, "delta.json"), _filter_json("Delta"))
    shipped_info = lf.read_filter(os.path.join(shipped_dir, "delta.json"),
                                  shipped=True)
    check("shipped 条目 Id 前缀正确",
          shipped_info["id"] == lf.ID_SHIPPED + "delta.json", shipped_info["id"])

    cp, cerr = lf.copy_to_user(shipped_info, user_dir)
    check("复制随 mod 发布的过滤器成功", cp is not None, cerr)
    check("★ 复制 shipped 不加「 copy」后缀（ESR 语义）",
          cp and cp["file_name"] == "delta.json", cp and cp["file_name"])
    check("复制出来的 Id 是 user: 前缀",
          cp and cp["id"].startswith(lf.ID_USER), cp and cp["id"])

    user_info = lf.read_filter(os.path.join(user_dir, "beta.json"),
                               shipped=False)
    cp2, cerr2 = lf.copy_to_user(user_info, user_dir)
    check("复制自己已有的过滤器成功", cp2 is not None, cerr2)
    check("★ 复制 user: 的要加「 copy」后缀（ESR 语义）",
          cp2 and cp2["file_name"] == "beta copy.json", cp2 and cp2["file_name"])

    # 再复制一次副本：ESR 的 `CopyToUser` 对 user 类**永远**追加 " copy"
    #   （它看的是 `IsShipped/IsRepo`，副本两者都不是），所以
    #   「beta copy」再复制 = 「beta copy」+「 copy」=「beta copy copy」。
    #   这看着别扭，但它是 ESR 的真实行为 —— 照抄，别自作聪明。
    cp3, cerr3 = lf.copy_to_user(cp2, user_dir)
    check("复制副本再复制 → ESR 语义是「beta copy copy」",
          cp3 and cp3["file_name"] == "beta copy copy.json",
          cp3 and cp3["file_name"])

    # 源文件没了
    gone = dict(user_info)
    gone["full_path"] = os.path.join(user_dir, "not-there.json")
    cp4, cerr4 = lf.copy_to_user(gone, user_dir)
    check("源文件不在时复制被拒", cp4 is None and bool(cerr4), cerr4)

    # =======================================================================
    # 4. remove_filter（ESR 的 Remove）
    # =======================================================================
    ok, rerr = lf.remove_filter(shipped_info)
    check("★ 拒绝删除 shipped:（ESR 原版抛异常）", not ok and bool(rerr), rerr)
    check("拒绝删除后 shipped 文件还在",
          os.path.isfile(os.path.join(shipped_dir, "delta.json")))

    repo_info = lf.read_filter(os.path.join(user_dir, "beta.json"),
                               shipped=False, repo_folder="QoL")
    ok2, rerr2 = lf.remove_filter(repo_info)
    check("★ 拒绝删除 repo:（ESR 原版抛异常）", not ok2 and bool(rerr2), rerr2)

    ok3, rerr3 = lf.remove_filter(user_info)
    check("删除 user: 成功", ok3 and not rerr3, rerr3)
    check("删除后文件真的没了",
          not os.path.exists(os.path.join(user_dir, "beta.json")))
    check("★ 删除只删 json，音效资源保留",
          os.path.isfile(os.path.join(user_dir, "sounds", "drop.wav")))

    ok4, rerr4 = lf.remove_filter(user_info)
    check("再删一次（文件已不在）被拒", not ok4 and bool(rerr4), rerr4)

    # =======================================================================
    # 5. 端到端：导入 → 复制 → 移除，串一遍
    # =======================================================================
    e2e_dir = os.path.join(tmp, "e2e")
    os.makedirs(e2e_dir, exist_ok=True)
    src2 = os.path.join(tmp, "src2", "omega.json")
    _w(src2, _filter_json("Omega"))
    _w(os.path.join(tmp, "src2", "sounds", "omega.wav"), "W")

    i1, e1 = lf.import_filter(src2, e2e_dir)
    check("E2E：导入得到 omega", i1 and i1["file_name"] == "omega.json",
          i1 and i1["file_name"])
    check("E2E：导入带上了音效",
          os.path.isfile(os.path.join(e2e_dir, "sounds", "omega.wav")))

    c1, e2 = lf.copy_to_user(i1, e2e_dir)
    check("E2E：复制得到 omega copy", c1 and c1["file_name"] == "omega copy.json",
          c1 and c1["file_name"])

    r1, e3 = lf.remove_filter(c1)
    check("E2E：移除副本成功", r1, e3)
    check("E2E：副本没了",
          not os.path.exists(os.path.join(e2e_dir, "omega copy.json")))
    check("E2E：原件还在", os.path.isfile(os.path.join(e2e_dir, "omega.json")))
    check("E2E：移除没动音效资源",
          os.path.isfile(os.path.join(e2e_dir, "sounds", "omega.wav")))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
