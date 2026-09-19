// ===== 配置编辑页 =====
// 应用内调色板色值（避免依赖系统级 <input type=color> 对话框）
const COLOR_PALETTE = [
  "#ff0000", "#ff7f00", "#ffff00", "#00ff00", "#00ffff", "#0000ff",
  "#7f00ff", "#ff00ff", "#ffffff", "#c0c0c0", "#808080", "#000000",
];

const Editor = {
  currentData: null,
  searchFilter: "",
  ws: null,
  translateFailed: false,   // 引擎故障时只提示一次，避免刷屏
  dirtyArrays: new Set(),   // 已改动未落库的数组行索引

  render(tabData) {
    this.currentData = tabData;
    this.dirtyArrays.clear();   // 重新渲染 = DOM 与后端一致，清空待提交标记
    const data = tabData.data;
    const page = document.getElementById("page-editor");

    if (!data || !data.groups) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">📄</div>
          <div class="title">未打开配置文件</div>
          <div class="desc">从插件列表点「配置」，或直接打开一个配置文件</div>
          <button class="btn primary" onclick="openFileViaPicker()">打开配置文件</button>
        </div>`;
      return;
    }

    page.innerHTML = `
      <div class="toolbar">
        <div class="search-box">
          <span>🔍</span>
          <input type="text" id="editor-search" placeholder="搜索选项/注释/值..." value="${this.esc(this.searchFilter)}">
        </div>
        <button class="btn" onclick="undoCurrent()">↶ 撤销</button>
        <button class="btn primary" onclick="saveCurrent()">💾 保存</button>
        <button class="btn" onclick="saveAsCurrent()" title="另存为 (Ctrl+Shift+S)">📄 另存为</button>
        <div class="spacer"></div>
        <button class="btn" id="btn-translate-all">🌐 翻译全部</button>
        <button class="btn" id="btn-writeback-all">📝 写回全部</button>
      </div>
      <div class="scroll-area" id="editor-scroll"></div>
    `;

    this.renderGroups(data);
    this.bindToolbar();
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
      html += `<div class="group-section" data-group="${sectionName}">`;
      html += `<div class="group-header" onclick="Editor.toggleGroup(this)">
        <span class="arrow">▼</span>
        <span>${sectionName}</span>
        <span class="count">${entries.length} 项</span>
      </div>`;
      html += `<div class="group-entries">`;

      for (const e of entries) html += this.renderEntry(e);

      const lastIdx = group.entries.length
        ? group.entries[group.entries.length - 1].idx + 1 : 0;
      html += `<div class="add-entry-hint" onclick="Editor.addEntry(${lastIdx})">＋ 在此组新增选项</div>`;
      html += `</div></div>`;
    }
    scroll.innerHTML = html;
  },

  renderEntry(e) {
    let cardClass = "entry-card";
    let controls = "";

    if (e.vtype === "bool") {
      const isOn = ["true", "yes", "on"].includes(String(e.value).toLowerCase());
      cardClass += isOn ? " bool-on" : " bool-off";
      controls = `<div class="switch ${isOn ? "on" : ""}" title="点击切换"
        onclick="Editor.toggleBool(${e.idx})"><div class="knob"></div></div>`;
    } else if (e.vtype === "number") {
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
      <button class="btn sm" title="翻译选项名" onclick="Editor.translateOne('key', ${e.idx})">译</button>
    </div>`;
    if (e.tr_key) {
      keyHtml += `<div class="entry-key-translation">${this.esc(e.tr_key)}</div>`;
    }

    return `<div class="${cardClass}" data-idx="${e.idx}">
      ${commentHtml}
      <div class="entry-row">
        ${keyHtml}
        <div class="entry-controls">${controls}</div>
        <div class="entry-actions">
          <button class="btn-icon" onclick="Editor.writeback(${e.idx})" title="写回选项名翻译">📝</button>
          <button class="btn-icon" onclick="Editor.editEntry(${e.idx})" title="编辑">✏</button>
          <button class="btn-icon" onclick="Editor.deleteEntry(${e.idx})" title="删除">🗑</button>
        </div>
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
  },

  markModified() {
    App.tabs.get(App.currentTab).modified = true;
    renderTabList();
    updateStatus();
  },

  // ---- 布尔切换 ----
  async toggleBool(idx) {
    const e = this.entry(idx);
    if (!e) return;
    const newVal = ["true", "yes", "on"].includes(String(e.value).toLowerCase()) ? "false" : "true";
    try {
      await API.updateEntry(this.currentData.tab_id, idx, newVal);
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
        await API.updateEntry(this.currentData.tab_id, idx, input.value);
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
        await API.updateEntry(this.currentData.tab_id, idx, input.value);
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
};

window.Editor = Editor;
