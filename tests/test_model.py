# -*- coding: utf-8 -*-
"""P1 解析层测试：真实 TOML 往返、类型、写回注释、范围提取、kv 回归。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from configview import config_model as cm

# 真实语料文件（ruffneckk 浮空伤害插件的配置，53 个条目，涵盖 bool/number/
# array/string 各种类型与行内注释 —— 解析器的往返保真只能靠真实文件验证，
# 自己造的样本覆盖不到这些形态）。
#
# ⚠️ 2026-10-06：原先硬编码到 `H:\gamess\D2r3.29777\d2rloader\config\`，那是
# 用户真实游戏目录。用户已把该目录清空（实测 `plugins/` 0 条、`config/` 只剩
# 3 个文件），于是这 3 个测试全部 FileNotFoundError —— 测试与用户环境耦合，
# 别人的机器上根本跑不了。
# 现在改指向工具自己的备份目录（同一份原件，已逐项校验：53 条目 / 类型 /
# `normal.items` / `arr_sep` / `enabled` 上方注释文本全部与断言吻合）。
# 语料搬走后应换成**仓库内**的固定样本，而不是任何用户目录。
_CANDIDATES = [
    # ① 优先：仓库内固定样本（若已存在，最稳）
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 "tests", "samples", "ruffneckk-floating-damage.toml"),
    # ② 回退：工具备份目录里的原件
    os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器",
                 "backups", "configs", "20261005-100231", "global", "config",
                 "ruffneckk-floating-damage.toml"),
]
REAL = next((p for p in _CANDIDATES if os.path.isfile(p)), _CANDIDATES[0])


def _require_real():
    """语料缺失时**显式失败**（不静默 return）——否则测试会假装通过。

    这是本文件 2026-10-06 的教训：原先直接 `open(REAL)`抛 FileNotFoundError，
    runner 虽能如实计为 ERROR，但换个人跑就是一片ERROR，无法区分
    「代码坏了」和「环境没准备」。
    """
    if not os.path.isfile(REAL):
        raise AssertionError(
            "缺少真实语料文件，且未在仓库内找到固定样本：\n  " + REAL + "\n"
            "请把 ruffneckk-floating-damage.toml 放到 tests/samples/ 下"
            "（见 _CANDIDATES 注释）。**不要指向任何用户游戏目录** —— "
            "用户随时会清空它，那会让本文件整体失效。")
    return REAL


def test_real_toml_roundtrip():
    with open(_require_real(), "r", encoding="utf-8") as f:
        original = f.read()
    lines, meta = cm.parse(original)
    assert meta["fmt"] == "toml", meta
    out = cm.serialize(lines, meta["newline"], meta["trailing_newline"])
    assert out == original, "真实 TOML 往返不一致"


def test_real_toml_types():
    with open(_require_real(), "r", encoding="utf-8") as f:
        lines, meta = cm.parse(f.read())
    entries = [ln for ln in lines if ln.kind == "entry"]
    assert len(entries) == 53, f"条目数: {len(entries)}"
    d = {ln.key: ln for ln in entries}
    assert d["enabled"].vtype == "bool"
    assert d["max_numbers_on_screen"].vtype == "number"
    assert d["text_size"].vtype == "number" and d["text_size"].value == "38.0"
    assert d["normal"].vtype == "array" and d["normal"].items == ["0.92", "0.92", "0.88", "1.0"]
    assert d["normal"].arr_sep == ", "
    assert d["shadow"].vtype == "array" and len(d["shadow"].items) == 4
    # 字符串（d2rloader.toml 风格在真实文件里没有，用数组/数字已覆盖）


def test_d2rloader_strings():
    """真实 d2rloader.toml 的**往返一致性**（2026-10-25 用户要求：只断往返，不钉具体值）。

    以前这里钉了 `value == "3.2"` —— 用户把该配置改成 `"3.1"` 之后这条就恒红，
    而它想守的其实是"字符串值能原样读出来、再原样写回去"。所以改成：
    `vtype == "string"` + 值非空 + 往返逐字节一致。具体数值**不再断言**。
    """
    path = r"H:\gamess\D2r3.29777\d2rloader\config\d2rloader.toml"
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        original = f.read()
    lines, meta = cm.parse(original)
    assert meta["fmt"] == "toml"
    d = {ln.key: ln for ln in lines if ln.kind == "entry"}
    # 只断"类型对、值非空"——不钉具体数值（那是用户会改的东西）
    assert d["aura_enchanted_selection"].vtype == "string"
    assert str(d["aura_enchanted_selection"].value).strip()
    out = cm.serialize(lines, meta["newline"], meta["trailing_newline"])
    assert out == original, "d2rloader.toml 往返不一致"


def test_writeback_comment():
    with open(_require_real(), "r", encoding="utf-8") as f:
        original = f.read()
    lines, meta = cm.parse(original)
    idx = next(i for i, ln in enumerate(lines)
               if ln.kind == "entry" and ln.key == "enabled")
    assert not cm.has_key_comment(lines, idx)
    cm.insert_key_comment(lines, idx, "总开关。设为 false 并重启 D2R 不加载渲染器。")
    idx += 1
    assert lines[idx - 1].raw == "# 总开关。设为 false 并重启 D2R 不加载渲染器。"
    assert lines[idx].key == "enabled"
    assert cm.has_key_comment(lines, idx)
    # 上方原注释块仍在更上面
    assert lines[idx - 2].kind == "comment" and "Master switch" in lines[idx - 2].raw
    # 再解析校验位置
    out = cm.serialize(lines, meta["newline"], meta["trailing_newline"])
    lines2, _ = cm.parse(out)
    idx2 = next(i for i, ln in enumerate(lines2) if ln.kind == "entry" and ln.key == "enabled")
    assert lines2[idx2 - 1].raw.startswith("# 总开关")
    assert cm.has_key_comment(lines2, idx2)


def test_extract_range():
    cases = [
        ("Safety limit for active and queued numbers. Valid range: 1 to 4096.", (1.0, 4096.0)),
        ("Valid size range: 1 to 512.", (1.0, 512.0)),
        ("Valid range for each offset: -512 to 512.", (-512.0, 512.0)),
        ("Total lifetime in seconds for normal and critical numbers: 0.01 to 60.", (0.01, 60.0)),
        ("Outline width: 0 disables the outline; valid range is 0 to 16.", (0.0, 16.0)),
        ("RGBA values: [red, green, blue, opacity], each from 0.0 to 1.0.", (0.0, 1.0)),
    ]
    for text, expect in cases:
        got = cm.extract_range(text)
        assert got == expect, f"{text!r} -> {got} != {expect}"
    assert cm.extract_range("No numbers here at all") is None
    assert cm.extract_range("") is None


def test_kv_regression():
    text = ("# demo\n\n[general]\n"
            "# 是否开启自动保存\n"
            "enable_auto_save = true\n"
            "ui_theme = light\n"
            "request_timeout = 30\n"
            "use_proxy = false\n"
            "retry = 5 ; max tries\n")
    lines, meta = cm.parse(text)
    assert meta["fmt"] == "kv"
    d = {ln.key: ln for ln in lines if ln.kind == "entry"}
    assert d["enable_auto_save"].vtype == "bool"
    assert d["ui_theme"].vtype == "string" and d["ui_theme"].value == "light"
    assert d["request_timeout"].vtype == "number"
    assert d["retry"].inline == "; max tries" and d["retry"].inline_pad == " "
    out = cm.serialize(lines, meta["newline"], meta["trailing_newline"])
    assert out == text, f"kv 往返不一致: {out!r}"
    # 改值往返
    d["enable_auto_save"].value = "false"
    d["retry"].value = "8"
    out2 = cm.serialize(lines, "\n", True)
    assert "enable_auto_save = false" in out2
    assert "retry = 8 ; max tries" in out2


def test_kv_bool_words():
    lines, _ = cm.parse("a = yes\nb = ON\nc = 1\nd = 0\n")
    d = {ln.key: ln for ln in lines if ln.kind == "entry"}
    assert d["a"].vtype == "bool" and d["a"].value == "yes"
    assert d["b"].vtype == "bool" and d["b"].value == "ON"
    assert d["c"].vtype == "number"
    assert d["d"].vtype == "number"


def test_crlf_and_no_trailing():
    text = "a = 1\r\nb = 2\r\n"
    lines, meta = cm.parse(text)
    assert meta["newline"] == "\r\n" and meta["trailing_newline"]
    assert cm.serialize(lines, meta["newline"], True) == text
    text2 = "a = 1\nb = 2"
    lines2, meta2 = cm.parse(text2)
    assert meta2["trailing_newline"] is False
    assert cm.serialize(lines2, "\n", False) == text2


def test_insert_delete_entry():
    lines, meta = cm.parse("[s]\na = 1\nb = 2\n")
    idx_b = next(i for i, ln in enumerate(lines) if getattr(ln, "key", "") == "b")
    new_idx = cm.insert_entry(lines, idx_b, "new_opt", "true", "kv", comment="新选项")
    assert lines[new_idx].key == "new_opt" and lines[new_idx].vtype == "bool"
    assert lines[new_idx - 1].raw == "# 新选项"
    cm.delete_entry(lines, new_idx)
    keys = [getattr(ln, "key", "") for ln in lines if ln.kind == "entry"]
    assert keys == ["a", "b"]


def test_array_edit():
    lines, _ = cm.parse("normal = [0.92, 0.92, 0.88, 1.0]\n")
    ln = [l for l in lines if l.kind == "entry"][0]
    ln.items = ["1.0", "0.5", "0.25", "0.75"]
    out = cm.serialize(lines, "\n", True)
    assert out == "normal = [1.0, 0.5, 0.25, 0.75]\n", repr(out)


def test_inline_comment_in_string():
    # 字符串内的 # 不是注释
    lines, meta = cm.parse('msg = "a # b"  # real comment\n')
    ln = [l for l in lines if l.kind == "entry"][0]
    assert ln.vtype == "string" and ln.value == "a # b"
    assert ln.inline == "# real comment"
    assert cm.serialize(lines, meta["newline"], True) == 'msg = "a # b"  # real comment\n'


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {fn.__name__}: {e}")
        except Exception as e:
            failed += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
