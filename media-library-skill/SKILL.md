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

# 云端：只读分析 115 / 夸克 / 百度 的 Incoming
python mediactl.py incoming analyze --ds 115  --out plan-115.json
python mediactl.py incoming analyze --ds quark --out plan-quark.json
python mediactl.py incoming analyze --ds baidu --out plan-baidu.json
# 同集多版本（字幕组）时按优先级链留一个，其余进 _junk（可逗号分隔多级，按顺序回落）：
python mediactl.py incoming analyze --ds baidu --prefer-group "[喵萌奶茶屋][1080p],豌豆" --out plan-baidu.json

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
- `MEDIA_TASK_TAG`：strm 任务标签（默认 `115`；换数据源设 `baidu`/`qk`/`nas`）。mfetch 的 `movie@115`/`tv@115` 等任务名由它拼出。
- `LITEPAN_URL` / `JELLYFIN_URL` / `PANSOU_URL`：LitePan、Jellyfin、pansou 地址。**2026-11-29 起不再内置任何内网默认值**：取值顺序为「环境变量 > `deploy/mfetch/services.json` > 报错退出」，缺了会给出可操作提示（`doctor` 里显示为「未配置」而不是连到别处）。
- `PYTHONIOENCODING=utf-8`：GBK 终端下避免打印 `✓`/中文崩溃（mediactl 已在 import 时重配 stdout/stderr，通常无需手动设）。

## 配置项的唯一来源（2026-11-29 收敛）

| 事实 | 唯一来源 | 其它地方怎么拿 |
|---|---|---|
| 隔离目录名 | `rules.QUARANTINE_ROOT`（`_junk`） | mediactl `JUNK_ROOT`、source 搬运、incoming 计划都用它；mfetch 经 `rules.json` 的 `quarantine_root` 读 |
| 媒体库目录名 | `incoming.TYPE_DIR` | mediactl 的 `TASK_BY_TYPE` 由它派生；mfetch 的 `WORK_TYPES[*].root` 与之同名 |
| 规则集（扩展名/垃圾/命名/语言） | `rules.py` | `mediactl rules export` 写到 **`deploy/mfetch/rules.json`**（唯一一份，别再在 skill 目录留副本） |
| 数据源 → 任务标签 | mediactl `DS_TAG`（115/qk/nas/**baidu**） | `sync_after_apply` 拼 `{group}@{tag}` |

Kids 的已知缺口：LitePan 侧没有 `kids@*` strm 任务，`Kids/` 下的内容会正常入库但**不会自动扫描/刮削**；`sync_after_apply` 会打印提示，需要时先建任务再手动 `sync kids@<tag>`。

## 硬性规则：季号与集号一律以 TMDB 的结构为准（2026-11-28 用户拍板）

**这条不可用字幕组自己的季/集编号替代，也不按「第一季/第二季」目录名想当然拆季。** 用户原话：*「分季和集数按TMDB的结构，这个规则固化到skill里面」*。

- 落盘前先读 `tmdb.details('tv', id, cred)['seasons']`，拿到 TMDB 真实的季列表与集数；季号、集号都照它来。
- 有多季合集时（`multi`）的判定顺序（`incoming.analyze_entries` 已实现，`show_seasons` 回调由 mediactl 注入）：
  1. 文件集号落在这个季子目录对应季的 TMDB 集表里 → 用 `(该季, 该集号)`；
  2. 否则在 TMDB 所有季里找包含该集号的季 → 用它（典型：TMDB 把三季 60 集全放 `Season 01`，于是源文件的 49–57 就是 `S01E49–E57`，**不建 Season 02/03**）；
  3. 都没有 → 按 TMDB 前序季的集数折算成季内集号；再不行才退回字幕组自己的季内号。
- 因此**目标目录可能只有一个 `Season 01`**，这是正确结果，不要为了「看起来分季」而拆目录。反之若 TMDB 确实拆了季，就必须跟着拆。
- 集号提取统一用 `incoming.abs_episode()`（`31.mp4` / `[54]` / `- 53` / `03_51` / `S03E07` 五种命名都覆盖），不要手写正则。
- 写盘前把「TMDB 季数/集数 vs 计划里的季集」写进确认表交给用户，明确说明为什么是这些季和集号。

## 同集多版本（字幕组）取舍

- 用 `--prefer-group` 传优先级链（逗号分隔）：每个 `(季, 集)` 只留优先级最高的一个版本，其余标 `junk` 并移到 `_junk/<原 Incoming 路径>`（保留原结构，可整体回滚）。
- 首选组缺该集时自动回落到链上的下一组（例：喵萌只有 49–55，56/57 落到豌豆）。
- 落选版本自带的字幕（含其子目录）跟随进 `_junk`，不要在 Incoming 里留孤儿字幕。
- 计划里的 junk 条目 `target` 就是 `_junk/...` 本身，确认表直接用，不要再换算。

## 演唱会归档（规范第九章，2026-11-29 115 整批实做）

演唱会**不查 TMDB、不写 TMDB ID**（规范 9.1：没有对应条目时不得伪造）。落点为
`Concerts/[<艺人>/]<演出名 (年份)>/<原文件名>`，文件名保持原样（多碟 `Disc1/Disc2` 撞名风险高，不要改名）。

- `infer_type()` 已支持中文别名：`演唱会|音乐会|演奏会|交响音乐会` → `concert`（此前只匹配英文目录名，导致整批被当成 movie）。
- `parse_concert(rel_parts, file_name, fallback_title, fallback_year)` 负责拆分艺人/演出名/年份：
  - `CONCERT_TYPE_DIRS`（演唱会/音乐会/concerts/live…）与 `CONCERT_CATEGORY_DIRS`（精选/华语/欧美/精华/合集…）**都不算艺人层**，要先剔除；
  - 艺人层只在**明确**时采用：上一级是纯艺人名（短、无演出关键词/发行词/年份）或形如 `<艺人>演唱会`；路径里没有艺人信息就**不建艺人层**，直接 `Concerts/<演出名 (年份)>/`；
  - 演出名优先取最深的目录名（含演唱会/Live/Tour 等词时），否则从文件名清洗；年份从演出名或路径里取，取完把年份、空括号、技术词（Blu-ray/4K/UHD/Disc）清掉。
- **分组 key 必须带每文件解析指纹**（`incoming.py` 约 660 行）：
  `key = "concert:<目录>|<艺人>/<演出名>|<年份>"`。只按目录分组会把「精选」根下散落的几十个不同演出并成一个作品，
  全部套用第一个文件的目标目录（115 实际踩过：38 个互不相关的 ISO 被塞进欧洲歌唱大赛目录，1.11 TB 错位）。
- 确认表要把「艺人/演出名/年份」三列都列出来给用户看，演唱会没有 TMDB 兜底，命名错只能靠人工发现。

## 硬性规则：网盘一律不删除，垃圾与空目录都挪进 `_junk/`（2026-11-29 用户定规）

用户原话：*「网盘都不要进行删除操作，把空目录和垃圾文件都移动到junk下面，记住」*。115 / 夸克 / 百度 **任何数据源都不做删除**，包括删空目录、删广告图、删字幕、清理旧版本。

- 垃圾文件（广告图/说明文档/样本）：挪到 `_junk/<原 Incoming 路径>`，保留原目录结构，可整体回滚。
- 空目录：同样整体挪走，**不要**调 `DELETE /api/files/delete`（115 上本来也常报 `990003 操作失败`）。`CloudSource.remove_dir()` 已改为「空目录就搬到 `_junk/`」，`cleanup_empty_parents()` 因此也只是搬运。
  - 实际搬运时目标用 **`_junk/_empty/<原路径>`**，不要用 `_junk/<原路径>`：后者常与之前隔离同类垃圾时建的同名目录相撞（例如 `_junk/Incoming/<作品>` 里已躺着广告图），搬进去会变成嵌套或覆盖。
  - 空目录要**自底向上、多轮**搬：一次 `list_dir` 只认当层为空才算空，子目录搬走后父目录才变空；`115` 的 `list_dir` 默认走 30 分钟缓存，判断「还空不空」必须带 `force_refresh=true`，否则复读会显示「没动」。
  - 别用 `source.CloudSource.walk/list_dir` 做这件事（每层都 `force_refresh=true`，115 上极慢、会假死）；直接最小 API：`GET /api/files/list{account_id,parent_id[,force_refresh]}` → `POST /api/files/move{account_id,file_ids,target_parent_id}`。
- 代码闸门：`deploy/mfetch/mfetch.py` 的 `--delete-junk` 已废弃（传了也只告警并降级为搬运）；`_delete_files()` 已停用，调用会直接抛错。新增清理逻辑时**不要**再接删除接口。
- 需要在库内腾空间/下架内容时，先问用户：默认动作也是「挪进 `_junk/`」，不是删。

## 已知坑（命名解析，2026-11-29 实踩）

- **SxxExx 前面紧贴汉字**：`绝命毒师S05E01.mkv` 这类中文剧集命名，旧的 `EP_RE` 要求 `S` 前必须是 ASCII 分隔符，整批被判「无集号」→ 类型落成 `movie`、季集全空。现改为 `(?<![A-Za-z0-9])S(\d{1,2})[.\s_-]?E(\d{1,3})(?![A-Za-z0-9])`（`rules.py` 的 `EP_RE`）。
- **季号不在目录开头**：`绝命毒师 第五季 更多请关注公众号【浪漫的西红柿】`、`风骚律师 第六季【微信公众号：…】` 这类「剧名 + 第 N 季 + 广告尾巴」的目录，旧实现要求「第N季」在开头，导致季号取不到。现 `season_from_subdir()` 先按开头匹配，失败再用 `_SUB_SEASON_ANY_RE` 在任意位置找「第N季」（只认「第N季」，不会把作品根的「1-5季全」误判成某一季）。
- **多季合集里夹着剧场版/番外**：`美剧【绝命毒师】1-5季全/绝命毒师续命之徒/El.Camino…mkv` 没有集号，旧的 `is_series` 只看「根目录是多季合集」就把它并进剧集，还会用它的类型把整个作品带成 `movie`。现要求 `multi_season and ep_like`（有集号/季内号）才算剧集，剧场版会独立成一个 movie 作品。
- **`mediactl.py sync` 不转发未知参数**：`--allow-new-scope` 只存在于 `mfetch.py`，经 mediactl 会报 `unrecognized arguments`。新范围首次同步要直接调 `python ../deploy/mfetch/mfetch.py sync <task> --under "<作品目录>" --allow-noop --allow-new-scope`（先 `--save-only` 建基线也行）。

## 已知坑（云盘驱动）

- **路径当 id 的驱动**：百度（baidu_open）的文件 id 就是路径字符串（`/Media/…/01.mp4`）。移动后旧 id 立即失效，此时若还用旧 id 调 `/api/files/rename` 会报「百度 API 错误(12)：未知错误」。`source.CloudSource.move()` 已改为移动后按新路径重新取 id 再改名（2026-11-28 修复）；同类驱动（115 等）也走这条更稳的路径。
- 移动后改名是**两步**：先 `/api/files/move` 到目标目录（保留原名），再 `/api/files/rename`。失败时文件已在目标目录但名字未改，需要按「新路径 + 原文件名」补一次改名，不要以为移动失败而重跑整个 apply（源已不在，会报 SourceNotFound）。
- 回读核验要看**目标目录里的真实文件名**，不能只看 apply 的 JSON：`moved` 计数以改名成功为准，改名失败会记为 `failed`。
- **apply 会在超长中文标点路径上挂死**（115 实测两次，都在含 `《》．` + 双空格 + 200+ 字符的作品上）：进程 CPU 近乎为 0、十几分钟无进展，但同一文件用 `src.move()` 脚本调用瞬间成功。处置：`job_kill` 掉 apply，按计划的 `source`/`target` 写脚本直接 `src.exists` + `src.move` 收尾，再回读核验；不要傻等，也不要整个 apply 重跑（源已部分不在，会报 SourceNotFound）。
- **`src.exists()` 不可靠**：115 驱动在刚移动完的文件上会返回 False（索引延迟）。判断「还剩多少没做完」要用 `list_dir` 实际列目录，不要用 exists 统计，否则会误判 pending 数量。
- **115 删除空目录会失败**：`DELETE /api/files/delete` 对目录返回 `{"success": false, "message": "115 API 错误(990003)：操作失败。"}`（百度同接口正常）。**不过按 2026-11-29 定规，任何网盘都不再走删除**：空目录一律 `remove_dir()` → 挪到 `_junk/<原路径>`。
- 云端 `analyze --root` 只接受本地路径，想只分析某个子目录（如只处理 `Incoming/演唱会`）没有现成参数；可以先全量 analyze，再按 `works[*].files[*].source` 前缀裁剪出子计划（`plan["works"]` 里所有作品置 `confirmed=True` 并重算 `summary`），交给 `apply` 用。

## 让 Jellyfin 收录新数据源（以百度为例，2026-11-28 实做）

云端入库只是把文件搬进网盘媒体目录；要在 Jellyfin 里看到，还差三步：

1. **LitePan STRM 任务**：每个「数据源 × 分组」一个任务，`POST /api/admin/strm/tasks`，
   关键字段 `account_id`、`parent_id`（如 `/Media/Anime`）、`output_folder`（如 `anime@baidu`）、
   `group_dir`（如 `anime`）、`recursive=true`、`scan_mode=incremental_update`、`status=active`。
   触发扫描只能 `POST /api/admin/strm/tasks/{id}/run`，`/scan`、`/strm/scan` 都是 404。
   产物落在 NAS 的 `/media/strm/<group_dir>/<output_folder>/`，Jellyfin 容器内即 `/strm/<group_dir>/<output_folder>`。
2. **刮削**：`mfetch.py sync <task> --under "<作品目录>" --allow-noop`（扫描 + 刮削 + 刷库）。
   `--allow-noop` 用于扫描计数为 0 但刮削仍有活的情况，否则会被当成空转退出。
3. **Jellyfin 库路径**：`POST /Library/VirtualFolders/Paths?refreshLibrary=false`，
   body `{"Name":"动画","PathInfo":{"Path":"/strm/anime/anime@baidu"}}` → 204。
   路径目录必须**已经存在**，否则 404 `Error processing request.`；目录不存在时先在 NAS 侧
   `POST /api/files/create-folder {account_id,parent_id,name}` 建好（LitePan 只有在生成首批文件时才自建）。
4. **扫描**：`POST /ScheduledTasks/Running/{taskId}`（任务名「扫描媒体库」）。
   **坑**：`/Library/Refresh` 触发的扫描可能被别的任务/客户端打断，`LastExecutionResult.Status` 会停在
   `Cancelled`、进度卡在 60% 左右，此时新路径永远不入库；要显式启动「扫描媒体库」任务并等它 `Completed`。
   strm 库很大，一次全库扫描 3–10 分钟属于正常，别看计数没变就重复触发。

核验：`GET /Shows/{seriesId}/Episodes` 应为实际集数，`Path` 指向 `/strm/<group>/<…>.strm`；
再取 `.strm` 内容里的播放 URL 做一次 `Range: bytes=0-1023` 探测，期望 `206 video/mp4`（LitePan 会跳转网盘）。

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
