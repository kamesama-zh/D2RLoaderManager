/* =====================================================================
   全局右键菜单（2026-11-01，改进项 4）
   ---------------------------------------------------------------------
   目标：任何带 `data-ctx-path` 的元素，右键就出「打开文件位置 / 打开所在文件夹 /
   复制路径」——**玩家模式和开发者模式共用这一份**，不在每个页面各写一遍。

   用法（约定）：
     <div data-ctx-path="D:\…\文件.dll">                       文件
     <div data-ctx-path="D:\…\目录" data-ctx-kind="dir">        目录
   可选：`data-ctx-name` 给菜单标题用（不填就用路径末段）。

   设计约束：
   - **不抢输入框的右键**：只有命中 `[data-ctx-path]` 才 preventDefault，
     其余一律走浏览器默认菜单（复制/粘贴还在）。
   - 颜色走两套 token 的回退链：`var(--bg-card, var(--card, …))` ——
     开发者模式是 style.css 的 --bg-card/--text-primary/--border，
     玩家模式是 player.css 的 --card/--text/--line，一份样式两边都吃。
   - 不引入任何依赖，样式在运行时注入一次，避免动两个 CSS 文件。
   ===================================================================== */
(function () {
  "use strict";

  var MENU_ID = "ctxmenu";
  var STYLE_ID = "ctxmenu-style";

  function injectStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var css = ""
      + "#" + MENU_ID + "{position:fixed;z-index:9999;min-width:168px;padding:5px;"
      + "border-radius:var(--radius,8px);border:1px solid var(--border,var(--line,#45475a));"
      + "background:var(--bg-card,var(--card,#1e1e2e));"
      + "color:var(--text-primary,var(--text,#cdd6f4));"
      + "box-shadow:0 8px 28px rgba(0,0,0,.38);font-size:13px;display:none;}"
      + "#" + MENU_ID + ".open{display:block;}"
      + "#" + MENU_ID + " .cm-title{padding:5px 10px 7px;font-size:11.5px;"
      + "color:var(--text-muted,var(--text2,#8b949e));"
      + "border-bottom:1px solid var(--border,var(--line,#45475a));margin-bottom:4px;"
      + "overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:340px;}"
      + "#" + MENU_ID + " .cm-item{display:flex;align-items:center;gap:9px;width:100%;"
      + "padding:8px 10px;border:none;background:none;border-radius:6px;cursor:pointer;"
      + "color:inherit;font:inherit;text-align:left;}"
      + "#" + MENU_ID + " .cm-item:hover{background:var(--bg-card-hover,var(--bg2,rgba(255,255,255,.08)));}"
      + "#" + MENU_ID + " .cm-item.danger{color:var(--red,var(--danger,#f38ba8));}"
      + "#" + MENU_ID + " .cm-item:disabled{opacity:.45;cursor:not-allowed;}"
      + "#" + MENU_ID + " .cm-item svg{flex:none;opacity:.85;}";
    var s = document.createElement("style");
    s.id = STYLE_ID;
    s.textContent = css;
    document.head.appendChild(s);
  }

  var ICON = {
    file: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
    folder: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
    copy: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h8"/></svg>'
  };

  function el(id) { return document.getElementById(id); }

  function close() {
    var m = el(MENU_ID);
    if (m) m.classList.remove("open");
  }

  function ensureMenu() {
    var m = el(MENU_ID);
    if (m) return m;
    injectStyle();
    m = document.createElement("div");
    m.id = MENU_ID;
    m.setAttribute("role", "menu");
    document.body.appendChild(m);
    return m;
  }

  /** 显示菜单。items: [{label, icon, danger, disabled, onClick}] */
  function show(x, y, items, title) {
    var m = ensureMenu();
    m.innerHTML = "";
    if (title) {
      var t = document.createElement("div");
      t.className = "cm-title";
      t.textContent = title;
      t.title = title;
      m.appendChild(t);
    }
    (items || []).forEach(function (it) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "cm-item" + (it.danger ? " danger" : "");
      b.setAttribute("role", "menuitem");
      if (it.disabled) b.disabled = true;
      b.innerHTML = (ICON[it.icon] || "") + "<span></span>";
      b.lastChild.textContent = it.label;
      b.addEventListener("click", function (ev) {
        ev.stopPropagation();
        close();
        try { it.onClick && it.onClick(); } catch (e) {
          if (window.console) console.error("[ctxmenu]", e);
        }
      });
      m.appendChild(b);
    });
    // 先显示再量尺寸，避免贴边溢出
    m.classList.add("open");
    m.style.left = "0px";
    m.style.top = "0px";
    var w = m.offsetWidth, h = m.offsetHeight;
    var vw = window.innerWidth, vh = window.innerHeight;
    m.style.left = Math.max(6, Math.min(x, vw - w - 6)) + "px";
    m.style.top = Math.max(6, Math.min(y, vh - h - 6)) + "px";
  }

  function api(path, body) {
    return fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {})
    }).then(function (r) { return r.json().catch(function () { return {}; }); });
  }

  function baseName(p) {
    var s = String(p || "").replace(/[\\/]+$/, "");
    var i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/"));
    return i >= 0 ? s.slice(i + 1) : s;
  }

  /** 为某个路径构造菜单项（供需要自定义菜单的页面复用）。 */
  function itemsFor(path, isDir) {
    var out = [];
    if (!isDir) {
      out.push({
        label: "打开文件位置", icon: "file",
        onClick: function () { api("/api/reveal-file", { path: path }); }
      });
    }
    out.push({
      label: isDir ? "打开这个文件夹" : "打开所在文件夹", icon: "folder",
      onClick: function () {
        api("/api/reveal", { path: isDir ? path : dirOf(path) });
      }
    });
    out.push({
      label: "复制路径", icon: "copy",
      onClick: function () {
        try { navigator.clipboard.writeText(path); } catch (e) {}
      }
    });
    return out;
  }

  function dirOf(p) {
    var s = String(p || "");
    var i = Math.max(s.lastIndexOf("\\"), s.lastIndexOf("/"));
    return i > 0 ? s.slice(0, i) : s;
  }

  function onContextMenu(ev) {
    var t = ev.target;
    var host = (t && t.closest) ? t.closest("[data-ctx-path]") : null;
    if (!host) return;                     // 不命中 → 交给浏览器默认菜单
    var path = host.getAttribute("data-ctx-path") || "";
    if (!path) return;
    ev.preventDefault();
    var isDir = host.getAttribute("data-ctx-kind") === "dir";
    var title = host.getAttribute("data-ctx-name") || baseName(path);
    show(ev.clientX, ev.clientY, itemsFor(path, isDir), title);
  }

  document.addEventListener("contextmenu", onContextMenu);
  document.addEventListener("click", function (ev) {
    var m = el(MENU_ID);
    if (m && m.classList.contains("open") && !m.contains(ev.target)) close();
  }, true);
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") close();
  });
  window.addEventListener("resize", close);
  window.addEventListener("blur", close);
  document.addEventListener("scroll", close, true);

  window.CtxMenu = { show: show, close: close, itemsFor: itemsFor };
})();
