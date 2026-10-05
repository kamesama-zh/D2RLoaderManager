"""判断 archive label 落盘是否会发生编码损坏。

在**临时目录**里建一份最小状态包（不碰真实用户数据、不碰 H:\\gamess），
分别用纯 ASCII / 中文 / 全角括号 label 各建一次，检查目录名与 manifest.label 是否原样保留。
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import statepack  # noqa: E402
from configview.scopes import Scope  # noqa: E402


def make_fake_game(root):
    """造一个最小的游戏目录 + 1 个作用范围（validate_scope 要求 config/ 存在）。"""
    sd = os.path.join(root, "d2rloader")
    os.makedirs(os.path.join(sd, "config"), exist_ok=True)
    os.makedirs(os.path.join(sd, "plugins"), exist_ok=True)
    with open(os.path.join(sd, "config", "d2rloader.toml"), "w", encoding="utf-8") as f:
        f.write('[d2rloader]\ndefault_mod = "X"\n')
    with open(os.path.join(sd, "config", "x.toml"), "w", encoding="utf-8") as f:
        f.write("a = 1\n")
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        with open(os.path.join(root, n), "wb") as f:
            f.write(b"MZ" + b"\0" * 32)
    return sd


def main():
    tmp = tempfile.mkdtemp(prefix="d2r-label-test-")
    data_dir = os.path.join(tmp, "data")
    game = os.path.join(tmp, "game")
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(game, exist_ok=True)
    scope_dir = make_fake_game(game)

    scope = Scope("global", "全局", scope_dir, is_global=True)

    labels = ["1.2.0-beta", "测试版本A", "1.2.0-beta（备用）", "1.2.0-beta·候选"]
    try:
        for lab in labels:
            m = statepack.create_state_pack(
                data_dir, game, [scope], label=lab, note="", loader_dir=game)
            pack_dir = os.path.join(statepack.versions_dir(data_dir),
                                    m.get("dir_name") or "")
            name = os.path.basename(pack_dir) if pack_dir else "?"
            ok = (name == lab) and (m.get("label") == lab)
            print(f"输入 label = {lab!r}")
            print(f"  目录名     = {name!r}  {'一致' if name == lab else '★ 不一致'}")
            print(f"  manifest   = {m.get('label')!r}  "
                  f"{'一致' if m.get('label') == lab else '★ 不一致'}")
            print(f"  结果       = {'OK' if ok else '★ 编码损坏'}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
