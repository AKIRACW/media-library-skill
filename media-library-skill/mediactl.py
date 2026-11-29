"""mediactl —— 媒体库管理 skill 的命令行入口。

用法：
  python mediactl.py doctor [--deep]
  python mediactl.py incoming analyze --root "\\\\nas\\media" [--out plan.json]
  python mediactl.py incoming apply --plan plan.json [--apply]
  python mediactl.py sync tv@115 --under "某剧" [--dry-run] [--allow-noop]
  python mediactl.py verify 93405 [--expect S01:9,S02:7]
  python mediactl.py rules export [--out rules.json]

原则：默认只读；`--apply` 才写；写入禁止覆盖；所有输出可 `--json`。
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import shutil
import subprocess
import sys
import time
from pathlib import Path

# GBK 终端下打印 ✓/中文等会抛 UnicodeEncodeError；导入时就重配置为 UTF-8。
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
try:
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

import incoming
import rules
import source
import tmdb


def home_dir() -> Path:
    p = Path(os.environ.get("MEDIA_CONSOLE_HOME") or (Path.home() / ".media-console"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def mfetch_path() -> Path:
    return Path(__file__).resolve().parent.parent / "deploy" / "mfetch" / "mfetch.py"


def run_mfetch(args: list[str]) -> int:
    mp = mfetch_path()
    if not mp.exists():
        print(f"找不到 mfetch.py：{mp}", file=sys.stderr)
        return 2
    return subprocess.call([sys.executable, str(mp)] + args, cwd=str(mp.parent))


# ---------------------------------------------------------------- doctor


def cmd_doctor(args) -> int:
    checks = []
    checks.append({"name": "ffprobe", "ok": bool(shutil.which("ffprobe")),
                   "detail": shutil.which("ffprobe") or "not found"})
    tinfo = tmdb.info()
    checks.append({"name": "tmdb", "ok": tinfo["configured"],
                   "detail": f"source={tinfo['source']} mode={tinfo['mode']}"})
    mp = mfetch_path()
    checks.append({"name": "mfetch", "ok": mp.exists(), "detail": str(mp)})
    if args.deep:
        try:
            sys.path.insert(0, str(mp.parent))
            import mfetch  # type: ignore
            lp = mfetch.LitePan()
            lp.login()
            checks.append({"name": "litepan", "ok": True, "detail": "login ok"})
        except Exception as e:
            checks.append({"name": "litepan", "ok": False, "detail": str(e)})
        try:
            import mfetch  # type: ignore
            jf = mfetch.Jellyfin()
            data = jf.call("/System/Info")
            checks.append({"name": "jellyfin", "ok": bool(data),
                           "detail": str(data.get("Version") or "")})
        except Exception as e:
            checks.append({"name": "jellyfin", "ok": False, "detail": str(e)})
    ok = all(c["ok"] for c in checks)
    if args.json:
        print(json.dumps({"ok": ok, "checks": checks}, ensure_ascii=False, indent=2))
    else:
        for c in checks:
            print(f"[{'ok' if c['ok'] else '!!'}] {c['name']:<8} {c['detail']}")
    return 0 if ok else 1


# ---------------------------------------------------------------- incoming


def _human_size(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


def _md_cell(s) -> str:
    return str(s if s is not None else "").replace("|", "\\|").replace("\n", " ")


def _verdict_label(v) -> str:
    return {"new": "新增", "exists": "已存在", "uncertain": "待确认"}.get(v, str(v))


def _season_span(works) -> str:
    seasons = sorted({int(f.get("season") or 0) for f in works if f.get("season")})
    if not seasons:
        return "-"
    label = f"S{seasons[0]:02d}" if len(seasons) == 1 else f"S{seasons[0]:02d}-S{seasons[-1]:02d}"
    return f"{label} · {len(works)} 集"


def plan_table(plan: dict, only=None) -> str:
    """把「识别到的作品 + 即将执行的入库计划」渲染成 Markdown 表格。"""
    works = list(plan.get("works") or [])
    if only:
        works = [w for w in works if w.get("key") in set(only)]
    s = plan.get("summary") or {}
    review = (plan.get("review") or {}).get("works") or {}
    new_works = [w for w in works if w.get("verdict") == "new"]
    confirmed = sum(1 for w in new_works if (review.get(w.get("key")) or {}).get("confirmed"))

    lines = ["## 识别结果与入库计划", ""]
    lines.append(f"- 数据源：`{plan.get('label') or plan.get('root')}`")
    lines.append(
        f"- 扫描：{s.get('files', 0)} 文件 / {s.get('videos', 0)} 视频 / {s.get('works', 0)} 作品；"
        f"新增 {s.get('newWorks', 0)}、已存在 {s.get('existsWorks', 0)}、待确认 {s.get('uncertainWorks', 0)}"
    )
    lines.append(f"- 新增体积：{_human_size(s.get('newBytes', 0))}；已确认新增作品：{confirmed}/{len(new_works)}")
    if only:
        lines.append(f"- 本次只处理：{', '.join('`%s`' % k for k in only)}")
    lines.append("")

    lines.append("### 作品汇总")
    lines.append("")
    lines.append("| # | 结论 | 类型 | 标题 | 年份 | TMDB | 季/集 | 视频 | 伴随 | 体积 | 目标目录 | 备注 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for i, w in enumerate(works, 1):
        files = w.get("files") or []
        comps = w.get("companions") or []
        lines.append(
            "| %d | %s | %s | %s | %s | %s | %s | %d | %d | %s | `%s` | %s |"
            % (
                i,
                _verdict_label(w.get("verdict")),
                _md_cell(w.get("typeDir") or w.get("type") or "-"),
                _md_cell(w.get("title") or "-"),
                _md_cell(w.get("year") or "-"),
                _md_cell(w.get("tmdbId") or "-"),
                _md_cell(_season_span(files)),
                len(files),
                len(comps),
                _human_size(w.get("bytes") or 0),
                _md_cell(w.get("targetDir") or "-"),
                _md_cell((w.get("reason") or "")[:40]),
            )
        )
    if not works:
        lines.append("| - | - | - | （没有识别到作品） | - | - | - | - | - | - | - | - |")
    lines.append("")

    details = [w for w in works if w.get("verdict") == "new"]
    if details:
        lines.append("### 文件明细（仅新增作品；已存在/待确认不写入）")
        lines.append("")
        for w in details:
            lines.append(f"**{w.get('title')} ({w.get('year')}) · {w.get('key')}**")
            lines.append("")
            lines.append("| 源文件 | 目标文件 | 大小 |")
            lines.append("|---|---|---|")
            for f in w.get("files") or []:
                lines.append(
                    "| `%s` | `%s` | %s |"
                    % (_md_cell(f.get("source")), _md_cell(f.get("target")), _human_size(f.get("size") or 0))
                )
            comps = w.get("companions") or []
            if comps:
                lines.append("")
                lines.append("| 伴随文件 | 目标文件 |")
                lines.append("|---|---|")
                for f in comps:
                    lines.append("| `%s` | `%s` |" % (_md_cell(f.get("source")), _md_cell(f.get("target"))))
            lines.append("")

    pending = [w for w in new_works if not (review.get(w.get("key")) or {}).get("confirmed")]
    if not new_works:
        lines.append("> 没有可写入的新增作品；待确认项请用 `confirm --work KEY --title 正确片名` 纠正后再看表。")
    elif pending:
        lines.append(f"> 还有 **{len(pending)}** 个新增作品未确认；确认前 `apply --apply` 会被拒绝。")
    else:
        lines.append("> 新增作品已全部确认，可以执行 `incoming apply --apply`。")
    return "\n".join(lines)


def cmd_incoming_analyze(args) -> int:
    prefer = getattr(args, "prefer_group", None) or ""
    if args.ds:
        src = source.CloudSource(args.ds)
        root = f"{args.ds}:/Media" if args.ds != "115" else f"{args.ds}:/MEDIA"
        label = f"{args.ds} 云端"
    else:
        if not args.root:
            print("本地分析需要 --root；云端分析用 --ds 115|quark|baidu", file=sys.stderr)
            return 2
        root = str(Path(args.root).resolve())
        src = source.LocalSource(root)
        label = root
    if not src.exists("Incoming"):
        print(f"没有 Incoming：{label}", file=sys.stderr)
        return 2
    entries = src.walk("Incoming", max_files=args.max_files)
    lib = src.library_index()
    library = incoming._Library(lib["tmdb_ids"], lib["name_keys"])
    cred = tmdb.resolve_credential()

    def verify(media_type, title, original, year):
        return tmdb.verify(media_type, title, original, year, cred)

    def season_episodes(show_id, season):
        return tmdb.season_details(show_id, season, cred).get("episodes") or []

    def show_seasons(show_id):
        return (tmdb.details("tv", show_id, cred) or {}).get("seasons") or []

    plan = incoming.analyze_entries(entries, verify, library, season_episodes=season_episodes,
                                    prefer_group=prefer, show_seasons=show_seasons)
    plan.update({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "root": root,
                 "ds": args.ds or "", "label": label, "preferGroup": prefer,
                 "entries": entries, "overrides": {}, "review": {"works": {}}})
    out = Path(args.out) if args.out else home_dir() / "plans" / f"incoming-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps({"plan": str(out), "summary": plan["summary"]}, ensure_ascii=False))
    else:
        print(plan_table(plan))
        print(f"\n计划已写入：{out}")
        print("下一步先把上表交给用户确认：python mediactl.py incoming confirm --plan \"%s\" --all" % out)
        print("（识别有误时用 --work <key> --title <正确片名> [--year 年份] 纠正）")
    return 0


def _open_plan_source(plan: dict):
    if plan.get("ds"):
        return source.CloudSource(plan["ds"])
    return source.LocalSource(str(Path(plan["root"]).resolve()))


def _rebuild_plan(plan: dict, overrides: dict) -> dict:
    src = _open_plan_source(plan)
    entries = plan["entries"]
    lib = src.library_index()
    library = incoming._Library(lib["tmdb_ids"], lib["name_keys"])
    cred = tmdb.resolve_credential()

    def verify(media_type, title, original, year):
        return tmdb.verify(media_type, title, original, year, cred)

    def season_episodes(show_id, season):
        return tmdb.season_details(show_id, season, cred).get("episodes") or []

    def show_seasons(show_id):
        return (tmdb.details("tv", show_id, cred) or {}).get("seasons") or []

    newp = incoming.analyze_entries(entries, verify, library,
                                    season_episodes=season_episodes, overrides=overrides,
                                    prefer_group=plan.get("preferGroup") or "",
                                    show_seasons=show_seasons)
    newp.update({"at": plan.get("at"), "root": plan.get("root"), "ds": plan.get("ds", ""),
                 "label": plan.get("label", ""), "preferGroup": plan.get("preferGroup", ""),
                 "entries": entries, "overrides": overrides,
                 "review": {"works": dict((plan.get("review") or {}).get("works") or {})}})
    return newp


def cmd_incoming_confirm(args) -> int:
    path = Path(args.plan)
    plan = json.loads(path.read_text(encoding="utf-8"))
    if not plan.get("entries"):
        print("这份计划来自旧版本，缺少确认所需信息；请重新 incoming analyze。", file=sys.stderr)
        return 2
    overrides = dict(plan.get("overrides") or {})
    if args.work and args.title:
        overrides[args.work] = {"title": args.title.strip(), "year": (args.year or "").strip()}
    elif args.work and args.year and not args.title:
        print("改年份时请同时给出 --title（或用正确片名重新识别）", file=sys.stderr)
        return 2
    if overrides != (plan.get("overrides") or {}):
        plan = _rebuild_plan(plan, overrides)
    print(plan_table(plan))
    review = plan.setdefault("review", {"works": {}})
    works_review = review.setdefault("works", {})
    if args.all:
        for w in plan["works"]:
            works_review[w["key"]] = {"confirmed": True}
    elif args.work:
        if not any(w["key"] == args.work for w in plan["works"]):
            print(f"计划里没有这个作品 key：{args.work}", file=sys.stderr)
            return 2
        works_review.setdefault(args.work, {})["confirmed"] = True
    else:
        print("请给 --all（全部确认）或 --work KEY（逐个确认/纠正）", file=sys.stderr)
        return 2
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"已更新确认状态：{path}")
    for w in plan["works"]:
        ok = bool((works_review.get(w["key"]) or {}).get("confirmed"))
        flag = {"new": "+", "exists": "=", "uncertain": "?"}.get(w["verdict"], " ")
        print(f"[{'✓' if ok else ' '}] {flag} {w['typeDir']}/{w['title']} ({w['year']}) "
              f"tmdb={w['tmdbId']}  {w['targetDir']}")
        print(f"      key={w['key']}")
    pending = [w["key"] for w in plan["works"] if w["verdict"] == "new"
               and not (works_review.get(w["key"]) or {}).get("confirmed")]
    if pending:
        print(f"\n还有 {len(pending)} 个新增作品未确认。")
    else:
        print("\n全部新增作品已确认；可以执行："
              f"python mediactl.py incoming apply --plan \"{path}\" --apply")
    return 0


def _safe_join(root: Path, rel: str) -> Path:
    rel = str(rel).replace("\\", "/").lstrip("/")
    p = (root / rel).resolve()
    if root != p and root not in p.parents:
        raise source.SourceError(f"路径越界：{rel}")
    return p


# 媒体库目录 → LitePan strm 任务组。目录名从 incoming.TYPE_DIR 派生，任务组名在此声明，
# 避免「目录表」和「任务表」各写一份后漂移（2026-11-29 收敛）。
STRM_GROUPS = {
    "movie": "movie", "tv": "tv", "anime": "anime",
    "variety": "variety", "concert": "concerts", "documentary": "documentary",
}
# Kids 在 LitePan 侧没有 kids@* 任务：文件会正常入库，但不会自动扫描/刮削。
# 这里显式列出并在挪动后提示，不再像以前那样静默跳过。
NO_STRM_TYPES = {"kids"}
TASK_BY_TYPE = {incoming.TYPE_DIR[t]: g for t, g in STRM_GROUPS.items()}
# 数据源 → strm 任务标签。缺哪个盘就补哪个键（以前缺 baidu，靠 .get(ds, ds) 默认值凑巧对）。
DS_TAG = {"quark": "qk", "115": "115", "nas": "nas", "baidu": "baidu"}


def quarantine_candidates(src, all_files, planned_sources):
    """待隔离的垃圾文件：在作品/季目录下、是垃圾、且不在本次计划移动清单中。

    预演时文件还未真正移走，若不排除 planned_sources，坏名文件会被误报为待隔离。
    """
    work_dirs = set()
    for s_rel in planned_sources:
        d = posixpath.dirname(s_rel)
        if rules.is_season_dir(posixpath.basename(d)):
            d = posixpath.dirname(d)
        work_dirs.add(d)
    out = []
    for f in all_files:
        if f["rel"] in planned_sources:
            continue
        if not any(f["rel"].startswith(w + "/") for w in work_dirs):
            continue
        if rules.is_junk(f["name"]) and not rules.is_video(f["name"]):
            out.append(f)
    return out


# 隔离根目录单一来源：rules.QUARANTINE_ROOT（rules.json 也由它导出给 mfetch 用）
JUNK_ROOT = rules.QUARANTINE_ROOT


def junk_target(rel: str) -> str:
    """Incoming 下的相对路径 → _junk/Incoming/...，保留来源结构便于整体回滚。"""
    rel = str(rel).replace("\\", "/").lstrip("/")
    if rel.startswith("Incoming/"):
        return f"{JUNK_ROOT}/{rel}"
    return f"{JUNK_ROOT}/Incoming/{rel}"


def sync_after_apply(plan, moved_pairs) -> None:
    """入库后自动扫 strm + LitePan 刮削 + 刷 Jellyfin，避免漏掉刮削这一步。"""
    ds = plan.get("ds") or ""
    tag = DS_TAG.get(ds, ds)
    pairs = set()
    skipped = set()
    for _, t in moved_pairs:
        parts = t.split("/")
        if len(parts) < 2:
            continue
        group = TASK_BY_TYPE.get(parts[0])
        if not group:
            skipped.add(parts[0])
            continue
        under = posixpath.dirname(t)[len(parts[0]) + 1:]
        pairs.add((f"{group}@{tag}", under))
    for d in sorted(skipped):
        print(f"提示：{d}/ 在 LitePan 没有对应的 strm 任务，本次未自动扫描/刮削"
              f"（已知缺口：Kids）。需要时先建 kids@{tag} 任务，再手动跑："
              f"python mediactl.py sync kids@{tag} --under \"<目录>\" --allow-noop",
              file=sys.stderr)
    for task, under in sorted(pairs):
        print(f"自动同步：{task} --under {under!r}（扫描 → LitePan 刮削 → 刷 Jellyfin）")
        rc = run_mfetch(["sync", task, "--under", under,
                         "--allow-new-scope", "--allow-noop"])
        if rc != 0:
            print(f"同步返回 {rc}；可手动重跑：python mediactl.py sync {task} "
                  f"--under \"{under}\" --allow-noop", file=sys.stderr)


def cmd_incoming_apply(args) -> int:
    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    print(plan_table(plan, args.only))
    if args.apply:
        works_review = (plan.get("review") or {}).get("works") or {}
        pending = [w["key"] for w in plan["works"] if w["verdict"] == "new"
                   and not (works_review.get(w["key"]) or {}).get("confirmed")]
        if pending:
            print(f"还有 {len(pending)} 个新增作品未确认，拒绝写入。", file=sys.stderr)
            print("请先让用户确认作品信息，然后运行：", file=sys.stderr)
            print(f'  python mediactl.py incoming confirm --plan "{args.plan}" --all', file=sys.stderr)
            print("识别有误时：--work <key> --title <正确片名> [--year 年份]", file=sys.stderr)
            return 2
    selected = [w for w in plan["works"] if w.get("verdict") == "new"
                and (not args.only or w["key"] in args.only)]
    if not selected:
        print("\n没有可执行的新增作品（已存在/待确认不会写入）。", file=sys.stderr)
        return 2
    if plan.get("ds"):
        src = source.CloudSource(plan["ds"])
        root: Path | None = None
    else:
        src = source.LocalSource(str(Path(plan["root"]).resolve()))
        root = Path(plan["root"]).resolve()
    dry = not args.apply
    print("\n立即执行（--apply）的移动与隔离：" if not dry else "\n预演（不写入）的移动与隔离：")
    moved = failed = 0
    failures = []
    moved_pairs = []
    quarantine = []
    junk_list = []
    for w in plan["works"]:
        if w["verdict"] != "new" or (args.only and w["key"] not in args.only):
            continue
        for f in list(w["files"]) + list(w["companions"]):
            s_rel, t_rel = f["source"], f["target"]
            if f.get("junk"):
                # 同集多版本里落选的版本：不进库，进 _junk 保留原结构
                j_rel = junk_target(s_rel)
                if dry:
                    print(f"预演隔离：{s_rel} -> {j_rel}")
                else:
                    try:
                        src.move(s_rel, j_rel)
                    except Exception as e:
                        failed += 1
                        failures.append({"source": s_rel, "target": j_rel, "error": str(e)})
                        continue
                junk_list.append({"source": s_rel, "target": j_rel,
                                  "reason": f.get("junkReason") or "落选版本"})
                continue
            try:
                if dry:
                    print(f"预演：{s_rel} -> {t_rel}")
                else:
                    src.move(s_rel, t_rel)
                moved += 1
                moved_pairs.append((s_rel, t_rel))
            except source.SourceConflict as e:
                failed += 1
                failures.append({"source": s_rel, "target": t_rel, "error": str(e)})
            except Exception as e:
                failed += 1
                failures.append({"source": s_rel, "target": t_rel, "error": str(e)})

    # 垃圾隔离：作品根与文件目录下的非视频/非字幕文件
    all_files = src.walk("Incoming")
    planned_sources = {s_rel for s_rel, _ in moved_pairs} | {
        f["source"] for w in plan["works"] if w.get("verdict") == "new"
        for f in (list(w.get("files") or []) + list(w.get("companions") or []))
    }
    for f in quarantine_candidates(src, all_files, planned_sources):
        tail = f["rel"][len("Incoming/"):] if f["rel"].startswith("Incoming/") else f["rel"]
        q = src.quarantine(tail, "Incoming", "")
        if dry:
            print(f"预演隔离：{f['rel']} -> {q}")
        else:
            try:
                src.move(f["rel"], q)
            except Exception as e:
                failures.append({"source": f["rel"], "target": q, "error": str(e)})
                continue
        quarantine.append({"source": f["rel"], "target": q})

    # 回收空目录：不删除，整体挪到 _junk/ 下保留原结构（Incoming 根不动）
    cleaned = []
    if not dry and moved:
        for s_rel, _ in moved_pairs:
            for d in src.cleanup_empty_parents(s_rel):
                if d not in cleaned:
                    cleaned.append(d)

    verified = 0
    if not dry:
        for _, t_rel in moved_pairs:
            try:
                if src.exists(t_rel):
                    verified += 1
            except Exception:
                pass

    result = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "root": plan.get("root"), "ds": plan.get("ds", ""), "dryRun": dry,
        "planned": len(moved_pairs), "moved": moved, "failed": failed,
        "verified": verified, "quarantined": len(quarantine) + len(junk_list), "cleaned": len(cleaned),
        "junk": junk_list[:200], "failures": failures[:100], "cleanedDirs": cleaned[:100],
    }
    if not dry:
        log = home_dir() / "logs" / "incoming.jsonl"
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(result, ensure_ascii=False) + "\n")
            result["log"] = str(log)
        except OSError as e:
            # 日志目录不可写（只读/沙箱）不应让已完成的入库动作报错
            print(f"警告：写入入库日志失败（不影响入库结果）：{log}（{e}）", file=sys.stderr)

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not dry and moved and not args.no_sync and (args.sync or plan.get("ds")):
        sync_after_apply(plan, moved_pairs)
    return 0 if failed == 0 else 1


# ---------------------------------------------------------------- 其它


def cmd_organize_fix_subs(args) -> int:
    import re
    root = Path(args.root).resolve()
    src = source.LocalSource(str(root))
    rel_dir = args.dir.replace("\\", "/").strip("/")
    items = src.list_dir(rel_dir)
    videos = [i for i in items if not i["is_dir"] and rules.is_video(i["name"])]
    subs = [i for i in items if not i["is_dir"] and rules.is_subtitle(i["name"])]
    ep_of = {}
    for v in videos:
        info = rules.parse_episodes(v["name"])
        if info:
            ep_of[info["episodes"][0]] = v["name"]
    if not ep_of:
        print(f"{rel_dir} 下没有可识别的剧集视频", file=sys.stderr)
        return 2
    jobs, errors = [], []
    for s in subs:
        info = rules.parse_episodes(s["name"])
        if not info:
            errors.append(f"{s['name']}：识别不到 SxxEyy")
            continue
        season, ep = info["season"], info["episodes"][0]
        new_ep = ep + args.delta
        if new_ep not in ep_of:
            errors.append(f"{s['name']}：E{ep:02d} → E{new_ep:02d} 不在视频集号里")
            continue
        code = rules.ep_code(season, new_ep)
        new_name = re.sub(r"S\d{2}E\d{2}", code, s["name"], count=1)
        if new_name == s["name"]:
            errors.append(f"{s['name']}：替换集号后没有变化")
            continue
        if any(i["name"] == new_name for i in items):
            errors.append(f"{s['name']} → {new_name}：目标已存在")
            continue
        jobs.append({"source": f"{rel_dir}/{s['name']}", "target": f"{rel_dir}/{new_name}",
                     "from": f"S{season:02d}E{ep:02d}", "to": code})
    for j in jobs:
        print(("预演：" if not args.apply else "改名：") + f"{j['source']} -> {j['target']}")
    for e in errors:
        print("跳过：" + e, file=sys.stderr)
    if errors and not args.allow_partial:
        print(f"\n有 {len(errors)} 个问题，整批未执行（要部分执行加 --allow-partial）。", file=sys.stderr)
        return 1
    done = 0
    if args.apply:
        for j in jobs:
            name = posixpath.basename(j["source"])
            new_name = posixpath.basename(j["target"])
            try:
                src.rename(j["source"], new_name)
                done += 1
            except Exception as e:
                errors.append(f"{j['source']}：{e}")
        if done:
            log = home_dir() / "logs" / "organize.jsonl"
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                     "root": str(root), "dir": rel_dir, "delta": args.delta,
                                     "jobs": jobs, "done": done}, ensure_ascii=False) + "\n")
            print(f"完成 {done} 个改名；日志 {log}")
    return 0 if not errors else 1


def cmd_sync(args) -> int:
    params = [args.task]
    if args.under:
        params += ["--under", args.under]
    if args.dry_run:
        params.append("--dry-run")
    if args.allow_noop:
        params.append("--allow-noop")
    return run_mfetch(["sync"] + params)


def wait_until(check, timeout=0, interval=0):
    """轮询 check() 直到返回非空结果或超时；timeout<=0 表示只试一次。

    Jellyfin 强制刷新是异步的，立即 verify 常拿到刷新前的旧集数，造成假阴性。
    """
    deadline = time.time() + max(0, float(timeout))
    while True:
        result = check()
        if result:
            return result
        if time.time() >= deadline:
            return None
        if interval > 0:
            time.sleep(float(interval))


def cmd_verify(args) -> int:
    params = ["verify", str(args.tmdb), "--json"]
    if args.expect:
        params += ["--expect", args.expect]
    if not getattr(args, "wait", 0):
        return run_mfetch(params)

    # Jellyfin 刷新异步：反复调用 verify 直到 ok=true 或超时
    deadline = time.time() + float(args.wait)
    rc = 4
    last = None
    while True:
        rc = run_mfetch(params)
        if rc == 0:
            return 0
        last = rc
        if time.time() >= deadline:
            print(f"verify 等待 {args.wait}s 后仍未达到期望集数（最后返回 {last}）", file=sys.stderr)
            return last or 4
        time.sleep(min(5, max(1, float(args.wait) / 6)))


def cmd_rules_export(args) -> int:
    """导出 mfetch 用的规则集。**唯一目的地是 deploy/mfetch/rules.json**——
    以前默认写在本目录（没有任何代码读那份），改了规则却不生效（2026-11-29 修正）。"""
    spec = rules.mfetch_spec()
    default_dir = mfetch_path().parent
    if default_dir.is_dir():
        out = Path(args.out) if args.out else default_dir / "rules.json"
    else:
        out = Path(args.out) if args.out else Path(__file__).resolve().parent / "rules.json"
        print(f"[警告] 没找到 {default_dir}，规则回退写到 skill 目录；mfetch 可能读不到", file=sys.stderr)
    out.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    print(str(out))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="mediactl", description="媒体库管理 skill CLI")
    p.add_argument("--json", action="store_true", help="JSON 输出（部分命令）")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor")
    d.add_argument("--deep", action="store_true", help="额外检查 LitePan/Jellyfin")
    d.add_argument("--json", action="store_true")
    d.set_defaults(fn=cmd_doctor)

    inc = sub.add_parser("incoming")
    isub = inc.add_subparsers(dest="sub", required=True)
    a = isub.add_parser("analyze")
    a.add_argument("--root", default="")
    a.add_argument("--ds", choices=["115", "quark", "baidu"], default="")
    a.add_argument("--max-files", type=int, default=6000)
    a.add_argument("--out", default="")
    a.add_argument("--prefer-group", default="",
                   help="同一集有多个字幕组版本时优先入库的来源（子串匹配，如 豌豆 / 喵萌）；未指定的版本进 _junk")
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=cmd_incoming_analyze)

    ap = isub.add_parser("apply")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--apply", action="store_true", help="真正写入（默认只预演）")
    ap.add_argument("--only", nargs="*", default=[], help="只执行指定的 work key")
    ap.add_argument("--sync", action="store_true", help="入库后强制同步（本地计划默认不自动同步）")
    ap.add_argument("--no-sync", action="store_true", help="入库后不自动同步（云端计划默认自动）")
    ap.set_defaults(fn=cmd_incoming_apply)

    cp = isub.add_parser("confirm", help="确认作品信息（或纠正片名）后才能 apply")
    cp.add_argument("--plan", required=True)
    cp.add_argument("--all", action="store_true", help="全部新增作品确认无误")
    cp.add_argument("--work", default="", help="要确认/纠正的 work key")
    cp.add_argument("--title", default="", help="正确的作品名称（会重新查 TMDB）")
    cp.add_argument("--year", default="", help="可选年份")
    cp.set_defaults(fn=cmd_incoming_confirm)

    org = sub.add_parser("organize")
    osub = org.add_subparsers(dest="sub", required=True)
    fs = osub.add_parser("fix-subs", help="按集号偏移对齐字幕（默认只预演）")
    fs.add_argument("--root", required=True)
    fs.add_argument("--dir", required=True, help="相对媒体库根的作品/季目录")
    fs.add_argument("--delta", type=int, required=True, help="集号偏移，例如 -24")
    fs.add_argument("--apply", action="store_true")
    fs.add_argument("--allow-partial", action="store_true")
    fs.set_defaults(fn=cmd_organize_fix_subs)

    s = sub.add_parser("sync")
    s.add_argument("task")
    s.add_argument("--under", default="")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--allow-noop", action="store_true")
    s.set_defaults(fn=cmd_sync)

    v = sub.add_parser("verify")
    v.add_argument("tmdb", type=int)
    v.add_argument("--expect", default="")
    v.add_argument("--wait", type=int, default=0, metavar="秒",
                   help="等待 Jellyfin 异步刷新，反复核验直到达标或超时（0=不等）")
    v.set_defaults(fn=cmd_verify)

    r = sub.add_parser("rules")
    rsub = r.add_subparsers(dest="sub", required=True)
    re_ = rsub.add_parser("export")
    re_.add_argument("--out", default="")
    re_.set_defaults(fn=cmd_rules_export)

    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
