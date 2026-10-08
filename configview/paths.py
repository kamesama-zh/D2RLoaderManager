# -*- coding: utf-8 -*-
"""统一解析「可写数据目录」。

背景：PyInstaller onefile 下 `__file__` 指向 %TEMP%\\_MEIxxxx 临时解包目录，
进程退出即被删除。任何写在该目录下的数据（设置、密钥、翻译缓存、日志）
都会在下次启动时消失——这是 v1 打包后"每次都要重新配置"的根因。

规则：
- 打包态：数据目录 = %APPDATA%\\D2RLoader管理器（持久）
- 源码态：数据目录 = 项目根目录（保持开发期行为不变）
- 静态资源等只读资源仍从包内目录读取（bundle_dir）

改名迁移（D2）：旧数据目录名为 ConfigView，新名为 D2RLoader管理器。
`migrate_legacy()` 会在目标不存在时把旧目录里的数据文件搬过来，
保证改名后用户的 loader 目录设置与翻译密钥不丢。
"""
import os
import shutil
import sys

APP_NAME = "D2RLoader管理器"

# 改名前的旧数据目录名（迁移来源）
LEGACY_APP_NAMES = ("ConfigView",)

# 需要持久化的数据文件（用于首次迁移）
DATA_FILES = ("settings.json", "translate_cache.json")

# 需要整目录迁移的子目录（档案 / 快照 / 备份）
DATA_SUBDIRS = ("versions", "snapshots", "backups", "history")

# ★ C5（2026-10-07）：数据目录可改可迁移 —— 指针文件名。
#   实测数据目录已到 1.1 GB（versions 561M + backups 447M + 其它），
#   全在 C 盘。用户要求「能改路径，改的时候把已产生的文件迁过去」。
#
#   为什么用「指针文件」而不是把路径存进 settings.json：
#   settings.json **本身就在数据目录里**。把路径存进它 = 路径跟着数据一起
#   搬走，搬完就找不到自己指向哪了（先有鸡还是先有蛋）。
#   所以指针必须放在**永不移动**的地方 —— 一个几十字节的文本文件。
POINTER_NAME = "data_dir.txt"


def is_frozen():
    return getattr(sys, "frozen", False)


def bundle_dir():
    """只读资源所在目录（打包后为解包目录，源码态为项目根）。"""
    if is_frozen():
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def exe_dir():
    """可执行文件所在目录（打包后为 exe 旁边，源码态为项目根）。"""
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return bundle_dir()


def _appdata_root():
    return os.environ.get("APPDATA") or os.path.expanduser("~")


def legacy_data_dirs():
    """旧数据目录候选（用于迁移）。返回存在的路径列表。"""
    root = _appdata_root()
    out = []
    for name in LEGACY_APP_NAMES:
        d = os.path.join(root, name)
        if os.path.isdir(d):
            out.append(d)
    return out


def default_data_dir():
    """**没有指针时**的数据目录（打包态 %APPDATA%\\D2RLoader管理器，源码态项目根）。"""
    if is_frozen():
        return os.path.join(_appdata_root(), APP_NAME)
    return bundle_dir()


def pointer_path():
    """指针文件位置。**固定在默认目录**，不随数据目录搬走。

    它必须绝对稳定 —— 数据目录搬到 D 盘后，下次启动仍要能找到它，
    否则就退回默认目录，用户会以为迁移丢了。
    """
    return os.path.join(default_data_dir(), POINTER_NAME)


def read_pointer():
    """读指针，返回自定义数据目录；没有/无效/不存在都返回 None。

    **只在目录真实存在时才认**：指针指向一个被拔掉的移动硬盘或已删目录时，
    必须退回默认目录，而不是让整个工具启动失败。
    """
    try:
        p = pointer_path()
        if not os.path.isfile(p):
            return None
        with open(p, "r", encoding="utf-8") as f:
            target = f.read().strip()
    except OSError:
        return None
    if not target:
        return None
    target = os.path.abspath(os.path.expanduser(target))
    # 指回默认目录 = 取消自定义，写成指针也没意义
    if os.path.normcase(target) == os.path.normcase(os.path.abspath(default_data_dir())):
        return None
    return target if os.path.isdir(target) else None


def write_pointer(target):
    """写/清指针。`target` 传 None 或空串 = 取消自定义。

    返回实际写进去的路径（取消时返回 None）。
    """
    p = pointer_path()
    try:
        if not target:
            if os.path.isfile(p):
                os.remove(p)
            return None
        d = os.path.abspath(os.path.expanduser(str(target).strip()))
        os.makedirs(default_data_dir(), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(d)
        return d
    except OSError as e:
        raise RuntimeError("写数据目录指针失败：%s" % e)


def data_dir():
    """可写数据目录，保证存在。

    ★ C5：优先读**指针文件**（用户自定义路径），没有才用默认位置。
    指针指向的目录不存在（盘拔了/被删了）时**退回默认目录**，
    绝不抛异常 —— 启动不了比"没迁移"糟糕得多。
    """
    custom = read_pointer()
    if custom:
        try:
            os.makedirs(custom, exist_ok=True)
            return custom
        except OSError:
            pass
    d = default_data_dir()
    os.makedirs(d, exist_ok=True)
    return d


def data_path(name):
    return os.path.join(data_dir(), name)


def migrate_legacy():
    """把旧位置的数据搬到数据目录（仅在目标不存在时）。返回迁移项列表。

    两类来源：
    1. exe 旁边 / 解包目录里散落的数据文件（v1 的 bug 遗留）
    2. 旧数据目录 %APPDATA%\\ConfigView（改名前的正式位置）
    """
    moved = []
    target_dir = data_dir()

    # 1) 散落文件
    for name in DATA_FILES:
        dst = os.path.join(target_dir, name)
        if os.path.exists(dst):
            continue
        for src_dir in {exe_dir(), bundle_dir()}:
            src = os.path.join(src_dir, name)
            if os.path.isfile(src):
                try:
                    shutil.copy2(src, dst)
                    moved.append(name)
                except Exception:
                    pass
                break

    # 2) 旧数据目录（改名迁移）：文件 + 档案子目录
    for old_dir in legacy_data_dirs():
        if os.path.abspath(old_dir) == os.path.abspath(target_dir):
            continue
        for name in DATA_FILES:
            src = os.path.join(old_dir, name)
            dst = os.path.join(target_dir, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                try:
                    shutil.copy2(src, dst)
                    moved.append(name)
                except Exception:
                    pass
        for sub in DATA_SUBDIRS:
            src = os.path.join(old_dir, sub)
            dst = os.path.join(target_dir, sub)
            if os.path.isdir(src) and not os.path.exists(dst):
                try:
                    shutil.copytree(src, dst)
                    moved.append(sub + "/")
                except Exception:
                    pass
    return moved
