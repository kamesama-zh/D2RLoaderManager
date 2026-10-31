# -*- coding: utf-8 -*-
"""`/api/library/config-states` 要带出「当前范围里生效的配置路径」（2026-10-31）。

## 背景（UI 审核 #35）

插件库页此前只能看「配置改没改过」，**点不开**那份配置 ——
`library.js` 里 `openFile(` 命中 0，用户想改配置得先跑去插件管理页找同名行。
这是「库 → 配置」的一个断点。

修法不是在前端拼路径（拼错就是"打开了一个不存在的文件"），而是让**已经算过一次**
配置名的那个批量端点把路径一起带出来 —— 口径与「是否改动」判定同源，不另造解析。

## 这个测试钉住四件事

1. 有出厂配置的条目：`config.name` / `path` / `exists` 三项齐全；
2. `path` 真的落在**使用目录的 config 目录**下（不是库里的出厂原件）；
3. ★ **没有出厂配置**的条目也给路径（用户改的是生效配置，与"库里有没有存原件"无关）；
4. 文件不存在时 `exists=False`，但 `path` 仍给 —— 前端据此提示
   「还没勾选装入这个范围」，而不是弹一个空编辑器。

不用 TestClient 走完整 app（那要造整套游戏目录），直接调端点函数 +
打桩 `_library` / `state.get_pm`：被测的就是那段新加的分支。

运行：.venv/Scripts/python.exe tests/test_lib_config_path.py
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from web import api                                    # noqa: E402

RESULTS = []
ROOT = tempfile.mkdtemp(prefix="d2rl_cfgpath_")


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name
          + (("   " + str(detail)) if detail else ""))


class FakeLib:
    def __init__(self, entries):
        self._idx = {"entries": entries}

    def load_index(self):
        return self._idx


class FakePlugin:
    def __init__(self, name, config_path):
        self.name = name
        self.config_path = config_path


class FakePM:
    """只带端点会用到的三处：config_dir、root、scan()。

    ★ `scan()` 是**关键**：生效配置的权威来源是它（与 /api/plugins 同源），
    库里记的 `config_basename` 只是"存过出厂配置"的副产品 —— 实测用户的库里
    39 条一条出厂配置都没有，但插件本身都有生效配置。所以这里必须模拟 scan()。
    """

    def __init__(self, root, plugins=()):
        self.root = root
        self.config_dir = os.path.join(root, "config")
        self._plugins = list(plugins)

    def scan(self):
        return self._plugins


def main():
    cfgdir = os.path.join(ROOT, "game", "d2rloader")
    os.makedirs(os.path.join(cfgdir, "config"), exist_ok=True)

    # 造一份真的生效配置（用来断 exists=True）
    present = os.path.join(cfgdir, "config", "a-present.toml")
    with open(present, "w", encoding="utf-8") as f:
        f.write("[general]\nenabled = true\n")

    # 再造一份「扫描出来的生效配置」—— 它**不**依赖库里有没有出厂配置记录
    b_file = os.path.join(cfgdir, "config", "b-effective.toml")
    with open(b_file, "w", encoding="utf-8") as f:
        f.write("[general]" + chr(10) + "interval = 5" + chr(10))
    pm = FakePM(cfgdir, plugins=[
        FakePlugin("a.dll", present),
        FakePlugin("b.dll", b_file),
    ])

    entries = [
        # ① 有出厂配置 + 生效配置在
        {"lib_name": "a.dll", "config_basename": "a-present.toml",
         "factory_config_exists": True},
        # ② ★ 库里没有出厂配置，但扫描出来有生效配置 → 仍然要给路径（本轮的关键分支）
        {"lib_name": "b.dll", "config_basename": None,
         "factory_config_exists": None},
        # ③ 有出厂配置，但还没装到本范围 → exists=False，path 仍给
        {"lib_name": "c.dll", "config_basename": "c-notinstalled.toml",
         "factory_config_exists": True},
        # ④ 压根没有配置文件名 → 不该出现在结果里（没有可编辑的东西）
        {"lib_name": "d.dll", "config_basename": "",
         "factory_config_exists": False},
    ]

    api._library = lambda: FakeLib(entries)                    # noqa: E731
    api.state.get_pm = lambda scope=None: pm                   # noqa: E731
    # 「是否改动」那部分走 baseline 比对，这里不关心，打桩掉免得读真实数据
    api._config_state_one = lambda pm_, scope_, cfg_: {        # noqa: E731
        "ok": True, "changed": None, "reason": "测试不打桩比对",
        "keys_total": 0, "keys_changed": 0}

    r = api.library_config_states(scope="")
    states = (r or {}).get("states") or {}
    print("  返回 states：", sorted(states))

    a = states.get("a.dll") or {}
    check("[1] 有出厂配置的条目带 config", bool(a.get("config")), str(a)[:140])
    check("[1] config.name 是配置文件名",
          (a.get("config") or {}).get("name") == "a-present.toml",
          str((a.get("config") or {}).get("name")))
    check("[1] exists=True（文件真的在）",
          (a.get("config") or {}).get("exists") is True)

    apath = (a.get("config") or {}).get("path") or ""
    check("[2] ★路径落在使用目录的 config 下（不是库里的出厂原件）",
          apath.replace("\\", "/").endswith("/d2rloader/config/a-present.toml"),
          apath)
    check("[2] 路径与磁盘上的文件是同一个",
          os.path.isfile(apath) and
          os.path.normcase(os.path.abspath(apath)) ==
          os.path.normcase(os.path.abspath(present)), apath)

    b = states.get("b.dll") or {}
    check("[3] ★没有出厂配置也给路径（改的是生效配置，与库里有没有原件无关）",
          bool(b.get("config")), str(b)[:140])
    check("[3] 这种条目不应带「改没改动」的判定（它没有基线）",
          "changed" not in b, str(sorted(b)))

    c = states.get("c.dll") or {}
    check("[4] 还没装到本范围：path 仍给", bool((c.get("config") or {}).get("path")),
          str(c)[:140])
    check("[4] 但 exists=False（前端据此提示「还没装入」而不是弹空编辑器）",
          (c.get("config") or {}).get("exists") is False)

    check("[5] 没有配置文件名的条目不出现（没东西可编辑）",
          "d.dll" not in states, str(sorted(states)))

    # ⑤ 范围没配置（pm 为 None）→ 不崩、也不给假路径
    api.state.get_pm = lambda scope=None: None                 # noqa: E731
    r2 = api.library_config_states(scope="")
    s2 = (r2 or {}).get("states") or {}
    check("[6] ★没配置范围时不崩、且不给 config（不退化成假路径）",
          all("config" not in (v or {}) for v in s2.values()), str(s2)[:140])

    print("\n" + "=" * 66)
    bad = [n for n, ok, _ in RESULTS if not ok]
    print("共 %d 项：通过 %d，失败 %d" % (len(RESULTS),
                                         len(RESULTS) - len(bad), len(bad)))
    shutil.rmtree(ROOT, ignore_errors=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
