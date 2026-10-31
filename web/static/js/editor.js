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
  // 左栏插件段是否被用户折叠（2026-10-31 #37）。**会话级**，不落盘。
  _plugCollapsed: false,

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
      // ★ 2026-10-13（UI 体检 H1）：没有打开任何配置时，必须**清掉右侧状态**。
      //   ① `_rightHtml` 不清 → 关掉全部标签后右侧还留着上一份配置的残影
      //      （用户会以为那个文件还开着，甚至以为自己的改动还在）；
      //   ② `currentData` 不清 → renderShell() 里那段「把正在看的配置画回来」
      //      会拿旧数据重画，空态永远出不来。
      //   清完之后 renderShell() 会用 `emptyRightHtml()` 画出引导。
      this._rightHtml = "";
      this.currentData = null;
      // ★ 已有文件清单就**同步**画外壳：走 `loadTree()` 时它会在
      //   「正在读清单（`_scanning`）」时直接 early-return，DOM 不更新 ——
      //   空状态就出不来（E2E 实测：右侧停在旧的工具条上，321 字符）。
      if (this._tree && this._tree.length) { this.renderShell(); }
      else { this.loadTree(); }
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
    const rightHtml = `
      <div class="toolbar toolbar-editor" title="当前配置的操作：搜索 / 撤销 / 保存 / 另存为">
        <div class="search-box">
          ${icon("search")}
          <input type="text" id="editor-search" placeholder="搜索选项/注释/值…" value="${this.esc(this.searchFilter)}">
        </div>
        <button class="btn" onclick="undoCurrent()">↶ 撤销</button>
        <button class="btn primary" onclick="saveCurrent()">${icon("save")} 保存</button>
        <button class="btn" onclick="saveAsCurrent()" title="另存为 (Ctrl+Shift+S)">${icon("file")} 另存为</button>
        <div class="spacer"></div>
        <button class="btn" id="btn-refresh-file" title="放弃界面上的改动，重新从磁盘读取">↻ 重新载入</button>
        <button class="btn" id="btn-translate-all"
                title="把选项名/注释翻译成中文（Alt+T）。F5 现在是「刷新当前页」，不再绑翻译">${icon("globe")} 翻译全部</button>
        <button class="btn" id="btn-writeback-all">${icon("note")} 写回全部</button>
        <button class="btn" id="btn-player-decl"
                title="维护「玩家选项声明」：勾选哪些选项暴露给玩家模式、起中文名（子母结构的母）">玩家选项声明…</button>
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
    // ★ ux A5（2026-10-10）：把右侧 HTML **存下来**。
    //   `renderShell()` 重建骨架时会用它填回 `#editor-main`；以前这里
    //   直接写进 DOM 却不存，于是「切到别的页再切回来」右侧变空白
    //   （当时用户会以为正在编的内容丢了）。
    this._rightHtml = rightHtml;
    host.innerHTML = rightHtml;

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
    this.applyReadonlyState();   // 直接 render 的路径也要套只读态
  },

  /** 配置编辑页的空态：直接列出当前范围内的可编辑文件（G3），
   *  不再只提示「去插件列表点配置」。 */
  async loadTree(force) {
    const page = document.getElementById("page-editor");
    if (!page) return;
    // ⚠ B7（2026-10-07）：这里**不再因为「已经打开过配置」就 return**。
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
    // ★ 正在扫描 → **不重复请求**（这是切页时反复打后端的一处来源）。
    //   注意判据只认 `_scanning`：以前写成「在扫 **且** 已有列表」，于是
    //   「在扫但列表还空着」（第一次进来）时会**再发一次** /api/files。
    if (this._scanning) return;
    const tok = App.beginLoad("editor");      // 取消上一次 + 本次令牌（问题 1）
    App.beginPage(page, "正在读取配置文件列表…");   // 有内容就留着，别擦
    let d = null;
    this._scanning = true;
    try {
      d = await API.files(scopeQuery(), tok.signal);
    } catch (e) {
      d = null;
    } finally {
      // ★ 必须无条件放开：被取消时如果不清，页面会**永远停在加载态**
      this._scanning = false;
    }
    if (!App.loadAlive(tok)) return;          // 已切页 → 不写 DOM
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
    // ★ P1：范围 chip 会截断，光有 label 看不全 —— 存一份完整路径给 title 用
    this._scopePath = sc.path || "";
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
      <div class="plug-notices" id="plug-notices"></div>
      <div class="editor-split">
        <div class="editor-side" id="editor-side" style="--eside-w:${sideW}px">
          ${this.sidePluginsHtml()}
          <div class="side-sep"></div>
          <!-- ★ 问题 1（2026-10-11「布局比例失衡」）：插件段与文件段之间
               原来是写死的 .side-plugins{max-height:38%}，用户没法按需分配。
               现在加一条**水平拖拽条**，与右侧那条竖直的同理。 -->
          <div class="side-vresizer" id="side-vresizer" role="separator"
               aria-orientation="horizontal" tabindex="0"
               title="上下拖动调整插件区高度（双击恢复默认）"></div>
          ${this.sideFilesHtml()}
          <!-- ★ 2026-10-13：未归类段的拖拽条（与插件段那条同一套绑定）。 -->
          <div class="side-vresizer side-vresizer-unc" id="side-unc-resizer"
               role="separator" aria-orientation="horizontal" tabindex="0"
               title="上下拖动调整「未归类」区高度（双击恢复默认）"></div>
          <div id="side-unc"></div>
        </div>
        <div class="editor-resizer" id="editor-resizer" role="separator"
             aria-orientation="vertical" title="拖动调整文件列表宽度"></div>
        <div class="editor-main" id="editor-main">${this._rightHtml || this.emptyRightHtml()}</div>
      </div>`;
    this.bindFileSearch();
    this.bindPlugSearch();
    // 问题 1：把记忆的插件段高度套上去（要在 loadSidePlugins 之前，
    // 否则插件列表先按 38% 渲染出来，再被改高度会闪一下）
    // ★ 2026-10-31：#37 折叠态下**不要**套高度，否则收起后又撑回 220px —— 折叠失效。
    const pblk = page.querySelector(".side-plugins");
    if (pblk && !this._plugCollapsed) {
      pblk.style.maxHeight = this.readPlugHeight() + "px";
    }
    // ★ 需求 4：左栏并入插件段与未归类段（配置编辑侧边栏 + 插件管理侧边栏合并）
    this.loadSidePlugins();
    this.loadSideUnclassified();
    this.bindResizer();
    this.bindSideVResizer();
    this.bindSideUncVResizer();
    const box = document.getElementById("editor-file-list");
    if (box) this.restoreScroll(box, prevTop);   // H4：还原滚动位置（已加固）

    // ★ ux A5（2026-10-10）：骨架重建完，把**正在看的那份配置**画回右侧。
    //   光有 `_rightHtml` 只是空壳（里面的选项组是 `renderGroups()` 后来
    //   填进 DOM 的，不在那段字符串里），所以还得再走一次 `render()`。
    //   ⚠ 有 `currentData` 才做；`_restoring` 防止 render→renderShell→render
    //   互相调用绕不出来。
    if (this.currentData && this._restoring !== true) {
      this._restoring = true;
      try {
        this.render(this.currentData);
      } finally {
        this._restoring = false;
      }
    }
    this.applyReadonlyState();   // 游戏在跑时：提示条 + 选项置灰
  },

  /** 右侧空状态（UI 体检 H1，2026-10-13）。
   *
   *  以前 `renderShell()` 用 `this._rightHtml || ""` 填右侧 —— 没有任何配置被
   *  打开时就是**一片空白**。而这个页面正是启动默认页，于是首次打开软件的用户
   *  看到大半屏黑块，以为软件坏了（体检报告实测截图）。
   *
   *  两种情况都落在这一条上：① 首次启动、从未打开过任何配置；
   *  ② 关掉了全部标签（`App` 那条兜底会以空数据调 `render()`）。
   *  「未配置游戏目录」是另一条独立的空态，在 `loadTree()` 里，不要混。 */
  emptyRightHtml() {
    return `
      <div class="empty-state">
        <div class="icon">📄</div>
        <div class="title">还没有打开配置文件</div>
        <div class="desc">从左侧列表选一个配置文件，或点下面的按钮打开任意配置</div>
        <button class="btn primary" onclick="openFileViaPicker()">选择配置文件…</button>
      </div>`;
  },

  /**
   * 游戏运行中的**只读视觉态**（2026-10-10，UI 报告 P0）。
   *
   * 后端本来就会拦「游戏在跑时的写操作」（E7），但界面以前**看起来照样能改**，
   * 用户改完存下去才被拒 —— 挫败感很强。状态可见原则：只读要是看得见的。
   * 这里做两件事：顶部挂一条提示条 + 把选项控件置灰（不动保存按钮，
   * 让后端那道拦截继续兜底，两层防护各司其职）。
   */
  applyReadonlyState() {
    const page = document.getElementById("page-editor");
    if (!page) return;
    const running = !!(window.App && App.gameRunning);
    // ★ 2026-10-22（用户要求）：横幅上加「允许编辑」—— 点了之后**本会话**放行，
    //   但不假装没风险：横幅换成橙色警示 + 「恢复只读」，保存前后端会先留备份。
    const allow = !!(window.App && App.editWhileRunning);
    const ro = running && !allow;
    page.classList.toggle("readonly-in-game", ro);
    let bar = document.getElementById("editor-readonly-bar");
    if (running && !bar) {
      bar = document.createElement("div");
      bar.id = "editor-readonly-bar";
      page.insertBefore(bar, page.firstChild);
    } else if (!running && bar) {
      bar.remove();
      bar = null;
    }
    if (bar) {
      bar.className = "readonly-bar" + (allow ? " readonly-bar-warn" : "");
      // ⚠ 界面是纯文本/内联 HTML，**不要写 markdown 星号**
      bar.innerHTML = allow
        ? (`<span>已允许在游戏运行时编辑：写盘可能被游戏占用而失败，`
           + `每次保存会<b>先做一份时间戳备份</b>（backups/running-save/）。</span>`
           + `<button class="btn sm" type="button"`
           + ` onclick="Editor.toggleAllowEdit(false)">恢复只读</button>`)
        : (`<span>游戏运行中：配置暂时只读。等游戏退出后再改，避免写坏正在使用的文件。</span>`
           + `<button class="btn sm" type="button"`
           + ` onclick="Editor.toggleAllowEdit(true)">允许编辑</button>`);
    }
    // 只置灰**选项区**的控件，搜索框与工具按钮不受影响（禁掉搜索很难受）
    page.querySelectorAll("#editor-scroll input, #editor-scroll select, "
      + "#editor-scroll textarea")
      .forEach((el) => { el.disabled = ro; });
  },

  /**
   * 只读横幅上的「允许编辑 / 恢复只读」（2026-10-22 用户要求）。
   *
   * 放行是**会话级**的（`App.editWhileRunning`，不写设置）：
   * 重启工具或切页后仍按"游戏在跑就只读"的默认走 —— 这个开关不该被遗忘成常态。
   */
  async toggleAllowEdit(on) {
    if (!on) {
      App.editWhileRunning = false;
      this.applyReadonlyState();
      toast("已恢复只读（游戏运行中）", "ok");
      return;
    }
    const go = await confirmDialog("允许在游戏运行时编辑",
      "游戏正在运行，现在改配置<b>可能写坏正在被占用的文件</b>，"
      + "也可能存完立刻被游戏覆盖。<br><br>"
      + "放行后每次保存都会<b>先复制一份时间戳备份</b>到 "
      + "<code>backups/running-save/</code>，出问题可以从那里找回。<br>"
      + "只在清楚风险时使用。确定允许吗？");
    if (!go) return;
    App.editWhileRunning = true;
    this.applyReadonlyState();
    toast("已允许编辑（游戏运行中：保存前会自动备份）", "warn");
  },

  // ---- A（2026-10-08）：左侧栏可拖宽 + 本地记忆 ----
  // 只做**右边缘**（列表与编辑区之间的那条分界）：拖它 = 调整列表宽度，
  // 语义明确。列表的**左边缘**是面板与页面留白之间的外边，拖它没有可调目标
  // （左边没有别的东西可伸缩），所以不做，也没有横向拖拽条。
  SIDE_W_KEY: "d2rl.editorSideWidth",
  /* ★ 问题 2（2026-10-11）：200px 装不下「开关 + 名称 + 四个 26px 按钮」，
     名称会被压到只剩几个字、按钮被迫换行。现在抬到 240 —— 这是「名称至少
     能看清 + 按钮不换行」的实际下限。旧记忆值（200）会被自动钳上来，
     不用清 localStorage。 */
  SIDE_W_MIN: 240,
  /* ★ 2026-10-11（二轮问题 2）：**上限已按用户要求移除**。
     旧的 SIDE_W_MAX=600 / SIDE_W_MAIN_MIN=320 钳制删掉 —— 用户反馈
     「有小上限与不能拖没本质区别」。现在宽度只受窗口物理宽度约束
     （sideWidthCap = 视口宽 - 8px），想拖多宽拖多宽；拖过头了用
     「恢复默认布局」一键回来。 */

  /* ---- 侧栏垂直方向（问题 1，2026-10-11）----
   * 插件段高度的**记忆键**与下限。★ 2026-10-11（二轮）：旧的
   * SIDE_H_MAX_RATIO=0.7（最多占侧栏 70%）也删了 —— 同一条反馈：
   * 有上限就不是自由拖拽。现在垂直方向同样只受物理边界约束。 */
  SIDE_H_KEY: "d2rl.editorPlugHeight",
  SIDE_H_MIN: 72,      /* 至少留得下一行插件 + 标题 */
  SIDE_H_DEFAULT: 220,
  /* ★ 2026-10-13（用户实测反馈）：未归类区原来高度由内容决定、被 34% 封顶，
     实测只有两行高并出现内滚动，而且**没有任何拖拽件**。
     现在给它独立的高度记忆键与默认高度，拖拽条复用同一套绑定（见 _bindSplitDrag）。 */
  SIDE_UNC_KEY: "d2rl.editorUncHeight",
  SIDE_UNC_MIN: 72,
  SIDE_UNC_DEFAULT: 180,

  /** 侧栏宽度上限 = 视口宽 − 8px（★ 二轮问题 2：不再有 600 的业务上限）。
   *  只挡「拖出窗口外」这种物理上无意义的值。 */
  sideWidthCap() {
    const w = window.innerWidth
      || (document.documentElement && document.documentElement.clientWidth)
      || 0;
    return Math.max(this.SIDE_W_MIN, w - 8);
  },

  /** 读回记忆宽度：非法/缺失 → 默认 300，并**钳制**到 [MIN, 当前上限]。 */
  readSideWidth() {
    let v = 0;
    try { v = parseInt(localStorage.getItem(this.SIDE_W_KEY), 10); } catch (e) {}
    if (!v) v = 300;
    return Math.max(this.SIDE_W_MIN, Math.min(this.sideWidthCap(), v));
  },

  /** 记到本地（下一句就重开也保得住）。 */
  saveSideWidth(w) {
    try { localStorage.setItem(this.SIDE_W_KEY, String(w)); } catch (e) {}
  },

  /** 插件段高度的**当前上限** = 侧栏高度 − 8px
   * （★ 二轮问题 2：旧的「70% 封顶」已删，自由拖到占满侧栏也行）。 */
  plugHeightCap() {
    const side = document.getElementById("editor-side");
    const h = (side && side.clientHeight) || 0;
    if (!h) return 800;
    return Math.max(this.SIDE_H_MIN, h - 8);
  },

  /** 读回插件段高度：非法/缺失 → 默认 220px，并**钳制**到 [MIN, 上限]。 */
  readPlugHeight() {
    let v = 0;
    try { v = parseInt(localStorage.getItem(this.SIDE_H_KEY), 10); } catch (e) {}
    if (!v) v = this.SIDE_H_DEFAULT;
    return Math.max(this.SIDE_H_MIN, Math.min(this.plugHeightCap(), v));
  },

  savePlugHeight(h) {
    try { localStorage.setItem(this.SIDE_H_KEY, String(h)); } catch (e) {}
  },

  /** 未归类段的当前上限 = 侧栏高度 − 插件段高度 − 140（给文件段留出空间）。 */
  uncHeightCap() {
    const side = document.getElementById("editor-side");
    const h = (side && side.clientHeight) || 0;
    if (!h) return 400;
    const rest = h - this.readPlugHeight() - 140;
    return Math.max(this.SIDE_UNC_MIN, rest);
  },

  readUncHeight() {
    let v = 0;
    try { v = parseInt(localStorage.getItem(this.SIDE_UNC_KEY), 10); } catch (e) {}
    if (!v) v = this.SIDE_UNC_DEFAULT;
    return Math.max(this.SIDE_UNC_MIN, Math.min(this.uncHeightCap(), v));
  },

  saveUncHeight(h) {
    try { localStorage.setItem(this.SIDE_UNC_KEY, String(h)); } catch (e) {}
  },

  /** 未归类段为空时，整段（连同它上面那条拖拽条）都不该占位。 */
  syncUncResizer() {
    const rz = document.getElementById("side-unc-resizer");
    const blk = document.querySelector("#editor-side .side-unc");
    if (rz) rz.hidden = !blk;
  },

  /**
   * ★ 二轮问题 2（2026-10-11）：恢复默认布局。
   *
   * 上下限删掉之后，用户可以把侧栏拖到几乎整窗宽、插件段拖到占满侧栏 ——
   * 自由是有代价的：拖过头想回来得有个「一键归位」。这里清掉两个记忆键，
   * 再整体重画骨架（宽度走 readSideWidth() 的默认 300），插件段高度
   * 复位 SIDE_H_DEFAULT。放在工具条上，与「刷新」并排，随手可点。
   */
  resetLayout() {
    try {
      localStorage.removeItem(this.SIDE_W_KEY);
      localStorage.removeItem(this.SIDE_H_KEY);
      localStorage.removeItem(this.SIDE_UNC_KEY);
    } catch (e) { /* 清不掉记忆键也要继续把界面复位 */ }
    this.renderShell();   // 重画时宽度/高度都会从本地读回 = 默认值
    const blk = document.querySelector("#page-editor .side-plugins");
    if (blk) blk.style.maxHeight = this.SIDE_H_DEFAULT + "px";
    this.savePlugHeight(this.SIDE_H_DEFAULT);
    toast("已恢复默认布局", "ok");
  },

  /**
   * 通用「水平拖拽改高度」绑定（2026-10-13 抽出来共用）。
   *
   * 原来只有插件段一条；未归类段也要可调，于是抽成一份共用 —— 本项目吃过
   * 「同类操作各写一份、行为慢慢漂移」的亏，宁参数化不复制。
   *
   * cfg = { resizerId, blockSel, anchor, fixed, min, def, cap(), read(), save(h) }
   *
   * ⚠ anchor 必须传对：
   *   · 顶部锚定的块（插件段）：高度 = 指针Y − 块顶边（往下拖 = 变高）
   *   · 底部锚定的块（未归类段）：必须用**块底边 − 指针Y**。底部块的顶边会
   *     随高度变化而移动，用顶边算会得到「h 与自身相关」的方程（无解），
   *     拖起来数值乱跳。
   * ⚠ fixed=true 的块（未归类段）会真正占住这个高度（同时写 height 与 maxHeight）：
   *   maxHeight 单独用的话，内容比上限短时怎么拖都没反应 —— 用户会以为「拖不动」。
   *
   * 双击恢复默认；↑↓（Shift 加速）微调 —— 拖拽对键盘用户不可用，得给条路。
   * 兜底与右侧那条一致：pointercancel / 窗口 blur 都走 onUp。
   */
  _bindSplitDrag(cfg) {
    const rz = document.getElementById(cfg.resizerId);
    if (!rz) return;
    // ★ 2026-10-14：允许**重复调用**（幂等）。未归类段是「后出现的」——首次
    //   渲染外壳时它还不存在，那时 `!block` 会早退、没绑上；等导入产生未归类
    //   条目后 `renderSideUnclassified()` 重画了该段，却没有重新绑定 →
    //   拖拽/键盘微调全程没反应（真实缺陷：E2E 的 ui13b_unc_kbd_resize 报红）。
    //   所以：绑定一次后打标记；**块本身每次都用选择器现取**（该段每次重画都会
    //   换新元素，闭包里捕获旧元素会指向已脱离文档的节点）。
    if (rz.__splitBound) return;
    const getBlock = () => document.querySelector(cfg.blockSel);
    if (!getBlock()) return;              // 块还不存在：等它出现后再调一次
    rz.__splitBound = true;
    const clamp = (h) => Math.max(cfg.min, Math.min(cfg.cap(), h));
    const measure = (ev) => {
      const b = getBlock();
      if (!b) return 0;
      const r = b.getBoundingClientRect();
      return cfg.anchor === "bottom" ? (r.bottom - ev.clientY)
                                     : (ev.clientY - r.top);
    };
    const apply = (h) => {
      const b = getBlock();
      if (!b) return;
      const v = Math.round(clamp(h)) + "px";
      b.style.maxHeight = v;
      if (cfg.fixed) b.style.height = v;
    };
    const onMove = (ev) => { apply(measure(ev)); };
    const onUp = () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
      document.removeEventListener("pointercancel", onUp);
      window.removeEventListener("blur", onUp);
      document.body.classList.remove("editor-resizing");
      const b = getBlock();
      const h = b ? parseFloat(b.style.maxHeight) : NaN;
      cfg.save(Math.round(isNaN(h) ? cfg.read() : h));
    };
    rz.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      document.body.classList.add("editor-resizing");
      document.addEventListener("pointermove", onMove);
      document.addEventListener("pointerup", onUp);
      document.addEventListener("pointercancel", onUp);
      window.addEventListener("blur", onUp);
    });
    rz.addEventListener("dblclick", () => {
      apply(cfg.def);
      cfg.save(cfg.def);
    });
    rz.addEventListener("keydown", (ev) => {
      const step = ev.shiftKey ? 64 : 24;
      const b = getBlock();
      if (!b) return;
      let cur = parseFloat(b.style.maxHeight) || cfg.read();
      if (ev.key === "ArrowUp") cur -= step;
      else if (ev.key === "ArrowDown") cur += step;
      else return;
      ev.preventDefault();
      apply(cur);
      cfg.save(Math.round(clamp(cur)));
    });
  },

  /** 绑插件段下方那条**水平**拖拽条。每次 renderShell 都要重绑。 */
  bindSideVResizer() {
    this._bindSplitDrag({
      resizerId: "side-vresizer",
      blockSel: "#page-editor .side-plugins",
      anchor: "top", fixed: false,
      min: this.SIDE_H_MIN, def: this.SIDE_H_DEFAULT,
      cap: () => this.plugHeightCap(),
      read: () => this.readPlugHeight(),
      save: (h) => this.savePlugHeight(h),
    });
  },

  /** ★ 2026-10-13：未归类段上那条（同一套绑定；底部锚定 + 自己的记忆键）。 */
  bindSideUncVResizer() {
    this._bindSplitDrag({
      resizerId: "side-unc-resizer",
      blockSel: "#page-editor .side-unc",
      anchor: "bottom", fixed: true,
      min: this.SIDE_UNC_MIN, def: this.SIDE_UNC_DEFAULT,
      cap: () => this.uncHeightCap(),
      read: () => this.readUncHeight(),
      save: (h) => this.saveUncHeight(h),
    });
  },

  /** 绑右边缘拖拽。**每次 renderShell 都要重绑**（整页 innerHTML 被换掉了）。
   *
   *  约束：
   *    ① 拖拽条是 `.file-row` **之外的独立元素** → 不会触发 `openFromTreeByIndex`；
   *    ② 拖动期间给 `<body>` 加 `.editor-resizing`（`user-select:none`）→ 不选文本；
   *    ③ 宽度**钳制**在 [SIDE_W_MIN, 视口宽−8]，拖不出窗口；
   *    ④ ★兜底：`pointerup` 万一没送达（拖出窗口/切走再松手）也要解绑 + 摘掉
   *       `.editor-resizing`，否则残留的 `user-select:none` 会让整页选不中文字，
   *       用户会以为「卡住了」。所以 `pointercancel`（触控/触笔被系统取消）与
   *       窗口 `blur`（拖出窗口后失焦）都走同一个 `onUp`。
   */
  bindResizer() {
    const rz = document.getElementById("editor-resizer");
    const side = document.getElementById("editor-side");
    if (!rz || !side) return;
    // 拖拽上限跟窗口走（窄窗下别把主区挤没了）—— 见 sideWidthCap()
    const clamp = (w) => Math.max(this.SIDE_W_MIN,
                                  Math.min(this.sideWidthCap(), w));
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
   * ⚠ 这段说明写在模板字符串**外面**：反引号里的 `//` 只是普通字符，
   * 会被整段当正文渲染到页面上（本项目已犯过两次，用户两次截图反馈）。
   */
  fileSearchHtml() {
    return `
      <div class="file-search-row">
        <div class="search-box file-search">
          ${icon("search")}
          <input type="text" id="editor-file-search" autocomplete="off"
                 placeholder="搜索配置文件…"
                 value="${esc2(this.fileFilter)}">
        </div>
        <button class="btn sm" id="btn-translate-names"
                title="把当前列表里还没翻译的配置名翻成中文（只翻点得着的、缓存里没有的那些）"
                onclick="Editor.translateNames()">${icon("globe")} 翻译文件名</button>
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
   *  ⚠ 必须与后端 `_cached_name_tr` 的输入**逐字符一致** ——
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
        toast("翻译引擎未配置或不可达", "warn");
        return;
      }
      await this.loadTree(true);
      toast("已翻译 " + (r.translated || 0) + " 个", "ok");
    } catch (e) {
      toast("翻译引擎未配置或不可达", "warn");
    } finally {
      if (btn) { btn.disabled = false; btn.innerHTML = `${icon("globe")} 翻译文件名`; }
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
    this.restoreScroll(box, top);
  },

  /**
   * 还原滚动位置（2026-10-11 加固）。
   *
   * 历史修复（H4）是在 `innerHTML` 重建后**同步**写回 `box.scrollTop = top`。
   * 这在内容不高时够用，但**内容一高就不可靠**：
   * `innerHTML` 刚写完时布局尚未重算，容器可滚动范围可能还是旧的，
   * 此时赋一个超出范围的值会被浏览器**静默钳到 0** —— 表现就是
   * 「点一个文件，下面一大半的配置列表莫名跳回顶部」。
   *
   * 所以这里**立即 + 下一帧**各还原一次：第一次覆盖同步可用的场景，
   * 第二次兜住布局稳定之后的真实位置。
   */
  restoreScroll(box, top) {
    if (!box || !top) return;
    try { box.scrollTop = top; } catch (e) { /* 元素可能已被换掉 */ }
    requestAnimationFrame(() => {
      if (box.isConnected) {
        try { box.scrollTop = top; } catch (e) { /* 同上 */ }
      }
    });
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
    // ⚠ 顺序必须与插件管理 / 插件库两页**一致**（2026-10-07 统一三页工具条）：
    //   [搜索] → 主操作(primary) → 全部启用 → 全部关闭 → 打开当前文件夹
    //   → 刷新 → [各页次要] → spacer → 范围 chip
    // 本页没有批量按钮与搜索框（搜索在左侧文件列表上方），所以是
    //   主操作 → 打开当前文件夹 → 刷新 → spacer → 范围 chip
    // ★ 范围 chip 原在**最左边**，另两页在**最右边** —— 位置统一到右边。
    return `
      <div class="toolbar" title="左栏同时管插件与配置文件，这里是页面级操作">
        <!-- ★ 需求 4：左栏已并入**插件**，所以插件的批量操作也搬到这一页 ——
             一处办完，不用为了「全启用」再切回插件管理页。复用 Plugins 的实现，
             不另写一套。 -->
        <button class="btn" onclick="Plugins.addFlow()"
                title="添加插件到当前范围">＋ 插件</button>
        <button class="btn" onclick="Plugins.enableAll()">全启用</button>
        <button class="btn" onclick="Plugins.disableAll()">全关闭</button>
        <div class="side-sep-v"></div>
        <button class="btn primary" onclick="openFileViaPicker()">选择其它文件…</button>
        <button class="btn" id="btn-open-folder-config" onclick="Editor.openFolder()">打开当前文件夹</button>
        <button class="btn" onclick="Editor.loadTree(true)">刷新</button>
        <button class="btn" onclick="Editor.resetLayout()"
                title="左栏宽度、插件区高度恢复默认（拖拽自由调整后可一键归位）">恢复默认布局</button>
        <div class="spacer"></div>
        <span class="scope-chip" title="${esc2(this._scopePath || this._scopeLabel || "-")}"
          >范围：${esc2(this._scopeLabel || "-")}</span>
      </div>`;
  },

  /**
   * 左栏「插件」段（需求 4）。
   *
   * 与插件管理页**同一个接口**（`API.getPlugins(scopeQuery())`）——
   * 不另造数据源，所以两页看到的启停状态永远一致，不存在「这边关了那边还亮」。
   * 加载失败只在本段显示错误，不影响下面的文件列表。
   */
  sidePluginsHtml() {
    // ★ 二轮问题 3（2026-10-11）：补上搜索框（旧插件管理页有、合并时丢了）。
    //   输入框在 side-plug-list **外面** —— 过滤只重画列表，不重建输入框，
    //   打字焦点不丢（与文件搜索 bindFileSearch 同构）。
    return `<div class="side-block side-plugins${this._plugCollapsed ? " collapsed" : ""}">
      <div class="side-title">
        <!-- ★ 2026-10-31（UI 审核 #37）：插件段可折叠。
             探针实测：左栏 300px × 464px 高，插件段拿走 220px（19 个插件只看得见 4 行），
             文件段只剩 217px（24 个文件只看得见 3 行）—— 两段互相挤，都不好用。
             折叠插件段后，文件段能吃到 430+px（约 11 行）。
             折叠是**会话级**的（不写 localStorage）：它是一次性的临时取舍，
             不该被记成"永久偏好"（记忆里已经踩过"开关被遗忘成常态"）。 -->
        <button class="side-tgl" type="button" id="side-tgl-plugins"
                onclick="Editor.togglePlugSide()"
                title="${this._plugCollapsed ? "展开插件列表" : "折叠插件列表（把高度让给下面的文件列表）"}"
                aria-expanded="${this._plugCollapsed ? "false" : "true"}"
                >${this._plugCollapsed ? "▸" : "▾"}</button>
        插件<span class="side-count" id="side-plug-n"></span>
      </div>
      <div class="search-box side-plug-search">
        ${icon("search")}
        <input type="text" id="side-plug-search" autocomplete="off"
               placeholder="搜索插件…" value="${esc2(this._plugSearch || "")}">
      </div>
      <div class="side-list" id="side-plug-list">
        <div class="side-loading">读取中…</div>
      </div>
    </div>`;
  },

  /** ★ 二轮问题 3：插件搜索框的输入监听（renderShell 每次重绑）。 */
  bindPlugSearch() {
    const inp = document.getElementById("side-plug-search");
    if (!inp) return;
    inp.addEventListener("input", () => {
      this._plugSearch = inp.value;
      this.renderSidePlugins(this._plugRows || []);
    });
  },

  /**
   * 折叠 / 展开左栏的插件段（2026-10-31，UI 审核 #37）。
   *
   * 为什么要有：左栏固定 300px 宽、可用高约 464px，插件段与文件段**互相挤** ——
   * 实测插件段 220px（19 个插件见 4 行）、文件段 217px（24 个文件见 3 行）。
   * 想认真翻文件列表时，得先去拖那条 vresizer，很别扭。点一下标题把它收起来，
   * 文件段立刻吃到 430+px。
   *
   * 状态是**会话级**的（挂在 Editor 上，不写 localStorage）：这是一次性的临时取舍，
   * 不该被记成永久偏好（本项目已踩过"放行开关被遗忘成常态"的坑）。
   */
  togglePlugSide() {
    this._plugCollapsed = !this._plugCollapsed;
    const blk = document.querySelector("#page-editor .side-plugins");
    if (blk) {
      blk.classList.toggle("collapsed", !!this._plugCollapsed);
      // 展开时把记忆高度套回去；折叠时清掉内联 max-height，让它缩到标题高度
      blk.style.maxHeight = this._plugCollapsed
        ? "" : (this.readPlugHeight() + "px");
    }
    const btn = document.getElementById("side-tgl-plugins");
    if (btn) {
      btn.textContent = this._plugCollapsed ? "▸" : "▾";
      btn.title = this._plugCollapsed
        ? "展开插件列表" : "折叠插件列表（把高度让给下面的文件列表）";
      btn.setAttribute("aria-expanded", this._plugCollapsed ? "false" : "true");
    }
    // 折叠后插件段不再显示列表，但搜索框要一起收起（见 CSS 的 .collapsed 规则）
  },

  /**
   * 插件段内容。行内一律用**下标寻址**（血泪线①），并且下标直接对应
   * `Plugins.plugins` —— 改名/关联/挪库/删除这几个方法都按它的下标取数据。
   *
   * ★ 二轮问题 3（2026-10-11）：
   *   ① 支持 `_plugSearch` 过滤（匹配文件名 / 译名 / 插件 id / 摘要）；
   *   ② 名称两行对照：上行译名（display_name），下行**原文件名**小字 ——
   *     旧插件页的「译名大字 + 文件名小字」在合并时丢了，用户点名要回；
   *   ③ 当前在右侧详情里看着的插件行加 `sel` 高亮。
   */
  renderSidePlugins(plugins) {
    this._plugRows = plugins || [];
    const host = document.getElementById("side-plug-list");
    const cnt = document.getElementById("side-plug-n");
    if (!host) return;
    if (cnt) cnt.textContent = this._plugRows.length ? String(this._plugRows.length) : "";
    if (!this._plugRows.length) {
      host.innerHTML = `<div class="side-empty">该范围没有插件</div>`;
      return;
    }
    const kw = (this._plugSearch || "").trim().toLowerCase();
    const hit = (p) =>
      p.name.toLowerCase().includes(kw) ||
      (p.display_name || "").toLowerCase().includes(kw) ||
      (p.plugin_id || "").toLowerCase().includes(kw) ||
      (p.summary || "").toLowerCase().includes(kw);
    const rows = kw ? this._plugRows.filter(hit) : this._plugRows;
    if (!rows.length) {
      host.innerHTML = `<div class="side-empty">没有匹配「${esc2(kw)}」的插件</div>`;
      return;
    }
    host.innerHTML = rows.map((p) => {
      const i = this._plugRows.indexOf(p);
      const sub = (p.display_name && p.display_name !== p.name)
        ? `<span class="side-plug-sub" title="文件名：${esc2(p.name)}">${escHl(p.name, this._plugSearch)}</span>`
        : "";
      // ★ 2026-10-13（B1 定位分化，用户拍板）：编辑页侧栏**只留「开关 + 打开配置」**。
      //   行内四按钮（改名/关联/挪库/删除）与右侧详情卡全部撤掉 —— 那些是
      //   「管理」动作，归插件管理页（全量操作台）。两页职责不再重叠。
      //   点名字与点按钮是同一个动作（都走 Plugins.openConfigByIndex），
      //   不是为了省事复制两条链路。
      //   ⚠ 没关联配置的插件不显示按钮（避免「点了没反应」的死按钮）。
      return `
      <div class="side-item side-plug${p.enabled ? " on" : ""}">
        <span class="switch ${p.enabled ? "on" : ""}" role="switch"
              tabindex="0" aria-checked="${p.enabled ? "true" : "false"}"
              title="${p.enabled ? "点击禁用" : "点击启用"}"
              onclick="Editor.sideTogglePlugin(${i})"
              onkeydown="if(event.key===' '||event.key==='Enter')Editor.sideTogglePlugin(${i})"
              ><span class="knob"></span></span>
        <span class="side-plug-info">
          <span class="side-name${p.config_path ? " can-open" : ""}"
                title="${esc2(p.path || p.name || "")}${p.config_path ? "（点开打开配置）" : ""}"
                data-tip="${esc2(p.path || p.name || "")}${p.config_path ? "（点开打开配置）" : ""}"
                ${p.config_path ? `onclick="Plugins.openConfigByIndex(${i})"` : ""}
                >${escHl(p.display_name || p.name, this._plugSearch)}</span>${sub}
        </span>
        ${p.config_path ? `<button class="btn-icon side-open" title="打开配置文件（编辑标签页）"
              data-tip="打开它的配置文件（开成编辑标签页）"
              onclick="Plugins.openConfigByIndex(${i})">${icon("file")}</button>` : ""}
      </div>`;
    }).join("");
  },

  /** 左栏「可编辑配置文件」段（就是原来的文件列表，收拢成一段）。 */
  sideFilesHtml() {
    return `<div class="side-block side-files">
      <div class="file-list-title">${esc2(this._scopeLabel || "-")} 下共
        ${(this._tree || []).length} 个可编辑文件</div>
      ${this.fileSearchHtml()}
      <div class="scroll-area" id="editor-file-list">${this.treeRowsHtml()}</div>
    </div>`;
  },

  /**
   * 「未归类」段：对**未能自动识别关联关系**的文件，按类型小分类归集，
   * 并允许人工分配到某个插件（需求 4 后半句）。
   *
   * 数据来自 `GET /api/library/unclassified`（按来源包 → 类型分组）。
   * 行内仍走**下标寻址**：文件名与来源路径都可能带引号/反斜杠。
   */
  async loadSideUnclassified() {
    const host = document.getElementById("side-unc");
    if (!host) return;
    try {
      const r = await API.getUnclassified();
      this._uncData = r.groups || [];
    } catch (e) {
      this._uncData = [];
      host.innerHTML = `<div class="side-block side-unc">
        <div class="side-title">未归类</div>
        <div class="side-empty">读取失败：${esc2(errText(e))}</div></div>`;
      return;
    }
    this.renderSideUnclassified();
  },

  renderSideUnclassified() {
    const host = document.getElementById("side-unc");
    if (!host) return;
    const gs = this._uncData || [];
    if (!gs.length) { host.innerHTML = ""; this.syncUncResizer(); return; }
    // 分配目标 = 插件（用左栏已加载的插件列表；没加载出来时退化成全部库条目）
    const targets = (this._plugRows || []).map(p => p.display_name || p.name);
    const flat = [];
    const itemHtml = (g, it) => {
      const i = flat.length;
      flat.push({source: g.source, name: it.name});
      return `<span class="unc-item">
        <span class="unc-name" title="${esc2(it.name)}">${esc2(it.name)}</span>
        <select class="input-str unc-sel"
          onchange="Editor.sideAssignUnc(${i}, this)">
          <option value="">分配给…</option>
          ${targets.map(t => `<option value="${esc2(t)}">${esc2(t)}</option>`).join("")}
        </select>
      </span>`;
    };
    this._uncFlat = flat;
    host.innerHTML = `
      <div class="side-block side-unc">
        <div class="side-title">未归类<span class="side-count">${
          gs.reduce((n, g) => n + g.total, 0)}</span></div>
        <div class="side-hint">没能自动识别归属，可手动分配到插件</div>
        ${gs.map(g => `
          <div class="unc-src" title="${esc2(g.source)}">${esc2(
            uncSourceLabel(g.source))}</div>
          ${g.groups.map(grp => `
            <div class="unc-kind">
              <span class="unc-kind-label">${esc2(grp.kind_label)}</span>
              ${grp.items.map(it => itemHtml(g, it)).join("")}
            </div>`).join("")}
        `).join("")}
      </div>`;
    // ★ 2026-10-13：把记忆的高度套上去（拖拽条写的就是这两个属性），
    //   并同步拖拽条显隐（这段为空时整段连同拖拽条一起收掉）。
    const blk = host.querySelector(".side-unc");
    if (blk) {
      const h = this.readUncHeight();
      blk.style.height = h + "px";
      blk.style.maxHeight = h + "px";
    }
    // ★ 2026-10-14：这里必须**补绑**一次拖拽条。未归类段是「后出现」的：
    //   renderShell 首次跑时它还不存在 → bindSideUncVResizer 早退没绑上；
    //   等导入产生条目、这段被画出来之后，若不补绑，拖拽/键盘微调全程无反应
    //   （E2E 的 ui13b_unc_kbd_resize 就是这么报红的）。
    this.bindSideUncVResizer();
    this.syncUncResizer();
  },

  // 来源包文案统一走 app.js 的全局 uncSourceLabel()（编辑页与库页共用一份，
  // 避免两处各写一份、行为漂移）。

  _uncAt(i) { return (this._uncFlat || [])[i] || null; },

  /** 人工分配：失败必须如实说，并把下拉选回空值（别留「看着生效了」的假象）。 */
  async sideAssignUnc(i, selEl) {
    const it = this._uncAt(i);
    if (!it || !selEl.value) return;
    const target = selEl.value;
    selEl.disabled = true;
    try {
      await API.assignUnclassified(it.source, it.name, target);
      toast(`已把 ${it.name} 分配给 ${target}`, "ok");
      await this.loadSideUnclassified();
    } catch (e) {
      toast("分配失败：" + errText(e), "error");
      selEl.value = "";
      selEl.disabled = false;
    }
  },

  /**
   * 左栏插件开关。
   *
   * ★ 2026-10-11 修的真实缺陷：这里原来直接调 `API.togglePlugin(p.name)`，
   *   **漏了第二个参数 `enable`**。而 `API.togglePlugin` 的签名是
   *   `(name, enable, scope, onConflict)` —— `enable` 是后端的**必填字段**，
   *   `undefined` 会被 JSON 序列化直接丢掉，于是后端报
   *   「操作失败：enable不合法：缺少必填项」。**开关完全点不动。**
   *
   * 现在改为复用 `Plugins.toggle(name, enable)`：参数对得上，而且
   * **409 冲突（同名文件已存在且内容不同）的三选弹窗**也在那条链路里，
   * 两页行为完全一致。逻辑不重复实现。
   */
  async sideTogglePlugin(i) {
    const p = (this._plugRows || [])[i];
    if (!p) return;
    await Plugins.toggle(p.name, !p.enabled);
    await this.loadSidePlugins();
  },

  // ★ 2026-10-13（B1 定位分化）：原 `sideOpenPlugin()` ——
  //   点插件名在右栏弹出「全量详情卡」（大小/时间/id/来源/摘要 + 五个操作按钮）——
  //   已**整体移除**：行内四按钮与详情卡都是「管理」动作，归插件管理页
  //   （那里本来就有同样的详情与按钮，还更全）。侧栏只留「开关 + 打开配置」。
  //   被撤掉的是「同屏看详情」这个交互，能力本身一个没少。

  async loadSidePlugins() {
    const host = document.getElementById("side-plug-list");
    if (!host) return;
    try {
      const d = await API.getPlugins(scopeQuery());
      // ★ 关键：写进 **`Plugins.plugins`**（共享那一份），不另存 `_plugRows` ——
      //   改名 / 关联配置 / 挪库 / 删除这几个方法都按 `Plugins.plugins`
      //   的下标取数据。用两份数组必然索引错位（列表顺序/过滤一变就错）。
      Plugins.plugins = (d && d.plugins) || [];
      this._plugRows = Plugins.plugins;
      this.renderSidePlugins(this._plugRows);
      // 失效引用等通知也搬过来了（复用插件页那份渲染，不重写）
      const nb = document.getElementById("plug-notices");
      if (nb) nb.innerHTML = Plugins.renderNotices(d || {});
      // 插件就位后再渲染未归类 —— 分配下拉要用插件名做选项
      if ((this._uncData || []).length) this.renderSideUnclassified();
    } catch (e) {
      this._plugRows = [];
      Plugins.plugins = [];
      host.innerHTML = `<div class="side-empty">插件读取失败：${
        esc2(errText(e))}</div>`;
    }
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
        data-ctx-path="${esc2(f.path || "")}" data-ctx-name="${esc2(f.name)}"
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
    if (!cur) { toast("请先在设置里配置游戏目录", "warn"); return; }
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
      // ★ 2026-10-11（需求 5）：「标签类」数组（成一串短文本的，如
      //   pickup_categories = ["runes","gems",…]）原来是一排 62px 的小输入框，
      //   项一多就挤成一团、点不准也看不清。改成**已选项 chip + 添加框**：
      //   可点击删除、可回显、可再加 —— 每个标签都有独立的操作区。
      const isTags = !isColor && e.items.length > 0 && e.items.every(v => {
        const t = String(v == null ? "" : v).trim();
        return t.length > 0 && t.length <= 24 && !/^[-+]?\d*\.?\d+$/.test(t);
      });
      if (isTags) {
        controls = `<div class="tag-editor" data-idx="${e.idx}">
          <div class="tag-list">
            ${e.items.map((v, i) => `<span class="tag-chip" title="点铅笔改名">
              <span class="tag-txt">${this.esc(v)}</span>
              <button class="tag-btn" title="改名"
                onclick="Editor.tagEdit(${e.idx}, ${i}, this)">${icon("pencil")}</button>
              <button class="tag-btn tag-del" title="删除这一项"
                onclick="Editor.tagRemove(${e.idx}, ${i})">${icon("close")}</button>
            </span>`).join("")}
          </div>
          <div class="tag-add">
            <input type="text" class="input-str" placeholder="输入后点「添加」"
              onkeydown="if(event.key==='Enter')Editor.tagAdd(${e.idx}, this)">
            <button class="btn sm" title="添加到列表"
              onclick="Editor.tagAdd(${e.idx}, this)">添加</button>
          </div>
        </div>`;
      } else controls = `<div class="array-inputs">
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
          <button class="btn-icon" onclick="Editor.writeback(${e.idx})" title="写回选项名翻译">${icon("note")}</button>
          <button class="btn-icon" onclick="Editor.editEntry(${e.idx})" title="编辑">${icon("pencil")}</button>
          <button class="btn-icon" onclick="Editor.deleteEntry(${e.idx})" title="删除">${icon("trash")}</button>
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

  // ---- 玩家选项声明（子母结构的「母」；2026-10-31）----
  // 勾选哪些键暴露给玩家模式、起中文名、定控件类型与是否折叠进
  // 「更多选项」。保存 = 写 <数据目录>/player-options/<文件名>.json
  //（后端过 validate_decl，非法不落盘）。声明键用 section.key 全名，
  // 重名裸键（enabled 们）靠全名区分，绝不猜。

  /** 收集当前 TOML 的全部键 → [{full, key, section, vtype}]。
   *  full = section(去括号) + "." + key；顶层裸键 full = key。
   *  顶层组（section=""）排在最前，与编辑页视觉一致。 */
  _collectKeys(data) {
    const out = [];
    for (const g of ((data && data.groups) || [])) {
      let sec = (g.section || "").trim();
      if (sec.startsWith("[") && sec.endsWith("]")) sec = sec.slice(1, -1);
      for (const e of (g.entries || [])) {
        if (!e.key) continue;
        out.push({ full: sec ? sec + "." + e.key : e.key,
                   key: e.key, section: sec,
                   value: e.value, vtype: e.vtype || "string" });
      }
    }
    return out;
  },

  /** vtype/值 → 声明控件类型。数组不可暴露（返回 null）。 */
  _declTypeOf(e) {
    const v = String(e.value == null ? "" : e.value);
    if (e.vtype === "bool") return "bool";
    if (e.vtype === "number") return "number";
    if (e.vtype === "string") {
      if (/^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(v)) return "color";
      return "text";
    }
    return null;                       // array 等：不暴露
  },

  async openPlayerDecl() {
    const tab = this.currentData;
    if (!tab || !tab.path) { toast("先打开一个配置文件", "warn"); return; }
    if (tab.kind !== "toml") { toast("玩家声明目前只支持 TOML 配置", "warn"); return; }
    const baseName = (tab.path.split(/[\\/]/).pop()) || tab.path;
    const keys = this._collectKeys(tab.data);
    if (!keys.length) { toast("这份配置里没有可声明的键", "warn"); return; }

    // 现有声明回填（用户版/内置版；坏的也能进来改好）
    const prev = {}, prevAdv = {};
    let prevChoices = {};
    let prevTitle = "";
    let sourceTxt = "尚未声明";
    try {
      const r = await API.playerDeclGet(baseName);
      if (r && r.ok && r.decl) {
        prevTitle = r.decl.title || "";
        const idx = {};
        for (const g of (r.decl.groups || []))
          for (const o of (g.options || [])) idx[o.key] = { opt: o, adv: !!g.advanced };
        // 全名优先匹配，其次裸键唯一
        for (const k of keys) {
          let hit = idx[k.full];
          if (!hit) {
            const bare = Object.keys(idx).filter(x => x === k.key);
            if (bare.length === 1) hit = idx[bare[0]];
          }
          if (hit) {
            prev[k.full] = hit.opt;
            prevAdv[k.full] = hit.adv;
            if (Array.isArray(hit.opt.choices)) prevChoices[k.full] = hit.opt.choices;
          }
        }
        sourceTxt = r.source === "user" ? "正在编辑：用户声明（覆盖内置）"
                  : r.source === "builtin" ? "正在编辑：内置声明的副本（保存后成为用户声明）"
                  : "尚未声明";
      } else if (r && r.error) {
        sourceTxt = "⚠ 现有声明有问题：" + r.error;
      }
    } catch (e) { /* 拉不到就当未声明，不阻断编辑 */ }
    this._pdPrevChoices = prevChoices;

    const esc = (s) => this.esc(String(s == null ? "" : s));
    const typeOpts = (sel, dis) => ["bool", "number", "text", "select", "color"]
      .map(t => `<option value="${t}"${t === sel ? " selected" : ""}${dis ? " disabled" : ""}>${
        {bool: "开关", number: "数字", text: "文本", select: "下拉", color: "颜色"}[t]}</option>`).join("");

    let lastSec = null, i = 0;
    const rowsHtml = keys.map((k) => {
      const t = (prev[k.full] && prev[k.full].type) || this._declTypeOf(k);
      const lock = t === null;         // array 等：不可暴露
      const p = prev[k.full] || {};
      const secHead = k.section !== lastSec
        ? `<div class="decl-sec">${esc(k.section || "（顶层）")}</div>` : "";
      lastSec = k.section;
      const rid = "pd-" + (i++);
      return secHead + `
      <div class="decl-row${lock ? " pd-locked" : ""}" data-full="${esc(k.full)}">
        <input type="checkbox" class="decl-on" id="${rid}-on"${p.key ? " checked" : ""}${lock ? " disabled" : ""}
               title="${lock ? "数组类型的键暂不支持暴露给玩家" : "勾选后暴露给玩家模式"}">
        <span class="decl-full mono" title="${esc(k.full)}">${esc(k.full)}</span>
        <input type="text" class="decl-label" placeholder="中文名（必填）" value="${esc(p.label || "")}">
        <select class="decl-type"${lock ? " disabled" : ""}>${typeOpts(t || "text", lock)}</select>
        <label class="decl-adv-l"><input type="checkbox" class="decl-adv"${(prevAdv[k.full] || p.advanced) ? " checked" : ""}>高级</label>
        <input type="text" class="decl-desc" placeholder="说明（可选，给玩家的一句话）" value="${esc(p.desc || "")}">
      </div>`;
    }).join("");

    showModal(`
      <div class="modal-title">玩家选项声明 — ${esc(baseName)}</div>
      <div class="modal-body">
        <div class="decl-src">${esc(sourceTxt)}</div>
        <div class="decl-head">
          <label>插件在玩家模式里显示的名字</label>
          <input type="text" id="pd-title" value="${esc(prevTitle || baseName.replace(/\\.toml$/, ""))}">
        </div>
        <div class="decl-cols"><span></span><span>键</span><span>中文名</span><span>类型</span><span>折叠</span><span>说明</span></div>
        <div class="decl-list">${rowsHtml}</div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="Editor.deletePlayerDecl('${esc(baseName)}')">删除用户声明（回到内置）</button>
        <div class="spacer"></div>
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Editor.savePlayerDecl('${esc(baseName)}')">保存声明</button>
      </div>
    `, true, true);
  },

  async savePlayerDecl(baseName) {
    const rows = Array.from(document.querySelectorAll(".decl-row:not(.pd-locked)"));
    const title = (document.getElementById("pd-title").value || "").trim();
    const main = [], adv = [];
    let n = 0, needChoices = 0;
    for (const r of rows) {
      if (!r.querySelector(".decl-on").checked) continue;
      const label = r.querySelector(".decl-label").value.trim();
      if (!label) { toast("键 " + r.dataset.full + " 已勾选但没填中文名", "warn"); return; }
      const o = { key: r.dataset.full, label,
                  type: r.querySelector(".decl-type").value,
                  desc: r.querySelector(".decl-desc").value.trim() };
      if (o.type === "select") {
        const pc = (this._pdPrevChoices || {})[o.key];
        o.choices = Array.isArray(pc) && pc.length ? pc
          : [{ value: "", label: "（请编辑声明 JSON 补充下拉选项）" }];
        if (!pc) needChoices++;
      }
      (r.querySelector(".decl-adv").checked ? adv : main).push(o);
      n++;
    }
    if (!n) { toast("一个键都没勾：这样保存会把玩家视图清空", "warn"); return; }
    const groups = [];
    if (main.length) groups.push({ id: "main", name: "玩家选项", advanced: false, options: main });
    if (adv.length) groups.push({ id: "adv", name: "更多选项（高级）", advanced: true, options: adv });
    const decl = { version: 1, target: baseName, title: title || baseName,
                   hide_keys: [], groups };
    try {
      await API.playerDeclSave(baseName, decl);
      closeModal();
      toast(`已保存声明：${n} 个选项暴露给玩家` +
            (needChoices ? `（其中 ${needChoices} 个下拉需在声明 JSON 里补选项）` : ""), "ok");
    } catch (e) { toast("保存失败：" + errText(e), "error"); }
  },

  async deletePlayerDecl(baseName) {
    try {
      const r = await API.playerDeclDelete(baseName);
      closeModal();
      toast(r.removed ? "已删除用户声明，玩家视图回到内置版" : "本来就没有用户声明", "ok");
    } catch (e) { toast("删除失败：" + errText(e), "error"); }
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
    document.getElementById("btn-player-decl")?.addEventListener("click", () => this.openPlayerDecl());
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

  /**
   * 标签类数组的增删改（2026-10-11，需求 5）。
   *
   * 三件事都走**同一个**后端通道（`API.updateEntry(…, items)`），
   * 不另开一条路 —— 否则就会出现「chip 上改了、文件里没改」的分裂。
   */
  async _commitTags(idx, items) {
    const e = this.entry(idx);
    if (!e) return;
    try {
      await API.updateEntry(this.currentData.tab_id, idx, null, items);
      e.items = items;
      this.dirtyArrays.delete(idx);
      this.markModified();
      this.renderGroups(this.normalize(this.currentData.data));
    } catch (err) {
      toast("保存失败：" + errText(err), "error");
      this.renderGroups(this.normalize(this.currentData.data));  // 回滚显示
    }
  },

  /** 加一项。空值不干活；重复项提示而不是默默加两份。 */
  async tagAdd(idx, inputEl) {
    const box = inputEl.closest(".tag-add");
    const raw = (box?.querySelector("input")?.value || "").trim();
    if (!raw) { toast("先输入内容再添加", "warn"); return; }
    const e = this.entry(idx);
    if (!e) return;
    if (e.items.some(v => String(v).trim() === raw)) {
      toast("已经有同名的一项了", "warn");
      return;
    }
    await this._commitTags(idx, e.items.concat([raw]));
  },

  /** 删一项。 */
  async tagRemove(idx, itemIdx) {
    const e = this.entry(idx);
    if (!e || itemIdx < 0 || itemIdx >= e.items.length) return;
    await this._commitTags(idx, e.items.filter((_, i) => i !== itemIdx));
  },

  /** 改名：直接把 chip 上的文字变成输入框，回车/失焦提交。 */
  tagEdit(idx, itemIdx, btnEl) {
    const chip = btnEl.closest(".tag-chip");
    const txt = chip?.querySelector(".tag-txt");
    if (!chip || !txt) return;
    if (chip.querySelector("input")) return;          // 已经在编辑了
    const old = txt.textContent;
    const inp = document.createElement("input");
    inp.type = "text";
    inp.className = "input-str tag-edit-input";
    inp.value = old;
    chip.replaceChild(inp, txt);
    inp.focus();
    inp.select();
    const finish = async (save) => {
      const v = inp.value.trim();
      const e = this.entry(idx);
      if (save && v && v !== old && e) {
        const items = e.items.slice();
        items[itemIdx] = v;
        await this._commitTags(idx, items);
      } else {
        this.renderGroups(this.normalize(this.currentData.data));
      }
    };
    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") { ev.preventDefault(); finish(true); }
      if (ev.key === "Escape") { ev.preventDefault(); finish(false); }
    });
    inp.addEventListener("blur", () => finish(true));
  },

  async commitArray(idx) {
    const e = this.entry(idx);
    if (!e) return;
    const card = document.querySelector(`.entry-card[data-idx="${idx}"]`);
    const inputs = card ? Array.from(card.querySelectorAll(".array-inputs input")) : [];
    if (inputs.some(i => i.classList.contains("invalid"))) {
      toast("数组里还有非法数字，未保存", "warn");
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
        <div class="pick-preview" id="pick-preview"
             style="background:${cur};color:${Editor.inkOn(cur)}">预览</div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Editor.applyColor(${idx})">应用</button>
      </div>
    `);
    // ★ P2 A2：预览块的文字色以前**写死 #fff** —— 用户挑白/浅黄时，
    //   「预览」两个字就白底白字看不见了。改成按底色亮度自动选黑/白。
    const paint = (hex) => {
      const pv = document.getElementById("pick-preview");
      if (!pv) return;
      pv.style.background = hex;
      pv.style.color = Editor.inkOn(hex);
    };
    const sync = (hex) => {
      document.getElementById("pick-hex").value = hex;
      document.getElementById("pick-custom").value = hex;
      paint(hex);
    };
    document.querySelectorAll("#palette .swatch-btn").forEach(b =>
      b.addEventListener("click", () => sync(b.dataset.color)));
    document.getElementById("pick-custom").addEventListener("input", ev => sync(ev.target.value));
    document.getElementById("pick-hex").addEventListener("input", ev => {
      const v = ev.target.value.trim();
      if (/^#[0-9a-fA-F]{6}$/.test(v)) {
        paint(v);
        document.getElementById("pick-custom").value = v;
      }
    });
  },

  /**
   * 给定底色，返回该用**深字还是浅字**（P2 A2）。
   *
   * 以前调色盘预览的文字色写死 `#fff` —— 用户挑白色/浅黄时，
   * 「预览」两个字就白底白字，**直接看不见**。
   * 用相对亮度（WCAG 那套）判断：亮底配深字、暗底配浅字。
   * 阈值取 0.55 而不是 0.5，是让「中等亮度」也倾向深字 ——
   * 深字配中等亮度底色的对比度普遍更好。
   *
   * @param {string} hex `#rgb` 或 `#rrggbb`
   * @returns {string} `#1f2430`（深）或 `#ffffff`（浅）
   */
  inkOn(hex) {
    let h = String(hex || "").trim().replace(/^#/, "");
    if (h.length === 3) h = h.split("").map(c => c + c).join("");
    if (!/^[0-9a-fA-F]{6}$/.test(h)) return "#1f2430";
    const ch = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
    const lin = ch.map(c => (c <= 0.03928 ? c / 12.92
                                  : Math.pow((c + 0.055) / 1.055, 2.4)));
    const L = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    return L > 0.55 ? "#1f2430" : "#ffffff";
  },

  async applyColor(idx) {
    const e = this.entry(idx);
    if (!e) return;
    const hex = (document.getElementById("pick-hex").value || "").trim();
    if (!/^#[0-9a-fA-F]{6}$/.test(hex)) {
      toast("颜色格式需为 #RRGGBB", "warn");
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
    if (!key) { toast("选项名不能为空", "warn"); return; }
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
    if (!key) { toast("选项名不能为空", "warn"); return; }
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
      toast("翻译服务连接失败，界面显示原文", "warn");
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
            toast("翻译未完成：" + (msg.msg || "引擎错误") + "（界面继续显示原文）", "warn");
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
    if (!text) { toast("请先翻译该选项名，再写回", "warn"); return; }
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
      toast(missing > 0 ? "还没有选项名翻译，请先翻译" : "没有可写回的翻译", "warn");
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
    if (!cur) { toast("请先在设置里配置游戏目录", "warn"); return; }
    const sep = cur.path.indexOf("\\") >= 0 ? "\\" : "/";
    await window.openFile(cur.path + sep + "config" + sep + "d2rloader.toml", cur.key);
  },
};

window.Editor = Editor;
