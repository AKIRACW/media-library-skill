# 媒体库管理 Skill

从 WebUI 收敛出来的「Agent 通用 skill」内核：一个 Python CLI + 一套规则，不依赖 Node 服务、不依赖浏览器。任何 Agent 只要会调用命令行，就能扫描、分析、入库、纠偏、同步、核验。

当前进度：**41 个 unittest 通过**；本地、115、夸克三端都做过真实只读与写入验证（115/夸克已跑过真实 move/rename/隔离，并验证过回滚）。

## 安装（重要）

`mediactl.py` 用「本目录的上一级 + `deploy/mfetch/mfetch.py`」定位同步实现，所以**不能只拷本目录**：

```
D:\tools\media-library\
  media-library-skill\   ← 本目录（junction 指向它）
  deploy\mfetch\         ← 必须同级
```

```powershell
git clone https://github.com/AKIRACW/media-library-skill.git D:\tools\media-library

New-Item -ItemType Junction -Path "$HOME\.codex\skills\media-library" `
  -Target "D:\tools\media-library\media-library-skill"
```

注意事项：

- 一个仓库给多个 agent 共用，不要复制多份（日志与 mfetch state 会分叉）。
- 凭据放 `%APPDATA%\media-console\secrets.json`，或 `LITEPAN_*` / `JELLYFIN_*` / `TMDB_*` 环境变量；不要把 secrets 放进仓库。
- Agent 若在受限沙箱里，`spawn python` 与访问 NAS/LitePan 可能被拦，需在沙箱外执行。
- 云端第一次写入先 `--only <作品>` 小步或先 dry-run 对计划。
- 本地入库默认不自动同步，需要 `--sync`；云端 apply 默认自动同步，`--no-sync` 关闭。
- 同一 TMDB 在 Jellyfin 出现两条记录（跨源）不会自动合并。

## 入库确认表（必须）

`incoming analyze`、`confirm`、`apply` 都会打印一张 Markdown 表：

1. 作品汇总：结论（新增/已存在/待确认）、类型、标题、年份、TMDB、季/集、视频数、伴随数、体积、目标目录、备注；
2. 文件明细：新增作品的「源 → 目标 + 大小」；
3. 伴随明细：字幕/海报/NFO；
4. 未确认数量提示。

Agent 必须把完整表格展示给用户并等待明确确认，才能 `confirm --all` / `apply --apply`；未确认的新增作品，`apply --apply` 直接退出码 2。`--json` 模式不打印表。

## 目录

```
media-library-skill/
├─ SKILL.md                # Agent 加载入口：触发条件、命令、安全门
├─ rules.py                # 唯一规则源：扩展名/垃圾/artwork/语言/命名/季集/隔离区
├─ incoming.py             # Incoming 入库分析：分组、合集识别、字幕与元数据伴随、目标路径
├─ tmdb.py                 # TMDB：中文回退链、同名歧义、季集核验
├─ source.py               # 数据源：LocalSource（本地/UNC）+ CloudSource（115/夸克，LitePan）
├─ mediactl.py             # CLI：doctor / incoming / organize / sync / verify / rules
├─ rules.json              # `mediactl rules export` 产物，供 mfetch.py 读取
├─ tests/                  # 41 个用例
└─ archive/organize-prototypes/  # 从 .tmp 抽出的云端整理原型（JS，仅参考）
```

## 快速开始

```powershell
cd media-library-skill

python mediactl.py doctor --deep

# 本地/UNC
python mediactl.py incoming analyze --root "\\\\NAS\\media" --out plan.json

# 云端只读
python mediactl.py incoming analyze --ds 115   --out plan-115.json
python mediactl.py incoming analyze --ds quark --out plan-quark.json

# 作品信息确认（不可跳过；有误时给正确片名重查）
python mediactl.py incoming confirm --plan plan.json --all
python mediactl.py incoming confirm --plan plan.json `
  --work "Incoming/某目录" --title "正确的作品名称" --year 2021

# 预演 → 执行（云端会逐项建目录、移动、隔离）
python mediactl.py incoming apply --plan plan.json
python mediactl.py incoming apply --plan plan.json --apply

# 字幕集号纠偏
python mediactl.py organize fix-subs --root "\\\\NAS\\media" `
  --dir "TV Shows/某剧 (2020) [tmdbid-95479]/Season 01" --delta -24 --apply

# 同步 / 核验
python mediactl.py sync tv@115 --under "某剧 (2020) [tmdbid-123]" --dry-run
python mediactl.py verify 93405 --expect S01:9,S02:7
```

安全规则：默认只读；`--apply` 才写；移动前检查目标不存在；垃圾只隔离不删除；日志追加到 `~/.media-console/logs/`，计划在 `~/.media-console/plans/`。

## 规则与 mfetch 同源

`rules.py` 是唯一规则源；`mediactl.py rules export` 生成 `rules.json`，`deploy/mfetch/mfetch.py` 启动时读取同一文件。

## 测试

```powershell
python -m unittest discover -s tests -v
```

## 尚未完成

1. `organize` 目前只有 `fix-subs`；完整整理（多季合并、合集拆分）仍需按 TMDB 季表人工确认。
2. `mfetch verify <tmdb>` 只查 Series，电影会报 not-found，需人工核对。
3. 夸克 CLI 在 Docker 中的支持仍是待办。
4. 不抓取 TMDB 图片（P0-4），只复用源包自带海报/NFO。
