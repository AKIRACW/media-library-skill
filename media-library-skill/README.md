# 媒体库管理 Skill

从 WebUI 收敛出来的「Agent 通用 skill」内核：一个 Python CLI + 一套规则，不依赖 Node 服务、
不依赖浏览器。任何 Agent 只要会调用命令行，就能扫描、分析、入库、纠偏、同步、核验。

当前进度：**第 1–3 步完成**。33 个 unittest 通过，本地与 115/夸克只读路径均已实跑。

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
├─ tests/                  # 33 个用例
└─ archive/organize-prototypes/  # 从 .tmp 抽出的云端整理原型（JS，仅参考）
```

## 快速开始

```powershell
cd media-library-skill

python mediactl.py doctor --deep

# 本地/UNC
python mediactl.py incoming analyze --root "\\192.168.31.183\media" --out plan.json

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
python mediactl.py organize fix-subs --root "\\192.168.31.183\media" `
  --dir "TV Shows/咒术回战 (呪術廻戦) (2020) [tmdbid-95479]/Season 01" --delta -24 --apply

# 同步 / 核验
python mediactl.py sync tv@115 --under "某剧 (2020) [tmdbid-123]" --dry-run
python mediactl.py verify 93405 --expect S01:9,S02:7
```

安全规则：默认只读；`--apply` 才写；移动前检查目标不存在；垃圾只隔离不删除；
日志追加到 `~/.media-console/logs/`，计划在 `~/.media-console/plans/`。

## 规则与 mfetch 同源

`rules.py` 是唯一规则源；`mediactl.py rules export` 生成 `rules.json`，
`deploy/mfetch/mfetch.py` 启动时读取同一文件。WebUI 归档前与 `lib/rules.js` 保持同义。

## 测试

```powershell
python -m unittest discover -s tests -v
```

## 尚未完成

1. 云端写入只做过内存单测与空目录实跑；第一次对真实有内容的 Incoming 执行前，
   建议 `--only <作品>` 小步验证。
2. `organize` 目前只有 `fix-subs`；完整整理（多季合并、合集拆分）仍需按 TMDB 季表人工确认，
   不能全自动判断。
3. WebUI 尚未归档，`.tmp`（382 MB）/`data`（71 MB）待确认后清理。
4. 3 个真实样本的 dry-run 对齐记录还没写进 CHECKPOINT。
