// ============================================================================
// 自建 tooltip（问题 2，2026-10-11）
// ============================================================================
//
// 为什么不用原生 `title`：
//   原生提示由浏览器绘制，我们控制不了 ——
//     ① 它出现在指针的固定方位，正好压住指针底下的按钮；
//     ② 贴近视口边缘时被**裁掉**（左栏挤窄时最明显）。
//   这两点在窄窗口下都是用户实际遇到的（见截图）。
//
// 行为：
//   · 事件用**委托**挂在 document 上 —— 侧栏列表是反复 innerHTML 重建的，
//     逐个元素绑定会在重建后全部失效。
//   · 内容取 `data-tip`（没有则退回 `title`，所以老代码不改动也能用）。
//   · 显示延迟 350ms：鼠标扫过一排按钮时不会闪出一串提示。
//   · 位置自己算：默认放在指针**右下方**；右边/下边放不下就翻面；
//     最后仍越界则**贴边钳制** —— 保证任何情况下完整可见、不被裁剪。
//   · 按 Esc 立即隐藏；窗口尺寸变化时也隐藏（位置已失效）。

const TIP = (() => {
  const DELAY = 350;
  const GAP = 10;          // 指针与浮层的间距
  let box = null;
  let timer = 0;

  function ensure() {
    if (box) return box;
    box = document.createElement("div");
    box.className = "tip";
    // aria-hidden：读屏用户走各自的 title/aria-label，不该读两遍
    box.setAttribute("aria-hidden", "true");
    document.body.appendChild(box);
    return box;
  }

  function hide() {
    clearTimeout(timer);
    timer = 0;
    if (box) box.classList.remove("show");
  }

  /** 当前要提示的元素（最近的带 data-tip 或 title 的祖先）。 */
  function targetOf(el) {
    let n = el;
    while (n && n !== document.body) {
      if (n.getAttribute) {
        const t = n.getAttribute("data-tip") || n.getAttribute("title");
        if (t) return { node: n, text: (n.getAttribute("data-tip") || t).trim() };
      }
      n = n.parentElement;
    }
    return null;
  }

  /**
   * 把浮层摆到 (x, y) 附近，且**保证完整可见**。
   * 先试右下 → 放不下试左上 → 仍放不下就贴边钳制。
   */
  function place(x, y) {
    const b = ensure();
    b.classList.add("show");
    // 先量尺寸（必须先上屏、去掉 visibility 才能量到真实宽高）
    b.style.left = "0px";
    b.style.top = "0px";
    const r = b.getBoundingClientRect();
    const vw = window.innerWidth || document.documentElement.clientWidth;
    const vh = window.innerHeight || document.documentElement.clientHeight;
    const M = 6;                       // 离视口边缘至少留一点，别贴死
    let left = x + GAP;
    let top = y + GAP;
    // 右边放不下 → 翻到指针左侧
    if (left + r.width + M > vw) left = x - GAP - r.width;
    // 下边放不下 → 翻到指针上方
    if (top + r.height + M > vh) top = y - GAP - r.height;
    // 还是越界（指针就在角落、浮层又大）→ 贴边钳制，宁可挨着指针也不被裁
    left = Math.max(M, Math.min(left, vw - r.width - M));
    top = Math.max(M, Math.min(top, vh - r.height - M));
    b.style.left = Math.round(left) + "px";
    b.style.top = Math.round(top) + "px";
  }

  let lastX = 0, lastY = 0, cur = null;
  let px = 0, py = 0;

  document.addEventListener("mouseover", (ev) => {
    const t = targetOf(ev.target);
    if (!t) { hide(); cur = null; return; }
    cur = t;
    lastX = t.node;
    px = ev.clientX; py = ev.clientY;
    hide();
    timer = setTimeout(() => {
      // 显示前再核一次：延迟期间可能已经移开了
      if (!lastX || !lastX.isConnected) { hide(); return; }
      place(px, py);
    }, DELAY);
  });

  // 指针在元素内移动时也跟着挪 —— 否则浮层停在旧位置会显得「飘」
  document.addEventListener("mousemove", (ev) => {
    if (!box || !box.classList.contains("show")) return;
    px = ev.clientX; py = ev.clientY;
    place(px, py);
  }, { passive: true });

  document.addEventListener("mouseout", (ev) => {
    // 移到**子元素**上不算离开（事件会冒泡到父元素再回来）
    const t = targetOf(ev.relatedTarget);
    if (t && t.node === lastX) return;
    hide();
    cur = null;
    lastX = null;
  });

  // 点击时立刻收起来：提示不该盖住刚弹出的对话框
  document.addEventListener("mousedown", hide, true);
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") hide();
  });
  window.addEventListener("resize", hide);
  window.addEventListener("blur", hide);
  // 滚轮滚动时跟随滚动容器 —— 固定定位的浮层不会自己动
  document.addEventListener("scroll", hide, true);

  return { hide, place, isOn: () => !!(box && box.classList.contains("show")) };
})();

// 注意：必须**显式挂到 window**：顶层 `const TIP` 不会成为 window 的属性
//（只存在于脚本的词法作用域）。不挂的话页面里的 onclick 与 E2E 都拿不到它。
// 这不是给测试开后门 —— 前端调试、控制台手动收起提示都靠它。
window.TIP = TIP;
