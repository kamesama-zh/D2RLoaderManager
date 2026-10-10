# -*- coding: utf-8 -*-
"""问题 3：失效引用「移除」能力的后端测试（2026-10-11）。

改配置文件是有风险的操作，所以逐条钉住：
  · 只删**点名的那一条**（子串相似的邻居不能被误伤）；
  · 删之前一定备份，且备份里是**改前**内容；
  · 找不到 / 没这一行 → **如实报错**，不假装成功；
  · `load_order` 未设置（注释掉的默认示例）与「设置为空列表」要区分开。
"""
import io
import os
import shutil
import sys
import tempfile
import atexit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

PASS, FAIL = [], []


def check(cond, msg, extra=""):
    (PASS if cond else FAIL).append(msg)
    print(("PASS " if cond else "FAIL ") + msg + (("  -> " + str(extra)) if extra else ""))


def make_env():
    """造一个最小可用的作用域。

    ⚠️ PluginManager 的构造参数是**作用域根**（d2rloader/ 那一层），
       `config_dir` 由它派生成 `<root>/config` —— 传 config_dir 会 TypeError。
    """
    tmp = tempfile.mkdtemp(prefix="cv_dangle_")
    atexit.register(shutil.rmtree, tmp, True)
    root = os.path.join(tmp, "d2rloader")
    cfg = os.path.join(root, "config")
    os.makedirs(cfg)
    d2r = os.path.join(cfg, "d2rloader.toml")
    with io.open(d2r, "w", encoding="utf-8") as f:
        f.write('# 注释行不能被当成设置\n'
                '[d2rloader]\n'
                'launcher = "d2rloader.exe"\n'
                '\n'
                '[d2rloader.plugins]\n'
                'load_order = ["GoodMod", "GoneMod", "GoodMod2"]\n')
    binds = os.path.join(cfg, "input-bindings.toml")
    with io.open(binds, "w", encoding="utf-8") as f:
        f.write('# 按键绑定\n'
                '[bindings]\n'
                '"good-plugin/act" = "Ctrl+1"\n'
                '"gone-plugin/act" = "Ctrl+2"\n'
                '"good-plugin/act2" = "Ctrl+3"\n')
    return tmp, root, cfg, d2r, binds


def build(root):
    from configview.plugin_manager import PluginManager
    return PluginManager(root)


def main():
    tmp, root, cfg, d2r, binds = make_env()
    pm = build(root)
    bak = os.path.join(tmp, "backups")

    # ---------- 前置：读得到失效引用 ----------
    vals, path, err = pm.read_load_order()
    check(vals == ["GoodMod", "GoneMod", "GoodMod2"],
          "前置：read_load_order 读出 3 项", vals)
    bd = pm.read_bindings()
    check("gone-plugin/act" in bd["bindings"],
          "前置：读出 gone-plugin/act 这条 binding")
    check("good-plugin/act" in bd["bindings"],
          "前置：保留 id 被正确过滤，good-plugin 仍在")

    # ---------- ① 移除 load_order 里的一条 ----------
    r = pm.remove_dangling("order", "GoneMod", backup_dir=bak)
    check(r.get("ok"), "移除 load_order 里的一项成功", r.get("error"))
    check(os.path.isfile(d2r), "load_order 所在文件仍在（不是删文件）")
    now = io.open(d2r, encoding="utf-8").read()
    check("GoneMod" not in now, "目标项已从 load_order 移除")
    check('"GoodMod"' in now and '"GoodMod2"' in now,
          "★ 邻居项都还在（没有误伤相似名）")
    vals2, _, _ = pm.read_load_order()
    check(vals2 == ["GoodMod", "GoodMod2"],
          "★ 重新读回只剩 2 项、顺序不变", vals2)
    check(r.get("backed_up") and os.path.isfile(r["backed_up"]),
          "★ 备份文件真实存在", r.get("backed_up"))
    if r.get("backed_up"):
        btxt = io.open(r["backed_up"], encoding="utf-8").read()
        check("GoneMod" in btxt,
              "★ 备份里存的是**改前**内容（删错了还能还原）")

    # ---------- ② 移除 bindings 的一条 ----------
    r2 = pm.remove_dangling("binding", "gone-plugin/act", backup_dir=bak)
    check(r2.get("ok"), "移除 binding 成功", r2.get("error"))
    btxt2 = io.open(binds, encoding="utf-8").read()
    check("gone-plugin/act" not in btxt2, "目标 binding 已移除")
    check('"good-plugin/act"' in btxt2 and '"good-plugin/act2"' in btxt2,
          "★ 同前缀的其他 binding 未被误伤")
    bd2 = pm.read_bindings()
    check("gone-plugin/act" not in bd2["bindings"]
          and "good-plugin/act2" in bd2["bindings"],
          "★ 重新读回确认", sorted(bd2["bindings"]))
    check(r2.get("backed_up") and os.path.isfile(r2["backed_up"]),
          "★ binding 也备份了")

    # ---------- ③ 找不到时必须**如实报错**（不能静默成功）----------
    r3 = pm.remove_dangling("order", "GoneMod", backup_dir=bak)
    check(not r3.get("ok"), "重复移除同一条 → 报失败而非假成功", r3.get("error"))
    r4 = pm.remove_dangling("binding", "no-such/act", backup_dir=bak)
    check(not r4.get("ok"), "移除不存在的 binding → 报失败", r4.get("error"))
    r5 = pm.remove_dangling("weird", "x", backup_dir=bak)
    check(not r5.get("ok"), "未知类型 → 报失败", r5.get("error"))

    # ---------- ④ 未设置 vs 设为空列表，要区分 ----------
    tmp2 = tempfile.mkdtemp(prefix="cv_dangle2_")
    atexit.register(shutil.rmtree, tmp2, True)
    root2 = os.path.join(tmp2, "d2rloader")
    cfg2 = os.path.join(root2, "config")
    os.makedirs(cfg2)
    with io.open(os.path.join(cfg2, "d2rloader.toml"), "w",
                 encoding="utf-8") as f:
        # load_order 被**注释掉** = 未启用（不是空列表）
        f.write('[d2rloader]\n'
                '[d2rloader.plugins]\n'
                '# load_order = ["A", "B"]\n')
    pm2 = build(root2)
    v2, _, _ = pm2.read_load_order()
    check(v2 is None, "注释掉的 load_order 读作「未设置」（values is None）", v2)
    r6 = pm2.remove_dangling("order", "A", backup_dir=bak)
    check(not r6.get("ok") and "无需处理" in (r6.get("error") or ""),
          "★ 未设置时说「无需处理」，不会去乱改文件", r6.get("error"))

    # ---------- ⑤ 注释行不能被误改 ----------
    txt_before = io.open(os.path.join(cfg2, "d2rloader.toml"),
                         encoding="utf-8").read()
    check("# load_order" in txt_before,
          "★ 注释掉的示例行在「未设置」情况下原样保留")

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
