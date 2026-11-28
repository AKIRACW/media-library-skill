# 真实云端写入验证（115）

日期：2026-11-28 14:40–14:43
账号：115（account_id=1，媒体库根 `/MEDIA`）
目的：在不新增上传能力的前提下，验证 `mediactl incoming apply --ds 115` 的
扫描 → 计划 → 确认 → 移动+改名 → 校验 → 空目录回收 全链路。

## 测试方法

把真实文件临时借出来做“入库”，验证后完整还原。

- 借出文件：`TV Shows/喜人奇妙夜 (2024) [tmdbid-257161]/Season 01/喜人奇妙夜.2024.S01E13.mkv`
  （fid `3572052465454941734`，2,690,628,677 字节）
- 暂存位置：`Incoming/Movies/Primer (2004) 1080p/Primer.2004.1080p.mkv`
  （手动建目录 + move + rename，均走 LitePan API）

## 执行结果

| 步骤 | 命令 | 结果 |
|---|---|---|
| 分析 | `mediactl incoming analyze --ds 115` | 1 文件 / 1 视频 / 1 作品；`初始者 (Primer) (2004)`，tmdb=14337，结论「新增」 |
| 预演 | `incoming apply --plan .tmp/verify-115-plan.json` | `moved=1`（dry-run，无写入） |
| 执行 | 同命令加 `--apply` | `planned=1 moved=1 failed=0 verified=1 cleaned=2` |
| 校验 | 115 列目录 | `Movies/初始者 (Primer) (2004) [tmdbid-14337]/初始者.Primer.2004.1080p.mkv`，2,690,628,677 字节 |
| 回收 | 自动 | `Incoming/Movies/Primer (2004) 1080p`、`Incoming/Movies` 已删除，Incoming 为空 |

日志：`C:\Users\AMZ\.media-console\logs\incoming.jsonl`。

## 还原

- 文件 move 回 `Season 01/` 并 rename 为 `喜人奇妙夜.2024.S01E13.mkv`（大小一致）。
- 空的 `Movies/初始者 (Primer) (2004) [tmdbid-14337]` 目录删除（进回收站）。
- 复核：喜人 Season 01 共 **23 个视频 / 123,984,601,844 字节**（16 mkv + 7 mp4），
  E13 在位；`Movies` 下无 Primer 目录；Incoming 为空。

## 本次修掉的真实 bug

`CloudSource._resolve` 原先调用 `lp.resolve`，命中 LitePan 30 秒目录缓存；
`ensure_dir` 刚建好的目录在缓存里看不到，导致 `apply` 报“找不到目标目录”。

修复：
1. `_resolve` 改为逐级 `list_dir(force=True)` 手工下钻；
2. `ensure_dir` 返回最终 fid；
3. `move` 直接使用 `ensure_dir` 的 fid，不再二次 resolve。

单测 33 例仍全过。

## 尚未覆盖

- 云端**批量大文件**移动（本次只 1 个文件；115 分片/异步完成在批量的表现未测）。
- 云端垃圾隔离（本次 Incoming 无垃圾，只验证了路径计算与空目录回收）。
- 夸克云端写入（同一套 CloudSource，但未做真实写入）。
- 上传（当前设计不需要；所有内容先由用户/分享转存进入 Incoming）。

## 结论

`incoming analyze/apply --ds 115` 已可用：真实移动、改名、校验、空目录回收都符合预期，
日志与计划文件齐全，可直接用于日常“115 Incoming → 媒体库”的入库。
