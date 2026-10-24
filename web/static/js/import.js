// ===== 导入与升级（B 节）=====
// 支持四种入口：拖文件、拖文件夹、原生文件对话框、浏览器 file input。
// 流程：解析（只看不动）→ 展示识别结果 → 冲突三选 → 安装。
//
// 拖文件夹（2026-10-08 补）：用 `webkitGetAsEntry()` 递归读目录树，按
// **相对路径**打包上传，服务端据此重建目录结构（原实现直接把目录塞进
// FormData，拿不到内容 → 前端只看到 `Failed to fetch`）。
const Import = {
  dragoverBound: false,

  open() {
    showModal(`
      <div class="modal-title">导入插件包 / 版本包</div>
      <div class="modal-body">
        <div class="dropzone" id="dropzone">
          <div class="dz-icon">📦</div>
          <div class="dz-title">把 .zip / .7z / 文件夹拖到这里</div>
          <div class="dz-hint">也支持 .dll / .toml / .json 单文件</div>
          <div class="dz-actions">
            <button class="btn" onclick="Import.pickFiles()">选择文件…</button>
          </div>
        </div>
        <div class="modal-hint">
          目标范围：<b>${esc2(currentScopeObj() ? currentScopeObj().label : "未配置")}</b>
          —— 包里若带 <code>plugins/</code> <code>config/</code> <code>patches/</code> 目录会自动归位。
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
      </div>
    `, true);
    const dz = document.getElementById("dropzone");
    if (dz) {
      dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
      dz.addEventListener("dragleave", () => dz.classList.remove("over"));
      dz.addEventListener("drop", (e) => {
        e.preventDefault();
        dz.classList.remove("over");
        // ★ 立刻同步快照 dataTransfer：条目对象必须在事件回调里取出来，
        //   事件结束后 dataTransfer 会失效（异步 await 后取就取不到了）。
        Import.handleDrop(snapshotDataTransfer(e.dataTransfer), false);
      });
    }
  },

  async pickFiles() {
    const paths = await Bridge.call("pick_archive_files");
    if (paths && paths.length) { await this.analyzePaths(paths); return; }
    if (Bridge.ready) return;           // 原生模式：用户取消
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    input.accept = ".zip,.7z,.dll,.toml,.json";
    input.onchange = (e) => {
      const files = Array.from(e.target.files || []);
      if (files.length) this.analyzeFiles(files);
    };
    input.click();
  },

  async analyzePaths(paths) {
    this.showBusy("正在解析…");
    try {
      const r = await API.analyzeImport(paths, scopeQuery());
      this.showPlans(r.plans || []);
    } catch (e) { this.showError(errText(e)); }
  },

  /**
   * 处理一次拖放。`snap` 是**同步快照**（见 `snapshotDataTransfer`）。
   *
   * - 有目录条目（`snap.entries`）→ 递归读出所有文件再上传（支持拖文件夹）；
   * - 只有普通文件 → 走原来的单文件上传路径；
   * - 环境不支持读目录、但拖入的确实是文件夹 → 明确提示「压缩成 zip」，
   *   而不是让用户看到 `Failed to fetch`。
   */
  handleDrop(snap, openFirst) {
    if (openFirst) this.open();
    if (snap.entries && snap.entries.length) { this.analyzeEntries(snap.entries); return; }
    const files = (snap.files || []);
    if (!files.length) {
      this.showError("没有读到任何文件。若是文件夹，请先压缩成 .zip 再拖。");
      return;
    }
    if (snap.itemsPresent && !snap.hasEntryApi && looksLikeFolderList(files)) {
      this.showError(
        "当前环境无法直接读取文件夹（浏览器不支持文件夹拖拽）。" +
        "请把文件夹压缩成 .zip 再拖，或使用桌面版。");
      return;
    }
    this.analyzeFiles(files);
  },

  /**
   * 把一次拖拽快照转成「可上传的条目」（支持目录树）。**只收集，不解析。**
   *
   * 2026-10-25：模组页也要拖拽导入，但它**不能**走插件的解析链路
   * （那会弹插件弹窗、按插件规则分类）。所以把"收集"这一步抽出来共用，
   * 由调用方决定往哪条后端送。
   */
  async collectItems(snap) {
    if (snap && snap.entries && snap.entries.length) {
      const got = await collectEntryFiles(snap.entries);
      return got || [];
    }
    return ((snap && snap.files) || []).map(f => ({file: f, path: f.name}));
  },

  /** 拖文件夹：递归读目录树 → 带相对路径上传 → 复用同一条解析链路。 */
  async analyzeEntries(entries) {
    this.showBusy("正在读取文件夹…");
    let items;
    try {
      items = await collectEntryFiles(entries);
    } catch (e) {
      this.showError(e && e.message ? e.message : String(e));
      return;
    }
    if (!items.length) { this.showError("选中的文件夹里没有任何文件。"); return; }
    this.showBusy(`正在上传并解析（${items.length} 个文件）…`);
    try {
      const r = await API.uploadImport(items, scopeQuery());
      this.showPlans(r.plans || []);
    } catch (e) { this.showError(errText(e)); }
  },

  async analyzeFiles(files) {
    this.showBusy("正在上传并解析…");
    try {
      const r = await API.uploadImport(files, scopeQuery());
      this.showPlans(r.plans || []);
    } catch (e) { this.showError(errText(e)); }
  },

  showBusy(msg) {
    const dz = document.getElementById("dropzone");
    if (dz) dz.innerHTML = `<div class="spinner"></div><div class="dz-title">${esc2(msg)}</div>`;
  },

  /**
   * 解析失败提示。
   *
   * `scroll=true`：错误文本长度不可控（可能是很长的异常/路径清单），
   * 传 true 保证内容区可滚动、底部按钮始终可点。
   */
  showError(msg) {
    showModal(`
      <div class="modal-title">解析失败</div>
      <div class="confirm-msg">${esc2(msg)}</div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">关闭</button>
        <button class="btn primary" onclick="Import.open()">重新选择</button>
      </div>
    `, true, true);
  },

  /**
   * 展示识别结果：哪些会装、装到哪、有没有冲突。**此步不改动任何文件**。
   *
   * ⚠ 第三个参数 `scroll=true` 必须有（2026-10-08 修的缺陷）：
   * 一个包可能列出几十个文件，内容比屏幕还高，原来的弹窗**不滚动**，
   * 底部的「确认 / 导入进库并安装」按钮被顶到屏幕外，用户够不着。
   * `showModal` 的第三参会给 box 加 `.modal-scroll`（内容区滚动 + footer 固定）。
   */
  showPlans(plans) {
    this.plans = plans;
    const blocks = plans.map((p, i) => this.renderPlan(p, i)).join("");
    const anyInstallable = plans.some(p => p.installable);
    showModal(`
      <div class="modal-title">包内容识别结果</div>
      <div class="modal-body">
        ${blocks || '<div class="empty-state"><div class="title">没有可识别的包</div></div>'}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn" onclick="Import.pickFiles()">换个文件</button>
        ${anyInstallable ? `
          <button class="btn" onclick="Import.install('skip')"
                  title="直接复制到使用目录，不经过插件库">仅安装</button>
          <button class="btn primary" onclick="Import.toLibrary()"
                  title="先收进插件库（dll+mpq+README 一起），再从库复制到使用目录。
库是唯一本体，以后开关、删除、换版本都从库走。">导入进库并安装</button>
          <button class="btn" onclick="Import.toLibraryOnly()"
                  title="只收进插件库，不动使用目录（以后在库里勾选才生效）">仅导入进库</button>
        ` : ""}
      </div>
      <div class="modal-hint" style="margin:0 12px 10px">
        <b>「导入进库并安装」</b>：先在插件库里存一份完整副本（dll + mpq 一起），
        再从库里复制到使用目录 —— 这样库是<b>唯一本体</b>，开关与删除都从库走。
        <br>你之前直接「安装」的插件，库里没有存mpq，需要重新走一次这个按钮才补得全。
      </div>
    `, true, true);
    // 复选框渲染完先刷一次「已选 n/N」
    setTimeout(() => Import.refreshPickCount(), 0);
  },

  /** D3：先入库，再启用（库里是唯一本体）。 */
  async toLibrary(enable = true) {
    const plans = (this.plans || []).filter(p => p.source && !p.error);
    if (!plans.length) { toast("没有可导入的包", "error"); return; }
    this.showBusy(enable ? "正在入库并启用…" : "正在导入进库…");
    const done = [];
    const failed = [];
    for (const p of plans) {
      try {
        const r = await API.libImport([p.source], "", enable, scopeQuery());
        if ((r.added || []).length) done.push(...r.added);
        if ((r.failed || []).length) failed.push(...r.failed);
        for (const nt of (r.notes || [])) {
          toast(nt, "warn");
        }
      } catch (e) {
        failed.push({path: p.source, error: errText(e)});
      }
    }
    closeModal();
    if (failed.length) {
      toast(`入库：成功 ${done.length} 个，失败 ${failed.length} 个 —— ` +
            failed.map(f => `${basename(f.path)}（${f.error}）`).join("；"), "error");
    } else if (enable) {
      toast(`已入库 ${done.length} 个并启用（使用目录已生效）`, "ok");
    } else {
      toast(`已入库 ${done.length} 个（未启用，在库里勾选才生效）`, "ok");
    }
    // D4：入库/启用后立刻刷新相关页面，用户不用手动点刷新
    await Library.load();
    if (App.currentPage === "plugins") await Plugins.load();
  },

  toLibraryOnly() { return this.toLibrary(false); },

  renderPlan(p, i) {
    if (p.error) {
      return `<div class="plan-block error">
        <div class="plan-title">${esc2(basename(p.source))}</div>
        <div class="plan-msg">${esc2(p.error)}</div>
      </div>`;
    }
    if (p.is_release) {
      const known = p.release && p.release.known_as;
      return `<div class="plan-block release">
        <div class="plan-title">${esc2(basename(p.source))}
          <span class="chip">D2RLoader 官方发行包</span></div>
        <div class="plan-msg">
          ${known ? `SHA-256 与官网公布值一致 → 版本 <b>${esc2(known)}</b>`
                  : "SHA-256 不在已知官方列表中，请确认来源可信"}
        </div>
        <div class="plan-hint">官方包请用「导入为新版本」——会建成一份<b>仅含三件套</b>的版本档案（不抓当前插件与配置，避免新旧错配），并把包内默认配置存为出厂基线。</div>
        <button class="btn primary" onclick="Import.installRelease(${i})">导入为新版本…</button>
      </div>`;
    }
    if (!p.installable) {
      return `<div class="plan-block">
        <div class="plan-title">${esc2(basename(p.source))}</div>
        <div class="plan-msg">包里没有可安装的插件或配置。</div>
        ${(p.docs || []).length ? `<div class="plan-hint">文档：${p.docs.map(d => esc2(basename(d))).join("、")}</div>` : ""}
      </div>`;
    }
    const meta = p.metadata && p.metadata.metadata ? p.metadata.metadata : null;
    // ★ 导入勾选（2026-10-11）：每个可安装文件前面加复选框，默认勾上。
    //   不勾的文件**不会安装** —— 避免一个包里几十个文件一次性全灌进去。
    //   `data-k` 用 member（包内成员名），单文件导入时退回 name。
    const list = (arr, tag) => arr.length
      ? `<div class="plan-group"><span class="pg-tag">${tag}</span>
           ${arr.map((x, i) => {
             const k = esc2(x.member || x.name);
             return `<div class="pg-item${x.conflict ? " conflict" : ""}">
             <label class="chk-inline"><input type="checkbox" checked
                    data-pick="1" data-src="${esc2(p.source)}" data-k="${k}"
                    onchange="Import.onPick(this)">
               <span class="fname" title="${esc2(x.name)}">${esc2(x.name)}</span></label>
             ${x.conflict ? '<span class="chip-warn">同名已存在</span>' : ""}
             ${x.paired_plugin ? `<span class="pg-pair">↔ ${esc2(x.paired_plugin)}</span>` : ""}
           </div>`;
           }).join("")}
         </div>` : "";
    const conflicts = p.conflicts || [];
    const warn = (p.warnings || []).map(w => `<div class="plan-msg warn">${esc2(w)}</div>`).join("");
    return `<div class="plan-block">
      <div class="plan-title">${esc2(basename(p.source))}
        ${meta ? `<span class="chip">${esc2(meta.name || "")} ${esc2(meta.modVersion || "")}</span>` : ""}
      </div>
      <div class="plan-msg">
        <label class="chk-inline"><input type="checkbox" checked
          onchange="Import.toggleAll(this)"> 全选</label>
        <span id="pick-count" class="pg-pair"></span>
        识别到：插件 ${p.plugins.length} · 配置 ${p.configs.length} · 补丁 ${p.patches.length}
        ${(p.docs || []).length ? ` · 文档 ${p.docs.length}` : ""}
        ${(p.unrecognized || []).length ? ` · 未识别 ${p.unrecognized.length}` : ""}
      </div>
      ${warn}
      ${list(p.plugins.filter(x => !x.resource), "插件")}
      ${list(p.plugins.filter(x => x.resource), "资源")}
      ${list(p.configs, "配置")}
      ${list(p.patches, "补丁")}
      ${conflicts.length ? `<div class="plan-msg warn">
        有 ${conflicts.length} 个文件与现有同名，安装时请选择处理方式。</div>` : ""}
      ${(p.unrecognized || []).length ? `<div class="plan-hint">
        未识别（不会安装）：${(p.unrecognized || []).map(u => esc2(basename(u))).join("、")}</div>` : ""}
    </div>`;
  },

  async install(mode) {
    const plans = (this.plans || []).filter(p => p.installable && !p.is_release);
    if (!plans.length) { toast("没有可安装的包", "error"); return; }
    const conflicts = plans.reduce((n, p) => n + (p.conflicts || []).length, 0);
    if (conflicts && mode === "skip") {
      // 有冲突时先让用户选，避免「以为装上了其实被跳过」
      this.conflictChoice(conflicts);
      return;
    }
    await this.doInstall(mode);
  },

  conflictChoice(n) {
    showModal(`
      <div class="modal-title">有 ${n} 个同名文件</div>
      <div class="confirm-msg">这些文件在目标范围里已经存在。请选择处理方式：<br>
        · <b>跳过</b>：保留现有文件，不装这些<br>
        · <b>保留两者</b>：新文件加序号（如 <code>xxx (1).dll</code>）<br>
        · <b>覆盖</b>：用新文件替换，<u>你改过的配置值会被继承</u>，旧文件归档到 backups\\
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn" onclick="closeModal(); Import.doInstall('skip')">跳过</button>
        <button class="btn" onclick="closeModal(); Import.doInstall('rename')">保留两者</button>
        <button class="btn danger" onclick="closeModal(); Import.doInstall('overwrite')">覆盖</button>
      </div>
    `, true);
  },

  /** 收集某个包当前勾选了的文件（member 优先，退回 name）。 */
  pickedFor(source) {
    const box = document.getElementById("modal-box");
    if (!box) return null;
    const out = [];
    box.querySelectorAll('input[data-pick][data-src="' + CSS.escape(source) + '"]')
      .forEach(el => { if (el.checked) out.push(el.getAttribute("data-k")); });
    return out;
  },

  /** 复选框变化时刷新计数。 */
  onPick(el) { this.refreshPickCount(); },

  /** 「全选」总开关：同时管住本包所有文件。 */
  toggleAll(el) {
    const box = document.getElementById("modal-box");
    if (!box) return;
    const src = el.closest(".plan-block")?.querySelector('input[data-pick]')?.getAttribute("data-src");
    box.querySelectorAll('input[data-pick]' + (src ? '[data-src="' + CSS.escape(src) + '"]' : ""))
      .forEach(x => { x.checked = el.checked; });
    this.refreshPickCount();
  },

  refreshPickCount() {
    const box = document.getElementById("modal-box");
    if (!box) return;
    const all = box.querySelectorAll("input[data-pick]");
    const on = Array.prototype.filter.call(all, x => x.checked).length;
    box.querySelectorAll("#pick-count").forEach(el => {
      el.textContent = all.length ? `（已选 ${on}/${all.length}）` : "";
    });
  },

  async doInstall(mode) {
    const plans = (this.plans || []).filter(p => p.installable && !p.is_release);
    // 全都没勾就直接拦下来 —— 不然会「什么都没装」还弹成功提示
    const pickedAll = plans.map(p => ({p, only: this.pickedFor(p.source)}));
    if (pickedAll.every(x => x.only && x.only.length === 0)) {
      toast("一个文件都没勾选，无事可做", "error");
      return;
    }
    this.showBusy("正在安装…");
    const done = [];
    let failed = 0;
    for (const {p, only} of pickedAll) {
      try {
        const r = await API.installImport(p.source, mode, true, scopeQuery(),
                                          only && only.length ? only : null);
        done.push(r);
      } catch (e) {
        failed++;
        done.push({error: errText(e), plan: p});
      }
    }
    await Import.report(done, failed, mode);
  },

  /**
   * 安装完成汇总。`scroll=true`：装了多个包时逐条列出，条目数不可控，
   * 关掉「完成」按钮的可达性前提就是内容区可滚动。
   */
  async report(results, failed, mode) {
    const lines = results.map(r => {
      if (r.error) return `<div class="plan-block error">
          <div class="plan-title">${esc2(basename(r.plan && r.plan.source))}</div>
          <div class="plan-msg">${esc2(r.error)}</div></div>`;
      const res = r.result || {};
      const inh = (res.inherited || []).filter(x => (x.inherited || []).length);
      return `<div class="plan-block">
        <div class="plan-title">${esc2(basename(r.plan.source))}</div>
        <div class="plan-msg">
          已装：插件 ${(res.plugins || []).length} · 配置 ${(res.configs || []).length} · 补丁 ${(res.patches || []).length}
          ${(res.skipped || []).length ? ` · 跳过 ${res.skipped.length}` : ""}
          ${Object.keys(res.renamed || {}).length ? ` · 改名 ${Object.keys(res.renamed).length}` : ""}
        </div>
        ${inh.length ? `<div class="plan-msg">
          <b>已继承你改过的值：</b>${inh.map(x => `${esc2(x.name)}（${(x.inherited || []).map(esc2).join("、")}）`).join("；")}
        </div>` : ""}
        ${(res.archived || []).length ? `<div class="plan-hint">
          旧文件已归档（含被新版删掉的键）：${res.archived.map(a => esc2(a.name)).join("、")}</div>` : ""}
        ${(res.errors || []).length ? `<div class="plan-msg warn">
          失败：${res.errors.map(x => esc2(String(x))).join("；")}</div>` : ""}
      </div>`;
    }).join("");
    showModal(`
      <div class="modal-title">导入完成</div>
      <div class="modal-body">${lines}</div>
      <div class="modal-footer">
        <button class="btn primary" onclick="closeModal(); refreshCurrentPage()">完成</button>
      </div>
    `, true, true);
    toast(failed ? `有 ${failed} 个包安装失败` : "导入完成", failed ? "error" : "ok");
  },

  async installRelease(i) {
    const p = this.plans[i];
    const ver = (p.release && p.release.known_as) || "";
    showModal(`
      <div class="modal-title">导入为新版本</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>版本号（留空则读包内 exe 的版本资源）</label>
          <input type="text" id="rel-label" value="${esc2(ver)}">
        </div>
        <div class="modal-hint">
          会做三件事：① 建一份<b>仅含三件套</b>的版本档案
          （只从包内取 D2RLoader.exe / D2RCore.dll / d2rloader.mpq，不抓当前插件与配置，避免新旧错配）；
          ② 把包内默认 <code>d2rloader.toml</code> 存为该范围的<b>出厂基线</b>（A4）；
          ③ 出现「恢复默认」时可一键回到出厂状态。
          <br>注意：这一步<b>不会</b>把三件套写进游戏目录 —— 要切换请到「版本管理」页。
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="Import.showPlans(Import.plans)">返回</button>
        <button class="btn primary" onclick="Import.doInstallRelease(${i})">建档</button>
      </div>
    `, true);
  },

  async doInstallRelease(i) {
    const p = this.plans[i];
    const label = (document.getElementById("rel-label") || {}).value || "";
    showModal(`<div class="modal-title">正在建档…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">正在打包当前状态（约 100M，需要一点时间）…</div></div></div>`, true);
    try {
      const r = await API.importRelease(p.source, label.trim(), scopeQuery());
      const res = r.result || {};
      showModal(`
        <div class="modal-title">已导入为新版本</div>
        <div class="modal-body">
          <div class="plan-block">
            <div class="plan-title">${esc2(res.version || "未知版本")}</div>
            <div class="plan-msg">${esc2(res.baseline_note || "")}</div>
            <div class="plan-hint">这是一份<b>仅含三件套</b>的版本档案（不含插件与配置）。现在可以在「版本管理」页看到它，并可一键切换。</div>
          </div>
          ${(res.warnings || []).map(w => `<div class="plan-msg warn">${esc2(w)}</div>`).join("")}
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">关闭</button>
          <button class="btn primary" onclick="closeModal(); switchPage('versions')">打开版本管理</button>
        </div>
      `, true, true);
    } catch (e) { this.showError(errText(e)); }
  },
};

function basename(p) {
  if (!p) return "";
  const s = String(p).replace(/\\/g, "/");
  return s.substring(s.lastIndexOf("/") + 1);
}

// ===== 拖文件夹支持（2026-10-08）=====
// 上限：拖一个大目录（比如整个游戏目录）时，不设上限会把内存/请求拖死。
// 超限时报**具体超了多少**，绝不静默失败。
// 阈值取 10000 文件 / 1 GB：带贴图的插件，其 mpq 里 sprite 上几百个是常态
// （实测 monsterdisplay 的 mpq 内有 20 个 sprite），对「单个插件包」要留足；
// 而「整个游戏目录」是几万到几十万文件，仍会被拦下。
const MAX_DROP_FILES = 10000;
const MAX_DROP_BYTES = 1024 * 1024 * 1024;   // 1 GB

/**
 * 同步快照一次 `DataTransfer`。
 *
 * ⚠ `webkitGetAsEntry()` 必须在 drop 事件回调里**同步**调用 —— 事件结束后
 * `dataTransfer` 会失效，异步再取只会得到 null。所以这里先把目录/文件
 * **条目对象**取出来，之后再异步读它们的内容。
 *
 * 返回 `{itemsPresent, hasEntryApi, entries, files}`。
 */
function snapshotDataTransfer(dt) {
  const out = {itemsPresent: false, hasEntryApi: false, entries: [], files: []};
  if (!dt) return out;
  const items = dt.items ? Array.prototype.slice.call(dt.items) : [];
  out.itemsPresent = items.length > 0;
  out.hasEntryApi = items.length > 0 &&
    typeof items[0].webkitGetAsEntry === "function";
  if (out.hasEntryApi) {
    for (let k = 0; k < items.length; k++) {
      if (items[k].kind !== "file") continue;
      const en = items[k].webkitGetAsEntry();
      if (en) out.entries.push(en);
    }
  }
  out.files = dt.files ? Array.prototype.slice.call(dt.files) : [];
  return out;
}

/** 拖入物的列表「看起来像文件夹」：全是 0 字节且无 MIME 类型。 */
function looksLikeFolderList(files) {
  if (!files || !files.length) return false;
  for (let i = 0; i < files.length; i++) {
    if (files[i].type || files[i].size) return false;
  }
  return true;
}

/** `readEntries` **一次不一定读完**，必须循环读到返回空数组为止（常见坑）。 */
function readAllEntries(reader) {
  return new Promise((resolve, reject) => {
    const all = [];
    const next = () => {
      reader.readEntries((batch) => {
        if (!batch || !batch.length) { resolve(all); return; }
        for (let i = 0; i < batch.length; i++) all.push(batch[i]);
        next();
      }, (err) => reject(new Error("读取文件夹失败：" + err)));
    };
    next();
  });
}

/** 取一个文件条目的 File 对象；取不到时 resolve(null)（不抛）。 */
function readEntryFile(entry) {
  return new Promise((resolve) => {
    try { entry.file((f) => resolve(f), () => resolve(null)); }
    catch (e) { resolve(null); }
  });
}

/** 超限时返回可读错误串，未超限返回 null。 */
function budgetError(budget) {
  if (budget.files > MAX_DROP_FILES) {
    return "文件夹太大：已读数 " + budget.files + " 个文件，超过上限 " +
           MAX_DROP_FILES + " 个。请压缩成 .zip 再拖，或只拖单个插件文件夹。";
  }
  if (budget.bytes > MAX_DROP_BYTES) {
    return "文件夹太大：已读数 " + humanSize(budget.bytes) + "，超过上限 " +
           humanSize(MAX_DROP_BYTES) + "。请压缩成 .zip 再拖，或只拖单个插件文件夹。";
  }
  return null;
}

/**
 * 递归读一个条目（文件或目录），把 `{file, path}` 收进 `out`。
 * `prefix` 是相对路径前缀（如 `monsterdisplay/plugins/`），
 * 服务端据此重建目录结构。
 */
async function walkEntry(entry, prefix, out, budget) {
  if (!entry) return;
  if (entry.isFile) {
    const file = await readEntryFile(entry);
    if (!file) return;
    budget.files += 1;
    budget.bytes += (file.size || 0);
    const err = budgetError(budget);
    if (err) throw new Error(err);
    out.push({file: file, path: prefix + entry.name});
    return;
  }
  if (entry.isDirectory) {
    const kids = await readAllEntries(entry.createReader());
    for (let i = 0; i < kids.length; i++) {
      await walkEntry(kids[i], prefix + entry.name + "/", out, budget);
    }
  }
}

/** 把一组目录/文件条目递归展开成 `[{file, path}]`（相对路径）。 */
async function collectEntryFiles(entries) {
  const budget = {files: 0, bytes: 0};
  const out = [];
  for (let i = 0; i < entries.length; i++) {
    await walkEntry(entries[i], "", out, budget);
  }
  return out;
}

window.Import = Import;

// 全局拖拽（在窗口任意位置拖入文件 / 文件夹都能导入）
(function bindGlobalDrop() {
  const stop = (e) => { e.preventDefault(); e.stopPropagation(); };
  ["dragenter", "dragover", "dragleave", "drop"].forEach(ev => {
    window.addEventListener(ev, stop, false);
  });
  window.addEventListener("drop", (e) => {
    const dt = e.dataTransfer;
    if (!dt) return;
    // ★ 同步快照后再 open()：open() 会重绘弹窗，而条目对象必须现在就取。
    const snap = snapshotDataTransfer(dt);
    if (!snap.entries.length && !(snap.files && snap.files.length)) return;
    // ★★ 2026-10-25（用户反馈）：**按所在页面分流**。
    //   模组页拖进来的是 mod，不该复用导入插件的链路 ——
    //   以前这里无条件 `Import.handleDrop()`，于是在模组页拖一个 mod 会弹出
    //   「导入插件」弹窗、按插件规则分类，文案和行为都对不上页面。
    if (window.App && App.currentPage === "mods"
        && window.Mods && typeof Mods.handleDrop === "function") {
      Mods.handleDrop(snap);
      return;
    }
    Import.handleDrop(snap, true);
  }, false);
})();
