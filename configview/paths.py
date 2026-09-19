# -*- coding: utf-8 -*-
"""统一解析「可写数据目录」。

背景：PyInstaller onefile 下 `__file__` 指向 %TEMP%\\_MEIxxxx 临时解包目录，
进程退出即被删除。任何写在该目录下的数据（设置、密钥、翻译缓存、日志）
都会在下次启动时消失——这是 v1 打包后"每次都要重新配置"的根因。

规则：
- 打包态：数据目录 = %APPDATA%\\ConfigView（持久）
- 源码态：数据目录 = 项目根目录（保持开发期行为不变）
- 静态资源等只读资源仍从包内目录读取（bundle_dir）
"""
import os
import shutil
import sys

APP_NAME = "ConfigView"

# 需要持久化的数据文件（用于首次迁移）
DATA_FILES = ("settings.json", "translate_cache.json")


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


def data_dir():
    """可写数据目录，保证存在。"""
    if is_frozen():
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        d = os.path.join(base, APP_NAME)
    else:
        d = bundle_dir()
    os.makedirs(d, exist_ok=True)
    return d


def data_path(name):
    return os.path.join(data_dir(), name)


def migrate_legacy():
    """把可能散落在 exe 旁边的旧数据文件搬到数据目录（仅在目标不存在时）。
    返回迁移的文件名列表。"""
    moved = []
    target_dir = data_dir()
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
    return moved
