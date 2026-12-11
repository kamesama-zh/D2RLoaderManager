# D2RLoader管理器

> 给 **D2R（Diablo II Resurrected）+ D2RLoader 插件体系**做的图形化管理器。
> 把散落在 `d2rloader/config` 里的一堆 `toml` / `json` 变成中文界面：
> 管插件、管模组叠加、管背包整理规则，并能把整套配置打成一个包发给别人。

- 版本号：见 [`assets/VERSION`](assets/VERSION)（`年.月.当周第几周.当周第几版`，由 `tools/bump_version.py` 维护）
- 技术栈：FastAPI + uvicorn（后端）· 原生 JS（无框架前端）· pywebview（桌面壳）· PyInstaller（打包）
- 平台：Windows（托盘、文件对话框、进程检测都走 Win32）
- 文档：见 [`docs/README.md`](docs/README.md)（**写插件的先看 [`docs/手册-插件配置对接-2026-11-06.md`](docs/手册-插件配置对接-2026-11-06.md)**）

---

## 功能一览

| 能力 | 说明 |
|---|---|
| 双模式界面 | **玩家模式**（只管启动/过滤器/模组/插件/配置/仓库与存货/常用配置/导出导入）与**开发者模式**（完整编辑器）。**启动默认进哪个由「设置 → 启动时默认进入」决定**；菜单/玩家页里的「切换」只影响本次运行，不改这个默认 |
| 玩家模式 · 过滤器 | 独立页（排在「启动」与「模组」之间）：列出可用掉落过滤器（随包 / 仓库 / 自建），选中并定严格度后写 `selection.json`，**游戏运行中也立即生效**。改动先在页面上暂存，点底部「**保存改动**」才一次写盘（点选零请求，不卡）。另有「**导入过滤器 / 复制到我的过滤器 / 移除 / 打开目录**」四个操作：导入与复制会把**音效图标资源一起搬过来**，重名自动加 ` (2)`，随包发布与仓库来源的**不能删** |
| 玩家模式 · 游戏目录 | 启动页最上面就能「选择文件夹… / 自动查找 / 手动填写」，不必切到开发者模式。选前先校验（不像 D2R 安装会明确报出来） |
| 玩家模式 · 整合包 | **装包 / 换包 / 修复的唯一写入口**：拿作者发的 `release/manifest.json` 与 `pack.json` 对账，算出「补齐 / 重写 / 校正插件启停 / 校准配置」四类动作，玩家确认后走事务落盘（失败按逆序回滚），可选的「疑似多余」只在你勾选后移进隔离区（按原路径摆好，能找回）。每笔事务都留报告 |
| 插件配置中文化 | 声明驱动：`configview/player_options_builtin/*.json` 描述「哪个配置文件的哪个键叫什么中文名、用什么控件」。**声明里开 `auto_append`** 时，插件升级新增的键会自动补行（标"未翻译"），否则不会出现 |
| 玩家配置界面 | 布尔/数字/文本/下拉/颜色/数组/列表/有序键列表全覆盖；**对象数组**（如自动整理背包的 `categoryPages`）与 `[[表]]` 都渲染成表格 |
| 规则表「界面层」 | 表格格子不显示文件原始 token：页号是起/止数字框，物品是中文标签 chips；写回由服务端构造 token 并复验 |
| 物品类型标签库 | 从插件自带的 `sizes.json` / `names.json` 求值出「符文/宝石/咒符/兑换券…」等标签，玩家只选类型、不碰代码 |
| 模组页 | 主 mod（路径引用，不复制）+ 从 mod（勾选后就地叠加），被替换的原文件进 `Mods\_launcher_backups` |
| 插件库 / Hub | 本地插件包管理、版本切换、更新检查 |
| 配置包 | 导出 = **本体 exe + 一个 zip + 说明.txt**；zip 拖进窗口（或拖到 exe 上）自动识别并导入，覆盖前自动备份。包内另带 **`favorites.json`**（侧栏「常用配置」书签 + 收藏的种子），导入方按自己的目录还原 |
| 网页模式 + 托盘 | 用系统浏览器打开，常驻托盘图标：「打开配置页面」/「退出启动器」 |

---

## 目录结构

```
configview/        后端领域层（不依赖 HTTP）
  player_options.py    玩家选项声明渲染 + 规则表读写
  player_options_builtin/  10 份内置「玩家选项声明」（随 exe 打包）
  item_tags.py         物品类型标签库
  config_model.py      TOML/kv 无损行模型
  jsonconf.py          JSON/JSONC 区间替换（保注释、保缩进）
  modwall.py           主/从 mod 账本
web/               HTTP 层与前端
  api.py               全部 API 端点
  app.py               启动入口（桌面窗口 / 浏览器 + 托盘）
  tray.py              Windows 托盘（纯 ctypes）
  static/              前端页面、JS、CSS
tests/             守卫式测试（单元 + 真实 DOM E2E + 打包态 E2E）
tools/             版本号、图标生成、离屏预览等开发工具
assets/            图标与版本号
docs/              文档（索引见 docs/README.md；归档在 docs/归档/）
```

---

## 快速开始（从源码跑）

前置：Windows 10/11、Python 3.13+（本项目开发用的 venv 是 **3.14.3**）、Git。

```bat
git clone <你的仓库地址> D2RLoaderManager
cd D2RLoaderManager

python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

copy settings.example.json settings.json
python run.py
```

启动后默认监听 `http://127.0.0.1:17260`（被占用会自动往后找端口）。
首次启动到 **设置（Ctrl+,）** 里填游戏目录；想用浏览器而不是桌面窗口，
把「运行模式」改成「用系统浏览器打开」——这时程序会常驻一个托盘图标，
右键「退出启动器」才算真正关掉。

**桌面窗口依赖 WebView2**：窗口内核是 Edge WebView2（还需 .NET Framework 4.6.2+）。
两者缺任一，pywebview 会**静默退回 IE11**，而本界面是 ES6+，在 IE11 上会整片空白。
所以启动时会先自检，缺什么就弹系统原生框说清，并给两条出路：

| 命令行 | 作用 |
|---|---|
| `D2RLoader管理器.exe --browser` | 强制用系统浏览器打开（没有 WebView2 也能用，只需一个浏览器） |
| `D2RLoader管理器.exe --disable-gpu` | 老显卡驱动导致窗口全白时的兜底（关掉 WebView2 的 GPU 加速） |

自检结果（系统版本 / .NET / WebView2 / 预计内核 / 端口）写到
`<数据目录>/startup.log`，出现白屏或启动失败时把这个文件发出来即可定位。

> ⚠️ 请务必用项目自己的 `.venv` 跑。系统 Python 缺 `fastapi` 等依赖时，
> 有些测试会**静默跳过**，看起来「全过」其实一行没跑。

---

## 配置与数据放在哪

| 位置 | 内容 | 是否入库 |
|---|---|---|
| `settings.json` | 本机路径与密钥（百度翻译/AI Key） | ❌ 已忽略 |
| `translate_cache.json` | 翻译缓存 | ❌ 已忽略 |
| `<数据目录>/player-options/*.json` | 你自己写的玩家声明（覆盖内置） | ❌ 不入库 |
| `<数据目录>/backups/` | 导入/覆盖前的备份 | ❌ 已忽略 |
| `assets/VERSION` | 版本号（单调递增） | ✅ |

数据目录：源码态就是项目根；打包态是 `%APPDATA%\D2RLoader管理器`，
若存在指针文件 `data_dir.txt` 则以它为准（换盘搬家用，**别提交**）。

---

## 测试（三条链，各管一段）

| 链 | 命令 | 能证明什么 | 证明不了什么 |
|---|---|---|---|
| 后端单测 | `.venv\Scripts\python.exe tests\test_xxx.py` | 接口与引擎逻辑对 | 界面是否真渲染、交互是否真能走通 |
| 真实 DOM E2E | `set D2RL_E2E_STUB_RUNNING_GUARD=1 && .venv\Scripts\python.exe tests\e2e_ui.py` | 界面渲染、CSS 生效、点下去真的调接口 | 打包态是否漏收依赖 |
| 打包实机 | `.venv\Scripts\python.exe tests\e2e_exe.py` | 打进 exe 的东西完整、onefile 真能启动 | 交互细节 |

跑全部单测（PowerShell）：

```powershell
Get-ChildItem tests\test_*.py | ForEach-Object { .\.venv\Scripts\python.exe $_.FullName }
```

当前基线（110 个单测脚本 / 共 3,394 条断言 / E2E 993 条 / 打包态 213 条）与踩坑记录见
[`目标与进度.md`](目标与进度.md) 的「五、怎么验收」和
[`测试与验收经验.md`](测试与验收经验.md) —— 那份文档里每条都是一次真实事故，
**写新断言之前先读它**。

---

## 打包

```bat
.venv\Scripts\python.exe tools\bump_version.py
.venv\Scripts\python.exe -m PyInstaller --noconfirm D2RLoaderManager.spec
```

产物：`dist\D2RLoader管理器.exe`（onefile）。图标与版本号随包（spec 里显式收录，
漏了只会在打包态暴露）。打包前先确认没有残留进程占着 `dist` 里的 exe。

---

## 分支与提交流程

- `main` 保持可发布；不直接往 `main` 推功能
- 分支命名：`feat/短描述`、`fix/短描述`、`docs/短描述`、`chore/短描述`
  （例：`feat/pack-drag-import`、`fix/tag-popup-close`）
- 提交信息：**一句话标题（动词开头）+ 空行 + 为什么改 / 怎么改 / 怎么验**；
  一次提交只做一件事，别把格式化混进功能提交
- 合并：PR → 自测三链 → squash merge 到 `main`，删掉功能分支
- 发版：`bump_version.py` 递增 → 打包 → `git tag -a v26.11.1.03 -m "…"` → `git push --tags`

示例提交信息：

```
修标签面板点击即关闭：label 的焦点滚动被当成「滚走」

点 <label> 会让浏览器把列表滚到该项可见，那个 scroll 被全局监听当成
玩家滚走了，面板立刻关掉。改成 div + role=checkbox，并让 scroll 监听
跳过面板内部。
验证：tests/test_table_ui_layer.py 81 项全过。
```

---

## 免责声明

- 本仓库**不包含**游戏本体、也不分发第三方插件/模组；`实验用插件包/`、
  `D2RMM Custom*/` 等第三方下载物一律不入库
- 插件与模组的版权归各自作者所有；本工具只做本地配置的读写与编排
- 使用前请自行备份 `d2rloader/config`（程序覆盖前会自动备份到 `backups\`）
