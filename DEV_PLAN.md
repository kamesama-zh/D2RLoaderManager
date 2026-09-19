# 开发计划 — ConfigView v1

依据：`PRD.md`（同目录）
开发目录：`F:\AI\wkbud\ConifigStingX`
运行时：`C:\Python314\python.exe`（托管版无 tkinter，禁用）；打包用 PyInstaller
纪律：每阶段完成即运行验证（写→验→报），不堆积未验证代码

---

## 0. 目标架构

```
ConifigStingX/
├── configview/                # 包
│   ├── __init__.py
│   ├── config_model.py        # 解析层：Line 模型 + parse/serialize（TOML & key=value）
│   ├── translator.py          # 翻译层：百度/AI + 缓存
│   ├── plugin_manager.py      # 插件层：扫描/启停/添加/zip/关联匹配（纯文件操作，无 UI）
│   ├── undo.py                # 撤销栈（命令快照）
│   ├── widgets.py             # 滑块开关、色块、卡片等自定义控件
│   ├── page_plugins.py        # 插件管理页
│   ├── page_editor.py         # 配置编辑页（分组卡片、控件、搜索、弹窗编辑）
│   ├── settings_dialog.py     # 设置对话框
│   └── app.py                 # 主窗口：左导航 + 页面切换 + 标签页管理 + 状态栏
├── config_editor.py           # 旧单文件版（迁移存档，开发中被包取代后删除）
├── tests/
│   ├── test_model.py          # 解析层单元测试
│   ├── test_plugin.py         # 插件层单元测试（沙盒目录）
│   └── test_undo.py           # 撤销栈测试
├── PRD.md
├── DEV_PLAN.md                # 本文件
├── settings.json              # 运行时生成
├── translate_cache.json       # 运行时生成
└── build.bat                  # PyInstaller 打包脚本
```

分层原则：解析层/翻译层/插件层**不依赖 tkinter**（可独立测试）；UI 层只做展示与交互。

---

## Phase 1：解析层重构（config_model.py + test_model.py）

现有 `config_editor.py` 的解析逻辑升级为双格式无损模型：

1. `Line` 扩展：新增 `fmt`（toml/kv，打开时探测：有引号字符串/数组/浮点即 TOML，二者都兼容按 kv 处理）、`quote`（字符串引号样式）、`items`（数组元素列表）
2. TOML 值类型：bool / int / float / string（保留引号原样）/ array（拆 items）
3. 数组序列化：保留元素间原分隔（", "）
4. 写回注释支持：`insert_key_comment(lines, idx, text)` —— 在选项上方、原注释块下方插入 `# text` 行；`has_key_comment()` 检测已有翻译注释
5. 范围提取：`extract_range(comment)` 正则匹配 `valid range[:s]?\s*([\d.\-]+)\s*(?:to|–|-)\s*([\d.\-]+)` 及 `: X to Y` 变体
6. 新增/删除行操作（供编辑页调用）

**验证**：`tests/test_model.py`——
- 用 `H:\gamess\D2r3.29777\d2rloader\config\ruffneckk-floating-damage.toml` 真实文件：往返 diff 完全一致；62 项类型断言（enabled→bool、text_size→float、normal→array[4]）
- 写回注释后再解析，注释位置与数量断言
- key=value 旧格式回归（沿用现有 test_logic 场景）
- CRLF、行尾注释、GBK 兜底读取

## Phase 2：翻译层 + 插件层（translator.py / plugin_manager.py + 测试）

**translator.py**（从旧代码迁移+扩展）：
1. `translate_batch(texts)`：合并请求（百度逐条限长，AI 可批量），带进度回调
2. 缓存并发安全（后台线程写、UI 读）
3. 引擎探测：未配密钥返回明确错误码供 UI 静默降级

**plugin_manager.py**（全新）：
1. `PluginManager(root)`：`scan()` 返回 `PluginInfo(name, path, enabled, size, mtime, config_path, manual_config)`；同时扫 `plugins/` 与 `plugins/disabled/`
2. `match_config()`：去 `d2rl-` 前缀、去非字母数字、小写比对 config/ 下 toml；手动关联存 settings.json 的 `plugin_config_map`
3. `toggle(name, enable)`：dll + 同名异扩展资源一起移动；`PermissionError` → 返回"游戏运行中"错误
4. `add_files(paths)`：普通文件复制；zip 用 `zipfile` 递归提取 `.dll/.mpq`（其余忽略）；冲突返回 conflict 列表由 UI 弹窗三选；改名保留 `(n)` 递增
5. `enable_all()`

**验证**：`tests/test_plugin.py`——在 `tempfile` 沙盒构造假 d2rloader 目录（fake dll/mpq/toml/zip），断言启停移动、同名资源同移、zip 提取、冲突三选、匹配规则（`d2rl-ruffneckk-floating-damage.dll` ↔ `ruffneckk-floating-damage.toml`）；翻译层用假 urllib 桩测签名与缓存。

## Phase 3：UI 骨架（app.py + widgets.py）

1. 主窗口：菜单栏（文件/工具/设置）+ 左栏（导航、已打开列表、D2R 目录显示）+ 右侧页面容器 + 状态栏
2. `widgets.py`：**滑块开关**（Canvas 绘制：圆角轨道+圆钮，蓝/灰两态，可绑定命令）；卡片亮/灰状态切换辅助
3. 标签页管理：`open_tab(path)`（已打开则激活）、切换、未保存圆点、关闭确认（保存/放弃/取消）
4. 快捷键绑定（Ctrl+O/S/Z/F、F5）
5. 设置对话框迁移：新增 D2RLoader 根目录选择 + plugins/config 校验提示

**验证**：冒烟脚本——实例化后断言导航可切换两个空页面；设置对话框可打开保存；settings.json 持久化正确。

## Phase 4：配置编辑页（page_editor.py）

按 PRD §5 逐项实现，内部再分四小步，每步冒烟：

**4a 分组卡片渲染**：滚动画布 + 分组头（折叠/展开、条目数）+ 选项卡片（注释/翻译/选项名+中文/写回/⋯/控件）+ 每组「＋新增选项」；搜索过滤（空组隐藏）
**4b 控件族**：滑块开关（联动卡片亮灰）；数字框（非法红 + 范围黄，范围来自 `extract_range`）；字符串框；数组拆框 + 色块（Canvas，值变实时刷色）+ 点击色块 `tkinter.colorchooser` → RGB 三框同步
**4c 弹窗编辑**：新增选项（类型选择/初值/注释）、编辑选项名、编辑注释（多行）、删除选项——全部走 Phase 1 行操作 API
**4d 翻译流**：打开自动后台翻译（queue+after 回流，状态栏进度 x/y）；单条「译」；F5 重翻；单条/批量「写回」；失败静默降级

**验证**：冒烟脚本 + 人工核对清单——加载真实 floating-damage.toml 截图比对线框图；8 分组、滑块、色块、改值/增删/写回各操作一遍后保存，diff 验证无损（对应 PRD 验收标准"配置编辑"全部条目）。

## Phase 5：插件管理页（page_plugins.py）

1. 工具栏（搜索/添加/全部启用）+ 插件行（滑块、名称、中文摘要、大小、时间、配置按钮、手动关联链接）+ 底部统计
2. 未配置目录 → 引导提示（点击直达设置）
3. 开关点即生效：调用 `toggle`；失败弹"请先关闭游戏"；成功后刷新行状态（不移除行）
4. 添加插件：文件多选 → 冲突弹窗三选 → 结果提示 + 刷新
5. 「配置」→ `app.open_tab(config_path)`；手动关联下拉选择 config/ 下 toml
6. 中文摘要：插件名后台翻译，缓存优先，占位显示文件名

**验证**：连接真实 `H:\gamess\D2r3.29777\d2rloader` 冒烟（只读断言：14 个 dll、关联匹配数）；启停/添加用沙盒目录全流程断言；真实目录启停做一次人工验证后还原。

## Phase 6：撤销 + 收尾（undo.py + 集成）

1. `UndoStack`：以"行列表浅拷贝 + 变更位置"为快照（改值/新增/删除/写回前压栈），Ctrl+Z 弹出并整体重渲染当前标签页；上限 50 步
2. `.bak`：保存前若目标存在且尚无 .bak → 复制生成
3. 整体回归：PRD §10 验收清单逐条跑

**验证**：`tests/test_undo.py` + 手工连续撤销四类操作各 2 次。

## Phase 7：打包 exe（build.bat）

1. `pip install pyinstaller`（隔离 venv）
2. `pyinstaller --onefile --noconsole --name ConfigView configview\app.py`（图标可后续加）
3. 在无 Python 的干净环境/另一台验证：双击运行，走通"配置目录 → 启停 → 编辑 → 保存 → diff → 翻译（需真实密钥）"主链路

---

## 里程碑与验收对照

| 阶段 | 产出 | 对应 PRD 验收 |
|------|------|---------------|
| P1 | 解析层 | 无损保存、写回注释位置 |
| P2 | 翻译/插件层 | 匹配规则、启停移动、zip 三选 |
| P3 | UI 骨架 | 导航/标签/设置持久化 |
| P4 | 配置编辑页 | 控件族、翻译流、写回、diff 无损 |
| P5 | 插件管理页 | 14 dll 列表、启停、添加、关联跳转 |
| P6 | 撤销+备份 | Ctrl+Z、.bak |
| P7 | exe | 干净环境可运行 |

依赖顺序：P1→P2 可并行 → P3 → P4/P5（P4 先，P5 复用其标签页机制）→ P6 → P7。

## 风险与预案

- **tkinter 滑块/色块绘制**：Canvas 自绘，Windows 下圆角用 `create_round_rect` 辅助函数；若字体渲染异常回退系统默认字体
- **dll 锁定**：`shutil.move` 捕 `PermissionError` 已覆盖；极端情况（杀软扫描瞬时锁）失败信息含"重试一次"建议
- **翻译配额**：打开自动翻译若文件大（62 项×2 文本）走批量+缓存；百度 QPS 限流 → 批量间隔 1s 内置在 translator
- **PyInstaller 体积/误报**：`--onefile` 约 12-15MB；若杀软误报改 `--onedir` 方案
