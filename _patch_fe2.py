# -*- coding: utf-8 -*-
"""补三样：色板常量化、底部常驻保存条、点击别处关闭色盘。"""
import io

p = "web/static/js/player.js"
s = io.open(p, encoding="utf-8").read()

# ---------------------------------------------------------------- 1) 色板
PALETTE = '''
// 预制色板（玩家不该记 RGBA）。顺序：中性 → 暖 → 红蓝 → 绿紫 → 暗色。
// 与声明里的 colors.* 一起决定「点一下就是能看见的颜色」。
var PD_PALETTE = [
  { n: "米白", h: "#EBEBE0" }, { n: "纯白", h: "#FFFFFF" }, { n: "暖白", h: "#FFF6E8" },
  { n: "浅灰", h: "#C8C8BE" }, { n: "淡金", h: "#F2E2A8" }, { n: "青白", h: "#DFFBFF" },
  { n: "暴击金", h: "#FFD645" }, { n: "琥珀", h: "#FFA733" }, { n: "电光黄", h: "#FFF259" },
  { n: "火焰橙", h: "#FF731E" }, { n: "深橙", h: "#E85A00" }, { n: "熔岩红", h: "#C22A12" },
  { n: "血红", h: "#E63535" }, { n: "深红", h: "#A81E1E" }, { n: "冰霜蓝", h: "#73C7FF" },
  { n: "电蓝", h: "#8FD8FF" }, { n: "浅蓝", h: "#BEE3FF" }, { n: "薄荷", h: "#A8F0E0" },
  { n: "毒素绿", h: "#59E64C" }, { n: "翠绿", h: "#2FD98C" }, { n: "酸黄绿", h: "#B6E635" },
  { n: "魔法紫", h: "#B873FF" }, { n: "粉紫", h: "#E08CE8" }, { n: "深紫", h: "#8A5BD6" },
  { n: "纯黑", h: "#0A0A08" }, { n: "深褐", h: "#291C08" }, { n: "暗褐", h: "#291C05" },
  { n: "深灰", h: "#404040" }, { n: "藏青", h: "#10192B" }, { n: "暗紫", h: "#1E1030" }
];

'''
anchor = "  var PD = {"
assert anchor in s, "PD 对象锚点"
s = s.replace(anchor, PALETTE + anchor, 1)

# ---------------------------------------------------------------- 2) 保存条
# 在配置详情页渲染完成后追加常驻条
old = '''      host.innerHTML = html;
    },
    /** 未声明配置：机翻兼容显示（需求确认 Q3）。'''
new = '''      host.innerHTML = html + this.saveBarHtml(view);
      this.bindSaveBar();
    },

    /** 底部常驻保存条：一直贴在内容区底部，不随内容滚走（用户 2026-11-01 要求）。
     *  自动保存是默认行为，这条负责「让你看得见已经保存到哪儿了」+ 一个手动落盘口。 */
    saveBarHtml: function (view) {
      var n = 0;
      (view.groups || []).forEach(function (g) {
        (g.options || []).forEach(function (o) {
          if (o.present && !o.readonly) n++;
        });
      });
      return '<div class="pd-savebar" id="pd-savebar">' +
        '<span class="txt" id="pd-savebar-txt">' + n + ' 项可改 · 改完立即保存</span>' +
        '<span class="sp"></span>' +
        '<button class="pd-btn sm ghost" onclick="PD.resetConfig()">恢复默认</button>' +
        '<button class="pd-btn primary" onclick="PD.flushSave()">保存</button>' +
        '</div>';
    },
    bindSaveBar: function () {
      var bar = document.getElementById("pd-savebar");
      if (!bar) return;
      // 内容区滚到底时不要被条遮住最后一行
      var c = document.getElementById("pd-content") || document.querySelector(".pd-content");
      if (c) c.classList.add("has-savebar");
    },
    /** 「保存」：把当前打开的这个配置立刻落盘（自动保存之外的显式兜底）。 */
    flushSave: async function () {
      if (!this.guardWrite()) return;
      var p = this._saveTarget;
      if (!p) { this.toast("没有打开中的配置", "warn"); return; }
      this.setSave("busy", "保存中…", "正在写入 " + p);
      try {
        var t = await this.ensureTab(p);
        await Api.post("/api/tab/" + t.id + "/save", {allow_while_running: false});
        this.setSave("saved", "已保存 " + new Date().toTimeString().slice(0, 8), "");
        this.toast("已保存", "ok");
      } catch (e) {
        this.setSave("err", "保存失败", errText(e));
        this.toast("保存失败：" + errText(e), "err");
      }
    },
    resetConfig: function () {
      this.toast("恢复默认请到开发者模式的文件编辑器里操作（避免误清全部设置）", "warn");
    },

    /** 未声明配置：机翻兼容显示（需求确认 Q3）。'''
assert old in s, "renderConfigView 结尾锚点"
s = s.replace(old, new, 1)

# ---------------------------------------------------------------- 3) 关闭色盘
old = '''document.addEventListener('click', function () { _closeColorPop(); });'''
if old not in s:
    # 在脚本末尾统一挂：点别处 / Esc / 滚动都收
    tail = '''
// 色盘：点别处、按 Esc、内容区滚动都收起（否则浮层会和按钮脱节）
document.addEventListener("click", function () { if (window.PD) PD.closeColor(); });
document.addEventListener("keydown", function (e) {
  if (e.key === "Escape" && window.PD) PD.closeColor();
});
document.addEventListener("scroll", function () {
  if (window.PD) PD.closeColor();
}, true);
'''
    assert s.rstrip().endswith("</script>") or True
    idx = s.rfind("</script>")
    assert idx > 0
    s = s[:idx] + tail + s[idx:]

io.open(p, "w", encoding="utf-8").write(s)
print("色板 + 保存条 + 关闭逻辑 已加")
