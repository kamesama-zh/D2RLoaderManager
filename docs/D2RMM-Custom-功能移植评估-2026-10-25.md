# D2RMM Custom 功能调研与移植评估（2026-10-25）

> 需求：「寻找有关 D2RMM Custom 部分功能移植文档」。
> 结论先给：**这个目录里没有人写的功能文档**（只有一个 Electron 打包产物），
> 但有三份**自带规范**可以当权威依据，其余功能面我从打包代码里反推出来了（本文第 2 节的每条都有证据路径）。

---

## 0. 结论先行

**它是什么**：`D2RMM Custom 1.9.9` 是开源项目 **D2RMM 2.x** 的一个**定制分支**
（Electron + React；`package.json` 里 `license: MIT`、`author: yinyin333333`）。
在原生 D2RMM 之上，这个分支做了两件大事：

1. **很深的 D2RLoader 集成**（`main.js` 里 `d2rloader` 出现 **717 次**）；
2. **Nexus Mods 集成 + 集合（Collections）**（`nexus` 602 次、`Collection` 440 次）。

**值得移植的三件事**（详见第 4 节）：

| 优先级 | 功能 | 为什么值 |
|---|---|---|
| **P0** | `mod.json` 的**参数 schema → 表单**（含条件显隐） | 这是"模组自己带参数界面"的唯一标准，我们有 schema 可直接照搬 |
| **P0** | **同名文件冲突检测**（谁覆盖谁） | 我们已有「跨目标目录收集文件」的能力，缺的只是一张对照表 |
| **P1** | **拖入 zip → 识别包结构 → 落到目标目录** | 规则导入我们已有（`configview/rules/*.json`），缺"d2rmm mod 树"这条规则 |

**不必移植**：Nexus OAuth / Collections、QuickJS 沙箱跑 `mod.js`、十一语言 i18n、MPQ 二进制构建器
（后者我们已有 MPQEditor + 规则导入，自己写风险远大于收益）。

---

## 1. 一手材料在哪（这就是"能当文档用"的三份）

| 材料 | 路径 | 含金量 |
|---|---|---|
| **mod.json 的 JSON Schema** | `D2RMM Custom 1.9.9/mods/config-schema.json` | ★★★ 字段类型、`defaultValue`/`overrideValue`、绑定表达式（`BindingAnd/Equals/LessThan/Includes…`）全在里面，**自带 description**，是最权威的"参数界面规范" |
| **D2RLoader 插件目录说明** | `.../d2rloader/D2RMM-PLUGINS-README.txt` | ★★ 5 行，说清 d2rloader 目录接受什么：插件文件夹/zip、裸 DLL、patch JSON/JSONC、TOML；启动时与 `Plugins > Refresh` 时导入 |
| **mod 内 `d2rloader/` 目录约定** | `.../mods/Eastern_Sun_Resurrected/d2rloader/README.txt` | ★★★ 权威的互操作契约（见第 3 节）：`config/d2rloader.toml` 覆盖、`plugins/`、`patches/`、`logs/`、`.DISABLE_DEBUG` 标记 |
| 打包后的 JS（功能面证据） | `build/d2rmm_analysis/{main.js,renderer.js,package.json}` | ★★ 2026-10-05 已抽出；1.2MB + 1.6MB，**webpack 压缩**，只能用于反推，不能直接读 |

> ⚠️ 想找"官方手写的 README/文档站"：**不在这份下载里**（Electron 包只带 `app.asar`）。
> 要人类可读的完整说明，得去 D2RMM 的上游仓库/文档站；本地能查的规范就只有上面三份。

---

## 2. 它的功能面（按证据列，不猜）

| 模块 | 证据 | 说明 |
|---|---|---|
| **mod 是 JS** | `main.js` 里 `mod.js` 出现 26 次；依赖 `quickjs-emscripten-core` | 每个 mod = `mod.json`(元数据+参数) + `mod.js`(在 QuickJS 沙箱里跑，调 MPQ/文件 API) |
| **MPQ overlay 构建** | `main.js` 里 `MPQ` 41 次；`mods/<名字>/data/...` 目录结构 | 「Install Mods」= 把所有启用 mod 的 `data/` 合并进输出 MPQ |
| **参数化配置界面** | `mods/config-schema.json`；UI 文案 `Configure Mod Settings` / `Config files` | 字段类型：`checkbox` / `number` / `text` / `select` / `color` / `section`；支持**条件显隐**（`Binding*` 表达式） |
| **启用顺序 / 覆盖** | UI 文案 `mod-config-overrides`、`overridesResolver` | 后者是 React 的，但项目确实有"覆盖"概念 |
| **冲突检测** | UI 文案 `Conflicts found`（多语言：`Conflictos encontrados` 等）；`worker.fileManager.writeWithoutRead.noConflict` | 写文件前比较，发现同名不同源就报冲突 |
| **安装（拖放）** | `.zip hier ablegen, um Mod zu installieren` / `D2RLoader DLL、JSON/JSONC、TOML、フォルダー、または ZIP パッケージをドロップします` | 拖 zip/文件夹进窗口即安装 |
| **更新检查** | `Check for Mod Updates` / `AppUpdaterAPI` / `D2RMM is preparing to update` | 自身更新 + mod 更新两套 |
| **Nexus 集成** | `nexus` 602 次；`Account connection and Nexus Mod Manager links` / `Create Nexus Mods Collection` | 账号 OAuth、mod 元数据、**集合（Collections）**的创建/更新 |
| **十一语言 i18n** | 文案里同时出现 de/es/fr/it/ja/ko/pl/pt/zh-CN/zh-TW/ru | 6181 条去重 UI 文案 |
| **D2RLoader 桥** | `d2rloader` 717 次；`Configure D2RLoader launch mode and D2RLoader config options` / `D2RLoader Logs` / `D2RLoader installed` / `plugins.status.conflicts` | 能装 D2RLoader 本体、改启动模式、导入插件、导出日志 |
| **游戏/存档路径** | `Open the default save folder` / `Game location, data source, generated output, and saves`；依赖 `regedit` | 读注册表定位游戏 |

---

## 3. 互操作契约（两个工具之间，最值得照抄的部分）

一个 D2RMM Custom 的 mod 文件夹**可以同时装两种东西**（实测 `mods/Eastern_Sun_Resurrected/`）：

```
mods/<mod 名字>/
├── <mod 名字>.mpq/            ← MPQ overlay：data/global/excel/... （D2RMM 的世界）
├── d2rloader/                 ← D2RLoader 的世界（本工具的领域）
│   ├── metadata.json          ← {schemaVersion, metadata{name,modVersion,author,…},
│   │                             d2rloader{version, bins{schemaVersion,gameVersion,gameBuild,sources[]}}}
│   ├── config/d2rloader.toml  ← 该 mod 激活时**覆盖**部分 loader 设置
│   ├── plugins/               ← 只属于这个 mod 的插件 DLL / 插件文件夹（如 d2rl-auto-waypoint、StashSearch.dll）
│   ├── patches/               ← 内存补丁 *.json（如 abyss-persistent-pull.json）
│   ├── logs/                  ← 该 mod 插件的日志
│   └── README.txt             ← 约定说明（可安全删除）
└── <mod 名字>.jpg
```

**README 里的硬约定**（原文要点，逐条对应我们的现状）：

| 约定 | 我们的现状 |
|---|---|
| `d2rloader/` 与 `<名字>.mpq/` **同级并列**，随 mod 一起分发 | ✅ 我们本来就这么读 scope 目录（`<root>/d2rloader/`） |
| `config/d2rloader.toml` = 该 mod 激活时覆盖部分设置 | ⚠️ 我们只在 scope 层读写 `d2rloader.toml`，没有"按 mod 叠加"的概念 |
| `plugins/` 放该 mod 专用插件（文件夹或裸 DLL） | ✅ 我们的 scope `plugins/` 同构 |
| `patches/` 放内存补丁 JSON | ✅ 已支持（`target=patches`，81 处引用） |
| `logs/` 存该 mod 日志 | ⚠️ 我们的日志观测是按 scope 扫的，不区分 mod |
| **`data/global/.DISABLE_DEBUG`** 空文件 = 该 mod 激活时关掉 loader 调试工具（打包 mpq 里无法删散文件，所以用标记） | ❌ **未实现**（代码里 0 命中） |
| `metadata.json` 的 `schemaVersion` / `d2rloader.bins` | ⚠️ 我们的 `importer.py` 认得 `metadata.json`（`_META_NAMES`），但不读 `schemaVersion` / `bins` |

> ⇒ **两个工具的数据是可以互认的**：我们完全可以做到「把 D2RMM mod 的 `d2rloader/` 部分一键导进我们的插件库」，
> 反之亦然。差的是三个未实现的约定（下表 P1）。

---

## 4. 可移植清单（带优先级、落点、工作量）

### P0-1　`mod.json` 参数 schema → 参数表单

- **拿什么**：`mods/config-schema.json` 的字段模型（`checkbox/number/text/select/color/section` + `defaultValue` + 条件 `Binding`）。
- **为什么值**：现在插件/模组的可调项都散在 `d2rloader.toml` 或各自配置文件里，用户得懂 TOML；
  有了 schema 就能给每个 mod 生成一个**只含它该有的选项**的表单（这才是 D2RMM 用户离不开它的原因）。
- **落点**：新增 `configview/mod_config.py`（schema 解析 + 默认值 + 条件求值，纯函数好测）；
  端点 `/api/mods/{stem}/schema`、`/api/mods/{stem}/params`（GET/POST）；
  前端在配置编辑页加一个「参数」入口（复用现有 `modal-field` 组件）。
- **工作量**：中（表单渲染是熟活；难点是 `Binding` 表达式求值 —— 建议只做 `And/Or/Equals/LessThan/Includes` 五种，够覆盖绝大多数 mod）。
- **注意**：schema 里 `defaultValue` 与 `overrideValue` 语义不同（前者"没存过才用"、后者"强制覆盖"），**别实现成一个**。

### P0-2　同名文件冲突检测

- **拿什么**：它的 `Conflicts found` + `writeWithoutRead.noConflict` 的思路 —— 写之前比对来源。
- **为什么值**：我们已经能算「一个条目在**所有目标目录**里有哪些文件」（`plugin_library.collect_entry_files`），
  把多条目结果并起来按 `(target, name)` 分组，>1 就是冲突 —— **零额外数据、只读分析**。
- **落点**：`configview/plugin_library.py` 新增 `detect_conflicts(entries, target_dirs)`；
  端点 `/api/library/conflicts`；插件库列表加一个「冲突」徽标 + 详情页列出"谁和谁抢同一个文件"。
- **工作量**：小（半天级），风险最低，建议**先做这个**。

### P1-1　D2RMM mod 的 `d2rloader/` 树一键导入

- **做什么**：给一个 `mods/<名字>/` 目录，把 `d2rloader/{config,patches,plugins}` **按现有规则**收进插件库
  （我们已有 `importer.py` + `rules/*.json`，只需加一条"d2rmm-mod"规则：识别 `d2rloader/` 与 `<名字>.mpq/` 同级）。
- **落点**：`configview/rules/d2rmm-mod.json` + `importer.py` 的目录识别；端点复用 `/api/library/import`。
- **工作量**：中。**这是"移植"最实在的一条**：用户手上那堆 D2RMM mod 能直接进我们的库。

### P1-2　补上三个未实现的互操作约定

1. `.DISABLE_DEBUG` 标记：scope/mod 激活时把它当"别放调试工具"的开关；
2. 读 `metadata.json` 的 `schemaVersion` / `d2rloader.bins`（`gameVersion`/`gameBuild`/`sources`）→ 直接填进我们条目的
   `game_build` / `mod_scope`（现在这些字段要么空、要么靠手填/日志猜）；
3. `config/d2rloader.toml` 的"按 mod 叠加"：明确"谁覆盖谁"的顺序（建议：mod 自带 < 用户全局，且冲突要报出来）。

### 不建议移植（说清为什么不）

| 功能 | 不做的理由 |
|---|---|
| **QuickJS 跑 `mod.js`** | 它是 D2RMM 的核心机制，但等于在我们的本地工具里执行**第三方任意 JS**（要沙箱、要 API 兼容层、要安全边界）。收益是"能吃脚本型 mod"，成本与风险都不成比例 |
| **Nexus OAuth / Collections** | 需要账号体系、外部 API 契约、限流处理；我们已经有自己的 Hub |
| **十一语言 i18n** | 6181 条文案 + 维护成本；本项目定位是中文单用户 |
| **MPQ 二进制构建** | 我们已有 MPQEditor（4.0，支持读 loader 创建的 mpq）+ 规则导入；自己实现 mpq 写入风险高 |
| **自身更新器（`updater.ps1`/`updater-launcher.exe`）** | 与我们的发布方式不同（我们是单 exe + 手动） |

---

## 5. 建议的执行顺序（如果动手）

1. **P0-2 冲突检测**（半天，只读、零风险，立刻能回答"为什么我的改动没生效"）
2. **P1-2 的 ②③**（读 `metadata.json` 的版本信息 + 补齐互操作标记 —— 小改动，直接提升条目质量）
3. **P0-1 参数 schema**（价值最高但工作量最大；先做 5 种 Binding + 4 种字段，够用再扩）
4. **P1-1 D2RMM mod 一键导入**（需要动导入链路，放最后）

---

## 6. 许可与风险

- **D2RMM 本体是 MIT**（`package.json` 里明确写了）。若真要搬代码，需保留其 LICENSE 与版权声明。
- 但**我们上面的建议都不搬代码**，只照搬**数据格式与思路**（JSON Schema 本身就是规范文档）→ 风险低。
- ⚠️ 各 **mod 自己的许可另算**（mod.js / 资源包），跟 D2RMM 的 MIT 无关。
- ⚠️ `D2RMM Custom 1.9.9/` 已加进 `.gitignore`（494 个文件，含 51MB 的 `app.asar`）—— 不入库；
  本文的所有结论都可以从该目录**现场复核**（路径都写在上面）。
