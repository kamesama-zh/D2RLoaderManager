# -*- coding: utf-8 -*-
"""前置实测：验证 D2RLoader 会不会加载 plugins\\disabled\\ 里的 .dll。

背景（静态取证已确认，见需求稿第 0.5 节）：
  - D2RCore.dll 内含官方停用机制的日志串：
      'Could not check the disabled plugins. Windows error %lu.'
      'D2RLoader could not check the disabled plugin folder.'
      'Disabled plugins:' / 'Problem plugins:'
  - 停用检查函数（RVA 0x474950）用 FindFirstFileW + FindNextFileW，
    且**没有对自身的递归调用** -> 单层枚举，不会下钻子目录。
  - 但「目录到底叫什么」「放进去的 dll 会被记成哪种状态」静态看不出来，
    必须真跑一次。

本脚本只做三件事，不改任何游戏文件以外的东西：
  1. 在 <scope>\\d2rloader\\plugins\\disabled\\ 放一个哑 DLL 探针
     （哑 = 最小 PE，只有 MZ 头，没有导出，必然加载失败；
       这样能区分「被扫到并记为失败」和「根本没被提及」）
  2. 清空主日志，便于只看本次运行
  3. 打印判读指引；游戏启动并退出后跑 --judge 读结果

用法：
  python tools/probe_disabled_dir.py prepare# 放探针（需先退出游戏）
  python tools/probe_disabled_dir.py judge    # 启动游戏并退出后，读日志出结论
  python tools/probe_disabled_dir.py cleanup# 移除探针，恢复原状
"""
import os
import shutil
import subprocess
import sys
import time

APPDATA = os.environ.get("APPDATA", r"C:\Users\Administrator\AppData")
TOOL_DATA = os.path.join(APPDATA, "D2RLoader管理器")

PROBE_NAME = "zzz_disabled_probe.dll"
# 最小 PE：MZ 头 + DOS stub。故意不做成合法 DLL —— 目的就是让它加载失败。
DUMMY_PE = bytes([
    0x4D, 0x5A, 0x90, 0x00, 0x03, 0x00, 0x00, 0x00,
    0x04, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00,
    0xB8, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x40, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
]) + b"This is a deliberate invalid PE used as a probe.\x00" * 4


def game_dirs():
    """从工具自己的设置里读游戏目录，避免写死路径。

    注意两字段语义不同（这是本项目的老坑）：
      - game_dir  = **游戏目录本身**，如 H:\\gamess\\Diablo3.3
      - d2r_root = **已经是 d2rloader 层**，如 ...\\D2r3.29777\\d2rloader
    所以两者都要归一到「d2rloader 层」再往下拼 plugins/logs。
    """
    import json
    sp = os.path.join(TOOL_DATA, "settings.json")
    if not os.path.isfile(sp):
        sys.exit("找不到工具设置：%s" % sp)
    with open(sp, "r", encoding="utf-8") as f:
        st = json.load(f)

    def as_scope_dir(p):
        """把游戏目录或 d2rloader 目录统一成 d2rloader 层目录。"""
        if not p:
            return None
        if os.path.basename(p.rstrip("\\/")).lower() == "d2rloader":
            return p
        return os.path.join(p, "d2rloader")

    out = []
    for field in ("game_dir", "d2r_root"):
        sd = as_scope_dir(st.get(field) or "")
        if not sd or not os.path.isdir(sd):
            continue
        if not any(sd == q for _, q in out):
            out.append((field, sd))
    if not out:
        sys.exit("设置里没有可用的 d2rloader 目录"
                 "（game_dir=%r d2r_root=%r）"
                 % (st.get("game_dir"), st.get("d2r_root")))
    return out


def log_path(scope_dir):
    return os.path.join(scope_dir, "logs", "d2rloader.log")


def plugin_dirs():
    """列出所有 scope 下的 plugins 目录。"""
    res = []
    for tag, sd in game_dirs():
        pd = os.path.join(sd, "plugins")
        res.append((tag, sd, pd, log_path(sd)))
    return res


def cmd_prepare():
    print("== 检查游戏是否在运行 ==")
    running = game_running()
    if running:
        sys.exit("游戏仍在运行（%s）。请先退出游戏再放探针，"
                 "否则会把插件状态写坏。" % running)

    for tag, sd, pd, lp in plugin_dirs():
        print("\n---- scope [%s] %s" % (tag, sd))
        if not os.path.isdir(pd):
            print("     plugins 目录不存在，跳过：%s" % pd)
            continue
        dis = os.path.join(pd, "disabled")
        os.makedirs(dis, exist_ok=True)
        probe = os.path.join(dis, PROBE_NAME)
        with open(probe, "wb") as f:
            f.write(DUMMY_PE)
        print("     已放探针：%s (%d 字节)" % (probe, len(DUMMY_PE)))

        # 清空主日志，只看本次运行
        if os.path.isfile(lp):
            bak = os.path.join(TOOL_DATA, "backups",
                               "probe-baseline-%s.log" % tag)
            os.makedirs(os.path.dirname(bak), exist_ok=True)
            shutil.copy2(lp, bak)
            open(lp, "w").close()
            print("     日志已清空（原内容备份到 %s）" % bak)
        else:
            print("     ⚠ 没找到日志文件：%s" % lp)

    print("\n\n下一步：启动游戏，进主菜单等插件加载完，然后退出游戏，"
          "再运行：\n    %s %s judge" % (sys.executable, os.path.basename(__file__)))


def game_running():
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq D2RLoader.exe", "/NH"],
        capture_output=True, text=True, errors="replace").stdout
    if "D2RLoader.exe" in out:
        return "D2RLoader.exe"
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq D2R.exe", "/NH"],
        capture_output=True, text=True, errors="replace").stdout
    if "D2R.exe" in out:
        return "D2R.exe"
    return None


def cmd_judge():
    print("== 游戏进程 ==", game_running() or "已退出\n")
    for tag, sd, pd, lp in plugin_dirs():
        print("=" * 66)
        print("scope [%s] %s" % (tag, sd))
        if not os.path.isfile(lp):
            print("  没有日志：%s" % lp)
            continue
        with open(lp, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read()
        print("  日志 %d 字节" % len(txt))

        for key in ("Disabled plugins:", "Problem plugins:",
                    "Loaded plugins:", "plugins loaded",
                    "disabled plugin", "Disabled plugin"):
            n = txt.count(key)
            if n:
                print("  含 %-22s x%d" % (repr(key), n))

        if PROBE_NAME.split(".")[0] in txt:
            print("  ★ 探针名出现在日志里")
        else:
            print("  · 探针名未出现")

        # 把相关行打出来
        print("  ---- 相关行 ----")
        for line in txt.splitlines():
            low = line.lower()
            if ("disabled" in low or "problem" in low
                    or "probe" in low
                    or "plugin skipped" in low
                    or "plugin rejected" in low
                    or "plugin failed" in low
                    or "plugins loaded" in low):
                print("   ", line.strip()[:200])

    print("\n" + "=" * 66)
    print("判读标准（对照需求稿第 0.5 节）：")
    print("  ① 探针既不在 Loaded 也不在 Disabled/Problem -> 目录被忽略，"
          "停用方案不可用")
    print("  ② 探针出现在 Disabled plugins: -> 方案成立，"
          "移进去即停用，且不污染失败列表")
    print("  ③ 探针出现在 Problem plugins: -> 不加载但污染失败提示，"
          "需另想办法")
    print("  ④ 探针出现在 Loaded plugins: -> 停用等于没停用，**必须换方案**")


def cmd_cleanup():
    for tag, sd, pd, lp in plugin_dirs():
        probe = os.path.join(pd, "disabled", PROBE_NAME)
        if os.path.isfile(probe):
            os.remove(probe)
            print("已删除 %s" % probe)
        dis = os.path.join(pd, "disabled")
        if os.path.isdir(dis) and not os.listdir(dis):
            os.rmdir(dis)
            print("已删除空目录 %s" % dis)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    {"prepare": cmd_prepare, "judge": cmd_judge,
     "cleanup": cmd_cleanup}[sys.argv[1]]()
