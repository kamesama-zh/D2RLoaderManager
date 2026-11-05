# ConfigView 修复清单（WebUI 版）

> ⚠️ **历史存档（2026-10-05）—— 不要照着它判断当前状态。**
> 本文列的 P0/P1/P2 全部已处理或明确不做；其中"界面完全没有设置入口""编辑器写操作
> 全失效""本地数据写进临时解包目录"等描述**只属于那个版本**。
> 当前状态看 `目标与进度.md`，测试方法看 `测试与验收经验.md`。

> 生成时间：2026-09-19 21:30
> 核查方式：对照 `PRD.md` 逐条比对代码 + **实机实测**（启动打包 exe 抓真实响应、无头 Chromium 渲染真实 DOM、pywebview 窗口内注入客户端错误上报）
> 结论：**PRD 的 13 项必做功能中，6 项完全不成立、5 项部分不成立、2 项达标。翻译相关功能整体不可用，设置类功能无入口，本地数据全部丢失。**

> ⚠️ 阅读顺序：**一~六节是 21:30 的审计快照（问题清单）**；**七节是滚动修复进度与最新验证结果**。P0 批次（含追加发现的 P0-6）已全部修复并完成打包实机验收。

---

## 一、先说截图里"什么都没有"的实测结论

| 实测项 | 结果 |
|---|---|
| 打包 exe 的 `/api/settings` | 返回 `d2r_root: ""`（配置**没有**被读到） |
| 打包 exe 的 `/api/plugins` | 返回 `configured: false` |
| exe 解包目录 `%TEMP%\_MEI*\client.log` | **存在**（前端日志被写进临时目录） |
| 项目目录 `settings.json` | exe 从未读取 |
| 静态资源 `/css/style.css`、`/js/*.js` | 全部 HTTP 200、内容完整 |
| pywebview 窗口内 JS 执行 | 正常，`hasApp/hasPlugins/hasEditor/hasSettings` 全部就绪，**无任何 JS 错误** |

**定性**：前端本身没坏（实测能正确渲染出"未配置 D2RLoader 目录"引导页）。截图里内容区纯空白，是因为**用户配置在打包版里根本没被读到**（见 P0-1），导致每次启动都退回"未配置"状态；加上插件页在等待接口返回期间**没有任何 loading 占位**（P2-19），首屏就是空白，看起来像"功能没了"。而截图底部那句"未配置 D2RLoader 目录"正是这条链路的直接产物。

> 本轮已在页面里加了客户端错误上报通道（`POST /api/client-log` → `client.log`）。这是 `--noconsole` 包体下唯一能看到前端异常的手段，建议长期保留（路径需按 P0-1 迁移）。

---

## 二、P0 阻断级（不修 = 功能不存在）

### P0-1 打包后所有本地数据写进临时解包目录，重启即清零
- **证据**：实测打包 exe 的 `client.log` 落在 `C:\Users\Administrator\AppData\Local\Temp\_MEI00001dc42\`；`/api/settings` 空、`/api/plugins` `configured:false`。
- **根因**：`web/api.py:30-31` 与 `web/app.py:19` 用 `_PARENT = dirname(dirname(__file__))` 定位数据文件。PyInstaller onefile 下 `__file__` 指向 `_MEIPASS` 临时目录，退出即删。
  涉及：`settings.json`、`translate_cache.json`、`client.log`、`crash.log`、`plugin_config_map`（手动关联）。
- **后果**：D2RLoader 目录、百度/AI 密钥、插件↔配置手动关联、翻译缓存**每次启动全部丢失**。PRD §10「设置修改后重启软件 → 配置保留」必然失败。
- **修复**：新增 `configview/paths.py` 统一数据目录：打包态 → `%APPDATA%\ConfigView\`；源码态 → 项目根目录。四个文件全部改用它；首次运行自动从旧位置迁移。
- **验收**：打包 exe 里配好目录 → 关掉 → 重开 → 插件列表直接出现 12 个插件，且 `%APPDATA%\ConfigView\settings.json` 存在。

### P0-2 翻译整条链路不可用（用户点名的"翻译相关的所有功能"）
- **证据 1**：`web/api.py` 第 558/561/564 行用了 `asyncio.*`，但**全文没有 `import asyncio`** → WebSocket 翻译在第一个进度回调就抛 `NameError`，被外层 `except` 吞掉变成 `{"type":"error"}`。
- **证据 2**：`on_progress` 里 `asyncio.run_coroutine_threadsafe(..., asyncio.get_event_loop())` 写法本身错误——在 executor 线程里调 `get_event_loop()` 会抛/拿到错的 loop。正确做法是主循环先持有 `loop` 再跨线程投递。
- **证据 3**：前端收到 error 只 `console.error`（`editor.js:386/419`），**用户在界面上看不到任何反应**，既不知道没配密钥，也不知道是坏了。
- **证据 4**：翻译结果只存 `tab.translations` 内存，缓存文件又因 P0-1 每次丢失 → 第二次打开同文件不可能秒出。
- **修复**：补 `import asyncio`；重写 WS 翻译（主循环持 loop + `run_coroutine_threadsafe`）；错误分类回传（未配置密钥 / 网络失败 / 引擎拒绝），在状态栏与卡片上给出一次性非侵入提示，无密钥时静默降级显示原文。
- **验收**：填好百度密钥 → 打开 `ruffneckk-floating-damage.toml` → 注释与选项名出现中文；关掉重开 → 0 请求秒出；清空密钥 → 状态栏提示"翻译引擎未配置"，界面显示原文不刷错误。

### P0-3 界面完全没有设置入口
- **证据**：`web/static/index.html` 全文无"设置"字样、无菜单栏；`Settings` 对象只在"未配置目录"的空状态里被引用一次。
- **后果**：**目录一旦配好，改密钥/换引擎/换目录/切换浏览器模式全部无路可走**。这就是截图里找不到设置按钮的原因。
- **修复**：补齐 PRD §2 的顶部菜单栏（文件/工具/设置）+ 侧栏底部「⚙ 设置」常驻按钮 + 快捷键 `Ctrl+,`（任选其一不够，至少要有一个**任何状态下都可见**的入口）。
- **验收**：插件列表已加载的状态下，2 次点击内能打开设置并保存生效。

### P0-4 打开配置文件功能实际不可用
- **证据 1**：`app.js:190` 用 `e.target.files[0].path`。`File.path` 是 Electron 私有属性，**Chromium/WebView2 不提供** → `undefined` → `/api/open?path=undefined` → 404。
- **证据 2**：唯一入口是侧栏"配置编辑"的**双击**（`app.js:179`），界面上没有任何提示；编辑页无标签时的空状态也没有"打开"按钮。
- **后果**：PRD §10「配置编辑页独立可用（Ctrl+O 打开任意配置）」不成立；用户无法打开任意配置文件，只能点插件行的「配置」。
- **修复**：接 pywebview JS 桥（`webview.create_window(..., js_api=...)`）暴露原生文件对话框；浏览器模式退化为"粘贴路径"对话框；编辑页空状态 + 工具栏各加一个显式「打开配置文件」按钮。
- **验收**：点「打开配置文件」→ 弹系统文件对话框 → 选中 toml → 右栏渲染出 9 个分组的卡片流。

### P0-5 数组值改了不保存（静默丢数据）
- **证据**：`editor.js:99/106` 数组小框只挂了 `oninput`（只改内存），**唯一调用 `commitArray` 的地方是调色盘**（`editor.js:258`）；失焦/回车都不提交。
- **后果**：手改 RGBA 数字 → 色块会跟着变色（看起来生效了）→ 保存后文件里还是旧值，用户以为改好了。这是比"功能缺失"更危险的静默数据丢失。
- **修复**：数组小框补 `onblur`/回车提交 + 逐项数字校验（非法标红不提交）+ 提交失败回滚显示。
- **验收**：改第 2 个小框 → 保存 → 与原文件 diff，该数组确实变化。

### P0-6 编辑器**所有写操作**全部失效（数组/数字/字符串/布尔/新增/删除/改名/写回）
- **发现方式**：P0-5 修完后，无头 E2E 仍报 `array_committed=false`。顺着"改完读回来还是旧值"往下挖，才暴露这是**面**而不是**点**的问题。
- **证据**：`app.js:159 selectTab()` 里 `const data = await API.getTab(tabId); Editor.render(data)`，而 `GET /api/tab/{id}`（`api.py:245-246`）返回体是 `{path, name, fmt, modified, data}`，**不含 `tab_id`**。于是 `Editor.currentData.tab_id === undefined`。
- **后果**：`editor.js` 里 **9 处**写操作（`updateEntry`×4、`addEntry`、`edit`、`deleteEntry`、`writeback`、`writebackAll`）全部 POST 到 `/api/tab/undefined/...` → 404 → 被 `try/catch` 吞成一句 toast。**整个配置编辑页"能看不能改"**：界面上数字变了、色块变了、开关跳了，磁盘/后端从未变化。比 P0-5 更严重，且同样静默。
- **为何之前没发现**：`undoCurrent()`（`app.js:314`）和 `selectTab` 之外的调用点**恰好**手动补了 `tab_id`，掩盖了 `selectTab` 这条主路径；旧测试只测后端 API（直接打 HTTP），没走前端 `selectTab` 渲染 → 写回这条真实链路。
- **修复**：`selectTab` 改为 `Editor.render(Object.assign({}, data, { tab_id: tabId }))`。
- **验收**：无头 E2E 断言 `tab_id_present=true`、`array_committed=true`、`bool_committed=true`（第二条写路径）、`edit_failed_toast=false` —— 全部通过。

---

## 三、P1 主要缺失（PRD 明确要求，未实现或实现错误）

| 编号 | 缺失项 | 证据 | 修复要点 |
|---|---|---|---|
| P1-6 | **编辑选项名 / 编辑注释未实现** | `editor.js:328-335` `doEdit` 直接 `alert("编辑功能待后端扩展")`；后端也没有 edit API | 后端加 `/api/tab/{id}/edit` + `config_model` 的改名/改注释方法；弹窗接上；入撤销栈 |
| P1-7 | **插件列表无中文摘要**（PRD §8.2） | `page_plugins` 只渲染名称/大小/日期/配置；`/api/plugins` 也没返回摘要 | `/api/plugins` 增量返回插件名翻译（走当前引擎 + 缓存）；禁用行摘要位置显示"已禁用" |
| P1-8 | **顶部菜单栏缺失**（PRD §2） | `index.html` 无菜单栏 | 文件（打开/保存/另存为/退出）、工具（清空翻译缓存）、设置 |
| P1-9 | **「另存为」缺失**（PRD §5 工具栏） | 全项目无该功能 | 加 `/api/tab/{id}/save-as` + 原生保存对话框 |
| P1-10 | **目录校验未接 + 浏览器模式无 UI** | `API.validateRoot` 已定义但**前端从未调用**；`use_browser` 在前端也搜不到 | 设置里选完目录即调校验，缺 `plugins/`、`config/` 时提示重选；补"用浏览器打开"开关 |
| P1-11 | 翻译错误对用户不可见 | 前端仅 `console.error`（`editor.js:386/419`） | 与 P0-2 一并做：状态栏一次性提示 + 卡片降级显示原文 |
| P1-12 | **写回内容可能错位** | `editor.js:444` 写回取 `e.tr_key \|\| e.tr_comment`，注释翻译会被当成选项名翻译插进文件（PRD 只允许写回选项名翻译）；且选项名一侧**没有单条「译」按钮** | 写回严格取 `tr_key`，缺失时提示"请先翻译选项名"；key 行补「译」按钮 |
| P1-13 | 数字校验缺文案 | `validateNum` 只切换 class，PRD 要求"标红 + 需为数字" | 加行内提示/tooltip |
| P1-14 | **窗口退出无未保存确认** | 标签关闭有确认（`app.js:88`），关闭窗口没有 | pywebview `window.events.closing` 里检查未保存标签并弹三选（保存/放弃/取消） |
| P1-15 | **添加插件"两者保留"会复制出多余副本** | 前端先调 `/api/plugins/add`（后端 resolver 恒为 `skip`，已把非冲突项装入），再调 `add-resolved?mode=rename` **重传同一批文件** → 刚装入的非冲突项这次变成"冲突"→ 被改名成 `xxx (1).dll` 复制一份 | 改为"上传前先探测冲突 → 一次带模式上传"，或后端返回暂存句柄让二次调用不重传 |
| P1-16 | 状态栏无引擎/翻译状态常显 | 状态栏只有文件·格式·项数·未保存 | 补当前引擎与翻译进度（PRD §2） |

---

## 四、P2 体验与一致性

| 编号 | 问题 | 证据 | 说明 |
|---|---|---|---|
| P2-17 | 插件页首屏无 loading 占位 | `Plugins.load()` 期间内容区为空 | 加骨架/加载态，避免"看起来坏了"（对应截图现象） |
| P2-18 | 撤销栈污染、粒度差 | `api.py:248` `tab.undo_stack[-1] is not tab.lines` **恒为真**（每次 snapshot 都是新 list），每次改值都压栈，50 上限很快占满 | 同键连续编辑合并压栈；上限可配 |
| P2-19 | 端口变化导致状态不同步 | `app.js:129` 用 `localStorage` 缓存 `d2r_root`，端口 17260→17261 时 origin 变了就丢 | 改用服务端返回的 `configured/d2r_root` 渲染 |
| P2-20 | 未保存检查被绕过 | 前端关标签走 `/force-close`，后端 `/close` 的 409 形同虚设 | 统一走确认流程 |
| P2-21 | 首次启动白屏 1~3 秒 | onefile 每次解包 19MB | 换 `--onedir` 或加启动 splash |
| P2-22 | 调色盘实现方式待实测 | 用游离 `<input type=color>` + `click()` | 若 WebView2 下不弹窗，改走 pywebview 原生对话框 |

---

## 五、PRD §10 验收标准当前达成情况

**插件管理**

| 验收项 | 现状 |
|---|---|
| 首启引导 + 设置选目录校验通过 + 列表出现全部 dll | ❌ 引导有；**设置无入口(P0-3)**、校验未接(P1-10)；且目录每次都丢(P0-1) |
| 开关启停 dll+同名 mpq、锁定时提示 | ✅ 达标（单元测试 + API 实测） |
| 添加 zip / 冲突三选 | ⚠️ 部分（zip 与三选逻辑通过测试，但"两者保留"会产生多余副本 P1-15） |
| 自动关联 floating-damage、无配置可手动指定 | ✅ 达标（接口实测 config_path 正确） |
| 点「配置」→ 右栏新开标签页 | ✅ 达标（走服务端路径，不受浏览器限制） |

**配置编辑**

| 验收项 | 现状 |
|---|---|
| 打开 toml → 分组全渲染、滑块/数字/数组控件 | ⚠️ 渲染通过（实测），但实际是 **9 个分组**（PRD 写 8，需更正） |
| 关闭布尔 → 卡片整块变灰 | ⚠️ 代码有（`.bool-off`），需人工看一眼视觉 |
| 调色盘选色 + 数字框与色块双向同步 | ❌ 数字框方向不同步到后端（P0-5） |
| 数字 `abc` 标红 / 超范围标黄 | ⚠️ 颜色有、文案缺（P1-13） |
| 打开自动翻译 + 缓存秒出 + 无密钥不报错刷屏 | ❌ **完全不成立**（P0-2 + P0-1） |
| 单条/批量写回、已有的跳过 | ⚠️ 代码在，但翻译结果拿不到（P0-2）；写回取错字段(P1-12) |
| 混合修改后 diff 无损（注释/空行/缩进/CRLF） | ✅ 达标（解析层 11/11 测试） |
| 保存前 .bak + Ctrl+Z 连续撤销四类操作 | ✅ 达标（测试通过；粒度问题见 P2-18） |
| 两个配置文件标签切换、未保存状态独立 | ✅ 达标 |

**通用**

| 验收项 | 现状 |
|---|---|
| 关闭未保存标签/退出弹确认 | ⚠️ 标签有、**退出没有**（P1-14） |
| 设置引擎/密钥/目录后重启保留 | ❌ **实测失败**（P0-1） |
| 干净 Windows 双击可运行、核心流程可用 | ⚠️ exe 能跑（实测），但核心流程因 P0-2/P0-4 不达标 |

**需同步更正 PRD 的事实**：插件 dll 数量 14 → **12**；配置分组数 8 → **9**；§2 的菜单栏尚未实现（属 P1-8）。
✅ **已于本次提交执行**：`PRD.md` §10 两处数字按实机实测改为 12 / 9；`DEV_PLAN.md` 同步改为 12；
另修正 `PRD.md` §7 数据文件位置（程序目录 → `%APPDATA%\ConfigView`，附 onefile 解包目录说明）
与 §10 色块验收行（补记应用内调色盘的三条改色途径，系统取色器仍保留）。§2 菜单栏已由 P1-8 实现，无需改 PRD。

---

## 六、建议修复批次

| 批次 | 内容 | 理由 |
|---|---|---|
| **第 1 批（P0，必做）** | P0-1 数据目录迁移 → P0-2 翻译链路 → P0-3 设置入口 → P0-4 原生文件对话框 → P0-5 数组提交 | 这 5 项互相咬合：数据目录定不下来，翻译缓存/密钥就没意义；设置入口不修，用户连密钥都填不了 |
| **第 2 批（P1）** | P1-6/7/8/9/10/12/14/15 | PRD 明确要求且用户可见 |
| **第 3 批（P2）** | P2-17/18/19/20/21 | 体验与一致性，不阻断使用 |

修复顺序建议按批次串行，每批完成即补对应测试（解析层/插件层已有 22 项测试作为回归基线，翻译链路需新增 WS 端到端测试）。

---

## 七、修复进度（滚动更新）

| 编号 | 状态 | 落点 | 验证方式 |
|---|---|---|---|
| P0-1 数据目录 | ✅ 已修 | 新增 `configview/paths.py`；`web/api.py` 四个数据文件改走 `app_paths.data_path()` | 单测（frozen 迁移、设置持久化）；E2E `meta_datadir` 指向项目根 |
| P0-2 翻译链路 | ✅ 已修 | `api.py` 补 `import asyncio`；重写 `/ws/translate`（主循环持 loop + `run_coroutine_threadsafe`）；错误分类回传 | 真实 uvicorn 起服的 WS 端到端测试 |
| P0-3 设置入口 | ✅ 已修 | `index.html` 侧栏底部常驻 `#btn-settings`；`Settings.open()` 全字段；快捷键 `Ctrl+,` | E2E：`modal_open=flex`、5 个字段齐全、非法目录 `modal-hint warn` |
| P0-4 打开文件 | ✅ 已修 | `web/app.py` `NativeApi.pick_config_file`；浏览器模式退化"粘贴路径"；`Ctrl+O` | E2E：`openFile()` 后渲染出 53 张卡片 / 9 分组 |
| P0-5 数组提交 | ✅ 已修 | `editor.js` 数组框补 `onblur` 提交 + `dirtyArrays` 标记 + 非法标红不提交 | E2E：`array_committed=true` |
| **P0-6 编辑器写路径** | ✅ 已修 | `app.js selectTab()` 注入 `tab_id` | E2E：`tab_id_present=true`、`bool_committed=true`、无误失败 toast |
| P1-7 插件中文摘要 | ✅ 已修 | `/api/plugins/summaries`（引擎故障时优雅降级）+ `plugins.js` 行内摘要 | API 测试 + E2E `plugin_rows=12` |
| P1-10 目录校验 | ✅ 已修 | `Settings.validate()` 调 `/api/settings/validate-root`；补 `use_browser` 开关 | E2E：`invalid_hint=modal-hint warn`、`field_browser=true` |
| P1-12 写回取错字段 | ✅ 已修 | `writeback` 严格取 `tr_key`，缺失提示"请先翻译选项名"；补 `has_key_comment` 跳过 | E2E：`writeback_guard=true` |
| P1-13 数字校验文案 | ✅ 已修 | `.num-hint` 行内"需为数字" | E2E：`range_hints=12`（含提示位） |
| P1-16 状态栏引擎 | ✅ 已修 | `#status-engine` 常显当前引擎 | E2E：`status_engine=百度翻译` |
| P1-14 退出未保存确认 | ✅ 已修 | `app.py` `window.events.closing` + `NativeApi.has_unsaved()` | 单测 `has_unsaved` 三种状态（无标签/无改动/有改动）；确认框本身属 WebView2 视觉，需人工看一眼 |
| P1-15 添加插件双副本 | ✅ 已修 | 改为"先探测 → 一次带模式上传" | API 测试（probe/rename/skip 流） |
| P1-6 编辑选项名/注释 | ✅ 已修 | 后端 `/api/tab/{id}/edit` + `EditEntryReq`；`config_model.set_key/set_entry_comment` | 单测（改名/改注释 + 撤销） |
| P1-8 顶部菜单栏 | ✅ 已修 | `index.html` 新增 `#menubar`（文件/工具/设置 三个下拉）+ `app.js` `toggleMenu/menuAction/quitApp` | E2E：`menubar_present=true`、`menu_items=文件/工具/设置`、`menu_dropdown_open=true`、`menu_has_save_as=true` |
| P1-9 另存为 | ✅ 已修 | 后端 `/api/tab/{id}/save-as` + `SaveAsReq`；前端 `Bridge.pickSavePath` / `saveAsCurrent` / 工具栏按钮 / `Ctrl+Shift+S` | 单测 6 项 + E2E `save_as_ok=true` + exe 实机真实落盘 |
| P2-17 首屏 loading | ✅ 已修 | `plugins.js` 加载态 | E2E `plugin_rows=12`（不再空白） |
| P2-18 撤销栈污染 | ✅ 已修 | `api.py` 新增 `_fingerprint` + `push_undo()`（按内容指纹去重），6 处压栈点统一走它 | 单测：同值重复提交不增快照、真实改动可逐步撤销回退 |
| P2-19 端口变化丢目录 | ✅ 已修 | 状态栏/侧栏改由 `/api/settings` 返回的 `d2r_root` 渲染，已无 `localStorage` | 静态核查：全项目 `localStorage` 命中 0 处 |
| P2-20 未保存检查被绕过 | ✅ 已修 | 新增 `requestCloseTab()`：先调 `/api/tab/{id}/close`（有未保存返回 409），确认后再 `/force-close` | 单测 `/close` 409 语义 + E2E `writeback_guard` 同类保护断言 |
| P2-22 调色盘 | ✅ 已修 | 改为**应用内调色盘**（12 色块 + 取色器 + `#RRGGBB` 输入 + 预览），不再依赖系统级 `<input type=color>`；新增纯函数 `itemsToHex`/`hexToItems` | E2E：`palette_modal`、`palette_swatches=12`、色值双向换算、`color_committed=true`（真实落库）、非法色值 `bad_color_rejected=true` |
| P2-21 首启白屏 | ✅ 已定 | **保持 onefile** | 实测冷启动：onefile **2.14s** vs onedir 1.38s，仅差 0.76s；不值得用 36MB 目录换。见下方"冷启动实测" |

**回归基线**：`tests/` 共 **101** 项（解析层 11 + 插件层 11 + 翻译层 11 + 修复专项 68），全绿；另有
① 无头 Chromium 真实 DOM 的 UI E2E（**50** 项断言，`web/static/_e2e.html`）；
② **打包 exe 实机验收 21 项**（`tests/e2e_exe.py`）。

**冷启动实测（`tests/startup_bench.py`，各 3 次）**：

| 形态 | 体积 | 冷启动 | 结论 |
|---|---|---|---|
| onefile | 单文件 18.8MB | 2.12 / 2.13 / 2.17s（均 2.14s） | **采用** |
| onedir | exe 7.7MB + 目录 36MB | 1.38 / 1.39 / 1.38s（均 1.38s） | 差异仅 0.76s，不值得 |

> ⚠️ 中途曾误报"冷启动 8.6~9.0s"。根因是**测量工具自身**：本机对关闭端口的 `connect`
> 不会立即返回 RST，而是等满超时，串行扫 41 个候选端口要 8.5s，于是把扫描开销算进了冷启动。
> 改用并发扫描（`tests/portscan.py`）后得到上表真实值。这条同时暴露并修正了一个更严重的
> 问题：**exe 验收里的"重启持久化"曾是假阳性**——PyInstaller onefile 的引导进程会再拉起
> 子进程运行应用，只 `terminate` 引导进程会留下孤儿继续监听，第二次探测读到的其实是旧进程。
> 现在关闭改为按进程树（`taskkill /T`），并强制断言"端口已释放 + 二次启动确实重新解包"。

**打包 exe 实机验收结果（2026-09-19 22:15，21/21 通过）**：

| 验证点 | 结果 |
|---|---|
| 数据目录 = 持久位置 | ✅ `C:\Users\Administrator\AppData\Roaming\ConfigView` |
| 旧数据自动迁移 | ✅ `dist\settings.json` → `%APPDATA%\ConfigView\settings.json` |
| 冷启动 | ✅ 2.2s |
| 重启后设置保留 | ✅ 端口真正释放（2.1s 重新解包）后，`d2r_root` 与 12 个插件均保留 |
| 翻译链路 | ✅ 真实 WebSocket 返回：`Damage Multiplier` → **伤害倍率** |
| 另存为 | ✅ 真实落盘 + 标签页切换到新文件（`cv_exe_saveas.toml`） |
| P0/P1 修复已进包 | ✅ `app.js`(tab_id / save-as) · `editor.js`(数组 onblur) · `index.html`(设置入口 / 菜单栏 / 另存为) |
| 启动无崩溃 | ✅ 无 `crash.log` |

**UI E2E 覆盖（50 项）**：设置弹窗 5 字段 + 非法目录告警、顶部菜单栏（存在/位置/三项/展开/含另存为/可收起）、
状态栏通栏、53 张卡片 / 9 分组、数组提交落库、**布尔开关写回落库**、写回保护、`tab_id` 注入、
翻译全部/写回全部按钮、另存为入口 + 真实落盘、搜索过滤、**调色盘色值换算与真实落库、非法色值被拒**。

---

### 第 8 轮（2026-10-05）：设置弹窗放不下 / 主题切换 / 档案备注 / 切换版本不换 loader / 启动页选 mod

来源：腾讯文档《待优化修改清单》第 8 轮 5 项（I1–I5）→ `需求确认稿-第8轮.md` → `设计稿-第8轮.md`。
**清单里 I4 写的是「切换版本 loader 版本没有实现」，实测结论相反：机制没坏，是建档时的取源错了**（见下）。

| 项 | 状态 | 落点 | 完成标志的实测证据 |
|---|---|---|---|
| **I1** 设置弹窗可滚动 + 固定「确定」+ 脏检查 | ✅ | `style.css` 新增 `.modal-box.modal-scroll`；`app.js` `showModal(html, wide, scroll)` 三参 + `window._modalBeforeClose` 钩子；`plugins.js` `Settings._snapshot/_dirty/cancel` | E2E：`.modal-body` 的 `overflowY=auto`、box `max-height=738px`、footer 底边在 900px 窗口内、滚到底能看到「翻译缓存」、主按钮文案「确定」、改字段后 `_dirty()=true`、点取消先弹中文确认且答 false 时保持打开 |
| **I2** 主题开关移到菜单栏末尾 | ✅ | `index.html` `menu-spacer` 与 `menu-hint` 之间插 `#btn-theme-toggle`（内联双 SVG）；`style.css` 按 `html[data-theme]` 显隐；`app.js` `Theme.toggle()`；设置里主题改「跟随系统」复选框 | E2E：按钮位置正确、内联 SVG 恰好 2 个、图标随实际主题、**真点按钮**后 `data-theme` dark→light 且 `settings.theme` 同步持久化、设置里已无 `#set-theme` 下拉 |
| **I3** 档案备注可编辑 | ✅ | 新增 `statepack.set_note()` + `POST /api/statepacks/note`；卡片与详情弹窗双入口（索引寻址） | E2E：写「东日」→ 接口回读一致 → 卡片 `.pack-note` 显示；详情弹窗 footer 有「改备注」；再置空 → 回读为 `""` 且卡片不再显示。注：备注字段本身早就存在，缺的是写入入口 |
| **I4** 导入只存三件套 + 修静默假成功 | ✅ | `importer.import_release` 改为包内取三件套（临时目录 → `create_state_pack(scopes=[], kind=KIND_LOADER, loader_dir=tmp)` → `finally` 清理）；新增 `statepack.KIND_LOADER`；`restore_loader` 空/部分均报错且不碰目标目录 | E2E + Python 兜底：假官方包导入的档案三件套 SHA-256 **== 包内成员**且**!= 沙盒初始安装**；档案无 `scopes/`、`kind=loader`；切换后已装 exe 指纹变成档案里的；空 `loader/` 档案切换 `ok=false`（报错点名"没有任何三件套文件"） |
| **I5** 启动页 mod 选择框 | ✅ | 新增 `plugin_manager.set_default_mod()`（行级改写）+ `GET /api/mods`（列 `Mods\` **全部**目录）+ `POST /api/mods/default`；`launch.js` `#launch-mod` 下拉 + 范围联动 | E2E：下拉含「（不启用模组）」+ Alpha（无 `d2rloader\` 的 Beta 也在列，`scopes.discover()` 会漏它）；选 Alpha → 全局 `default_mod` 变 + 侧栏范围联动；选「不启用」→ 清空。**字节级 diff：相对动手前基线只改 1 行且是 `default_mod` 行，注释 6→6、总行 18→18** |

**本轮根因（值得单独记）**：`import_release` 调 `create_state_pack` 时**漏传 `loader_dir`** → 默认取 `game_dir`
→ 档案里的三件套是「建档那一刻游戏目录里的现成品」。实测已安装 / `1.3.1-beta` 档案 / `1.2.0-beta` 档案的
三件套 SHA-256 **三方完全相同** → 「切换」等于把文件换成它自己，所以点多少次版本都不变。
**探针还挖到一个清单没提的缺陷**：`loader/` 目录存在但为空时 `restore_loader` 返回 `ok=True`，
一个文件没换却报成功（静默假成功），已一并修。

**验证结果**：
- 后端单测 **481** 项（基线 411 ＋ 新增 `test_round8.py` 70），基线无一条由绿转红
- 真实 DOM E2E **209** 项 / 硬失败 0（基线 157 ＋ 新增 52）
- 打包 exe 实机 **73** 项（基线 58 ＋ 新增 15）
- **反向验证**：把 `loader_dir=tmp` 改回 `game_dir` 重跑 E2E → `i4_sha_matches_pack`、
  `i4_sha_differs_installed`、`i4_switch_changed_exe` **三条立即报红**（包内 `6b8af919…` vs 档案 `787294c5…`＝已装）。
  **新断言确实抓得住这个 bug，不是假防线。**
- 顺手修 `tests/test_importer.py` 一条**编码旧行为**的断言（「档案里含范围配置层」）→ 改为 I4 新语义
- 全程用户真实的 `d2rloader.toml` 与 `%APPDATA%` 下真实档案**只读**；E2E 写操作全在临时沙盒；
  exe 实机只测**拒绝**分支（端点在落盘前完成校验，不碰真实 toml）

### 第 7 轮（2026-10-05）：启动页点开关报「保存失败: [object Object]」

**现象**：启动页里点布尔开关，右下角弹两条 `保存失败: [object Object]`，开关值不落盘。

**根因是两层，缺一不可**：

| # | 层 | 问题 | 修法 |
|---|---|---|---|
| D1 | 前端传参 | `launch.js` 的开关 `onclick` 传的是 **JS 布尔字面量**（`Launch.setEntry(15, true)`），而 `UpdateReq.value: Optional[str]` → Pydantic **422**，开关 100% 存不上 | 改传字符串字面量 `'true'/'false'`；`setEntry` 内加 `String()` 归一化兜底 |
| D2 | 错误呈现 | `errText()` 对 422 的 `{detail:[{loc,msg,...}]}` 直接字符串化 → 界面只剩 `[object Object]`，真实原因被吞 | 前端解析数组拼「字段：原因」；后端加 `RequestValidationError` handler，422 返回中文一句话 + `errors` 明细备查 |

**为什么上一轮「389 + 143 + 55 全绿」还是漏了**：DOM E2E 里 H6 的写值断言写的是
`API.updateEntry(id, idx, "true")` —— **绕开了界面的 `onclick`**，恰好把出问题的那一行跳过去了。
「测了功能」不等于「测了交互路径」。

**验证（三条链 + 反向验证）**：
- 单测 **411** 项（新增 `tests/test_round7.py` 22 项，含**静态契约检查**：扫源码禁止
  `setEntry(i, <裸布尔/模板表达式>)` 复现，且该规则自带自检）
- DOM E2E **157** 项（新增 `h6b_*`：**真实点击** `.switch` → 断言成功 toast + 值落盘翻转 + 无 error toast；
  `et_*`：errText 对 422 的解析）
- exe 实机 **58** 项（新增：包内 launch.js/app.js 已含修复 + 422 返回中文）
- **反向验证**：把代码改回修复前写法重跑 —— 静态检查报红 2 项、E2E 报红 `h6b_switch_ok`/`h6b_err_toasts`，
  且此时错误提示已是中文（证明 D2 独立生效）。**新断言确实抓得住这个 bug，不是假防线。**
- 全程只在真实 toml 的**副本**上验证，用户真实文件只读；改一项后字节 diff 仅 1 行，注释与键序未动。


