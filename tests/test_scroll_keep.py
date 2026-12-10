# -*- coding: utf-8 -*-
"""滚动位置守卫（2026-11-01 用户反馈：改一格页号，列表跳回顶部）。

根因不是 `.pd-content`（那里本来就有保护），而是**长表格自己的滚动区**
（`.pd-tablescroll.tall`）。整块重渲染把这张表连同它的 scrollTop 一起换掉了，
新节点 scrollTop = 0 —— 玩家改一行页号，表就回到第一条。

这个测试钉四件事：
  1. 长表滚动区带 `data-table` 锚点，`innerScroll/restoreInnerScroll` 按表名存取
  2. `renderConfigView` 在**换 DOM 之前**抓内部滚动，换完在 rAF 里还回去
  3. `loadConfig`（骨架屏会先毁掉旧 DOM）提前抓一份，交给 renderConfigView
  4. 整页重建的入口（loadHome/loadMods/loadPlugins/loadFav/loadSync）统一用
     keepScroll 包一层；而 goPage 反过来把内容区与长表都归零

行为验证（真点击）在 tools/_verify_scroll_keep.py。
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:200]) if extra else ""))


def main():
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()
    dev = io.open(os.path.join(ROOT, "web", "static", "js", "plugins.js"),
                  encoding="utf-8").read()

    print("=== 1. 长表滚动区可被定位 ===")
    check("长表容器带 data-table 锚点",
          "'\" data-table=\"' + esc(o.key) + '\">' +" in js, "")
    check("有按表名存取滚动位置的函数",
          "innerScroll: function" in js and "restoreInnerScroll: function" in js, "")

    print("\n=== 2. renderConfigView：换 DOM 前抓、换完还 ===")
    i = js.index("    renderConfigView: async function")
    j = js.index("    saveBarHtml: function")
    body = js[i:j]
    k_cap = body.index("keepInner")
    k_dom = body.index("host.innerHTML = html")
    k_res = body.index("restoreInnerScroll(keepInner)")
    check("抓取（keepInner）在换 DOM 之前", k_cap < k_dom, "%d vs %d" % (k_cap, k_dom))
    check("还原在换 DOM 之后", k_res > k_dom, "")
    check("换配置（same=false）不带上一份的内部滚动",
          "same ? (this._keepInner || this.innerScroll()) : {}" in body, "")
    check("还原放在 requestAnimationFrame 里（等布局算完）",
          "requestAnimationFrame(function () {\n          if (cbox && keepScroll)" in body, "")

    print("\n=== 3. loadConfig 提前抓（骨架屏会毁掉旧节点）===")
    i2 = js.index("    loadConfig: async function")
    j2 = js.index("    renderConfigView: async function")
    lc = js[i2:j2]
    k_cap2 = lc.index("this._keepInner = this.innerScroll();")
    k_skel = lc.index("host.innerHTML = '<div class=\"pd-skel\">")
    check("loadConfig 的抓取在骨架屏之前", k_cap2 < k_skel, "%d vs %d" % (k_cap2, k_skel))

    print("\n=== 4. 整页重建统一包 keepScroll；切页反向归零 ===")
    # ★ 2026-12-10：新增「过滤器」页后名单多了 loadFilters —— 断言跟着改，
    #   但**意图不变**：这几个整页重建入口必须都被 keepScroll 包住。
    #   这里逐个查名字（不写死整段字面量），免得以后再加页又红一次。
    _kw = js[js.index('["loadHome"'):js.index(".forEach", js.index('["loadHome"'))]
    check("keepScroll 包住了 loadHome/loadMods/loadPlugins/loadFav/loadSync/loadFilters",
          all(('"%s"' % n) in _kw
              for n in ("loadHome", "loadMods", "loadPlugins", "loadFav",
                        "loadSync", "loadFilters")), _kw[:120])
    check("keepScroll 等一帧再设（否则被夹回 0）",
          "requestAnimationFrame(function () { res(); });" in js, "")
    gs = js[js.index("    goPage: function"):js.index("    bindNav: function")]
    check("goPage 把内容区滚回顶部", "_box.scrollTop = 0" in gs, "")
    check("goPage 也把长表归零（两处规则一致）",
          "querySelectorAll(\"#pd-cfg-view .pd-tablescroll\")" in gs and
          "el.scrollTop = 0" in gs, "")

    print("\n=== 5. 开发者页插件列表（同类问题）===")
    check("renderList 渲染前记位置、渲染后放回",
          "const keepTop = list.scrollTop;" in dev and
          "list.scrollTop = keepTop;" in dev, "")
    # 空列表那段的模板字符串里有反引号，正则不好写 —— 取该位置往后一小段判断
    _k = dev.index("没有匹配的插件")
    _tail = dev[_k:_k + 240]
    check("空列表时归零（没有可滚内容）", "list.scrollTop = 0;" in _tail, _tail[:80])

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
