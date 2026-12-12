# LootFilters — 官方过滤器源

这个目录是启动器「过滤器」页的 **LIVE 源**：玩家启动时与每 10 分钟拉一次，
按 commit 判定是否需要更新。

## 目录结构（启动器只认这三类，其余文件会被忽略）

```
LootFilters/
  <name>.json     顶层过滤器（可以有多个；每个都必须是合法的过滤器 JSON）
  icons/          .sprite 小地图图标
  sounds/         .wav / .mp3 / .flac 音效（允许子目录）
```

## 三条硬规则

1. **不要把 `sources.json` 放进这个目录**。它在 mod 里（`Mods/<mod>/LootFilters/`），
   是「有哪些源」的配置；放到这里会被当成过滤器去解析，整份仓库被判定为无效 —— 
   所有玩家的过滤器会一起停在上一版。
2. **改完过滤器必须重新打整合包**（`build_manifest` → `build_pack`）。`sources.json`
   随 mod 发布、且在发布清单里，不在「缺失才补」白名单中 → 只改本地不改包，
   下次对齐会被覆盖回来。
3. **仓库必须保持公开**（匿名可读）。玩家侧没有 GitHub 凭据；私有仓库 = 拉取 404。

## 发布侧对应配置

mod 内的 `Mods/Eastern_Sun_Resurrected/LootFilters/sources.json`：

```json
{"formatVersion": 1,
 "repositories": [
   {"url": "https://github.com/kamesama-zh/D2RLoaderManager",
    "path": "LootFilters", "folder": "ESR-Official"}
 ]}
```

`path` 是 2026-12-13 新增的能力：mod 与过滤器同仓时，只在子目录里找。
`folder` 固定玩家侧的落地目录名，改 URL 不会让玩家多出一个目录。
