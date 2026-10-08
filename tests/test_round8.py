# -*- coding: utf-8 -*-
"""第 8 轮后端单测（T01）：档案备注 / 仅三件套导入 / restore_loader / default_mod。

覆盖设计稿 §6.1 的 8 个用例：

  1. set_note 写 & 清（含经 API）
  2. set_note 65 字符拒绝，且 manifest 落盘前未被改
  3. set_default_mod 只改一行（行数不变 / 注释行数不变 / 仅 1 行不同）
  4. set_default_mod 写 "" 保留该行与注释
  5. restore_loader 空 loader/ → ok=False + errors
  6. restore_loader 部分三件套 → ok=False + errors（目标目录未被改动）
  7. import_release 仅三件套建档（kind=loader / scopes=={} / 无 scopes 子目录 / 哈希==包内成员）
  8. /api/mods 列 Mods\\ 下全部目录（含无 d2rloader\\ 的）

全部在临时沙盒里跑，**绝不触碰**真实游戏目录（H:\\gamess\\D2r3.29777）与
%APPDATA%\\D2RLoader管理器 下的真实档案。

测试隔离三重（项目硬约定 4）：除 `api.DATA_DIR` 外，**必须**同时改
`api.SETTINGS_PATH` 与 `api.state.translator.cache_path` 并清 `translator.cache`，
否则会清空用户真实翻译缓存（本项目已踩过这个坑）。

运行：.venv/Scripts/python.exe tests/test_round8.py
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from web import api  # noqa: E402
from configview import (  # noqa: E402
    config_model as cm,
    fsutil,
    importer,
    plugin_manager as pm_mod,
    scopes as scope_mod,
    statepack as sp,
)

RESULTS = []

# 三件套的规范文件名（与 versioning.LOADER_FILES 一致）
RELEASE_NAMES = ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq")

# 全局 d2rloader.toml 样本：与真实文件（H:\gamess\D2r3.29777\...\d2rloader.toml）同构 ——
#   * [d2rloader] 段里有上方注释、default_mod 行本身**无行尾注释**
#   * 另有 [d2rloader.plugins] 段，用于验证「段定位精确（不是 startswith）」
GLOBAL_TOML = (
    "# D2RLoader 全局设置\n"
    "# 本文件注释与键序必须逐字节保留\n"
    "[general]\n"
    'language = "zhCN"\n'
    "\n"
    "[d2rloader]\n"
    "# Launch this mod automatically.\n"
    '# Example: default_mod = "My Mod"\n'
    'default_mod = "NewWang"\n'
    "\n"
    "# Add game arguments every time D2RLoader launches the game.\n"
    'launch_arguments = "-w"\n'
    "\n"
    "[d2rloader.plugins]\n"
    'load_order = ["ruffneckk-a", "*"]\n'
)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def rb(path):
    with open(path, "rb") as f:
        return f.read()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def count_comments(lines):
    return sum(1 for l in lines if l.lstrip().startswith("#"))


# ---------- 沙盒构造 ----------

def build_game(root):
    """假游戏目录：三件套（内容刻意不同于假官方包）+ 全局范围 + Mods\\A(有范围) + Mods\\B(无范围)。"""
    game = os.path.join(root, "game")
    wb(os.path.join(game, "D2RLoader.exe"), b"MZ installed exe (OLD)")
    wb(os.path.join(game, "D2RCore.dll"), b"MZ installed core (OLD)")
    wb(os.path.join(game, "d2rloader.mpq"), b"MPQ installed (OLD)")
    w(os.path.join(game, "d2rloader", "config", "d2rloader.toml"), GLOBAL_TOML)
    wb(os.path.join(game, "d2rloader", "plugins", "d2rl-x.dll"), b"MZ x")
    # Mods\A 有独立 d2rloader\（has_scope=True）；Mods\B 没有（has_scope=False）
    w(os.path.join(game, "Mods", "A", "d2rloader", "config", "d2rloader.toml"),
      '[d2rloader]\nlanguage = "zhCN"\n')
    os.makedirs(os.path.join(game, "Mods", "B"), exist_ok=True)
    return game


def make_fake_release_zip(root):
    """造假官方 zip：三件套内容互不相同，且刻意不同于沙盒「已装」。"""
    zpath = os.path.join(root, "D2RLoader-official-fake.zip")
    parts = {
        "D2RLoader.exe": b"MZ NEW-RELEASE exe v9.9.9 (fake)",
        "D2RCore.dll": b"MZ NEW-RELEASE core v9.9.9 (fake)",
        "d2rloader.mpq": b"MPQ NEW-RELEASE payload v9.9.9 (fake)",
    }
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            zf.writestr(name, data)
        # 官方包里那份默认 d2rloader.toml（供出厂基线逻辑）
        zf.writestr("d2rloader/config/d2rloader.toml",
                    '[d2rloader]\n# 官方默认\ndefault_mod = ""\n')
    return zpath, parts


def make_pack(versions_dir, name, note=""):
    p = os.path.join(versions_dir, name)
    os.makedirs(p, exist_ok=True)
    w(os.path.join(p, "manifest.json"),
      json.dumps({"schema": 1, "kind": "state", "label": name,
                  "dir_name": name, "note": note}, ensure_ascii=False))
    return p


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_r8_")

    # ---- 测试隔离三重（关键：只改 DATA_DIR 会清掉用户真实翻译缓存）----
    api.DATA_DIR = os.path.join(tmp, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.state.translator.cache_path = os.path.join(tmp, "translate_cache.json")
    api.state.translator.cache = {}
    # 免得环境里游戏/loader 恰好在跑导致写操作 409（保证可复现）
    api.gameproc.is_game_running = lambda *a, **k: False
    # ★ 也要打桩 which_game_process —— api._running_guard 调的是它，
    #   只打 is_game_running 会漏。实测 2026-10-07：游戏在跑时 14 项假失败
    api.gameproc.which_game_process = lambda *a, **k: ""
    client = TestClient(api.app)

    try:
        game = build_game(tmp)
        api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game, "theme": "dark"}
        api.state.translator.settings = api.state.settings
        api.state._pm_cache.clear()

        vdir = sp.versions_dir(api.DATA_DIR)

        # ==================== 1. set_note 写 & 清 ====================
        print("\n=== 1. set_note 写 & 清（引擎 + API）===")
        pack = make_pack(vdir, "1.3.1-beta")
        r = sp.set_note(pack, "东日")
        check("[1] set_note 返回 ok", r.get("ok") is True, str(r.get("ok")))
        check("[1] 写后 manifest.note == 东日",
              (sp.read_manifest(pack) or {}).get("note") == "东日",
              repr((sp.read_manifest(pack) or {}).get("note")))
        check("[1] 返回值 note 也是 东日", r.get("note") == "东日", repr(r.get("note")))

        ra = client.post("/api/statepacks/note", json={"path": pack, "note": "西日"})
        check("[1] API /api/statepacks/note 200", ra.status_code == 200, ra.text[:140])
        check("[1] API 写后 manifest.note == 西日",
              (sp.read_manifest(pack) or {}).get("note") == "西日",
              repr((sp.read_manifest(pack) or {}).get("note")))
        check("[1] API 回带 packs 列表", isinstance(ra.json().get("packs"), list))

        r2 = sp.set_note(pack, "")
        check("[1] 清备注返回 ok", r2.get("ok") is True)
        check("[1] 清后备注为空串", (sp.read_manifest(pack) or {}).get("note") == "",
              repr((sp.read_manifest(pack) or {}).get("note")))
        sp.set_note(pack, "临时")
        sp.set_note(pack, None)
        check("[1] note=None 也视为清除",
              (sp.read_manifest(pack) or {}).get("note") == "")

        # ==================== 2. set_note 超长拒绝 ====================
        print("\n=== 2. set_note 65 字符拒绝，且 manifest 未被改 ===")
        sp.set_note(pack, "正常值")
        before = sp.read_manifest(pack)
        long_note = "字" * 65
        try:
            sp.set_note(pack, long_note)
            check("[2] 65 字符抛 ValueError", False, "未抛")
        except ValueError as e:
            check("[2] 65 字符抛 ValueError", bool(str(e)), str(e))
        after = sp.read_manifest(pack)
        check("[2] 拒绝后 manifest 逐字段未被改", after == before, str(after))
        check("[2] 拒绝后 note 仍为『正常值』", after.get("note") == "正常值",
              repr(after.get("note")))
        ra = client.post("/api/statepacks/note", json={"path": pack, "note": long_note})
        check("[2] API 超长 note → 400", ra.status_code == 400, ra.text[:140])
        check("[2] API 400 后 note 仍为『正常值』",
              (sp.read_manifest(pack) or {}).get("note") == "正常值")

        # ==================== 3. set_default_mod 只改一行 ====================
        print("\n=== 3. set_default_mod 只改一行 ===")
        toml = os.path.join(tmp, "global_line_copy.toml")
        w(toml, GLOBAL_TOML)
        before_b = rb(toml)
        rr = pm_mod.set_default_mod(toml, "Other")
        after_b = rb(toml)
        bl = before_b.decode("utf-8").split("\n")
        al = after_b.decode("utf-8").split("\n")
        check("[3] 返回 old=NewWang / new=Other",
              rr.get("old") == "NewWang" and rr.get("new") == "Other", str(rr))
        check("[3] created=False（键已存在）", rr.get("created") is False, str(rr.get("created")))
        check("[3] 总行数不变", len(bl) == len(al), f"{len(bl)} -> {len(al)}")
        diffs = [i for i in range(len(bl)) if bl[i] != al[i]]
        check("[3] 只有 1 行不同", len(diffs) == 1, str(diffs))
        check("[3] 该行含 default_mod",
              len(diffs) == 1 and "default_mod" in al[diffs[0]],
              al[diffs[0]] if diffs else "")
        check("[3] 注释行数不变",
              count_comments(bl) == count_comments(al),
              f"{count_comments(bl)} -> {count_comments(al)}")
        check("[3] 除该行外逐行逐字节一致",
              all(bl[i] == al[i] for i in range(len(bl)) if i not in diffs))
        check("[3] 未误改 [d2rloader.plugins] 段",
              any("[d2rloader.plugins]" == l.strip() for l in al)
              and any("load_order" in l for l in al))

        # ==================== 4. 写 "" 保留该行与注释 ====================
        print("\n=== 4. set_default_mod 写 \"\" 保留该行与注释 ===")
        pm_mod.set_default_mod(toml, "")
        after2 = open(toml, encoding="utf-8").read()
        al2 = after2.split("\n")
        dml = [l for l in al2 if l.strip().startswith("default_mod")]
        check("[4] default_mod 行仍在（未删）", len(dml) == 1, str(dml))
        check("[4] 该行值写成空串（带引号）",
              len(dml) == 1 and 'default_mod = ""' in dml[0], str(dml))
        check("[4] 上方注释行仍在", "# Launch this mod automatically." in after2)
        # 行模型回读确认 value=="" 且 quote='"'
        lines, _ = cm.parse(after2, "toml")
        sec, found = "", None
        for ln in lines:
            if ln.kind == "section":
                sec = ln.raw.strip()
            elif ln.kind == "entry" and sec == "[d2rloader]" and ln.key == "default_mod":
                found = ln
        check("[4] 行模型回读 value=='' 且 quote=='\"'",
              found is not None and found.value == "" and found.quote == '"',
              repr(found and (found.value, found.quote)))

        # 4b. 带行尾注释的行：证明行尾注释也保留
        inline = os.path.join(tmp, "inline_comment.toml")
        w(inline, '[d2rloader]\ndefault_mod = "X"  # 保留我\n'
                  'launch_arguments = "-w"\n')
        pm_mod.set_default_mod(inline, "")
        iafter = open(inline, encoding="utf-8").read().split("\n")
        iline = [l for l in iafter if l.strip().startswith("default_mod")]
        check("[4] 行尾注释也保留",
              len(iline) == 1 and iline[0] == 'default_mod = ""  # 保留我',
              str(iline))

        # ==================== 5. restore_loader 空目录报错 ====================
        print("\n=== 5. restore_loader 空 loader/ 报错 ===")
        tgt = os.path.join(tmp, "tgt_loader")
        for n in RELEASE_NAMES:
            wb(os.path.join(tgt, n), ("OLD-" + n).encode())
        tgt_before = {n: rb(os.path.join(tgt, n)) for n in RELEASE_NAMES}
        empty_pack = os.path.join(tmp, "pack_empty_loader", "loader")
        os.makedirs(empty_pack, exist_ok=True)
        r = sp.restore_loader(empty_pack, tgt)
        check("[5] 空 loader/ → ok is False", r.get("ok") is False, str(r.get("ok")))
        check("[5] 空 loader/ → restored == []", r.get("restored") == [], str(r.get("restored")))
        check("[5] 空 loader/ → errors 非空", bool(r.get("errors")), str(r.get("errors")))
        check("[5] 空 loader/ → 目标目录未被改动",
              all(rb(os.path.join(tgt, n)) == tgt_before[n] for n in RELEASE_NAMES))
        # 目录都不存在（loader 子目录缺失）也要报错
        r_nodir = sp.restore_loader(os.path.join(tmp, "no_such_loader"), tgt)
        check("[5] loader 目录缺失 → ok False + errors",
              r_nodir.get("ok") is False and bool(r_nodir.get("errors")),
              str(r_nodir.get("errors")))

        # ==================== 6. restore_loader 部分三件套拒绝 ====================
        print("\n=== 6. restore_loader 部分三件套拒绝（目标未动）===")
        partial_pack = os.path.join(tmp, "pack_partial_loader", "loader")
        wb(os.path.join(partial_pack, "D2RLoader.exe"), b"NEW exe")
        wb(os.path.join(partial_pack, "D2RCore.dll"), b"NEW core")
        # 故意缺 d2rloader.mpq
        r = sp.restore_loader(partial_pack, tgt)
        check("[6] 部分三件套 → ok is False", r.get("ok") is False, str(r.get("ok")))
        check("[6] 部分三件套 → errors 含『不完整』",
              any("不完整" in str(e) for e in r.get("errors", [])), str(r.get("errors")))
        check("[6] 部分三件套 → restored == []", r.get("restored") == [], str(r.get("restored")))
        check("[6] 部分三件套 → 未做备份（拒绝得干净）",
              r.get("backup") is None, str(r.get("backup")))
        check("[6] 部分三件套 → 目标目录逐字节未被改动",
              all(rb(os.path.join(tgt, n)) == tgt_before[n] for n in RELEASE_NAMES))

        # 正向路径：三件套齐全 → 正常替换（别把正常功能改坏）
        full_pack = os.path.join(tmp, "pack_full_loader", "loader")
        full_bytes = {}
        for n in RELEASE_NAMES:
            full_bytes[n] = ("NEW-" + n).encode()
            wb(os.path.join(full_pack, n), full_bytes[n])
        r = sp.restore_loader(full_pack, tgt)
        check("[6] 三件套齐全 → ok True 且 restored 3 个",
              r.get("ok") is True and len(r.get("restored", [])) == 3, str(r))
        check("[6] 三件套齐全 → 目标已更新为档案内容",
              all(rb(os.path.join(tgt, n)) == full_bytes[n] for n in RELEASE_NAMES))

        # ==================== 7. import_release 仅三件套建档 ====================
        print("\n=== 7. import_release 仅三件套建档 ===")
        zip_path, parts = make_fake_release_zip(tmp)
        scopes = scope_mod.discover(game)
        target_scope = next(s for s in scopes if s.is_global)
        res = importer.import_release(api.DATA_DIR, zip_path, target_scope,
                                      [target_scope], game_dir=game)
        m = res["manifest"]
        check("[7] kind == loader", m.get("kind") == "loader", str(m.get("kind")))
        check("[7] manifest.scopes == {}（不打配置层）",
              m.get("scopes") == {}, str(m.get("scopes")))
        pack_dir = os.path.join(vdir, m.get("dir_name"))
        check("[7] 目录名走 label（非 auto- 前缀）",
              bool(m.get("dir_name")) and not str(m.get("dir_name")).startswith("auto-"),
              str(m.get("dir_name")))
        check("[7] 档案里没有 scopes/ 子目录",
              not os.path.isdir(os.path.join(pack_dir, "scopes")))
        check("[7] 档案存在 loader/ 目录",
              os.path.isdir(os.path.join(pack_dir, "loader")))
        ok_sha = True
        ok_differs = True
        for n in RELEASE_NAMES:
            p = os.path.join(pack_dir, "loader", n)
            if not os.path.isfile(p) or sha(rb(p)) != sha(parts[n]):
                ok_sha = False
            if sha(rb(os.path.join(game, n))) == sha(parts[n]):
                ok_differs = False
        check("[7] loader/ 三件套 SHA-256 == zip 内成员", ok_sha)
        check("[7] 且 != 沙盒『当前已装』三件套", ok_differs)
        check("[7] 返回 manifest.loader.files 记全 3 个",
              set((m.get("loader", {}).get("files") or {}).keys()) == set(RELEASE_NAMES),
              str(list((m.get("loader", {}).get("files") or {}).keys())))
        check("[7] 回带 version / sha256 字段",
              "version" in res and "sha256" in res,
              str({k: res.get(k) for k in ("version", "sha256")}))
        check("[7] 不再往数据目录写 .tmp_release_exe",
              not os.path.exists(os.path.join(api.DATA_DIR, ".tmp_release_exe")))

        # ==================== 8. /api/mods 列全部目录 ====================
        print("\n=== 8. /api/mods 列 Mods\\ 下全部目录 ===")
        r = client.get("/api/mods")
        check("[8] GET /api/mods 200", r.status_code == 200, r.text[:140])
        body = r.json()
        names = sorted(x["name"] for x in body.get("mods", []))
        check("[8] 列出 A 与 B 全部目录（含无 d2rloader\\ 的）",
              names == ["A", "B"], str(names))
        amod = next((x for x in body["mods"] if x["name"] == "A"), {})
        bmod = next((x for x in body["mods"] if x["name"] == "B"), {})
        check("[8] A.has_scope is True", amod.get("has_scope") is True, str(amod))
        check("[8] A.scope_key == 'A'", amod.get("scope_key") == "A", str(amod))
        check("[8] B.has_scope is False", bmod.get("has_scope") is False, str(bmod))
        check("[8] B.scope_key is None", bmod.get("scope_key") is None, str(bmod))
        check("[8] mods_dir 指向 <game>\\Mods",
              os.path.abspath(body.get("mods_dir", "")).lower()
              == os.path.abspath(os.path.join(game, "Mods")).lower(),
              str(body.get("mods_dir")))
        check("[8] 读到 default_mod == NewWang",
              body.get("default_mod") == "NewWang", repr(body.get("default_mod")))

        # API 写 default_mod（行级改写）
        gt = os.path.join(game, "d2rloader", "config", "d2rloader.toml")
        gbefore = rb(gt)
        rw = client.post("/api/mods/default", json={"mod": "A"})
        check("[8] POST /api/mods/default 200", rw.status_code == 200, rw.text[:140])
        check("[8] 返回 new == 'A'", rw.json().get("new") == "A", rw.text[:140])
        gafter = rb(gt)
        gbl, gal = gbefore.decode("utf-8").split("\n"), gafter.decode("utf-8").split("\n")
        gdiffs = [i for i in range(len(gbl)) if gbl[i] != gal[i]]
        check("[8] 写 API 也只改 1 行",
              len(gbl) == len(gal) and len(gdiffs) == 1,
              f"{len(gbl)} -> {len(gal)} diffs={gdiffs}")
        check("[8] 改动行含 default_mod",
              len(gdiffs) == 1 and "default_mod" in gal[gdiffs[0]],
              gal[gdiffs[0]] if gdiffs else "")
        check("[8] 注释行数不变",
              count_comments(gbl) == count_comments(gal),
              f"{count_comments(gbl)} -> {count_comments(gal)}")
        rb2 = client.get("/api/mods")
        check("[8] 读回 default_mod == 'A'",
              rb2.json().get("default_mod") == "A", repr(rb2.json().get("default_mod")))

        rbad = client.post("/api/mods/default", json={"mod": "Nope"})
        check("[8] Mods\\ 下没有的模组 → 400", rbad.status_code == 400, rbad.text[:140])
        rbad2 = client.post("/api/mods/default", json={"mod": "../evil"})
        check("[8] 非法模组名 → 400", rbad2.status_code == 400, rbad2.text[:140])

        rclear = client.post("/api/mods/default", json={"mod": ""})
        check("[8] 清空 default_mod → 200", rclear.status_code == 200, rclear.text[:140])
        rc = client.get("/api/mods")
        check("[8] 清空后 default_mod 为空/None",
              not rc.json().get("default_mod"), repr(rc.json().get("default_mod")))
        # 清空后该行仍在（只清值不删行）
        gclear = open(gt, encoding="utf-8").read()
        check("[8] 清空后 default_mod 行仍在且值为空串",
              any(l.strip().startswith("default_mod") and 'default_mod = ""' in l
                  for l in gclear.split("\n")))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 64)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
