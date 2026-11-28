# media-library-skill

给 Agent 用的媒体库管理 skill：**媒体库整理 / 新增媒体入库 / 增量同步与补片**，以 Python 单 CLI 形式发布，默认只读预演，写入前必须显式 `--apply` 并经过用户确认。

由原来的 `media-organizer-webui` 收敛而来：规则、命名、垃圾判定、入库计划、云端适配都集中在这一套代码里；WebUI 已弃用，仅保留作参考（不在本仓库）。

## 能力

- **规则单一源**（`rules.py`）：视频/字幕/音频/NFO/图片分类、标准 artwork 名单、垃圾判定、禁字符、季集解析、V2.2 命名、隔离区路径。
- **入库分析**（`incoming.py`）：扫描 `Incoming/`，按目录/文件名识别作品类型、季集、多集、合集与剧场版；生成目标路径与字幕/海报/NFO 伴随计划；无法确认的进「待确认」。
- **数据源**（`source.py`）：本地路径（NAS 挂载/UNC）与 LitePan 云端（115 / 夸克），只读扫描 + 受控移动/改名/隔离；绝不覆盖，目标已存在即失败。
- **TMDB**（`tmdb.py`）：中文名回退（zh-CN → zh-SG → zh-HK → zh-TW）、季集核验、同名同年歧义检测。
- **CLI**（`mediactl.py`）：`doctor` / `incoming analyze|confirm|apply` / `sync` / `verify` / `rules export` / `organize fix-subs`。
- **同步**：转调 `deploy/mfetch/mfetch.py`（既有的 LitePan STRM / 刮削 / Jellyfin 刷新实现）；云端入库默认在 apply 成功后自动定向同步，`--no-sync` 可关闭。

## 快速开始

```bash
python -m unittest discover -s tests        # 41 个用例
python mediactl.py doctor --deep            # ffprobe / TMDB / LitePan / Jellyfin
python mediactl.py rules export             # 生成 rules.json（mfetch 共用）

# 本地入库（默认只预演）
python mediactl.py incoming analyze --root "\\\\NAS\\media"
python mediactl.py incoming confirm --plan "~/.media-console/plans/incoming-xxx.json" --all
python mediactl.py incoming apply --plan "~/.media-console/plans/incoming-xxx.json" --apply

# 云端（115/夸克）
python mediactl.py incoming analyze --ds quark
python mediactl.py incoming apply --plan ... --apply          # 云端 apply 默认随后定向 sync
python mediactl.py sync variety@qk --under "某综艺 (2021) [tmdbid-136503]" --allow-noop
```

## 安装到其他 Agent

这个仓库必须**整仓使用**：`mediactl.py` 按「skill 目录的上一级 + `deploy/mfetch/mfetch.py`」找同步实现。
不要只拷 `media-library-skill/` 一个目录。

```powershell
git clone https://github.com/AKIRACW/media-library-skill.git D:\tools\media-library
```

然后把 skill 目录 junction 进 agent 的 skills 目录（Windows 示例）：

```powershell
# Codex CLI
New-Item -ItemType Junction -Path "$HOME\.codex\skills\media-library" `
  -Target "D:\tools\media-library\media-library-skill"

# Claude Code
New-Item -ItemType Junction -Path "$HOME\.claude\skills\media-library" `
  -Target "D:\tools\media-library\media-library-skill"
```

- DSH：当前 profile 没有现成 `skills/` 目录，建议在 `AGENTS.md` 里写一条“媒体库任务先读 `...\SKILL.md`”。
- 其他 agent：给它 `SKILL.md` 的绝对路径 + “先读再执行”。
- 用 junction 而不是复制，`git pull` 后自动生效，且 `..\deploy` 能解析到。

## 入库确认表（强制）

`incoming analyze`、`incoming confirm`、`incoming apply` 都会打印同一份 Markdown 表：

1. **作品汇总**：结论（新增/已存在/待确认）、类型、标题、年份、TMDB、季/集、视频数、伴随数、体积、目标目录、备注；
2. **文件明细**：每个新增作品的「源文件 → 目标文件 + 大小」；
3. **伴随明细**：字幕/海报/NFO 的源与目标；
4. 未确认数量提示。

Agent 在调用 `apply --apply` 前，必须把这张表完整展示给用户并等待明确确认；`--json` 模式不打印表。
未确认的新增作品，`apply --apply` 会直接退出码 2，不会写入任何文件。

## 注意事项

- **依赖仓库布局**：`media-library-skill/` 与 `deploy/mfetch/` 必须保持同级；单独拷 skill 目录会找不到 mfetch。
- **一个仓库给多个 agent 共用**，不要复制多份，否则 `~/.media-console/logs` 与 `deploy/mfetch/state` 会各写各的。
- **凭据**：`%APPDATA%\media-console\secrets.json`（或 `MEDIA_CONSOLE_SECRETS`），也可用 `LITEPAN_*` / `JELLYFIN_*` / `TMDB_*` 环境变量；不要把 secrets 放进仓库。
- **沙箱**：agent 若跑在受限沙箱里，`spawn python` 或访问 NAS / LitePan 可能被拦；这类任务要在沙箱外执行。
- **云端第一次写入**先 `--only` 限定一个作品或先 dry-run 对计划；默认不覆盖、不删除、不转码。
- **刮削不会自动补**：本地入库默认不同步，需显式 `--sync` 或手动 `sync <task> --under <作品>`；云端 apply 默认自动同步，可用 `--no-sync` 关闭。
- **跨源重复**：同一 TMDB 在 Jellyfin 出现两条记录时不会自动合并，需要人工处理。

## 安全约定

- 默认 dry-run；`--apply` 才写；没有确认过的「新增」作品，`apply` 直接退出码 2。
- 不覆盖、不删除、不转码；垃圾进 `_junk/<flow>/...`，可回滚。
- 云端写操作逐步重新解析目录（绕过 LitePan 30s 缓存）。
- 日志：`~/.media-console/logs/{incoming,organize}.jsonl`；计划：`~/.media-console/plans/`。

## 目录

```
media-library-skill/
  mediactl.py          CLI 入口
  rules.py             规则唯一源
  incoming.py          扫描/分组/计划
  source.py            LocalSource / CloudSource
  tmdb.py              TMDB 客户端
  tests/               41 个单测
  SKILL.md             Agent skill 定义
  archive/             旧一次性原型（整理/字幕修复/重命名）
deploy/mfetch/mfetch.py  STRM/扫描/刮削/Jellyfin 同步
deploy/mfetch/rules.json 由 rules export 生成
家庭影音媒体库整理标准作业规范_V2.2.md
```

## 已知限制

- 云端写入目前验证过 115 与夸克的 move/rename/隔离；`organize` 仅支持字幕集号修复，多季合并仍需人工确认。
- 夸克网盘 CLI 在 Docker 中的支持是后续待办。
- 不抓取 TMDB 图片，只复用源包自带海报/NFO。
