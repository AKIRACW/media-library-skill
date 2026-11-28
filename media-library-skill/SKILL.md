---
name: media-library
description: 媒体库管理（NAS / 115 / 夸克 + Jellyfin）。当用户要整理 Incoming、批量入库、规范命名、对齐字幕、检查季集、生成 strm 或刷新 Jellyfin 时使用。默认只读，写入必须显式 --apply。
---

# 媒体库管理

一个 Python CLI（`mediactl.py`）+ 一套规则（`rules.py`），用于把下载好的影视文件
按《家庭影音媒体库整理标准作业规范 V2.2》整理进媒体库，并让 Jellyfin 识别。

**代码位置**：skill 仓库 `C:\Users\AMZ\WorkBuddy\spaces\2026_11_26_11-52-54\media-library-skill\`；
mfetch 客户端在上一级 `C:\Users\AMZ\WorkBuddy\spaces\2026_11_26_11-52-54\deploy\mfetch\mfetch.py`。
所有命令都在 skill 仓库目录下执行（`cd` 到该目录再 `python mediactl.py ...`）。

## 安全门（必须遵守）

- **默认只读**：`incoming analyze`、`organize fix-subs` 不加 `--apply` 都只预演。
- **禁止覆盖**：目标存在时跳过并记失败，绝不 rename 覆盖。
- **不删除媒体**：只隔离垃圾到 `_junk/`（可回滚）；不转码、不猜标题。
- **云端写要先小步**：115/夸克写入已实现，但第一次对真实目录执行前，先用
  `--only` 限定一个作品或先跑 dry-run 对比计划。
- **密钥不进输出**：TMDB/LitePan/Jellyfin 凭据来自环境变量或 `~/.media-console/secrets.json`，
  不要打印。

## 命令

```bash
# 自检（--deep 会连 LitePan / Jellyfin）
python mediactl.py doctor --deep

# 本地 / UNC：分析 Incoming，生成计划
python mediactl.py incoming analyze --root "\\\\NAS\\media" --out plan.json

# 云端：只读分析 115 / 夸克 的 Incoming
python mediactl.py incoming analyze --ds 115  --out plan-115.json
python mediactl.py incoming analyze --ds quark --out plan-quark.json

# 先生成计划，再把识别出的作品信息交给用户确认（不能跳过）
python mediactl.py incoming confirm --plan plan.json --all
# 识别有误时，给正确片名（会重新查 TMDB），再确认：
python mediactl.py incoming confirm --plan plan.json \
  --work "Incoming/某目录" --title "正确的作品名称" --year 2021

# 确认无误后才允许写入：预演 → 执行（本地和云端同一命令）
python mediactl.py incoming apply --plan plan.json
# 云端计划默认在入库后自动「扫 strm → LitePan 刮削 → 刷 Jellyfin」；
# 本地计划默认不自动，需要同步时加 --sync；不想自动跑加 --no-sync。
python mediactl.py incoming apply --plan plan.json --apply

# 字幕集号纠偏（例如第二季连续集号被多加 24 集）
python mediactl.py organize fix-subs --root "\\\\NAS\\media" \
  --dir "TV Shows/咒术回战 (呪術廻戦) (2020) [tmdbid-95479]/Season 01" \
  --delta -24 --apply

# 增量同步 / 核验（转调 mfetch.py）
python mediactl.py sync tv@115 --under "某剧 (2020) [tmdbid-123]" --dry-run
python mediactl.py sync tv@115 --under "某剧 (2020) [tmdbid-123]" --allow-noop
python mediactl.py verify 93405 --expect S01:9,S02:7
# Jellyfin 强制刷新是异步的，刚刷完立即 verify 常拿到旧集数（假阴性）；
# 加 --wait 秒数反复核验直到达标或超时：
python mediactl.py verify 275176 --expect S00:44,S01:20 --wait 120
```

## 环境变量

- `MEDIA_CONSOLE_HOME`：计划/日志根目录（默认 `~/.media-console`）。沙箱里可指到工作区子目录规避只读限制。
- `MEDIA_STATE_DIR`：mfetch 状态快照目录（默认 `deploy/mfetch/state`）。日志/状态写失败会降级告警，不中断入库或同步。
- `PYTHONIOENCODING=utf-8`：GBK 终端下避免打印 `✓`/中文崩溃（mediactl 已在 import 时重配 stdout/stderr，通常无需手动设）。

## 自动化增强（2026-11-28）

- **字幕语言判定**：`rules.detect_subtitle_language(text)` 按 ASS 字体名（微软雅黑/方正黑体→zh-CN、PMingLiU→zh-TW、MS Gothic→ja）与简繁/假名字符统计判定，`detected_language_suffix()` 产出标准语言后缀。核对无扩展名线索的双语字幕时用它确认，不要凭片名猜。
- **综艺日期型文件名**：`parse_date_episode` 兼容 `10.15期-上` 与 `20241212-第8期上`；配合 `season_episodes`（TMDB 播出日期）自动映射到 SxxEyy；缺中文季名时季号回退为 1。Analyze 会把目标定为 `Variety Shows/...`。
- **坏文件名修复**：`rules.repair_file_name()` 给漏掉扩展名点的文件名补点（如 `20241212-第8期上mp4`），分析时用修复名判定类型/集号，源文件 rel 保留原名，apply 时按原名移动、按修复名命名。
- **跨源重复提示**：`cross_source_warning(work, lib)` 在库里同 tmdb 有多条来源记录时给出提示（Jellyfin 不会自动合并跨源 strm）。
- **预演隔离**：`quarantine_candidates()` 排除本次计划要移动的文件，预演不再把坏名视频误报成「待隔离」。

## 测试

```bash
# 在本机沙箱里 tempfile 需要指到工作区（否则 WinError 3/5），并以完整权限运行
$env:TMPDIR="C:\Users\AMZ\WorkBuddy\spaces\2026_11_26_11-52-54\.tmptest"
$env:TEMP=$env:TMPDIR; $env:TMP=$env:TMPDIR
python -m unittest discover -s tests -v   # 61 例全绿
```

## 典型流程

1. `incoming analyze` 出计划，检查「新增 / 已存在 / 待确认」和每个目标路径。
2. **把完整确认表展示给用户**（`analyze` / `confirm` / `apply` 会自动打印）：
   作品汇总（结论/类型/标题/年份/TMDB/季集/视频数/伴随数/体积/目标目录）+ 每个新增作品的
   源→目标文件明细 + 伴随文件明细 + 未确认数量。等用户明确说“确认/可以”后再继续。
   识别有误时让用户给正确片名，用 `incoming confirm --work KEY --title ...` 重查并更新计划；
   确认无误用 `confirm --all`。
3. `incoming apply`（预演）——再次展示同一张表，确认没有覆盖、没有越界。未确认的新增作品会被拒绝写入。
4. `incoming apply --apply`——移动视频与伴随（字幕/海报/NFO），垃圾进 `_junk`，回收空目录；
   云端计划随后自动执行「扫描 → LitePan 刮削 → 刷 Jellyfin」，本地计划加 `--sync` 才做。
5. 如果不自动同步（`--no-sync`），手动跑 `sync <task> --under <作品>`；扫描计数为 0 时加
   `--allow-noop`，并去 NAS 的 `strm/` 下确认。
6. `verify <tmdb> --expect ...` 核对集数。

## 入库确认表（必须展示）

`analyze`、`confirm`、`apply` 都会打印 Markdown 表，agent 不得省略：

- **作品汇总**：`| # | 结论 | 类型 | 标题 | 年份 | TMDB | 季/集 | 视频 | 伴随 | 体积 | 目标目录 | 备注 |`
- **文件明细**：只列「新增」作品的 `源文件 → 目标文件 + 大小`；
- **伴随明细**：字幕/海报/NFO 的源与目标；
- **未确认提示**：还有几个新增作品未确认；全部确认后才提示可以 apply。

规则：
- 展示完整表格后，必须等用户回复确认；用户没确认前不得 `confirm --all`，更不得 `apply --apply`。
- 识别错误（如把“10.15期-上”认成《哥斯拉-1.0》）先让用户给正确片名，`confirm --work KEY --title 正确片名 --year 年份`。
- `--json` 只给机器消费，不打印表；面向用户的执行一律用默认文本模式。

## 规则与限制

- 命名：`中文名 (英文/原名) (年份) [tmdbid-N]`；文件
  `中文.英文.年份.SxxEyy.资源标签.ext`；中文名回退 `zh-CN > zh-SG > zh-HK/zh-TW`。
- 垃圾判定：视频/字幕/音频/NFO 永不判垃圾；标准海报/季海报/剧照保留；其余图片与
  `txt/url/html/exe/apk/torrent/tmp/...` 隔离到 `_junk/`。
- 不抓取 TMDB 图片（P0-4），只复用源里已有的 poster/NFO。
- 云端写入为 115/夸克 LitePan API；跨源同 tmdb 的两条 Jellyfin 记录不会自动合并。
- 依赖：Python 3.8+；`ffprobe` 可选（doctor 会提示）；mfetch 同步需要
  `deploy/mfetch/mfetch.py` 与可用的 LitePan/Jellyfin 配置。

## 输出

- 计划：`~/.media-console/plans/incoming-*.json`
- 日志：`~/.media-console/logs/incoming.jsonl`、`organize.jsonl`
- 失败项：`incoming apply` 输出的 `failures`（含 source/target/error）
