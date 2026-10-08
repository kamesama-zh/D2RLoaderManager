// ===== 配置编辑页 =====
// 应用内调色板色值（避免依赖系统级 <input type=color> 对话框）
const COLOR_PALETTE = [
  "#ff0000", "#ff7f00", "#ffff00", "#00ff00", "#00ffff", "#0000ff",
  "#7f00ff", "#ff00ff", "#ffffff", "#c0c0c0", "#808080", "#000000",
];

const Editor = {
  currentData: null,
  searchFilter: "",
  fileFilter: "",       // 左侧**文件列表**的搜索词（与 searchFilter 是两回事）
  ws: null,
  translateFailed: false,   // 引擎故障时只提示一次，避免刷屏
  dirtyArrays: new Set(),   // 已改动未落库的数组行索引
  isJson: false,            // 当前标签是 JSON/JSONC（走 path 定点改写）

  /** JSON 的条目按 path 定位，而 path 长度会重复（idx 不唯一）。
   *  这里统一补一个**唯一序号**当 DOM/查找用的 idx，path 另存。
   *  这样 TOML 与 JSON 共用同一套渲染与查找逻辑。 */
  normalize(data) {
    if (!data || !data.groups) return data;
    this.isJson = data.kind === "json";
    if (this.isJson) {
      let n = 0;
      data.groups.forEach(g => (g.entries || []).forEach(e => { e.idx = n++; }));
    }
    return data;
  },

  /** 基线对照（A5）：返回 true 表示这个选项相对基线被改过。 */
  isChanged(e, data) {
    const base = data && data.baseline;
    if (!base) return false;
    const key = e.path ? e.path.join(".") : e.key;
    if (!(key in base)) return false;
    return String(base[key]) !== String(e.value);
  },

  render(tabData) {
    this.currentData = tabData;
    this.dirtyArrays.clear();   // 重新渲染 = DOM 与后端一致，清空待提交标记
    const data = this.normalize(tabData && tabData.data);
    const page = document.getElementById("page-editor");

    if (!data || !data.groups) {
      this.loadTree();
      return;
    }

    // ★ B7（2026-10-07）：**不整页覆盖**。
    //   旧写法是 `page.innerHTML = <编辑区全部内容>` —— 一打开配置就把
    //   文件列表整个顶掉，再也回不来（用户反馈的现象）。现在：
    //   ① 先确保 shell 在（工具栏 + 左侧列表 + 右侧容器）；
    //   ② 编辑区内容只写进**右侧容器**，左侧列表不动。
    this._curFilePath = tabData.path || tabData.name || "";
    if (!page.querySelector(".editor-split")) this.renderShell();
    const main = document.getElementById("editor-main");
    if (!main) { this.renderShell(); }
    const host = document.getElementById("editor-main") || main;
    host.innerHTML = `
      <div class="toolbar">
        <div class="search-box">
          <span>🔍</span>
          <input type="text" id="editor-search" placeholder="搜索选项/注释/值..." value="${this.esc(this.searchFilter)}">
        </div>
        <button class="btn" onclick="undoCurrent()">↶ 撤销</button>
        <button class="btn primary" onclick="saveCurrent()">💾 保存</button>
        <button class="btn" onclick="saveAsCurrent()" title="另存为 (Ctrl+Shift+S)">📄 另存为</button>
        <div class="spacer"></div>
        <button class="btn" id="btn-refresh-file" title="放弃界面上的改动，重新从磁盘读取">↻ 重新载入</button>
        <button class="btn" id="btn-translate-all">🌐 翻译全部</button>
        <button class="btn" id="btn-writeback-all">📝 写回全部</button>
      </div>
      ${this.isJson ? `<div class="notice info">
        <div class="notice-title">JSON 配置（${esc2(tabData.name || "")}）</div>
        <div class="notice-body">保存时只替换被改动值的字符区间 —— 原文件里的注释、缩进、键序全部保持原样。</div>
      </div>` : ""}
      ${data.baseline ? `<div class="notice">
        <div class="notice-title">已与出厂基线对照</div>
        <div class="notice-body">标了 <span class="chip-changed">已改</span> 的选项是你改过的值（相对基线）。</div>
      </div>` : ""}
      <div class="scroll-area" id="editor-scroll"></div>
    `;

    // ★ B7（2026-10-07）：编辑区内容只写进**右侧**容器，左侧文件列表由
    //   `renderShell()` 常驻。切配置时列表不动 —— 这样"打开一个配置"
    //   不再等于"吃掉整个页面"，文件列表一直都在，还能点别的配置。
    this._curFilePath = tabData.path || tabData.name || "";
    // 列表重画一次只为更新高亮（内容不变，只多一个 active 类）。
    // 走 `renderTree()`：它按 id 找容器，且**保留当前搜索词**——
    // 直接 `innerHTML` 整个侧栏会把用户刚打的字冲掉。
    this.renderTree();
    this.renderGroups(data);
    this.bindToolbar();
    // H6g：段名按需翻译。**不 await** —— 首屏先按原名画出来（`renderGroups`
    // 已经跑完了），译文回来后它自己 `rerender()`。await 就会让用户干等引擎。
    this.translateSectionsOnDemand(tabData.tab_id);
  },

  /** 配置编辑页的空态：直接列出当前范围内的可编辑文件（G3），
   *  不再只提示「去插件列表点配置」。 */
  async loadTree(force) {
    const page = document.getElementById("page-editor");
    if (!page) return;
    // ⚠️ B7（2026-10-07）：这里**不再因为「已经打开过配置」就 return**。
    //   旧代码第 82 行 `if (App.currentTab && this.currentData && ...) return;`
    //   的本意是「别打断正在编辑的内容」，但实际效果是**打开一个配置后
    //   文件列表就再也回不来了**（用户 2026-10-07 反馈的现象）。
    //   现在改成：文件列表**常驻左侧**，切配置只换右边内容。
    //   `force=true`（点刷新）时才重新读后端；否则复用已读到的 `this._tree`。
    if (!force && this._tree && this._tree.length
        && !this._scanning) {
      this.renderShell();
      return;
    }
    // 正在读，且已有列表 → 不重复请求（避免切页时反复打后端）
    if (this._scanning && this._tree && this._tree.length) return;
    page.innerHTML = `
      <div class="loading-state"><div class="spinner"></div>
        <div class="title">正在读取配置文件列表…</div></div>`;
    let d = null;
    this._scanning = true;
    try { d = await API.files(scopeQuery()); } catch (e) {}
    this._scanning = false;
    if (!d || !d.configured) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">📄</div>
          <div class="title">未配置游戏目录</div>
          <div class="desc">在设置里填「游戏目录」后，这里会列出全局与各模组的配置文件</div>
          <button class="btn primary" onclick="Settings.open()">打开设置</button>
        </div>`;
      return;
    }
    const sc = d.scope || {};
    // H1：文件清单存进模块属性，内联事件只传下标（路径绝不进 onclick）
    this._tree = d.files || [];
    this._scopeLabel = sc.label || "-";
    this.renderShell();
  },

  /** B7：整页骨架 = 工具栏 + 左侧文件列表（常驻）+ 右侧内容。
   *  切配置时只换 `this._rightHtml`（右侧），左侧列表不动。 */
  renderShell() {
    const page = document.getElementById("page-editor");
    if (!page) return;
    // ★ H4（2026-10-08）：整页重建会把 `#editor-file-list` 换成新节点 →
    //   它的 `scrollTop` 归零（"点一个配置，左边列表跳回顶部"）。
    //   重建前先记住位置，重建后还原。本项目记忆里的老问题「别整体重建
    //   滚动容器」，这里重建不可避免（要保证骨架在），所以显式保滚动。
    const prevBox = document.getElementById("editor-file-list");
    const prevTop = prevBox ? prevBox.scrollTop : 0;
    // A（2026-10-08）：左侧栏宽度从**本地**读回（默认 300，钳制 200–600）。
    // 宽度只写在 `--eside-w` 上，由 CSS 用它设 flex-basis/max-width（见 style.css）。
    const sideW = this.readSideWidth();
    page.innerHTML = `
      ${this.toolbarHtml()}
      <div class="editor-split">
        <div class="editor-side" id="editor-side" style="--eside-w:${sideW}px">
          <div class="file-list-title">${esc2(this._scopeLabel || "-")} 下共
            ${(this._tree || []).length} 个可编辑文件</div>
          ${this.fileSearchHtml()}
          <div class="scroll-area" id="editor-file-list">${this.treeRowsHtml()}</div>
        </div>
        <div class="editor-resizer" id="editor-resizer" role="separator"
             aria-orientation="vertical" title="拖动调整文件列表宽度"></div>
        <div class="editor-main" id="editor-main">${this._rightHtml || ""}</div>
      </div>`;
    this.bindFileSearch();
    this.bindResizer();
    const box = document.getElementById("editor-file-list");
    if (box) box.scrollTop = prevTop;   // H4：还原滚动位置
  },

  // ---- A（2026-10-08）：左侧栏可拖宽 + 本地记忆 ----
  // 只做**右边缘**（列表与编辑区之间的那条分界）：拖它 = 调整列表宽度，
  // 语义明确。列表的**左边缘**是面板与页面留白之间的外边，拖它没有可调目标
  // （左边没有别的东西可伸缩），所以不做，也没有横向拖拽条。
  SIDE_W_KEY: "d2rl.editorSideWidth",
  SIDE_W_MIN: 200,
  SIDE_W_MAX: 600,

  /** 读回记忆宽度：非法/缺失 → 默认 300，并**钳制**到 [MIN, MAX]。 */
  readSideWidth() {
    let v = 0;
    try { v = parseInt(localStorage.getItem(this.SIDE_W_KEY), 10); } catch (e) {}
    if (!v) v = 300;
    return Math.max(this.SIDE_W_MIN, Math.min(this.SIDE_W_MAX, v));
  },

  /** 记到本地（下一句就重开也保得住）。 */
  saveSideWidth(w) {
    try { localStorage.setItem(this.SIDE_W_KEY, String(w)); } catch (e) {}
  },

  /** 绑右边缘拖拽。**每次 renderShell 都要重绑**（整页 innerHTML 被换掉了）。
   *
   *  约束：
   *    ① 拖拽条是 `.file-row` **之外的独立元素** → 不会触发 `openFromTreeByIndex`；
   *    ② 拖动期间给 `<body>` 加 `.editor-resizing`（`user-select:none`）→ 不选文本；
   *    ③ 宽度**钳制**在 [SIDE_W_MIN, SIDE_W_MAX]，拖不出范围；
   *    ④ ★兜底：`pointerup` 万一没送达（拖出窗口/切走再松手）也要解绑 + 摘掉
   *       `.editor-resizing`，否则残留的 `user-select:none` 会让整页选不中文字，
   *       用户会以为「卡住了」。所以 `pointercancel`（触控/触笔被系统取消）与
   *       窗口 `blur`（拖出窗口后失焦）都走同一个 `onUp`。
   */
  bindResizer() {
    const rz = document.getElementById("editor-resizer");
    const side = document.getElementById("editor-side");
    if (!rz || !side) return;
    const clamp = (w) => Math.max(this.SIDE_W_MIN,
                                  Math.min(this.SIDE_W_MAX, w));
    const onMove = (ev) => {
      const w = ev.clientX - side.getBoundingClientRect().left;
      side.style.setProperty("--eside-w", clamp(w) + "px");
    };
    // 收尾：解绑**所有**监听 + 摘掉 .editor-resizing + 记忆宽度。
    // 幂等：pointerup/pointercancel/blur 可能都触发，重复调用无害。
    const onUp = () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
      document.removeEventListener("pointercancel", onUp);
      window.removeEventListener("blur", onUp);
      document.body.classList.remove("editor-resizing");
      const w = parseFloat(side.style.getPropertyValue("--eside-w"));
      this.saveSideWidth(Math.round(isNaN(w) ? this.readSideWidth() : w));
    };
    rz.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      document.body.classList.add("editor-resizing");
      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp);
      document.addEventListener("pointercancel", onUp);   // 触控/触笔被系统取消
      window.addEventListener("blur", onUp);               // 拖出窗口后失焦 → 兜底
    });
  },

  /**
   * 左侧文件列表上方的搜索框（用户 2026-10-08 反馈「配置编辑页没有搜索框」）。
   *
   * 参照插件库页 `library.js` 的 `lib-search` 写法（同款 `.search-box` 结构），
   * **输入即过滤**。搜索无结果时显示「没有匹配的文件」而不是空白 ——
   * 空白看起来像页面坏了。
   *
   * ⚠️ 这段说明写在模板字符串**外面**：反引号里的 `//` 只是普通字符，
   * 会被整段当正文渲染到页面上（本项目已犯过两次，用户两次截图反馈）。
   */
  fileSearchHtml() {
    return `
      <div class="file-search-row">
        <div class="search-box file-search">
          <span>🔍</span>
          <input type="text" id="editor-file-search" autocomplete="off"
                 placeholder="搜索配置文件..."
                 value="${esc2(this.fileFilter)}">
        </div>
        <button class="btn sm" id="btn-translate-names"
                title="把当前列表里还没翻译的配置名翻成中文（只翻点得着的、缓存里没有的那些）"
                onclick="Editor.translateNames()">🌐 翻译文件名</button>
      </div>`;
  },

  /** 绑文件列表搜索框。**每次 renderShell 都要重绑**（整页 innerHTML 被换掉了）。 */
  bindFileSearch() {
    const inp = document.getElementById("editor-file-search");
    if (!inp) return;
    inp.addEventListener("input", () => {
      this.fileFilter = inp.value;
      this.renderTree();
    });
  },

  // ---- H6g：按需翻译（点一下才翻） ----

  /** 配置文件名的**翻译输入**：去扩展名（`os.path.splitext(name)[0]`）。
   *
   *  ⚠️ 必须与后端 `_cached_name_tr` 的输入**逐字符一致** ——
   *    `name_tr` 读缓存用的就是这个去扩展名的名字。带扩展名去翻，
   *    写进缓存的键和读的键就是两个，界面上还是英文名，
   *    看着像"点了没反应"。这是同一个坑，别在两边各写一种算法。
   */
  nameStem(name) {
    const s = String(name == null ? "" : name);
    const i = s.lastIndexOf(".");
    // i > 0：`.gitignore` 这种点开头的没有扩展名（与 Python splitext 一致）
    return i > 0 ? s.slice(0, i) : s;
  },

  /** 要翻哪些名字：**当前列表可见的**（受搜索框过滤）**且缓存里还没有的**。
   *
   *  返回去重后的去扩展名清单。为什么只翻可见的：用户搜索框打了一半，
   *  意图是"翻我眼前这几项"，替他翻全部 101 个既慢又可能挨翻译额度。
   *  为什么跳过已有缓存的：那是别人已经翻好的（同一个 `name_tr` 键），
   *  再翻一遍是白等引擎。
   */
  namesNeedingTranslation() {
    const seen = new Set();
    const out = [];
    for (const f of this.filterFiles(this.fileFilter)) {
      if (String(f.name_tr || "").trim()) continue;   // 已有 → 不用翻
      const stem = this.nameStem(f.name);
      if (!stem || seen.has(stem)) continue;
      seen.add(stem);
      out.push(stem);
    }
    return out;
  },

  /** 「翻译文件名」按钮。翻**当前列表可见 + 缓存里没有**的那些。
   *
   *  翻完**重读文件清单**（`loadTree(true)`）而不是就地改 `this._tree`：
   *  后端已经把译文写进缓存，重读一次就带回了 `name_tr`，
   *  口径只有后端一处说了算 —— 前端自己拼一遍译文迟早与后端漂移。
   */
  async translateNames() {
    const btn = document.getElementById("btn-translate-names");
    const names = this.namesNeedingTranslation();
    if (!names.length) {
      // 不 disable：按钮还得能点，用户搜别的词再回来翻
      toast("这些名字都已有翻译", "ok");
      return;
    }
    if (btn) { btn.disabled = true; btn.textContent = "翻译中…"; }
    try {
      const r = await API.translateNames(names);
      if (!r || r.ok === false) {
        // 失败**不阻断**：照常显示原名，只是没中文。措辞沿用插件库页
        // 「翻译摘要」的既有说法（用户已经见过这句）。
        toast("翻译引擎未配置或不可达", "error");
        return;
      }
      await this.loadTree(true);
      toast("已翻译 " + (r.translated || 0) + " 个", "ok");
    } catch (e) {
      toast("翻译引擎未配置或不可达", "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🌐 翻译文件名"; }
    }
  },

  /** 段名的**翻译输入**：去掉 TOML 的方括号（`[a.b]` → `a.b`）。
   *  与后端 `/api/tab` 里填 `section_tr` 时的算法一致（同一把尺子）。 */
  sectionStem(section) {
    const s = String(section == null ? "" : section).trim();
    if (s.length >= 2 && s[0] === "[" && s[s.length - 1] === "]") {
      return s.slice(1, -1);
    }
    return s;
  },

  /** 打开某个配置时，**这个文件的段名**若还没缓存，就翻它（一次调用全翻）。
   *
   *  为什么不能并进「翻译文件名」按钮：段名在**文件内容里**，要拿到它就得
   *  打开那个文件 —— 101 个文件就是 101 次读取。所以改成"打开哪份配置、
   *  才翻哪份配置的段名"（通常 1–10 段，一次 `translate_batch` 搞定）。
   *
   *  三条护栏：
   *  ① **不阻塞渲染** —— 先按原样渲染（`renderGroups` 已经画完了），
   *     译文回来再 `rerender()` 一次，用户不用等。
   *  ② **缓存命中就跳过** —— 逐段看 `section_tr`，只有空的才送翻。
   *  ③ **同一文件不重复翻** —— 三态标记（见下），**只在内存**、不写盘。
   *
   *  ★ ③ 为什么是**三态**而不是一个"试过了"：
   *    「避免重复请求」是**体验**问题，「配好了引擎却不生效」是**信任**问题 ——
   *    后者严重得多。设想：引擎没配时打开某配置，翻译失败。若此时把它
   *    永久标记成"试过了"，用户后来配好引擎，这个文件**永远不会补翻**，
   *    而他看到的现象是"我明明配好了，为什么还是不翻译" → 会被当成功能坏了。
   *    所以**只有成功才进 `_tried`**；失败只从 `_flying` 撤走，
   *    下次切回这个文件**允许重试**（引擎配好了就会真的翻出来）。
   */
  async translateSectionsOnDemand(tabId) {
    const data = this.currentData && this.currentData.data;
    if (!tabId || !data || !data.groups || !data.groups.length) return;
    // 两个 Set 都纯内存、不写盘：写盘会把「这次会话翻过什么」变成跨会话状态，
    // 用户清过缓存后界面还留着旧译名，反而更怪。
    if (!this._secFlying) this._secFlying = new Set();   // 请求在飞
    if (!this._secTried) this._secTried = new Set();     // 成功过
    if (this._secTried.has(tabId)) return;      // ③ 成功过 → 不再请求
    if (this._secFlying.has(tabId)) return;     // ③ 正在翻 → 别重复发

    const pending = [];
    const seen = new Set();
    for (const g of data.groups) {
      if (String(g.section_tr || "").trim()) continue;   // ② 已有 → 跳过
      const stem = this.sectionStem(g.section);
      if (!stem || seen.has(stem)) continue;
      seen.add(stem);
      pending.push(stem);
    }
    if (!pending.length) return;               // 全都有译文，连请求都不发

    // 标记「在飞」要**在 await 之前**：请求还没回来时用户切走再切回来，
    // 不该再发一次（那会把同一个请求变成两个）。
    this._secFlying.add(tabId);
    const isCurrent = () => this.currentData
      && this.currentData.data === data;       // 等的过程中可能已切到别的文件
    try {
      const r = await API.translateNames(pending);
      if (r && r.ok !== false) {
        this._secTried.add(tabId);             // ★ 只有成功才进「试过」
      }
      this._secFlying.delete(tabId);
      if (!r || r.ok === false) return;        // 失败不阻断：原样显示即可
      if (!isCurrent()) return;                // 已切走 → 别把译文写错文件
      const map = r.names_tr || {};
      let hit = 0;
      for (const g of data.groups) {
        const t = map[this.sectionStem(g.section)];
        // 只填空的：这段可能在我们等的时候被别的路径填上了，别覆盖
        if (t && !String(g.section_tr || "").trim()) { g.section_tr = t; hit++; }
      }
      if (hit) this.rerender();                // 译文回来了才重画
    } catch (e) {
      // 失败：**不进 _tried**（下次切回允许重试，见上面 ③ 的说明），
      // 只从「在飞」里撤掉 —— 否则这个 key 会永远卡在"正在翻"，
      // 之后真的想重试也发不出去。
      this._secFlying.delete(tabId);
      // 失败不阻断：段名继续显示原文，不弹错误框（用户没点按钮，
      // 凭空弹个红条只会吓人）。真要翻可以点工具栏「翻译全部」。
    }
  },

  /** 只重画左侧文件列表 —— 不动输入框（否则打字时焦点丢失）。
   *
   *  ★ H4（2026-10-08）：`innerHTML` 整体替换会把滚动容器滚回顶部。
   *    「点一个配置」会走到这里（只为更新 active 高亮），若不复位滚动位置，
   *    列表稍长时用户就看不到自己刚点的是哪一个。所以替换前后保 `scrollTop`。
   */
  renderTree() {
    const box = document.getElementById("editor-file-list");
    if (!box) return;
    const top = box.scrollTop;          // 重建前记住
    box.innerHTML = this.treeRowsHtml();
    box.scrollTop = top;                // 重建后还原
  },

  /**
   * 按搜索词过滤文件清单。**纯函数**：`kw` 空/空白时**原样返回全部**
   * （不是返回空数组），搜不到时返回空数组 —— 由调用方决定显示「无匹配」。
   *
   * 匹配范围：文件名 + 作用范围标签 + 类别（配置/补丁），
   * 与插件库页 `Library.filtered()` 的做法一致（都匹配多个字段而非只匹配名字）。
   */
  filterFiles(kw) {
    const list = this._tree || [];
    const k = (kw || "").trim().toLowerCase();
    if (!k) return list;
    return list.filter(f => [f.name, f.scope_label, f.kind, f.path]
      .map(x => String(x || ""))
      .join(" ")
      .toLowerCase()
      .includes(k));
  },

  toolbarHtml() {
    // ⚠️ 顺序必须与插件管理 / 插件库两页**一致**（2026-10-07 统一三页工具条）：
    //   [搜索] → 主操作(primary) → 全部启用 → 全部关闭 → 打开当前文件夹
    //   → 刷新 → [各页次要] → spacer → 范围 chip
    // 本页没有批量按钮与搜索框（搜索在左侧文件列表上方），所以是
    //   主操作 → 打开当前文件夹 → 刷新 → spacer → 范围 chip
    // ★ 范围 chip 原在**最左边**，另两页在**最右边** —— 位置统一到右边。
    return `
      <div class="toolbar">
        <button class="btn primary" onclick="openFileViaPicker()">打开其它文件…</button>
        <button class="btn" id="btn-open-folder-config" onclick="Editor.openFolder()">打开当前文件夹</button>
        <button class="btn" onclick="Editor.loadTree(true)">刷新</button>
        <div class="spacer"></div>
        <span class="scope-chip">范围：${esc2(this._scopeLabel || "-")}</span>
      </div>`;
  },

  treeRowsHtml() {
    const all = this._tree || [];
    const cur = this.currentData || {};
    const curPath = cur.path || (this._curFilePath || "");
    const row = (f) => {
      const on = curPath && (f.path === curPath || f.name === curPath);
      // H1：内联事件只传**原始清单里的下标** —— 过滤后 list 是子集，
      // 直接用过滤后的下标会打开另一个文件（路径绝不进 onclick）。
      const i = all.indexOf(f);
      // H6f：配置名显示**译文**（后端给的缓存内译名 `name_tr`）；
      //   **未命中回退原名**、绝不显示空白/undefined；真实文件名进 `title`。
      const disp = (f.name_tr && String(f.name_tr).trim()) ? f.name_tr : f.name;
      return `<div class="file-row${on ? " active" : ""}"
        onclick="Editor.openFromTreeByIndex(${i})">
        <span class="kind ${f.kind === "patch" ? "patch" : "config"}">
          ${f.kind === "patch" ? "补丁" : "配置"}</span>
        <span class="fname" title="${esc2(f.name)}">${esc2(disp)}</span>
        <span class="scope-tag" title="${esc2(f.scope_label || "")}">${esc2(f.scope_label || "")}</span>
      </div>`;
    };
    const list = this.filterFiles(this.fileFilter);
    if (!list.length) {
      // 搜不到 ≠ 没有文件。这两种空态必须分开说，否则用户会以为
      // 「这个范围一个配置都没有」而跑去改设置。
      return all.length
        ? `<div class="empty-state"><div class="title">没有匹配的文件</div>
             <div class="desc">当前筛选「${esc2(this.fileFilter)}」没有命中任何配置</div></div>`
        : '<div class="empty-state"><div class="title">该范围下没有可编辑配置</div></div>';
    }
    return list.map(row).join("");
  },

  /** H1：按下标从文件清单取真实路径打开（路径不进内联事件属性）。 */
  async openFromTreeByIndex(i) {
    const f = (this._tree || [])[i];
    if (!f || !f.path) return;
    await window.openFile(f.path, App.currentScope || "");
  },

  async openFromTree(path) {
    const s = (App.currentScope || "");
    await window.openFile(path, s);
  },

  /** H4：打开当前范围的 config/ 目录。 */
  async openFolder() {
    const cur = currentScopeObj();
    if (!cur) { toast("请先在设置里配置游戏目录", "error"); return; }
    const sep = cur.path.indexOf("\\") >= 0 ? "\\" : "/";
    await OpenFolder.open(cur.path + sep + "config");
  },

  renderGroups(data) {
    const scroll = document.getElementById("editor-scroll");
    if (!scroll) return;

    const search = this.searchFilter.toLowerCase();
    let html = "";
    for (const group of data.groups) {
      let entries = group.entries;
      if (search) {
        entries = entries.filter(e =>
          e.key.toLowerCase().includes(search) ||
          (e.comment || "").toLowerCase().includes(search) ||
          (e.value || "").toLowerCase().includes(search) ||
          (e.tr_comment || "").toLowerCase().includes(search) ||
          (e.tr_key || "").toLowerCase().includes(search)
        );
      }
      if (search && entries.length === 0) continue;

      const sectionName = group.section || "(无分组)";
      // H6f：分组头名字显示**译文**（后端给的缓存内译名 `section_tr`，口径同配置名）；
      //   未命中回退原名；原名进 `title`（esc2 转义双引号，属性安全）。
      const secDisp = (group.section_tr && String(group.section_tr).trim())
        ? group.section_tr : sectionName;
      html += `<div class="group-section" data-group="${sectionName}">`;
      html += `<div class="group-header" onclick="Editor.toggleGroup(this)">
        <span class="arrow">▼</span>
        <span title="${esc2(sectionName)}">${esc2(secDisp)}</span>
        <span class="count">${entries.length} 项</span>
      </div>`;
      html += `<div class="group-entries">`;

      for (const e of entries) html += this.renderEntry(e);

      const lastIdx = group.entries.length
        ? group.entries[group.entries.length - 1].idx + 1 : 0;
      if (!this.isJson) {
        html += `<div class="add-entry-hint" onclick="Editor.addEntry(${lastIdx})">＋ 在此组新增选项</div>`;
      }
      html += `</div></div>`;
    }
    scroll.innerHTML = html;
  },

  renderEntry(e) {
    let cardClass = "entry-card";
    let controls = "";
    const changed = this.isChanged(e, this.currentData && this.currentData.data);

    if (e.vtype === "bool") {
      const isOn = ["true", "yes", "on"].includes(String(e.value).toLowerCase());
      cardClass += isOn ? " bool-on" : " bool-off";
      controls = `<div class="switch ${isOn ? "on" : ""}" title="点击切换"
        onclick="Editor.toggleBool(${e.idx})"><div class="knob"></div></div>`;
    } else if (e.vtype === "number" && !this.isJson) {
      const range = e.range;
      const rangeHint = range ? `<span class="range-hint">范围 ${range[0]}~${range[1]}</span>` : "";
      const rangeArg = range ? `[${range[0]},${range[1]}]` : "null";
      controls = `<div class="num-wrap">
        <input type="text" class="input-num" value="${this.esc(e.value)}"
          oninput="Editor.validateNum(this, ${rangeArg})"
          onblur="Editor.commitNum(this, ${e.idx})"
          onkeydown="if(event.key==='Enter')this.blur()">
        <span class="num-hint">需为数字</span>
      </div>${rangeHint}`;
    } else if (e.vtype === "number") {
      controls = `<div class="num-wrap">
        <input type="text" class="input-num" value="${this.esc(e.value)}"
          oninput="Editor.validateNum(this, null)"
          onblur="Editor.commitNum(this, ${e.idx})"
          onkeydown="if(event.key==='Enter')this.blur()">
        <span class="num-hint">需为数字</span>
      </div>`;
    } else if (e.vtype === "array") {
      const isColor = e.items.length >= 3 && e.items.length <= 4 &&
        e.items.every(v => {
          const n = parseFloat(v);
          return !isNaN(n) && n >= 0 && n <= 1;
        });
      const color = isColor ? this.itemsToColor(e.items) : null;
      controls = `<div class="array-inputs">
        ${e.items.map((v, i) => `<input type="text" class="input-num" value="${this.esc(v)}"
          oninput="Editor.arrayInput(this, ${e.idx}, ${i})"
          onblur="Editor.commitArray(${e.idx})"
          onkeydown="if(event.key==='Enter')this.blur()" style="width:${isColor ? 48 : 62}px">`).join("")}
        ${isColor ? `<div class="color-swatch" style="background:${color}"
          onclick="Editor.pickColor(${e.idx})" title="点击打开调色盘"></div>` : ""}
      </div>`;
    } else {
      controls = `<input type="text" class="input-str" value="${this.esc(e.value)}"
        onblur="Editor.commitStr(this, ${e.idx})"
        onkeydown="if(event.key==='Enter')this.blur()">`;
    }

    let commentHtml = "";
    if (e.comment) {
      commentHtml += `<div class="entry-comment">
        <span>${this.esc(e.comment)}</span>
        <button class="btn sm" onclick="Editor.translateOne('comment', ${e.idx})">译</button>
      </div>`;
    }
    if (e.tr_comment) {
      commentHtml += `<div class="entry-translation">${this.esc(e.tr_comment)}</div>`;
    }

    let keyHtml = `<div class="entry-key-row">
      <span class="entry-key">${this.esc(e.key)}</span>
      ${changed ? '<span class="chip-changed" title="与出厂基线不同">已改</span>' : ""}
      <button class="btn sm" title="翻译选项名" onclick="Editor.translateOne('key', ${e.idx})">译</button>
    </div>`;
    if (e.tr_key) {
      keyHtml += `<div class="entry-key-translation">${this.esc(e.tr_key)}</div>`;
    }

    // JSON 配置走「原文定点改写」：不支持改键名 / 增删键（会破坏原格式）
    const actions = this.isJson
      ? `<div class="entry-actions">
           <span class="json-ro" title="JSON 只支持改值；增删键请直接编辑文件">只读键名</span>
         </div>`
      : `<div class="entry-actions">
          <button class="btn-icon" onclick="Editor.writeback(${e.idx})" title="写回选项名翻译">📝</button>
          <button class="btn-icon" onclick="Editor.editEntry(${e.idx})" title="编辑">✏</button>
          <button class="btn-icon" onclick="Editor.deleteEntry(${e.idx})" title="删除">🗑</button>
        </div>`;

    return `<div class="${cardClass}${changed ? " changed" : ""}" data-idx="${e.idx}">
      ${commentHtml}
      <div class="entry-row">
        ${keyHtml}
        <div class="entry-controls">${controls}</div>
        ${actions}
      </div>
    </div>`;
  },

  esc(s) {
    if (s == null) return "";
    return String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;")
      .replace(/"/g,"&quot;").replace(/'/g,"&#39;");
  },

  itemsToColor(items) {
    if (items.length < 3) return "#000";
    const r = Math.round(parseFloat(items[0]) * 255);
    const g = Math.round(parseFloat(items[1]) * 255);
    const b = Math.round(parseFloat(items[2]) * 255);
    const a = items.length >= 4 ? parseFloat(items[3]) : 1;
    return `rgba(${r},${g},${b},${a})`;
  },

  // 0~1 浮点数组 → #RRGGBB（纯函数，便于确定化验证）
  itemsToHex(items) {
    if (!items || items.length < 3) return "#000000";
    return "#" + [0, 1, 2].map(i => {
      let n = Math.round(parseFloat(items[i]) * 255);
      if (isNaN(n)) n = 0;
      n = Math.max(0, Math.min(255, n));
      return n.toString(16).padStart(2, "0");
    }).join("");
  },

  // #RRGGBB → 0~1 浮点数组（保留两位小数，与配置文件里的写法一致）
  hexToItems(hex) {
    return [1, 3, 5].map(i => (parseInt(hex.slice(i, i + 2), 16) / 255).toFixed(2));
  },

  toggleGroup(header) {
    header.parentElement.classList.toggle("collapsed");
  },

  entry(idx) {
    if (!this.currentData) return null;
    return this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx) || null;
  },

  bindToolbar() {
    const search = document.getElementById("editor-search");
    if (search) {
      search.addEventListener("input", () => {
        this.searchFilter = search.value;
        this.renderGroups(this.currentData.data);
      });
    }
    document.getElementById("btn-translate-all")?.addEventListener("click", () => this.translateAll());
    document.getElementById("btn-writeback-all")?.addEventListener("click", () => this.writebackAll());
    document.getElementById("btn-refresh-file")?.addEventListener("click", async () => {
      if (!App.currentTab) return;
      const tab = App.tabs.get(App.currentTab);
      if (tab.modified && !await confirmDialog("重新载入",
          "界面上的未保存改动会丢失，确定从磁盘重新读取？")) return;
      await selectTab(App.currentTab);
      toast("已重新载入", "ok");
    });
  },

  markModified() {
    App.tabs.get(App.currentTab).modified = true;
    renderTabList();
    updateStatus();
  },

  /** 统一的写值入口：TOML 走行索引，JSON 走值路径（定点改写）。 */
  async saveValue(e, value, items) {
    const id = this.currentData.tab_id;
    if (e.path) return API.updateJson(id, e.path, value);
    return API.updateEntry(id, e.idx, value, items);
  },

  // ---- 布尔切换 ----
  async toggleBool(idx) {
    const e = this.entry(idx);
    if (!e) return;
    const newVal = ["true", "yes", "on"].includes(String(e.value).toLowerCase()) ? "false" : "true";
    try {
      await this.saveValue(e, newVal);
      e.value = newVal;
      this.markModified();
      this.rerender();
    } catch (err) { toast("修改失败：" + errText(err), "error"); }
  },

  // ---- 数值校验 ----
  validateNum(input, range) {
    const v = input.value.trim();
    const hint = input.parentElement.querySelector(".num-hint");
    const bad = v === "" || isNaN(parseFloat(v));
    input.classList.toggle("invalid", bad);
    if (hint) hint.style.display = bad ? "inline" : "none";
    input.classList.remove("warn");
    if (!bad && range) {
      const n = parseFloat(v);
      if (n < range[0] || n > range[1]) input.classList.add("warn");
    }
    return !bad;
  },

  async commitNum(input, idx) {
    if (input.classList.contains("invalid")) return;
    const e = this.entry(idx);
    if (e && e.value !== input.value) {
      try {
        await this.saveValue(e, input.value);
        e.value = input.value;
        this.markModified();
      } catch (err) {
        input.value = e.value;
        toast("保存数值失败：" + errText(err), "error");
      }
    }
  },

  async commitStr(input, idx) {
    const e = this.entry(idx);
    if (e && e.value !== input.value) {
      try {
        await this.saveValue(e, input.value);
        e.value = input.value;
        this.markModified();
      } catch (err) {
        input.value = e.value;
        toast("保存失败：" + errText(err), "error");
      }
    }
  },

  // 数组：oninput 只更新内存与色块，失焦/回车才落库
  arrayInput(input, idx, itemIdx) {
    const e = this.entry(idx);
    if (!e) return;
    const v = input.value.trim();
    const bad = v === "" || isNaN(parseFloat(v));
    input.classList.toggle("invalid", bad);
    if (bad) return;
    e.items[itemIdx] = v;
    this.dirtyArrays.add(idx);      // 标记待提交
    const swatch = input.parentElement.querySelector(".color-swatch");
    if (swatch && e.items.length >= 3) swatch.style.background = this.itemsToColor(e.items);
  },

  async commitArray(idx) {
    const e = this.entry(idx);
    if (!e) return;
    const card = document.querySelector(`.entry-card[data-idx="${idx}"]`);
    const inputs = card ? Array.from(card.querySelectorAll(".array-inputs input")) : [];
    if (inputs.some(i => i.classList.contains("invalid"))) {
      toast("数组里还有非法数字，未保存", "error");
      return;
    }
    if (!this.dirtyArrays.has(idx)) return;   // 没改过就不提交
    const items = inputs.length ? inputs.map(i => i.value.trim()) : e.items;
    try {
      await API.updateEntry(this.currentData.tab_id, idx, null, items);
      e.items = items;
      this.dirtyArrays.delete(idx);
      this.markModified();
    } catch (err) { toast("保存数组失败：" + errText(err), "error"); }
  },

  // ---- 调色盘（应用内，不依赖系统对话框，浏览器模式同样可用）----
  // 应用内调色板：色块 + 自定义取色 + #RRGGBB 输入，全部可确定化验证
  pickColor(idx) {
    const e = this.entry(idx);
    if (!e || e.items.length < 3) return;
    const cur = this.itemsToHex(e.items);
    showModal(`
      <div class="modal-title">选择颜色</div>
      <div class="modal-body">
        <div class="palette" id="palette">
          ${COLOR_PALETTE.map(c => `<button type="button" class="swatch-btn"
            data-color="${c}" style="background:${c}" title="${c}"></button>`).join("")}
        </div>
        <div class="field-row">
          <label>自定义</label>
          <input type="color" id="pick-custom" value="${cur}">
          <input type="text" id="pick-hex" class="input-str" style="width:110px"
                 value="${cur}" placeholder="#RRGGBB">
        </div>
        <div class="pick-preview" id="pick-preview" style="background:${cur}">预览</div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Editor.applyColor(${idx})">应用</button>
      </div>
    `);
    const sync = (hex) => {
      document.getElementById("pick-hex").value = hex;
      document.getElementById("pick-custom").value = hex;
      document.getElementById("pick-preview").style.background = hex;
    };
    document.querySelectorAll("#palette .swatch-btn").forEach(b =>
      b.addEventListener("click", () => sync(b.dataset.color)));
    document.getElementById("pick-custom").addEventListener("input", ev => sync(ev.target.value));
    document.getElementById("pick-hex").addEventListener("input", ev => {
      const v = ev.target.value.trim();
      if (/^#[0-9a-fA-F]{6}$/.test(v)) {
        document.getElementById("pick-preview").style.background = v;
        document.getElementById("pick-custom").value = v;
      }
    });
  },

  async applyColor(idx) {
    const e = this.entry(idx);
    if (!e) return;
    const hex = (document.getElementById("pick-hex").value || "").trim();
    if (!/^#[0-9a-fA-F]{6}$/.test(hex)) {
      toast("颜色格式需为 #RRGGBB", "error");
      return;
    }
    const items = e.items.slice();
    const rgb = this.hexToItems(hex);
    items[0] = rgb[0]; items[1] = rgb[1]; items[2] = rgb[2];
    closeModal();
    try {
      await API.updateEntry(this.currentData.tab_id, idx, null, items);
      e.items = items;
      this.markModified();
      this.rerender();
      toast("已应用颜色", "ok");
    } catch (err) { toast("保存颜色失败：" + errText(err), "error"); }
  },

  // ---- 增删改弹窗 ----
  addEntry(atIdx) {
    showModal(`
      <div class="modal-title">新增选项</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>选项名 (key)</label>
          <input type="text" id="new-key" placeholder="new_option">
        </div>
        <div class="modal-field">
          <label>值</label>
          <input type="text" id="new-value" placeholder="true">
        </div>
        <div class="modal-field">
          <label>注释（可选）</label>
          <textarea id="new-comment"></textarea>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Editor.doAdd(${atIdx})">添加</button>
      </div>
    `);
  },

  async doAdd(atIdx) {
    const key = document.getElementById("new-key").value.trim();
    const value = document.getElementById("new-value").value.trim();
    const comment = document.getElementById("new-comment").value.trim();
    if (!key) { toast("选项名不能为空", "error"); return; }
    closeModal();
    try {
      const r = await API.addEntry(this.currentData.tab_id, atIdx, key, value, comment);
      this.currentData.data = r.data;
      this.markModified();
      this.rerender();
      toast("已新增选项", "ok");
    } catch (e) { toast("添加失败：" + errText(e), "error"); }
  },

  editEntry(idx) {
    const e = this.entry(idx);
    if (!e) return;
    showModal(`
      <div class="modal-title">编辑选项</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>选项名</label>
          <input type="text" id="edit-key" value="${this.esc(e.key)}">
        </div>
        <div class="modal-field">
          <label>注释</label>
          <textarea id="edit-comment">${this.esc(e.comment)}</textarea>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Editor.doEdit(${idx})">保存</button>
      </div>
    `);
  },

  async doEdit(idx) {
    const key = document.getElementById("edit-key").value.trim();
    const comment = document.getElementById("edit-comment").value.trim();
    if (!key) { toast("选项名不能为空", "error"); return; }
    closeModal();
    try {
      const r = await API.post(`/api/tab/${this.currentData.tab_id}/edit`,
                               {idx, key, comment});
      this.currentData.data = r.data;
      this.markModified();
      this.rerender();
      toast("已保存修改", "ok");
    } catch (e) { toast("编辑失败：" + errText(e), "error"); }
  },

  async deleteEntry(idx) {
    const e = this.entry(idx);
    if (!e) return;
    if (!await confirmDialog("删除选项", `确定删除「${e.key}」？此操作可撤销。`)) return;
    try {
      const r = await API.deleteEntry(this.currentData.tab_id, idx);
      this.currentData.data = r.data;
      this.markModified();
      this.rerender();
      toast("已删除", "ok");
    } catch (err) { toast("删除失败：" + errText(err), "error"); }
  },

  // ---- 翻译 ----
  autoTranslate(tabId) {
    const tab = App.tabs.get(tabId);
    if (!tab || !tab.data) return;
    const texts = [];
    const entries = [];
    for (const g of tab.data.groups) {
      for (const e of g.entries) {
        if (e.comment && !e.tr_comment) {
          texts.push(e.comment);
          entries.push({kind: "comment", idx: e.idx, text: e.comment});
        }
        if (e.key && !e.tr_key) {
          texts.push(e.key);
          entries.push({kind: "key", idx: e.idx, text: e.key});
        }
      }
    }
    if (texts.length === 0) return;
    this.translateBatch(tabId, texts, entries);
  },

  async translateBatch(tabId, texts, entries) {
    const status = document.getElementById("status-translate");
    if (status) status.textContent = "翻译中…";
    try {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) await this.connectWS();
      this.ws.send(JSON.stringify({tab_id: tabId, texts, entries}));
    } catch (e) {
      if (status) status.textContent = "";
      toast("翻译服务连接失败，界面显示原文", "error");
    }
  },

  connectWS() {
    return new Promise((resolve, reject) => {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      this.ws = new WebSocket(`${proto}//${location.host}/ws/translate`);
      this.ws.onopen = () => resolve();
      this.ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        if (msg.type === "progress") {
          const status = document.getElementById("status-translate");
          if (status) {
            const pct = msg.total > 0 ? Math.round(msg.done / msg.total * 100) : 0;
            status.innerHTML = `<span class="translate-progress">翻译 ${pct}%</span>`;
          }
        } else if (msg.type === "done") {
          const status = document.getElementById("status-translate");
          if (status) status.textContent = "";
          this.translateFailed = false;
          if (this.currentData) {
            for (const g of this.currentData.data.groups) {
              for (const e of g.entries) {
                if (e.comment && msg.results[e.comment]) e.tr_comment = msg.results[e.comment];
                if (e.key && msg.results[e.key]) e.tr_key = msg.results[e.key];
              }
            }
            this.rerender();
          }
        } else if (msg.type === "error") {
          const status = document.getElementById("status-translate");
          if (status) status.textContent = "";
          if (!this.translateFailed) {
            this.translateFailed = true;
            toast("翻译未完成：" + (msg.msg || "引擎错误") + "（界面继续显示原文）", "error");
          }
        }
      };
      this.ws.onerror = () => reject(new Error("WebSocket 连接失败"));
    });
  },

  async translateOne(kind, idx) {
    const e = this.entry(idx);
    if (!e) return;
    const text = kind === "comment" ? e.comment : e.key;
    if (!text) return;
    await this.translateBatch(this.currentData.tab_id, [text], [{kind, idx, text}]);
  },

  async translateAll() {
    if (!this.currentData) return;
    this.translateFailed = false;
    // 强制重译：清掉内存里的旧译，让 autoTranslate 重新收集
    for (const g of this.currentData.data.groups) {
      for (const e of g.entries) { e.tr_comment = ""; e.tr_key = ""; }
    }
    this.autoTranslate(this.currentData.tab_id);
  },

  // ---- 写回（只写回选项名翻译，PRD 明确）----
  async writeback(idx) {
    const e = this.entry(idx);
    if (!e) return;
    if (e.has_key_comment) { toast("该选项已写过翻译注释，跳过"); return; }
    const text = e.tr_key;
    if (!text) { toast("请先翻译该选项名，再写回", "error"); return; }
    try {
      const r = await API.writeback(this.currentData.tab_id, idx, text);
      this.currentData.data = r.data;
      this.markModified();
      this.rerender();
      toast("已写入注释行", "ok");
    } catch (err) { toast("写回失败：" + errText(err), "error"); }
  },

  async writebackAll() {
    if (!this.currentData) return;
    const items = [];
    let missing = 0;
    for (const g of this.currentData.data.groups) {
      for (const e of g.entries) {
        if (e.has_key_comment) continue;
        if (e.tr_key) items.push({idx: e.idx, text: e.tr_key});
        else missing++;
      }
    }
    if (items.length === 0) {
      toast(missing > 0 ? "还没有选项名翻译，请先翻译" : "没有可写回的翻译", "error");
      return;
    }
    try {
      const r = await API.writebackAll(this.currentData.tab_id, items);
      this.currentData.data = r.data;
      this.markModified();
      this.rerender();
      toast(`已写回 ${r.inserted} 条` + (missing ? `，${missing} 条因缺翻译跳过` : ""), "ok");
    } catch (e) { toast("批量写回失败：" + errText(e), "error"); }
  },

  rerender() {
    if (this.currentData) this.renderGroups(this.currentData.data);
  },

  /** A7：直达当前范围的 d2rloader.toml（loader 自身设置）。 */
  async openD2RLoaderToml() {
    const cur = currentScopeObj();
    if (!cur) { toast("请先在设置里配置游戏目录", "error"); return; }
    const sep = cur.path.indexOf("\\") >= 0 ? "\\" : "/";
    await window.openFile(cur.path + sep + "config" + sep + "d2rloader.toml", cur.key);
  },
};

window.Editor = Editor;
