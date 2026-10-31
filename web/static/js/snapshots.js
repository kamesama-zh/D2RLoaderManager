// ===== 快照页（E 节）=====
// E1 单范围快照 / E2 多范围互不混淆 / E3 一键还原（还原前自动另存）
// E4 启停状态随快照走 / E5 可连带成套切换 loader / E6 失效预警 / E7 游戏运行保护
const Snapshots = {
  _list: [],        // 索引寻址用：避免把 Windows 路径塞进内联 onclick
  _scopes: [],
  _current: null,
  _dir: "",         // H4：快照存放目录（来自 /api/snapshots 的 snapshots_dir）

  async load() {
    const page = document.getElementById("page-snapshots");
    if (!page) return;
    const tok = App.beginLoad("snapshots");   // 取消上一次 + 本次令牌（问题 1）
    App.beginPage(page, "正在读取快照…");       // 有内容就留着，别擦（见 App.beginPage）
    let d = null;
    try { d = await API.snapshots(tok.signal); } catch (e) { d = null; }
    if (!App.loadAlive(tok)) return;
    if (!d) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">⚠</div>
          <div class="title">读取快照失败</div>
          <div class="desc">请确认游戏目录已配置、且程序有权限读写数据目录。</div>
          <button class="btn" onclick="Snapshots.load()">重试</button>
        </div>`;
      return;
    }
    this._list = d.snapshots || [];
    this._scopes = d.scopes || [];
    this._current = d.current;
    this._dir = d.snapshots_dir || "";
    if (!this._scopes.length) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">🗂</div>
          <div class="title">未配置游戏目录</div>
          <div class="desc">在设置里填「游戏目录」后，这里可以给全局或任意模组各建快照</div>
          <button class="btn primary" onclick="Settings.open()">打开设置</button>
        </div>`;
      return;
    }
    const manual = this._list.filter(s => s.kind !== "auto");
    const autos = this._list.filter(s => s.kind === "auto");
    page.innerHTML = `
      <div class="toolbar">
        <button class="btn primary" id="btn-new-snapshot">＋ 为当前范围建快照</button>
        <div class="spacer"></div>
        ${App.gameRunning ? '<span class="chip warn">游戏运行中：建/还原已被阻止</span>' : ""}
        <button class="btn" id="btn-open-folder-snapshots">打开当前文件夹</button>
        <button class="btn" id="btn-refresh-snapshots">刷新</button>
      </div>
      <div class="scroll-area">
        <div class="card">
          <div class="card-head">
            <div class="card-title">快照（${manual.length}）</div>
            <span class="card-note dim">一份快照 ＝ 某个作用范围的
              <code>config/</code> <code>patches/</code> <code>plugins/</code>
              <code>metadata.json</code>，不含三件套</span>
          </div>
          <div class="card-note dim">
            插件<b>启停状态随快照走</b>：启停是靠文件名有无 <code>.dll</code> 后缀体现的，
            归档时天然带上；还原后与建快照时一致。
          </div>
          ${manual.length ? this.renderScopeGroups(manual)
            : `<div class="empty-state sm"><div class="title">还没有快照</div>
               <div class="desc">点「为当前范围建快照」把某个模组的 d2rloader 配置层存下来</div></div>`}
        </div>
        ${autos.length ? `
        <div class="card">
          <div class="card-head">
            <div class="card-title">还原前自动存档（${autos.length}）</div>
            <span class="card-note dim">E3：每次还原前会自动把当时状态存一份，现状不会丢</span>
          </div>
          ${autos.slice(0, 8).map(s => this.renderCard(s, true, this._list.indexOf(s))).join("")}
        </div>` : ""}
        <div class="card">
          <div class="card-note dim">快照存放位置：${esc2(d.snapshots_dir || "")}</div>
        </div>
      </div>`;
    this.bind();
  },

  /** E2：按作用范围分组，避免多范围快照混在一起看不出归属。 */
  renderScopeGroups(list) {
    const groups = {};
    list.forEach(s => {
      const k = s.scope_key || "(未知范围)";
      (groups[k] = groups[k] || []).push(s);
    });
    return Object.keys(groups).map(k => {
      const arr = groups[k];
      const t = arr[0].totals || {};
      return `
        <div class="snap-group">
          <div class="snap-group-head">
            <span class="snap-scope">${esc2(this.scopeLabel(k))}</span>
            <span class="snap-scope-path" title="${esc2(arr[0].scope_path || "")}">${esc2(arr[0].scope_path || "")}</span>
            <span class="chip">${arr.length} 份</span>
          </div>
          ${arr.map(s => this.renderCard(s, false, this._list.indexOf(s))).join("")}
        </div>`;
    }).join("");
  },

  scopeLabel(key) {
    if (key === "global") return "全局（所有模组共用）";
    const s = this._scopes.find(x => x.key === key);
    return s ? s.label : `${key}（当前不存在）`;
  },

  renderCard(p, isAuto, idx) {
    const t = p.totals || {};
    const mb = t.bytes ? (t.bytes / 1048576).toFixed(2) : "?";
    const exists = this._scopes.some(s => s.key === p.scope_key);
    const disabled = App.gameRunning;
    return `<div class="pack-card${isAuto ? " auto" : ""}">
      <div class="pack-head">
        <div>
          <div class="pack-title">${esc2(p.label || p.dir_name || "")}
            ${isAuto ? '<span class="chip">还原前自动存档</span>' : ""}
            ${exists ? "" : '<span class="chip bad">所属范围已不存在</span>'}
          </div>
          <div class="pack-meta">
            ${esc2(this.scopeLabel(p.scope_key))} ·
            ${mb} MB · ${t.files || 0} 文件 ·
            插件 ${p.plugin_enabled || 0}/${p.plugin_total || 0} 启用 ·
            ${esc2(p.created_at || "")}
          </div>
          ${p.note ? `<div class="pack-note">${esc2(p.note)}</div>` : ""}
          ${(p.errors || []).length ? `<div class="pack-note warn">
            ${p.errors.length} 个文件归档时出错</div>` : ""}
        </div>
        <div class="pack-actions">
          <button class="btn" onclick="Snapshots.detail(${idx})">详情</button>
          <button class="btn primary" onclick="Snapshots.restoreFlow(${idx})"
            ${disabled ? 'disabled title="游戏运行中，禁止还原"' : ""}>还原…</button>
          <button class="btn danger" onclick="Snapshots.remove(${idx})"
            ${disabled ? 'disabled title="游戏运行中"' : ""}>删除</button>
        </div>
      </div>
    </div>`;
  },

  bind() {
    document.getElementById("btn-refresh-snapshots")
      ?.addEventListener("click",
        () => App.refreshWithFeedback({btnId: "btn-refresh-snapshots",
          loader: () => this.load(),
          listSel: "#page-snapshots .pack-card", unit: "个快照"}));
    document.getElementById("btn-new-snapshot")
      ?.addEventListener("click", () => this.createFlow());
    document.getElementById("btn-open-folder-snapshots")
      ?.addEventListener("click", () => this.openFolder());
  },

  /** H4：打开快照目录（数据目录下的 snapshots/）。 */
  async openFolder() {
    let dir = this._dir;
    if (!dir) {
      try { const d = await API.snapshots(); dir = d.snapshots_dir; } catch (e) {}
    }
    if (!dir) { toast("无法确定快照目录", "error"); return; }
    await OpenFolder.open(dir);
  },

  // ---- E1/E2 建快照 ----
  async createFlow() {
    if (App.gameRunning) {
      toast("游戏正在运行，建快照会读取正在被占用的文件，已阻止", "error");
      return;
    }
    if (!this._scopes.length) { toast("尚未配置游戏目录", "error"); return; }
    const cur = App.currentScope || (this._scopes[0] || {}).key;
    const opts = this._scopes.map(s => `<option value="${esc2(s.key)}"
        ${s.key === cur ? "selected" : ""}>${esc2(s.label)}
        ${s.is_global ? "（所有模组共用）" : ""}
        · 插件 ${s.plugin_enabled || 0}/${s.plugin_total || 0}</option>`).join("");
    showModal(`
      <div class="modal-title">为某个作用范围建快照</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>作用范围</label>
          <select id="snap-scope" style="width:100%">${opts}</select>
          <div class="modal-hint">全局与各模组各自独立存档，互不混淆。</div>
        </div>
        <div class="modal-field">
          <label>名称（可选）</label>
          <input type="text" id="snap-label" placeholder="留空则用范围名">
        </div>
        <div class="modal-field">
          <label>备注（可选）</label>
          <input type="text" id="snap-note" placeholder="例如：换字体之前">
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Snapshots.doCreate()">开始</button>
      </div>
    `);
  },

  async doCreate() {
    const scope = document.getElementById("snap-scope").value;
    const label = (document.getElementById("snap-label").value || "").trim();
    const note = (document.getElementById("snap-note").value || "").trim();
    showModal(`<div class="modal-title">正在建快照…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">正在归档该范围的配置层…</div></div></div>`, true);
    try {
      const r = await API.createSnapshot({
        scope, label: label || null, note: note || null,
      });
      const m = r.manifest || {};
      const t = m.totals || {};
      showModal(`
        <div class="modal-title">快照已建立</div>
        <div class="modal-body">
          <div class="plan-block">
            <div class="plan-title">${esc2(m.label || "")}</div>
            <div class="plan-msg">
              ${t.files || 0} 个文件 · ${((t.bytes || 0) / 1048576).toFixed(2)} MB ·
              插件 ${(m.scope || {}).plugin_enabled || 0}/${(m.scope || {}).plugin_total || 0} 启用
            </div>
            <div class="plan-msg dim">位置：${esc2(m.dir_name || "")}</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn primary" onclick="closeModal(); Snapshots.load()">完成</button>
        </div>
      `, true);
    } catch (e) {
      showModal(`<div class="modal-title">建快照失败</div>
        <div class="confirm-msg">${esc2(errText(e))}</div>
        <div class="modal-footer"><button class="btn primary" onclick="closeModal()">关闭</button></div>`);
    }
  },

  // ---- E3/E4/E5/E6/E7 还原 ----
  async restoreFlow(idx) {
    const p = this._list[idx];
    if (!p) return;
    showModal(`<div class="modal-title">正在预演还原…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">正在比对快照与当前状态…</div></div></div>`, true);
    let plan;
    try {
      plan = await API.planRestoreSnapshot(p.path);
    } catch (e) {
      showModal(`<div class="modal-title">无法还原</div>
        <div class="confirm-msg">${esc2(errText(e))}</div>
        <div class="modal-footer"><button class="btn primary" onclick="closeModal()">关闭</button></div>`);
      return;
    }
    this._pending = {idx, path: p.path, plan};

    // E6 失效预警
    const vst = plan.version_status;
    const verHtml = `<div class="notice ${vst === "mismatch" ? "warn" : "info"}">
      <div class="notice-title">${vst === "mismatch" ? "⚠ 版本预警（E6）" : "版本检查（E6）"}</div>
      <div class="notice-body">${esc2(plan.version_msg || "")}</div>
      ${vst === "undeclared" ? '<div class="notice-hint">未声明版本的模组跳过此项检查 —— 这不代表兼容。</div>' : ""}
    </div>`;

    // E4 缺失清单
    const absent = plan.absent_now || [];
    const missHtml = (plan.absent_total || 0) ? `<div class="notice warn">
      <div class="notice-title">⚠ 快照里有 ${plan.absent_total} 个文件现在不存在（会补回）</div>
      <div class="notice-body diff-list">${absent.slice(0, 30).map(esc2).join("<br>")}
        ${plan.absent_total > absent.length ? `<br>…还有 ${plan.absent_total - absent.length} 项` : ""}</div>
      <div class="notice-hint">这些多半是当初启用、后来被禁用（去掉 .dll 后缀）或被删掉的插件文件。
        还原后它们会按快照里的原始文件名落回，启停状态与建快照时一致。</div>
    </div>` : "";

    const warnHtml = (plan.warnings || []).length ? `<div class="notice warn">
      <div class="notice-title">⚠ 注意</div>
      <div class="notice-body">${plan.warnings.map(esc2).join("<br>")}</div>
    </div>` : "";

    // E5：可选连带成套切换 loader（默认不勾选）
    const packs = await this.loadPacks();
    const packOpts = packs.map(q => `<option value="${esc2(q.path)}">
        ${esc2((q.version || {}).effective || q.label)} · ${esc2(q.created_at || "")}</option>`).join("");
    const e5Html = `<div class="modal-field adv-box">
      <label class="chk">
        <input type="checkbox" id="snap-also-loader" ${packs.length ? "" : "disabled"}
          onchange="Snapshots.toggleE5()">
        同时按 A3 成套切换 loader 与其余范围（高级选项）
      </label>
      <div class="modal-hint">
        ⚠ 默认<b>不勾选</b>：只还原本范围，<b>不动</b> loader 三件套、不动其他范围。<br>
        勾选后会先成套切换到你选的版本档案（含 loader 与全部范围），
        之后<b>再把本快照内容落回本范围</b>（本范围以快照为准）。
        ${packs.length ? "" : "（当前还没有任何版本档案，此选项不可用）"}
      </div>
      <div class="modal-field" id="snap-pack-field" style="display:none">
        <label>要成套切换到的版本档案</label>
        <select id="snap-pack-sel" style="width:100%">${packOpts}</select>
        <div class="modal-hint">切换前会先自动存一份当前整套（A13），出问题可回退。</div>
      </div>
    </div>`;

    // E7 游戏运行保护
    const e7Html = plan.game_running ? `<div class="notice warn">
      <div class="notice-title">⚠ 检测到 D2R.exe 正在运行（E7）</div>
      <div class="notice-body">为避免写坏正在被游戏读取的文件，还原已被阻止。请先完全退出游戏。</div>
    </div>` : "";

    showModal(`
      <div class="modal-title">还原快照：${esc2(p.label || p.dir_name || "")}</div>
      <div class="modal-body">
        <div class="notice info">
          <div class="notice-title">将要发生什么</div>
          <div class="notice-body">
            ① 先把<b>本范围现状</b>自动另存为一份快照（E3）—— 现状不会丢；<br>
            ② 用快照内容覆盖 <code>${esc2(plan.scope_path || p.scope_path || "")}</code> 里的配置层；<br>
            ③ 快照里没有、而现在多出来的文件会被移除（先归档到 <code>backups\\</code>）。
          </div>
        </div>
        ${e7Html}
        ${verHtml}
        ${warnHtml}
        ${missHtml}
        ${e5Html}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消（不写任何文件）</button>
        <button class="btn primary" onclick="Snapshots.doRestore()"
          ${plan.game_running ? "disabled" : ""}>确认还原</button>
      </div>
    `, true);
  },

  async loadPacks() {
    try {
      const d = await API.statePacks();
      return (d.packs || []);
    } catch (e) { return []; }
  },

  toggleE5() {
    const on = document.getElementById("snap-also-loader");
    const f = document.getElementById("snap-pack-field");
    if (f) f.style.display = on && on.checked ? "block" : "none";
  },

  async doRestore() {
    const pend = this._pending;
    if (!pend) return;
    const also = document.getElementById("snap-also-loader");
    const alsoLoader = !!(also && also.checked);
    const packPath = alsoLoader
      ? (document.getElementById("snap-pack-sel") || {}).value : null;
    if (alsoLoader && !packPath) { toast("请选择要切换到的版本档案", "error"); return; }

    showModal(`<div class="modal-title">正在还原…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">先自动另存现状，再落回快照；请勿关闭窗口…</div></div></div>`, true);

    let r = null, sw = null;
    try {
      if (alsoLoader) {
        sw = await API.switchPack(packPath, undefined, true);
      }
      r = await API.restoreSnapshot(pend.path);
    } catch (e) {
      showModal(`<div class="modal-title">还原失败</div>
        <div class="confirm-msg">${esc2(errText(e))}</div>
        <div class="modal-footer">
          <button class="btn primary" onclick="closeModal(); Snapshots.load()">关闭并刷新</button>
        </div>`);
      return;
    }
    const steps = (r.steps || []);
    const auto = steps.find(s => s.step === "auto-backup");
    const sc = steps.find(s => s.step === "restore-scope") || {};
    const errors = (r.errors || []).concat((sw && sw.errors) || []);
    showModal(`
      <div class="modal-title">${r.ok && (!sw || sw.ok) ? "还原完成" : "还原未完全成功"}</div>
      <div class="modal-body">
        ${sw ? `<div class="notice ${sw.ok ? "info" : "warn"}">
          <div class="notice-title">A3 成套切换：${sw.ok ? "已完成" : "有错误"}</div>
          <div class="notice-body">已按所选档案切换 loader 与全部范围；随后再用本快照覆盖本范围。</div>
        </div>` : ""}
        ${sw && sw.aborted ? `<div class="plan-msg warn">
          A13 自动存档失败，成套切换已中止（未改动三件套），随后的本范围还原仍已执行。</div>` : ""}
        ${auto ? `<div class="notice info">
          <div class="notice-title">E3：还原前已自动另存现状</div>
          <div class="notice-body">${esc2(auto.label || "")} → <code>${esc2(auto.dir_name || "")}</code></div>
        </div>` : ""}
        <div class="plan-block">
          <div class="plan-title">本范围结果</div>
          <div class="plan-msg">
            ${esc2(sc.scope || pend.plan.manifest && pend.plan.manifest.scope_key || "")}：
            恢复 ${sc.restored || 0} 个文件，移除 ${sc.removed || 0} 个，
            ${sc.verified ? '<span class="chip ok">已逐文件校验</span>'
                          : '<span class="chip bad">校验未通过</span>'}
          </div>
        </div>
        ${errors.length ? `<div class="plan-block error">
          <div class="plan-title">错误</div>
          <div class="plan-msg">${errors.map(x => esc2(String(x))).join("<br>")}</div>
        </div>` : ""}
      </div>
      <div class="modal-footer">
        <button class="btn primary"
          onclick="closeModal(); Snapshots.load(); Plugins.load()">完成</button>
      </div>
    `, true);
  },

  // ---- 详情 ----
  detail(idx) {
    const p = this._list[idx];
    if (!p) return;
    const t = p.totals || {};
    const errs = p.errors || [];
    showModal(`
      <div class="modal-title">快照详情</div>
      <div class="modal-body">
        <div class="src-row">
          <div class="src"><span class="k">名称</span><span class="v">${esc2(p.label || "")}</span></div>
          <div class="src"><span class="k">作用范围</span><span class="v">${esc2(this.scopeLabel(p.scope_key))}</span></div>
          <div class="src"><span class="k">建立时间</span><span class="v">${esc2(p.created_at || "")}</span></div>
          <div class="src"><span class="k">文件数</span><span class="v">${t.files || 0}</span></div>
          <div class="src"><span class="k">体积</span><span class="v">${((t.bytes || 0) / 1048576).toFixed(2)} MB</span></div>
          <div class="src"><span class="k">插件（启用/总）</span>
            <span class="v">${p.plugin_enabled || 0}/${p.plugin_total || 0}</span></div>
        </div>
        <div class="card-note dim">范围路径：${esc2(p.scope_path || "")}</div>
        <div class="card-note dim">档案目录：${esc2(p.path || "")}</div>
        ${p.note ? `<div class="card-note">备注：${esc2(p.note)}</div>` : ""}
        ${errs.length ? `<div class="notice warn">
          <div class="notice-title">归档时有 ${errs.length} 个文件出错</div>
          <div class="notice-body diff-list">${errs.slice(0, 20).map(e =>
            esc2(`${e.file}: ${e.error}`)).join("<br>")}</div>
        </div>` : ""}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">关闭</button>
        <button class="btn primary" onclick="closeModal(); Snapshots.restoreFlow(${idx})"
          ${App.gameRunning ? "disabled" : ""}>还原…</button>
      </div>
    `, true);
  },

  async remove(idx) {
    const p = this._list[idx];
    if (!p) return;
    if (!await confirmDialog("删除快照",
        `删除「${esc2(p.label || p.dir_name || "")}」（${esc2(this.scopeLabel(p.scope_key))}）？
         这只删掉存档，不影响游戏目录里的文件。`)) return;
    try {
      await API.deleteSnapshot(p.path);
      await this.load();
      toast("已删除快照", "ok");
    } catch (e) { toast("删除失败：" + errText(e), "error"); }
  },
};

window.Snapshots = Snapshots;
