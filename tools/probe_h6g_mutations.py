# -*- coding: utf-8 -*-
"""H6g 破坏自验证（变异测试）：把**判断那一行**改坏，测试必须转红。

只改注释不算变异（断言本来就只看代码，不看注释）—— 那种"变异"证明不了
任何事。这里每一条都改**参与判断的代码本身**，跑完必须还原。

用法：python tools/probe_h6g_mutations.py
"""
import io
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TEST = os.path.join(ROOT, "tests", "test_h6g_translate.py")
PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
if not os.path.isfile(PY):
    PY = sys.executable

# (标签, 相对路径, 原文, 改后, 期望)
#⚠️ 期望 "red" = 测试必须失败。写 "green" 的一律视为**验��力不足**。
MUTATIONS = [
    # ---- 后端：写回缓存（最容易漏的一步）----
    ("① 端点不再写回缓存（翻完就丢，下次没了）",
     "web/api.py",
     "        if translator.cached(engine, target, text) is None:\n"
     "            translator.put_cache(engine, target, text, res)",
     "        if False:\n"
     "            translator.put_cache(engine, target, text, res)",
     "red"),

    # ---- 后端：去重被去掉（同名文件重复翻，白等引擎）----
    ("① 去重失效（同名重复送进引擎）",
     "web/api.py",
     "        if not s or s in seen:",
     "        if not s:",
     "red"),

    # ---- 后端：非字符串被强转（造出"名字叫123"的脏缓存键）----
    ("① 非字符串不再丢弃（str() 强转造脏数据）",
     "web/api.py",
     "        if not isinstance(item, str):\n"
     "            dropped += 1\n"
     "            continue",
     "        if False:\n"
     "            dropped += 1\n"
     "            continue",
     "red"),

    # ---- 后端：上限不再拦（一次翻 10000 个，静默截断没了）----
    ("① 上限检查失效（静默接受超大清单）",
     "web/api.py",
     "    if len(names) > MAX_TRANSLATE_NAMES:",
     "    if False:",
     "red"),

    # ---- 后端：失败时谎报 translated（把没翻的说成翻了）----
    ("① 引擎失败时谎报 translated 数量",
     "web/api.py",
     "        translated = sum(1 for n in pending if n in cached)",
     "        translated = len(pending)",
     "red"),

    # ---- 前端：不 await 段名翻译（改成阻塞首屏）----
    ("② 段名翻译改成 await（阻塞首屏渲染）",
     "web/static/js/editor.js",
     "    this.translateSectionsOnDemand(tabData.tab_id);",
     "    await this.translateSectionsOnDemand(tabData.tab_id);",
     "red"),

    # ---- 前端：去掉「已试过」标记（反复切换反复翻）----
    ("② 去掉「已尝试过」标记（同一文件反复触发）",
     "web/static/js/editor.js",
     "    if (this._secTried.has(tabId)) return;",
     "    if (false) return;",
     "red"),

    # ---- 前端三态：标记打在await **之后**（这才是真缺陷：
    #      请求在飞的时候没标记，切走再切回来会重复触发；
    #      失败时下一���次打开又重试，变成空转）----
    # ⚠️ 曾试过把 `add` 与 `if (!pending.length) return;` 对调 ——
    #   那个**不是缺陷**：pending 为空时两条路径都是零请求，等价。
    #   变异必须挑真的行为差异，否则"转红"证明不了任何事。
    ("② 「在飞」标记打在 await 之后（切回会重复触发）",
     "web/static/js/editor.js",
     "    this._secFlying.add(tabId);\n    const isCurrent",
     "    const isCurrent",
     "red"),

    # ---- 前端三态：成功也进了 _tried 之前就add（= 失败也记「试过」，
    #      引擎配好后永不补翻 —— team-lead 明确要求成功才进）----
    ("② 失败也记「已试过」（引擎配好后永不补翻）",
     "web/static/js/editor.js",
     "      if (r && r.ok !== false) {\n        this._secTried.add(tabId);",
     "      if (true) {\n        this._secTried.add(tabId);",
     "red"),

    # ---- 前端三态：失败时忘了从 _flying 撤走（key 永远卡在「在飞」）----
    ("② 失败时忘了从 _secFlying 撤走（重试永远发不出去）",
     "web/static/js/editor.js",
     "      this._secFlying.delete(tabId);\n      // 失败不阻断：段名继续显示原文，不弹错误框",
     "      // 变异：忘了 delete\n      // 失败不阻断：段名继续显示原文，不弹错误框",
     "red"),

    # ---- 前端三态：成功路径忘了从 _flying 撤走 ----
    ("② 成功路径忘了从 _secFlying 撤走",
     "web/static/js/editor.js",
     "      this._secFlying.delete(tabId);\n      if (!r || r.ok === false) return;",
     "      if (!r || r.ok === false) return;",
     "red"),

    # ---- 前端三态：去掉「在飞」防重（切走再切回来会发两次）----
    ("② 去掉「在飞」防重（同一文件可同时发两个请求）",
     "web/static/js/editor.js",
     "    if (this._secFlying.has(tabId)) return;     // ③ 正在翻 → 别重复发",
     "    // 变异：去掉了在飞检查",
     "red"),

    # ---- 前端三态：等的过程中切走也照样写译文（写错文件）----
    ("② 等的过程中已切文件也照样写译文（写错文件）",
     "web/static/js/editor.js",
     "      if (!isCurrent()) return;                // 已切走 → 别把译文写错文件",
     "      // 变异：不检查是否还是同一个文件",
     "red"),

    # ---- 前端：不再跳过已有译文的段名（白等引擎）----
    ("② 不再跳过已缓存的段名",
     "web/static/js/editor.js",
     '      if (String(g.section_tr || "").trim()) continue;   // ② 已有 → 跳过',
     "      // 变异：去掉了跳过",
     "red"),

    # ---- 前端：失败时弹错误框（不再是「失败不阻断」）----
    ("② 段名翻译失败时弹提示（不再是失败不阻断）",
     "web/static/js/editor.js",
     "      this._secFlying.delete(tabId);\n"
     "      // 失败不阻断：段名继续显示原文，不弹错误框（用户没点按钮，",
     "      this._secFlying.delete(tabId);\n"
     "      toast('翻译引擎未配置或不可达', 'error');\n"
     "      // 失败不阻断：段名继续显示原文，不弹错误框（用户没点按钮，",
     "red"),

    # ---- 前端：按钮不再 disabled（用户能重复点）----
    ("① 按钮点击后不再 disabled",
     "web/static/js/editor.js",
     '  if (btn) { btn.disabled = true; btn.textContent = "翻译中…"; }',
     '  if (btn) { btn.textContent = "翻译中…"; }',
     "red"),

    # ---- 前端：按钮文案用完不复原（永远显示「翻译中…」）----
    ("① 按钮文案用完不复原",
     "web/static/js/editor.js",
     '      if (btn) { btn.disabled = false; btn.textContent = "🌐 翻译文件名"; }',
     "      if (btn) { btn.disabled = false; }",
     "red"),

    # ---- 前端：翻译输入不再去扩展名（命中不了同一批缓存）----
    ("① 翻译输入不去扩展名（与 name_tr 口径不一致）",
     "web/static/js/editor.js",
     "      const stem = this.nameStem(f.name);",
     "      const stem = String(f.name || \"\");",
     "red"),

    # ---- 前端：不再跳过已有译文的文件（白等引擎）----
    ("① 不再跳过已有译文的文件",
     "web/static/js/editor.js",
     '      if (String(f.name_tr || "").trim()) continue;   // 已有 → 不用翻',
     "      // 变异：去掉了跳过",
     "red"),

    # ---- 前端：不过滤（忽略搜索框，把全部文件都翻了）----
    ("① 忽略搜索框过滤（把整个范围都翻了）",
     "web/static/js/editor.js",
     "    for (const f of this.filterFiles(this.fileFilter)) {",
     "    for (const f of (this._tree || [])) {",
     "red"),

    # ---- 前端：翻完不重读清单（就地改内存，口径会与后端漂移）----
    ("① 翻完不重读清单（就地改内存）",
     "web/static/js/editor.js",
     "      await this.loadTree(true);\n      toast(\"已翻译 \"",
     "      toast(\"已翻译 \"",
     "red"),

    # ---- 前端：失败措辞换掉（与库页不一致）----
    ("① 失败措辞不再沿用库页说法",
     "web/static/js/editor.js",
     '        toast("翻译引擎未配置或不可达", "error");\n        return;',
     '        toast("翻译出错了", "error");\n        return;',
     "red"),

    # ---- CSS：按钮被压扁/换行 ----
    ("CSS：按钮允许换行（会被压扁）",
     "web/static/css/style.css",
     ".editor-side .file-search-row .btn { flex: 0 0 auto; white-space: nowrap; }",
     ".editor-side .file-search-row .btn { }",
     "red"),

    # ---- CSS：行内margin 没去掉（搜索框与按钮错位）----
    ("CSS：行内 .file-search 没去掉自己的 margin",
     "web/static/css/style.css",
     ".editor-side .file-search-row .file-search { flex: 1; margin: 0; }",
     ".editor-side .file-search-row .file-search { flex: 1; }",
     "red"),

    # ---- API 客户端：端点写错 ----
    ("API 客户端打到别的端点",
     "web/static/js/app.js",
     'return this.post("/api/files/translate-names", {names: names || []});',
     'return this.post("/api/files/names-translate", {names: names || []});',
     "red"),
]


def run_tests():
    p = subprocess.run([PY, TEST], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=ROOT)
    out = (p.stdout or "") + (p.stderr or "")
    tail = [ln for ln in out.splitlines() if ln.startswith("共 ")]
    return p.returncode, (tail[-1] if tail else out[-200:])


def main():
    base_rc, base_tail = run_tests()
    print("【基线】rc=%s  %s" % (base_rc, base_tail))
    if base_rc != 0:
        print("基线就不绿，先修测试再谈变异。")
        return 1
    print()
    results = []
    for label, rel, old, new, expect in MUTATIONS:
        path = os.path.join(ROOT, rel.replace("/", os.sep))
        src = io.open(path, encoding="utf-8").read()
        if old not in src:
            results.append((label, "SKIP", "原文没找到（代码已变？）"))
            print("  SKIP  %s —— 原文没找到" % label)
            continue
        bak = tempfile.mktemp(suffix=".bak")
        shutil.copy2(path, bak)
        try:
            io.open(path, "w", encoding="utf-8", newline="").write(
                src.replace(old, new, 1))
            rc, tail = run_tests()
            got = "red" if rc != 0 else "green"
            ok = (got == expect)
            results.append((label, got, tail))
            print("  %s %s -> %s  %s" % ("PASS" if ok else "**验入力不足**",
                                         label, got, tail))
        finally:
            shutil.copy2(bak, path)
            os.remove(bak)

    #还原后复跑
    rc, tail = run_tests()
    print("\n【还原后】rc=%s  %s" % (rc, tail))
    bad = [r for r in results if r[1] != "red"]
    print("【变异结果】%d 条，应全部转红；实际转红 %d 条，异常 %d 条"
          % (len(MUTATIONS), sum(1 for r in results if r[1] == "red"), len(bad)))
    for label, got, tail in bad:
        print("   %s -> %s  %s" % (label, got, tail))
    return 1 if (bad or rc != 0) else 0


if __name__ == "__main__":
    sys.exit(main())