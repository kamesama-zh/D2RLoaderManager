# 项目长期约定（D2RLoader 管理器）

> 只记**跨会话仍然成立**的约定与坑；每日流水见 `YYYY-MM-DD.md`。
> 详细案例见仓库根 `测试与验收经验.md`（§1–§29）。

## 文件与编码

- **行尾是混合的，必须逐字节保持原样**。`.gitattributes` 明确 `* -text`（不做换行符转换）。
  实测：仓库里**多数**文件是 CRLF，但 `目标与进度.md` 是 **LF**。
- ★★ **用 Python 写文件时必须显式指定 `newline=""`**：
  ```python
  io.open(p, "w", encoding="utf-8", newline="")   # 写
  io.open(p, "r", encoding="utf-8", newline="")   # 读（不然 \r\n 被吞成 \n）
  ```
  否则 Windows 上 `\n` 会被自动翻成 `\r\n` —— 一次编辑就把**整个文件**变成 diff
  （实测：`目标与进度.md` 886 行全变；`git diff --ignore-cr-at-eol --numstat` 才知道
  真实改动只有 76/2）。改完**用 `git diff --numstat` 核对**改动量是否合理。
- 归档与产物目录已在 `.gitignore`：`tests/_ui_review_shots/`、`实验用插件包/`、`_ck.js`、`_e2e.out`。

## 界面文案

- **不要写 markdown 的 `**粗体**`**：界面是纯文本 / 内联 HTML 渲染，星号会**原样显示**。
  HTML 渲染的地方用 `<b>`，纯文本用「」。守卫：`tests/test_js_static.py` 规则③。
- **本机 cp936**：`.bat` 一律纯 ASCII；需要中文输出用 `for %%f in (...) do echo %%f` 动态取。
- `⚠️` 里的 U+FE0F 会被 `tests/test_icons.py` 拦（项目老坑）。

## 前端

- **切页/加载一律走 `App.beginLoad(page)` / `App.loadAlive(tok)` / `App.cancelLoad()`**
  （`web/static/js/app.js`）：`switchPage()` 会 `cancelLoad()` 把上一页在途请求 abort 掉；
  各页 `load()` 把 `tok.signal` 传给主请求，并在**每个 `await` 之后**校验 `loadAlive(tok)`，
  不通过就丢弃结果、不写 DOM。被取消**不当错误**（catch 里先校验令牌）。
  ⚠ `loadAlive` **只判令牌**，不要再加「必须是当前页」——`init()` 里会无条件先
  `Plugins.load()`（那时当前页还不是它），加了会把预加载挡成「只画加载态」（实测红 393 项）。
- 模板字符串里的 `<!-- -->` 注释**不能出现反引号**（会提前结束模板、静默截断返回值）。
  守卫：`tests/test_js_static.py` 规则①。
- **注释里别写「方法名 + 左括号」**（如 `Editor.render(`）—— 静态守卫用正则扫调用点，
  会把注释里的字样也算进去（实测）。守卫：`tests/test_fixes.py`。
- 调用的 API 方法必须真在 `app.js` 的 `API` 字面量里（曾出现 `API.install` 不存在、
  按钮从来没生效）。守卫：`tests/test_js_static.py` 规则④。
- **详情页与列表都渲染在 `#lib-list` 里** → 「可能发生在详情开着时」的重画必须走
  `Library._repaint()`，直接 `render()` 会把详情冲掉。
- CSS 一律走 token：圆角/字号/间距不许裸 px。守卫：`tests/test_css_tokens.py`。
- ★ **工具条一律 `class="toolbar …"`**（页面自己的类只做差异化附加，如 `.mods-toolbar`）：
  顺序 = 搜索(`.search-box`) → 次要按钮 → `.spacer` → 信息 → 设置项 → 动作；
  每页**最多一个** `.btn.primary`。自建类名会让 `tools/_probe_ui_audit.py` **量不到**
  （模组页曾因此 `tbH` 恒 0，体检空转很久）。守卫：`test_js_static.py` 规则⑨ + E2E `q20_*`。
  ⚠ 工具条里的竖分隔线用 `--border-light`，`--border` 在深色底上 1px 看不见。
- ★ **给某个页面加的 CSS 规则必须带 `#page-xxx` 作用域** —— `.group-entries`
  就因为没带作用域，把插件库的「卡片网格」串到了配置编辑页（2026-10-16 用户反馈问题 2）。
- ★★ **插件库条目的主键是 `pkg_dir`，不是 `lib_name`** —— 同一插件的多个版本
  在库里是**多条记录、多个 `pkg_dir`**，而 `lib_name`（文件名）完全相同
  （2026-10-21 实测：buff-panel 三条记录 `lib_name` 都是 `d2rl-buff-panel.dll`）。
  凡「精确指某一条」的地方（安装清单、启用/停用、Hub 溯源、删库、元数据）
  都必须用 `plugin_library.entry_key(entry)`；`find_entry(idx, name, pkg_dir)`
  带了 pkg_dir 才对得上。清单也按 `entry_key` 记账（老的 `lib_name` 键只读兼容）。
  另：`data` 是 MANUAL_TARGETS（工具不自动落盘）→ 收集/回收时**必须跳过**，
  否则会删掉用户手工合并的数据表。
- ★★ **调 pywebview 桥（`Bridge.call`）必须按后端返回的"真实形状"取值** ——
  `web/app.py` 里各 `pick_*` 的返回**不统一**：
  `pick_config_file` / `pick_save_path` / `pick_folder` → **字符串或 None**；
  `pick_archive_files` / `pick_plugin_files` → **列表**；
  `pick_plugin_package` → **`{kind, path}`**。
  2026-10-18 实测事故：数据目录的「浏览…」写成 `if (!r || !r.path) return;`，
  而 `pick_folder` 返回字符串 → 永远没有 `.path` → **选完直接 return、输入框永远空**。
  ⇒ 写调用时**先看后端那一行的 return**；跨形状取值时两种都兼容。

## 工具（探针）

- `tools/_probe_switch_freeze.py`：**切页卡死类**问题的探针。CDP + **真实时钟** +
  驱动**真应用**（`/`），可给 `/api/*` 加人为延迟把「加载在途」的窗口撑开；
  报告同步耗时 / 心跳 / 卡在加载态的页 / **在途请求数** / 后端微基准。
- `tools/_probe_switch_speed.py`：**切页耗时**探针（逐页「switchPage→画完」ms + 每个请求耗时，
  分首访/再访）。
- `tools/_probe_backend_bench.py`：**后端隔离基准**（每端点单次 + 8 并发，判是否串行）。
  ★ 量性能必须**隔离**：浏览器侧的数字里混着排队（实测 `/api/files` 浏览器侧 19s、隔离只 7ms）。
- `tools/_shot_editor_layout.py`：**布局类**改动的 A/B 截图 + 量化（同一份 DOM 换 CSS）。
- ★ `tests/e2e_ui.py` 跑在 `--virtual-time-budget` 下，**有未决 fetch 时虚拟时钟会冻住**
  —— 「加载在途 / 并发交互」类问题**在那里复现不出来**，必须用工具探针。
- ★ 给**末尾挂了 `app.mount("/", StaticFiles)`** 的 app 加测试用路由要注意注册顺序
  （后加的路由会被兜底挂载吞掉）→ 改用**中间件**。

## 后端性能（本机实测基线，2026-10-17）

- **只读 GET 端点一律写 `def`（同步），不要 `async def`** —— FastAPI 把 `async def`
  跑在事件循环上，里面做阻塞 I/O 会把**所有请求**串行化（实测改造前每个端点
  8 并发 ≈ 8 × 单次）。已把 27 个只读端点改成 `def`。
- ⚠ **搬线程池前必须确认端点真的只读**：`GET /api/library` 会走
  `list_entries → sync_scope → save_index`（**读端点写索引**），并行后必现
  `PermissionError(WinError 32)`。已按索引路径加模块级 RLock。
- ⚠ **别整读大文件去找一行**：`versioning.read_runtime_version` 原来 `f.read()` 整读日志，
  而 logs/ 里有 **210MB 的模组日志** → `/api/version` 3.4s。现为「分块命中即停 +
  单文件只扫头部 4MB + 按 (path,mtime,size) 记忆化」，→ 0.5s/再访 ~0。
- `/api/library` 首访 ~0.9s（`observe.summarize_scope_log()` 读日志，同一类问题，未优化）。

## 前端全局符号

- ★★ **顶层函数名绝不许重复**（含跨文件）。函数声明会提升，**后声明的静默覆盖前一个**。
  2026-10-31 实测：给 F5 新写了个 `refreshCurrentPage()`，而 `app.js` 812 行本来就有
  一个同名函数（`switchPage()` 用它加载当前页）→ 切页不再加载、各页全空、
  一连串 `Cannot read properties of null`。**`node --check` 通过、单测全绿**，
  只有 E2E 崩，且崩点离真因很远（旧版本页的一个按钮）。
  守卫：`tests/test_js_static.py` 规则⑧（跨文件重复即报错，含反向对照）。
  它上线时立刻抓到既有重复 `closeMenus()`（已删死的那份）。
- 改 `switchPage` / 页面加载相关的名字前先 `grep -rn "function <名字>" web/static/js`。

## 测试与验收

- **判「测试是否失败」只看退出码**，不要 grep 文本（PASS 行里可能含 `ERROR` 字样）。
- **判「成功/失败」看响应里的业务字段**，不看「有没有拿到响应」——
  `/api/library/unified` 等端点是**优雅降级**的（catch 掉 HubError 后返回 200 + `hubError`）。
- ★ **性能断言要数字节 / 探重叠，别掐时间**：耗时断言要留大余量，余量大到抓不住回归
  （实测「去掉记忆化」后重读 512KB 只要 2.9ms，< 50ms 的门槛放过去了）。
  确定性做法：临时包一层 `open` 数字节；把 `json.dump` 换成「登记/注销并发数」探是否重叠。
  并且**写一条反向对照**（撤掉修复，断言必须变红）自证有牙齿。
- **夹具要尽量走真实代码路径产生**；非要手搓状态时，补一条**形状断言**钉住前提
  （曾用 `_hub = null` 模拟断线，形状错 → 缺陷照样全绿）。
- ★ **HTTP 客户端超时要留余量**：本机 `/api/version` 实测 4.2~5.2s（读各模组 exe 的
  版本资源，H: 盘慢），而 `tests/e2e_exe.get()` 原本超时 4s → 时红时绿。现为 15s。
- 三链：全量单测（`tests/test_*.py` 逐脚本跑）· DOM E2E（`tests/e2e_ui.py`）·
  打包 exe（`tests/e2e_exe.py`，需先跑 `PyInstaller --noconfirm D2RLoaderManager.spec`）。
- 跑 exe 验收前先确认**没有残留进程**（会锁 `dist/*.exe` 并占端口）。
- E2E 的 iframe 引用会在中途重载后**分离**：每段必须**重新取** `#f` 的
  contentWindow/contentDocument。
- 往 `web/api.py` 那个 app 上加**测试用路由**要注意：末尾有 `app.mount("/", StaticFiles)`
  兜底挂载，**后加的路由会被它吞掉** → 改用**中间件**。
