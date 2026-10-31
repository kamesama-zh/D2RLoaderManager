// ===== 图标系统（Token 草案 M5，2026-10-10）=====
//
// 为什么不用 Emoji：Windows 会把它们渲染成**彩色**字体（macOS/Linux 还不一样），
// 既没法跟随主题色，也跟导航/主题那套 2px 线框 SVG 不是同一种语言。
// 这里统一成：**24 视框 + 2px 描边 + currentColor + 16px 盒**。
//
// 用法：把内联属性里的 emoji 换成 `icon("name")`，例如
//     <button class="btn-icon" title="删除">DEL_EMOJI</button>
//→<button class="btn-icon" title="删除">${icon("trash")}</button>
// （注释里刻意不写真emoji —— U+FE0F 会把注释也变成彩色字形，
//   而 `tests/test_icons.py` 会全站扫FE0F。）
//
// 注意：**高风险操作（删除 / 覆盖 / 挪库）旁边要留文字标签**，
//    别做成纯图标 —— 纯图标容易被误读，草案对此有明确共识。
const ICONS = {
  // —— 检索 ——
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  // —— 排序（模组页从 mod 列表的上下移）——
  up: '<path d="M12 19V5"/><path d="M5 12l7-7 7 7"/>',
  down: '<path d="M12 5v14"/><path d="M19 12l-7 7-7-7"/>',
  // —— 文件与读写 ——
  save: '<path d="M5 3h11l3 3v15H5z"/><path d="M8 3v6h7V3"/><rect x="8" y="13" width="8" height="5"/>',
  file: '<path d="M6 2h8l4 4v16H6z"/><path d="M14 2v4h4"/>',
  // 2026-10-25：模组页「在资源管理器里打开」用（原来只有 file/pencil/trash）
  folder: '<path d="M3 6h7l2 2h9v11H3z"/>',
  note: '<path d="M5 3h14v18H5z"/><path d="M9 8h6M9 12h6M9 16h4"/>',
  // —— 编辑 ——
  pencil: '<path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17z"/><path d="M14.5 6.5l3 3"/>',
  pencilSquare: '<path d="M4 4h9v16H4z"/><path d="M14 12l6-6 3 3-6 6-3.5.5z"/>',
  tag: '<path d="M3 12V4h8l9 9-8 8z"/><circle cx="7.5" cy="7.5" r="1.4"/>',
  // —— 迁入迁出 ——
  inbox: '<path d="M3 13h5l1.5 3h5L16 13h5"/><path d="M4.5 5h15L21 13v6H3v-6z"/>',
  box: '<path d="M3 7l9-4 9 4v10l-9 4-9-4z"/><path d="M3 7l9 4 9-4"/><path d="M12 11v10"/>',
  trash: '<path d="M4 7h16"/><path d="M9 7V4h6v3"/><path d="M6 7l1 13h10l1-13"/>',
  // —— 其他 ——
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18"/><path d="M12 3a15 15 0 0 1 0 18 15 15 0 0 1 0-18"/>',
  close: '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
};

/**
 * 取一个图标（内联 SVG 字符串）。
 * @param {string} name ICONS 里的键
 * @param {string} [cls] 额外 class，便于局部覆盖尺寸
 */
function icon(name, cls) {
  const d = ICONS[name];
  if (!d) return "";
  return `<svg class="ico${cls ? " " + cls : ""}" viewBox="0 0 24 24" `
    + `fill="none" stroke="currentColor" stroke-width="2" `
    + `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">`
    + d + `</svg>`;
}
window.icon = icon;