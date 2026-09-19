// ===== 配置编辑页 =====
const Editor = {
  currentData: null,
  searchFilter: "",

  render(tabData) {
    this.currentData = tabData;
    const data = tabData.data;
    const page = document.getElementById("page-editor");

    if (!data || !data.groups) {
      page.innerHTML = `<div class="empty-state"><div class="icon">📄</div><div class="title">未打开配置文件</div></div>`;
      return;
    }

    page.innerHTML = `
      <div class="toolbar">
        <div class="search-box">
          <span>🔍</span>
          <input type="text" id="editor-search" placeholder="搜索选项/注释/值..." value="${this.searchFilter}">
        </div>
        <button class="btn" onclick="undoCurrent()">↶ 撤销</button>
        <button class="btn primary" onclick="saveCurrent()">💾 保存</button>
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

      for (const e of entries) {
        html += this.renderEntry(e);
      }

      html += `<div class="add-entry-hint" onclick="Editor.addEntry(${group.entries.length > 0 ? group.entries[group.entries.length-1].idx + 1 : 0})">＋ 在此组新增选项</div>`;
      html += `</div></div>`;
    }
    scroll.innerHTML = html;
  },

  renderEntry(e) {
    let cardClass = "entry-card";
    let controls = "";

    if (e.vtype === "bool") {
      const isOn = ["true", "yes", "on"].includes(e.value.toLowerCase());
      cardClass += isOn ? " bool-on" : " bool-off";
      controls = `<div class="switch ${isOn ? "on" : ""}" onclick="Editor.toggleBool(${e.idx})">
        <div class="knob"></div>
      </div>`;
    } else if (e.vtype === "number") {
      const range = e.range;
      const rangeHint = range ? `<span class="range-hint">${range[0]}~${range[1]}</span>` : "";
      controls = `<input type="text" class="input-num" value="${this.esc(e.value)}"
        oninput="Editor.validateNum(this, ${e.idx}, ${range ? `[${range[0]},${range[1]}]` : "null"})"
        onblur="Editor.commitNum(this, ${e.idx})">
        ${rangeHint}`;
    } else if (e.vtype === "array") {
      const isColor = e.items.length >= 3 && e.items.length <= 4 &&
        e.items.every(v => {
          const n = parseFloat(v);
          return !isNaN(n) && n >= 0 && n <= 1;
        });
      if (isColor) {
        const color = this.itemsToColor(e.items);
        controls = `<div class="array-inputs">
          ${e.items.map((v, i) => `<input type="text" class="input-num" value="${v}"
            oninput="Editor.updateArrayItem(this, ${e.idx}, ${i})" style="width:48px">`).join("")}
          <div class="color-swatch" style="background:${color}"
            onclick="Editor.pickColor(${e.idx})" title="点击打开调色盘"></div>
        </div>`;
      } else {
        controls = `<div class="array-inputs">
          ${e.items.map((v, i) => `<input type="text" class="input-num" value="${v}"
            oninput="Editor.updateArrayItem(this, ${e.idx}, ${i})" style="width:60px">`).join("")}
        </div>`;
      }
    } else {
      // string
      controls = `<input type="text" class="input-str" value="${this.esc(e.value)}"
        onblur="Editor.commitStr(this, ${e.idx})">`;
    }

    let commentHtml = "";
    if (e.comment) {
      commentHtml += `<div class="entry-comment">${this.esc(e.comment)} <button class="btn sm" style="margin-left:4px" onclick="Editor.translateOne('comment', ${e.idx})">译</button></div>`;
    }
    if (e.tr_comment) {
      commentHtml += `<div class="entry-translation">${this.esc(e.tr_comment)}</div>`;
    }

    let keyHtml = `<div class="entry-key">${this.esc(e.key)}</div>`;
    if (e.tr_key) {
      keyHtml += `<div class="entry-key-translation">${this.esc(e.tr_key)}</div>`;
    }

    return `<div class="${cardClass}" data-idx="${e.idx}">
      ${commentHtml}
      <div class="entry-row">
        ${keyHtml}
        <div class="entry-controls">${controls}</div>
        <div class="entry-actions">
          <button class="btn-icon" onclick="Editor.writeback(${e.idx})" title="写回翻译">📝</button>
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

  toggleGroup(header) {
    header.parentElement.classList.toggle("collapsed");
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

  // ---- 布尔切换 ----
  async toggleBool(idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e) return;
    const newVal = ["true", "yes", "on"].includes(e.value.toLowerCase()) ? "false" : "true";
    await API.updateEntry(this.currentData.tab_id, idx, newVal);
    e.value = newVal;
    this.rerender();
  },

  // ---- 数值校验 ----
  validateNum(input, idx, range) {
    const v = input.value.trim();
    if (v === "" || isNaN(parseFloat(v))) {
      input.classList.add("invalid");
      input.classList.remove("warn");
    } else {
      input.classList.remove("invalid");
      if (range) {
        const n = parseFloat(v);
        if (n < range[0] || n > range[1]) input.classList.add("warn");
        else input.classList.remove("warn");
      }
    }
  },

  async commitNum(input, idx) {
    if (input.classList.contains("invalid")) return;
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (e && e.value !== input.value) {
      await API.updateEntry(this.currentData.tab_id, idx, input.value);
      e.value = input.value;
      App.tabs.get(this.currentData.tab_id).modified = true;
      renderTabList();
      updateStatus();
    }
  },

  async commitStr(input, idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (e && e.value !== input.value) {
      await API.updateEntry(this.currentData.tab_id, idx, input.value);
      e.value = input.value;
      App.tabs.get(this.currentData.tab_id).modified = true;
      renderTabList();
      updateStatus();
    }
  },

  async updateArrayItem(input, idx, itemIdx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e) return;
    e.items[itemIdx] = input.value;
    // 更新色块
    if (e.items.length >= 3) {
      const swatch = input.parentElement.querySelector(".color-swatch");
      if (swatch) swatch.style.background = this.itemsToColor(e.items);
    }
  },

  async commitArray(idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e) return;
    await API.updateEntry(this.currentData.tab_id, idx, null, e.items);
    App.tabs.get(this.currentData.tab_id).modified = true;
    renderTabList();
    updateStatus();
  },

  // ---- 调色盘 ----
  pickColor(idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e || e.items.length < 3) return;
    const r = Math.round(parseFloat(e.items[0]) * 255);
    const g = Math.round(parseFloat(e.items[1]) * 255);
    const b = Math.round(parseFloat(e.items[2]) * 255);
    const input = document.createElement("input");
    input.type = "color";
    input.value = "#" + [r, g, b].map(x => x.toString(16).padStart(2, "0")).join("");
    input.addEventListener("input", async () => {
      const hex = input.value;
      e.items[0] = (parseInt(hex.slice(1, 3), 16) / 255).toFixed(2);
      e.items[1] = (parseInt(hex.slice(3, 5), 16) / 255).toFixed(2);
      e.items[2] = (parseInt(hex.slice(5, 7), 16) / 255).toFixed(2);
      await this.commitArray(idx);
      this.rerender();
    });
    input.click();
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
    if (!key) { alert("选项名不能为空"); return; }
    closeModal();
    try {
      const r = await API.addEntry(this.currentData.tab_id, atIdx, key, value, comment);
      this.currentData.data = r.data;
      App.tabs.get(this.currentTab).modified = true;
      renderTabList();
      updateStatus();
      this.rerender();
    } catch (e) { alert("添加失败: " + (e.detail || e)); }
  },

  editEntry(idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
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
    window._editingIdx = idx;
  },

  async doEdit(idx) {
    const key = document.getElementById("edit-key").value.trim();
    const comment = document.getElementById("edit-comment").value.trim();
    closeModal();
    // 编辑选项名/注释目前后端没有直接 API，需要扩展。暂用 add+delete 模拟。
    // TODO: 后端加 edit_entry API
    alert("编辑功能待后端扩展");
  },

  async deleteEntry(idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e) return;
    if (!await confirmDialog("删除选项", `确定删除「${e.key}」？此操作可撤销。`)) return;
    try {
      const r = await API.deleteEntry(this.currentData.tab_id, idx);
      this.currentData.data = r.data;
      App.tabs.get(this.currentTab).modified = true;
      renderTabList();
      updateStatus();
      this.rerender();
    } catch (err) { alert("删除失败: " + (err.detail || err)); }
  },

  // ---- 翻译 ----
  autoTranslate(tabId) {
    const tab = App.tabs.get(tabId);
    if (!tab || !tab.data) return;
    // 收集所有注释和 key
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
    if (status) status.textContent = "翻译中...";

    try {
      // 用 WebSocket
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        await this.connectWS();
      }
      this.ws.send(JSON.stringify({tab_id: tabId, texts, entries}));
    } catch (e) {
      if (status) status.textContent = "";
      console.error("翻译失败", e);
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
            status.innerHTML = `<span class="translate-progress">翻译 ${pct}% <span class="bar"><span class="bar-fill" style="width:${pct}%"></span></span></span>`;
          }
        } else if (msg.type === "done") {
          const status = document.getElementById("status-translate");
          if (status) status.textContent = "";
          // 更新翻译结果到当前数据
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
          console.error("翻译错误:", msg.msg);
        }
      };
      this.ws.onerror = () => reject(new Error("WebSocket 连接失败"));
    });
  },

  async translateOne(kind, idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e) return;
    const text = kind === "comment" ? e.comment : e.key;
    if (!text) return;
    const entries = [{kind, idx, text}];
    await this.translateBatch(this.currentData.tab_id, [text], entries);
  },

  async translateAll() {
    if (!this.currentData) return;
    this.autoTranslate(this.currentData.tab_id);
  },

  // ---- 写回 ----
  async writeback(idx) {
    const e = this.currentData.data.groups.flatMap(g => g.entries).find(x => x.idx === idx);
    if (!e) return;
    const text = e.tr_key || e.tr_comment || "";
    if (!text) { alert("暂无翻译可写回，请先翻译"); return; }
    try {
      const r = await API.writeback(this.currentData.tab_id, idx, text);
      this.currentData.data = r.data;
      App.tabs.get(this.currentTab).modified = true;
      renderTabList();
      updateStatus();
      this.rerender();
    } catch (err) { alert("写回失败: " + (err.detail || err)); }
  },

  async writebackAll() {
    if (!this.currentData) return;
    const items = [];
    for (const g of this.currentData.data.groups) {
      for (const e of g.entries) {
        const text = e.tr_key || "";
        if (text && !e.has_key_comment) items.push({idx: e.idx, text});
      }
    }
    if (items.length === 0) { alert("无可写回的翻译"); return; }
    try {
      const r = await API.writebackAll(this.currentData.tab_id, items);
      this.currentData.data = r.data;
      App.tabs.get(this.currentTab).modified = true;
      renderTabList();
      updateStatus();
      this.rerender();
    } catch (e) { alert("批量写回失败: " + (e.detail || e)); }
  },

  rerender() {
    if (this.currentData) this.renderGroups(this.currentData.data);
  },
};

window.Editor = Editor;
