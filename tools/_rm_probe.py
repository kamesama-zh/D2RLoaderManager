# -*- coding: utf-8 -*-
"""移除临时探针 + 补「滚动保持」的回归断言。"""
import io

P = "web/static/_e2e.html"
s = io.open(P, encoding="utf-8").read()
i = s.find("    // ---- 临时探针：定位「点文件后跳顶」到底是哪个容器 ----")
j = s.find("    // ---- H7：亮/暗主题切换 + 重载保持", i)
assert 0 < i < j, "探针段落定位失败"
s = s[:i] + '''    // ---- 回归守卫：选文件后配置列表**不能跳回顶部**（需求 4 后续第 2 项）----
    //   历史修复（H4）是「重建前记住 scrollTop、之后写回」，但同步写在
    //   `innerHTML` 之后 —— 布局还没重算时赋一个超出范围的值会被浏览器
    //   **静默钳到 0**。现在改成「立即 + 下一帧」各还原一次。
    try {
      w.switchPage("editor");
      await sleep(1600);
      const _fl2 = d.getElementById("editor-file-list");
      const _rws2 = d.querySelectorAll("#editor-file-list .file-row");
      push("r2_file_list_exists", !!_fl2 && _rws2.length > 1);
      if (_fl2 && _rws2.length > 1) {
        _fl2.scrollTop = 100;
        await sleep(200);
        _rws2[_rws2.length - 1].click();
        await sleep(1500);
        const _fl3 = d.getElementById("editor-file-list");
        push("r2_scroll_kept", !!_fl3 && _fl3.scrollTop > 0,
              "scrollTop=" + (_fl3 ? _fl3.scrollTop : "N/A"));
        // 顺带确认新文件真的打开了（点得动，不只是没跳）
        push("r2_file_opened", !!w.App.currentTab);
      }
    } catch (e) {
      push("r2_EXCEPTION",
        e && e.message ? String(e.message).slice(0, 200) : String(e));
    }

''' + s[j:]
assert "probe_" not in s, "探针没清干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("探针已移除，滚动回归断言已加")

P = "tests/e2e_ui.py"
s = io.open(P, encoding="utf-8").read()
a = '    "c4b_shares_plugin_source": "true",'
b = ('    "c4b_shares_plugin_source": "true",\n'
     '    # ---- 选文件后配置列表不许跳回顶部（历史修复 H4 已加固）----\n'
     '    "r2_file_list_exists": "true",\n'
     '    "r2_scroll_kept": "true",\n'
     '    "r2_file_opened": "true",')
assert a in s
io.open(P, "w", encoding="utf-8", newline="").write(s.replace(a, b, 1))
print("MUST 已加")
