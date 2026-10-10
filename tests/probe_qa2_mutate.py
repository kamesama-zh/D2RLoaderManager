# -*- coding: utf-8 -*-
"""QA2 变异测试注入器：把 editor.js 的三态逻辑改坏，验证探针能变红。

只在本轮 QA 变异测试期间使用，跑完由 qa2 手工还原（并用 sha1 对账）。
"""
import io
import sys

P = 'web/static/js/editor.js'

# 变异 A：失败时也进 _secTried（就是"配好引擎也不补翻"那个缺陷）
# 手法：在 catch 里加一行 _secTried.add(tabId)。锚点用 catch 后的第一行删除动作。
A_OLD = "this._secFlying.delete(tabId);\n      // 失败不阻断：段名继续显示原文"
A_NEW = "this._secTried.add(tabId); this._secFlying.delete(tabId);\n      // 失败不阻断：段名继续显示原文"

# 变异 D：把「失败不进 _tried」的判定写反 —— ok:false 也算成功
D_OLD = "      if (r && r.ok !== false) {\n        this._secTried.add(tabId);             // ★ 只有成功才进「试过」\n      }"
D_NEW = "      if (r) {\n        this._secTried.add(tabId);\n      }"


def patch(old, new, tag):
    s = io.open(P, encoding='utf-8').read()
    if old not in s:
        print('!! %s 锚点未匹配，变异未注入' % tag)
        return False
    io.open(P, 'w', encoding='utf-8').write(s.replace(old, new, 1))
    print('   %s 已注入' % tag)
    return True


if __name__ == '__main__':
    which = sys.argv[1]
    ok = {'A': lambda: patch(A_OLD, A_NEW, '变异A：失败也进 _secTried'),
          'D': lambda: patch(D_OLD, D_NEW, '变异D：ok:false 也算成功')}[which]()
    sys.exit(0 if ok else 1)