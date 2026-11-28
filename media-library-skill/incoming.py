"""Incoming 入库分析（从 WebUI lib/incoming.js 移植的纯逻辑部分）。

输入：Incoming 下的文件清单（相对媒体库根，如 Incoming/TV Shows/<作品>/Season 01/a.mkv）
      + 一个 TMDB 核验函数 + 现有媒体库索引
输出：新增媒体计划（作品、目标路径、字幕/元数据伴随、结论）。

不直接做 I/O：本地/115/夸克的文件枚举与写入由调用方（适配器）负责，
这样同一套分组/命名逻辑可以在任何数据源上复用。
"""

from __future__ import annotations

import posixpath
import re
from datetime import date
from typing import Any, Callable, Iterable, Optional

import rules

TYPE_DIR = {
    "movie": "Movies",
    "documentary": "Documentary",
    "tv": "TV Shows",
    "anime": "Anime",
    "variety": "Variety Shows",
    "concert": "Concerts",
    "music": "Music",
    "mv": "Music Videos",
    "kids": "Kids",
}
LIBRARY_TYPES = ["movie", "tv", "anime", "variety", "documentary", "concert", "kids"]
TYPE_DIR_NAMES = {v.lower() for v in TYPE_DIR.values()}

AD_WORDS = ["【", "更多", "www.", "高清影视之家", "公众号", "微信群", "首发", "论坛", "QQ群"]

LOCAL_SEASON_DIR_RE = re.compile(r"^(?:season|s)\s*(\d{1,2})$", re.I)
RELEASE_CUT_RE = re.compile(r"^s\d{1,2}(e\d{1,3})?$", re.I)
RELEASE_TAG_RE = re.compile(
    r"^(2160p|1080p|720p|480p|8k|4k|uhd|web|web-?dl|webrip|bluray|bdrip|hdtv|remux)$", re.I
)
RELEASE_TAIL_RE = re.compile(
    r"[\s._-]+(?:2160p|1080p|720p|480p|576p|4k|8k|uhd|web-?dl|webrip|bluray|blu-ray|bdrip|"
    r"brrip|remux|hdtv|dvdrip|hevc|avc|x265|x264|h264|h265|10bit|hdr|dv|dolby[._ -]?vision|"
    r"atmos|dts[- ]?hd|truehd|aac|ddp?\d?(?:\.\d)?)$",
    re.I,
)
MOVIE_TAG_RE = re.compile(
    r"^(av1|avc|hevc|h265|h264|x265|x264|opus|aac|ac3|eac3|flac|dts|truehd|atmos|2160p|1080p|"
    r"720p|480p|4k|8k|uhd|uhdrip|bdrip|webrip|web-?dl|bluray|remux|chs|cht|chs&cht|gb|big5|"
    r"10bit|hdr|hdr10|dv|dvhe)$",
    re.I,
)


def ep_token(name: str) -> Optional[dict]:
    p = rules.parse_episodes(name)
    if not p:
        return None
    return {
        "season": p["season"],
        "episode": p["episodes"][0],
        "episodes": p["episodes"],
        "key": f"{p['season']}E{p['episodes'][0]}",
        "index": p["index"],
        "end": p["index"] + p["length"],
    }


def title_prefix(name: str, end_index: int) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name)[:end_index].lower())


def strip_type_dir(rel_parts: list[str]) -> list[str]:
    if len(rel_parts) > 2 and str(rel_parts[0]).lower() in TYPE_DIR_NAMES:
        return rel_parts[1:]
    return rel_parts


def is_video(name: str) -> bool:
    return rules.is_video(name)


def is_sub(name: str) -> bool:
    return rules.is_subtitle(name)


def is_junk(name: str) -> bool:
    if rules.is_junk(name):
        return True
    return any(w in str(name) for w in AD_WORDS) and not is_video(name) and not is_sub(name) and not rules.is_nfo(name)


def parse_dotted_work_name(s: str, today: Optional[date] = None) -> dict:
    tokens = [t for t in re.split(r"[.\s_]+", str(s)) if t]
    cut = len(tokens)
    for i, t in enumerate(tokens):
        if RELEASE_CUT_RE.match(t) or RELEASE_TAG_RE.match(t):
            cut = i
            break
    max_year = (today or date.today()).year + 1
    year = ""
    end = cut
    for i in range(cut - 1, -1, -1):
        if re.fullmatch(r"(19|20)\d{2}", tokens[i]) and int(tokens[i]) <= max_year:
            year = tokens[i]
            end = i
            break
    return {"title": " ".join(tokens[:end]).strip(), "original": "", "year": year}


def strip_release_tail(value: str) -> str:
    s = str(value or "").strip()
    for _ in range(8):
        nxt = RELEASE_TAIL_RE.sub("", s).strip()
        if not nxt or nxt == s:
            break
        s = nxt
    return s


def parse_work_name(name: str) -> dict:
    s = re.sub(r"\s*\[tmdbid-\d+\]\s*", "", str(name), flags=re.I).strip()
    m = re.search(r"\((19\d{2}|20\d{2})\)", s)
    year = m.group(1) if m else ""
    if year:
        s = s.replace(f"({year})", "").strip()
    # 清洗 [综艺]/[大陆]/[2024] 之类分类前缀标签，保留真正片名
    segs = [seg.strip() for seg in re.findall(r"\[([^\]]+)\]", s)]
    if segs:
        ym = [seg for seg in segs if re.fullmatch(r"(19|20)\d{2}", seg)]
        if ym and not year:
            year = ym[-1]
        s = re.sub(r"\[[^\]]+\]", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
    s = strip_release_tail(s)
    m = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", s)
    if m:
        return {"title": m.group(1).strip(), "original": m.group(2).strip(), "year": year}
    if "." in s:
        dotted = parse_dotted_work_name(s)
        if dotted["title"]:
            return dotted
    return {"title": s.strip(), "original": "", "year": year}


def bracket_resource_tag(name: str) -> str:
    stem = re.sub(r"\.[a-z0-9]+$", "", str(name), flags=re.I)
    segs = [m.group(1).strip() for m in re.finditer(r"\[([^\]]+)\]", stem)]
    if not segs:
        return ""
    res: list[str] = []
    src: list[str] = []
    codec: list[str] = []
    audio: list[str] = []
    lang: list[str] = []
    group = ""
    for i, seg in enumerate(segs):
        if re.fullmatch(r"[0-9a-f]{8,}", seg, re.I):
            continue
        if i == 0 and re.fullmatch(r"[a-z][a-z0-9]*", seg, re.I) and len(seg) <= 16:
            group = seg
            continue
        for t in re.split(r"[_ ]+", seg):
            if re.fullmatch(r"(2160p|1080p|720p|480p|4k|8k|uhd)", t, re.I):
                res.append(t.upper())
            elif re.fullmatch(r"(uhdrip|bdrip|webrip|web-?dl|bluray|remux|hdtv|dvdrip)", t, re.I):
                src.append(t.upper())
            elif re.fullmatch(r"(av1|hevc|avc|h264|h265|x264|x265|10bit)", t, re.I):
                codec.append(t.upper())
            elif re.fullmatch(r"(opus|aac|ac3|eac3|flac|dts|truehd|atmos)", t, re.I):
                audio.append(t.upper())
            elif re.fullmatch(r"(chs|cht|chs&cht|gb|big5)", t, re.I):
                lang.append(t.upper())
    parts = res + src + codec + audio + lang
    tag = ".".join(parts)
    return (tag + "-" + group) if (group and tag) else (group or tag)


def resource_tag(name: str, year: str = "") -> str:
    stem = re.sub(r"\.[^.]+$", "", str(name))
    if year and str(year) in stem:
        return rules.extract_resource_tag(name, year)
    m = re.search(r"(2160p|1080p|720p|480p|8K|4K|UHD)", stem, re.I)
    return stem[m.start():] if m else ""


def guess_title(name: str) -> str:
    s = re.sub(r"\.[a-z0-9]+$", "", str(name), flags=re.I)
    year = rules.extract_year(s)
    if year:
        i = s.find(year)
        if i > 0:
            s = s[:i]
    s = re.sub(r"[\[(][^\])]*[\])]", " ", s)
    parts = [p for p in re.split(r"[.\s_\-]+", s) if p]
    return (parts[0] if parts else s).strip()


def parse_movie_file_name(name: str) -> dict:
    stem = re.sub(r"\.[a-z0-9]+$", "", str(name), flags=re.I)
    parts = [m.group(1).strip() for m in re.finditer(r"\[([^\]]+)\]", stem)]
    year = rules.extract_year(stem) or ""
    if not parts:
        return {"title": guess_title(name), "original": "", "year": year}
    cands = [
        p for p in parts
        if not re.fullmatch(r"[0-9a-f]{8,}", p, re.I)
        and not MOVIE_TAG_RE.fullmatch(re.sub(r"\s+", "", p))
        and re.search(r"[a-z]", p, re.I)
        and len(re.sub(r"[^a-z]", "", p, flags=re.I)) >= 4
    ]
    cands.sort(key=len, reverse=True)
    seg = (cands[0] if cands else (parts[1] if len(parts) > 1 else parts[0]))
    seg = re.sub(r"_", " ", seg)
    return {"title": re.sub(r"\s+", " ", seg).strip(), "original": "", "year": year}


def infer_type(rel_parts: list[str], has_episode: bool) -> str:
    joined = "/".join(rel_parts).lower()
    for t in ("anime", "variety", "documentary", "concert", "kids"):
        if TYPE_DIR[t].lower() in joined:
            return t
    if re.search(r"动漫|动画", joined):
        return "anime"
    if "综艺" in joined:
        return "variety"
    if "纪录片" in joined:
        return "documentary"
    return "tv" if has_episode else "movie"


def norm_key(name: str) -> str:
    s = re.sub(r"\s*\[tmdbid-\d+\]\s*", "", str(name), flags=re.I)
    m = re.search(r"\((19\d{2}|20\d{2})\)", s)
    year = m.group(1) if m else ""
    title = re.sub(r"\((19\d{2}|20\d{2})\)", "", s)
    title = re.sub(r"\(([^()]*)\)", r"\1", title)
    title = re.sub(r"[.\s_\-]+", "", title).lower()
    return title + "|" + year


_CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_CN_SEASON_RE = re.compile(r"^(.*?)第([一二三四五六七八九十\d]+)季\s*$")
_DATE_EP_RE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})期[\s\-_]*([上下])")
# 紧凑日期格式：20241212-第8期上 / 20241212.第8期下
_COMPACT_DATE_EP_RE = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})[\s\-_.]*第\s*(\d{1,2})\s*期\s*([上下])")


def parse_cn_season(name: str):
    """「一年一度喜剧大赛第一季」→ ("一年一度喜剧大赛", 1)。"""
    m = _CN_SEASON_RE.match((name or "").strip())
    if not m:
        return None
    raw = m.group(2)
    n = int(raw) if raw.isdigit() else _CN_NUM.get(raw)
    if not n:
        return None
    base = strip_release_tail(m.group(1).strip()) or m.group(1).strip()
    return base, n


def parse_date_episode(name: str):
    """「10.15期-上」→ (10,15,"上")；「20241212-第8期上」→ (12,12,"上")。

    供按 TMDB 播出日期映射集号；紧凑格式取月、日，年份由调用方按剧集年份校验。
    """
    m = _DATE_EP_RE.search(name or "")
    if m:
        return int(m.group(1)), int(m.group(2)), m.group(3)
    m = _COMPACT_DATE_EP_RE.search(name or "")
    if m:
        return int(m.group(2)), int(m.group(3)), m.group(5)
    return None


def cross_source_warning(work: dict, lib: "_Library") -> Optional[str]:
    """同一 tmdb 在别的源已入库时给出提示（Jellyfin 不会合并跨源记录）。"""
    tid = str((work or {}).get("tmdbId") or "")
    ds = str((work or {}).get("ds") or "")
    locs = lib.locations.get(tid) or []
    others = [loc for loc in locs if ds and not str(loc).startswith(ds + ":")]
    if not others:
        return None
    sources = ", ".join(str(x) for x in others)
    return "同一 tmdb:%s 在其它源已存在（%s），Jellyfin 可能出现跨源重复条目" % (tid, sources)


class _Library:
    def __init__(self, tmdb_ids: Iterable[str] = (), name_keys: Iterable[str] = (),
                 locations: Optional[dict] = None):
        self.tmdb_ids = {str(x) for x in tmdb_ids}
        self.name_keys = {str(x) for x in name_keys}
        self.count = len(self.name_keys)
        # tmdb_id -> [ "ds:相对路径", ... ]，用于跨源重复提示
        self.locations = {str(k): list(v or []) for k, v in (locations or {}).items()}

    def has(self, tmdb_id: Any) -> bool:
        return str(tmdb_id) in self.tmdb_ids

    def has_key(self, key: str) -> bool:
        return bool(key) and key in self.name_keys


def analyze_entries(
    entries: list[dict],
    verify: Callable[[str, str, str, str], dict],
    library: Optional[_Library] = None,
    today: Optional[date] = None,
    max_verify: int = 80,
    season_episodes: Optional[Callable[[Any, int], list[dict]]] = None,
    overrides: Optional[dict] = None,
) -> dict:
    """entries: [{rel,name,size,dir?}]，rel 以 Incoming/ 开头；verify(media_type,title,original,year)->dict。
    season_episodes(tmdb_id, season) 可选，用于把「10.15期-上」按播出日期映射成集号。"""
    lib = library or _Library()
    today = today or date.today()
    all_files = []
    for e in entries:
        rel = str(e["rel"]).replace("\\", "/")
        name = str(e["name"])
        repaired = rules.repair_file_name(name)
        all_files.append({"rel": rel, "name": repaired, "size": int(e.get("size") or 0),
                          "orig_name": name})
    for f in all_files:
        f["dir"] = posixpath.dirname(f["rel"])

    videos = [f for f in all_files if is_video(f["name"]) and not is_junk(f["name"])]
    subs = [f for f in all_files if is_sub(f["name"])]
    junk = [f for f in all_files if is_junk(f["name"]) and not is_video(f["name"])]

    dir_video_count: dict[str, int] = {}
    for f in videos:
        dir_video_count[f["dir"]] = dir_video_count.get(f["dir"], 0) + 1

    groups: dict[str, dict] = {}
    for f in videos:
        raw_parts = f["rel"].split("/")[1:]
        rel_parts = strip_type_dir(raw_parts)
        ep = ep_token(f["name"])
        cn = parse_cn_season(rel_parts[0]) if rel_parts else None
        series_dir_rel = "Incoming/" + rel_parts[0] if (len(rel_parts) > 1 or cn) and rel_parts else ""
        ftype = infer_type(raw_parts, bool(ep))
        if cn:
            ftype = "variety"
        is_series = ftype in ("tv", "anime", "variety", "documentary") or bool(ep) or bool(cn)
        key = series_dir_rel if (is_series and series_dir_rel) else "file:" + f["rel"]
        g = groups.setdefault(
            key,
            {"key": key, "type": ftype, "is_series": is_series, "series_dir_rel": series_dir_rel,
             "dir_name": rel_parts[0] if series_dir_rel else "", "cn_season": cn[1] if cn else None,
             "files": []},
        )
        g["files"].append({**f, "ep": ep, "rel_parts": rel_parts})

    works: list[dict] = []
    verify_cache: dict[str, dict] = {}

    for g in groups.values():
        first = g["files"][0]
        dir_info = parse_work_name(g["dir_name"]) if g["dir_name"] else {"title": "", "original": "", "year": ""}
        cn = parse_cn_season(g["dir_name"]) if g.get("cn_season") else None
        if cn:
            dir_info = {"title": cn[0], "original": "", "year": ""}
        title = dir_info["title"] or guess_title(first["name"])
        original = dir_info["original"] or ""
        year = dir_info["year"] or rules.extract_year(first["name"]) or ""
        if not g["is_series"]:
            parent_rel = posixpath.dirname(first["rel"])
            parent_name = (first["rel_parts"][0] if first["rel_parts"] else "")
            collection = dir_video_count.get(parent_rel, 0) > 1 or parent_name.startswith("[")
            if collection:
                from_file = parse_movie_file_name(first["name"])
                ft = (from_file.get("title") or "").strip()
                # 纯数字/过短的前缀多半是日期或集号（如 "10.15期-上" → "10"），不能当片名去搜 TMDB
                if ft and len(ft) >= 2 and not ft.isdigit():
                    title, original, year = ft, "", from_file["year"] or year
        if year and int(year) > today.year + 1:
            year = ""
        ov = (overrides or {}).get(g["key"]) or {}
        if ov.get("title"):
            title, original = str(ov["title"]).strip(), str(ov.get("original") or "").strip()
        if ov.get("year"):
            year = str(ov["year"]).strip()
        media_type = "tv" if g["is_series"] else "movie"

        verified: dict = {"verified": False, "status": "skipped"}
        ck = f"{media_type}:{title.lower()}:{year}"
        if len(works) < max_verify:
            if ck in verify_cache:
                verified = verify_cache[ck]
            else:
                verified = verify(media_type, title, original, year) or verified
                verify_cache[ck] = verified

        type_dir = TYPE_DIR.get(g["type"], TYPE_DIR["tv" if g["is_series"] else "movie"])
        canonical_dir = rules.dir_name(verified, year) or "" if (verified.get("verified") and verified.get("tmdb_id")) else ""
        files: list[dict] = []
        unknown_ep = 0

        for f in g["files"]:
            ext = posixpath.splitext(f["name"])[1]
            tag = bracket_resource_tag(f["name"]) if re.match(r"^\[[^\]]+\]", f["name"]) else resource_tag(f["name"], year)
            target_name = f["name"]
            season = episode = None
            episodes: Optional[list[int]] = None
            if not f["ep"] and g["is_series"] and season_episodes and verified.get("tmdb_id"):
                d = parse_date_episode(f["name"])
                if d:
                    # 有「第X季」用它，否则默认第 1 季（综艺日期型常见）
                    use_season = g.get("cn_season") or 1
                    try:
                        eps = season_episodes(verified["tmdb_id"], use_season) or []
                    except Exception:
                        eps = []
                    same = [e for e in eps if str(e.get("air_date") or "").endswith(f"-{d[0]:02d}-{d[1]:02d}")]
                    same.sort(key=lambda e: int(e.get("episode_number") or 0))
                    if same:
                        pick = same[0] if (d[2] == "上" or len(same) == 1) else same[-1]
                        f["ep"] = {"season": use_season, "episode": int(pick["episode_number"]),
                                   "episodes": [int(pick["episode_number"])]}
            if f["ep"]:
                season = f["ep"]["season"]
                episodes = f["ep"]["episodes"]
                episode = episodes[0]
            else:
                season_seg = next(
                    (p for p in reversed(f["rel_parts"][:-1]) if LOCAL_SEASON_DIR_RE.match(p)), None
                )
                if season_seg:
                    season = int(LOCAL_SEASON_DIR_RE.match(season_seg).group(1))
                else:
                    unknown_ep += 1
            if canonical_dir:
                if g["is_series"]:
                    if season is not None and episode is not None:
                        target_name = rules.episode_file_name(
                            verified, season, episodes or episode, tag, ext, year
                        ) or f["name"]
                else:
                    target_name = rules.movie_file_name(verified, tag, ext, year) or f["name"]
            season_dir = "Season %02d" % (season or 1) if g["is_series"] else ""
            fallback_dir = re.sub(r'[\\/:*?"<>|]', " ", g["series_dir_rel"] or title or "_待确认")
            rel_target = "/".join(p for p in [type_dir, canonical_dir or fallback_dir, season_dir, target_name] if p)
            files.append(
                {"source": f["rel"], "target": rel_target, "name": f["name"], "size": f["size"],
                 "season": season, "episode": episode, "episodes": episodes,
                 "renamed": target_name != f["name"]}
            )

        companions: list[dict] = []
        for f in g["files"]:
            stem = re.sub(r"\.[^.]+$", "", f["name"])
            video_ep = ep_token(f["name"])
            for s in subs:
                if s["dir"] != f["dir"]:
                    continue
                if any(c["source"] == s["rel"] for c in companions):
                    continue
                suffix = None
                if s["name"].startswith(stem + "."):
                    suffix = s["name"][len(stem):]
                elif g["is_series"] and video_ep:
                    sub_ep = ep_token(s["name"])
                    same_ep = bool(sub_ep) and sub_ep["season"] == video_ep["season"] and (
                        video_ep["episodes"] or [video_ep["episode"]]
                    ).count(sub_ep["episode"]) > 0
                    if same_ep and title_prefix(s["name"], sub_ep["index"]) == title_prefix(f["name"], video_ep["index"]):
                        suffix = s["name"][sub_ep["end"]:]
                        if not suffix.startswith("."):
                            suffix = "." + suffix
                if suffix is None:
                    continue
                suffix = rules.normalize_subtitle_suffix(suffix)
                tgt = next((x for x in files if x["source"] == f["rel"]), None)
                tgt_stem = re.sub(r"\.[^.]+$", "", tgt["target"]) if tgt else ""
                companions.append(
                    {"source": s["rel"], "size": s["size"],
                     "target": (tgt_stem + suffix) if tgt_stem else (type_dir + "/" + f["rel"].split("/")[-1])}
                )

        first_parts = str(first["rel"]).split("/")
        season_idx = next((i for i, p in enumerate(first_parts) if LOCAL_SEASON_DIR_RE.match(p)), -1)
        work_dir_rel = "/".join(first_parts[:season_idx]) if season_idx > 1 else "/".join(first_parts[:-1])
        work_target_dir = "/".join(
            p for p in [type_dir, canonical_dir or re.sub(r'[\\/:*?"<>|]', " ", g["series_dir_rel"] or title or "_待确认")] if p
        )
        ep_video_target: dict[str, dict] = {}
        for f in g["files"]:
            ep = ep_token(f["name"])
            tgt = next((x for x in files if x["source"] == f["rel"]), None)
            if ep and tgt:
                ep_video_target[f"{ep['season']}-{ep['episode']}"] = {
                    "stem": re.sub(r"\.[^.]+$", "", posixpath.basename(tgt["target"])),
                    "dir": posixpath.dirname(tgt["target"]),
                }
        if work_dir_rel and work_dir_rel != "Incoming":
            for x in all_files:
                if not x["rel"].startswith(work_dir_rel + "/"):
                    continue
                if not ((rules.is_image(x["name"]) and rules.is_artwork(x["name"])) or rules.is_nfo(x["name"])):
                    continue
                if any(c["source"] == x["rel"] for c in companions):
                    continue
                rel_in_work = x["rel"][len(work_dir_rel) + 1:]
                sub_dir = rel_in_work.rsplit("/", 1)[0] if "/" in rel_in_work else ""
                ep = ep_token(x["name"])
                matched = ep_video_target.get(f"{ep['season']}-{ep['episode']}") if ep else None
                name = x["name"]
                if matched:
                    if rules.is_nfo(x["name"]):
                        name = matched["stem"] + ".nfo"
                    elif rules.is_image(x["name"]):
                        name = matched["stem"] + "-thumb" + posixpath.splitext(x["name"])[1].lower()
                folder = matched["dir"] if matched else work_target_dir
                if not matched and sub_dir:
                    folder = work_target_dir + "/" + sub_dir
                target = folder + "/" + name
                n = 2
                while any(c["target"] == target for c in companions):
                    target = folder + "/" + re.sub(r"(\.[^.]+)$", f"-{n}\\1", name)
                    n += 1
                companions.append({"source": x["rel"], "size": x["size"], "target": target})

        lib_key = norm_key(canonical_dir or g["series_dir_rel"] or title)
        verdict, reason = "new", "库里没有这部作品"
        if not (verified.get("verified") and verified.get("tmdb_id")):
            verdict, reason = "uncertain", verified.get("reason") or "TMDB 未确认，需人工判断"
        elif lib.has(verified["tmdb_id"]):
            verdict, reason = "exists", "库里已有同 TMDB ID 的作品"
        elif lib_key and lib.has_key(lib_key):
            verdict, reason = "exists", "库里已有同名同年的作品"
        if verdict == "new" and g["is_series"] and unknown_ep:
            verdict, reason = "uncertain", f"有 {unknown_ep} 个视频缺季集号，无法按 V2.2 命名"

        works.append(
            {
                "key": g["key"], "type": g["type"], "typeDir": type_dir, "mediaType": media_type,
                "title": (verified.get("localized_title") or title), "original": verified.get("original_title") or original,
                "year": str(verified.get("release_year") or year), "tmdbId": verified.get("tmdb_id"),
                "targetDir": f"{type_dir}/{canonical_dir}" if canonical_dir else "Unsorted/_待确认",
                "files": files, "companions": companions,
                "bytes": sum(f["size"] for f in files), "unknownEp": unknown_ep,
                "verdict": verdict, "reason": reason,
            }
        )

    works.sort(key=lambda w: (0 if w["verdict"] == "new" else 1, -w["bytes"]))
    summary = {
        "files": len(all_files),
        "videos": len(videos),
        "junk": len(junk),
        "works": len(works),
        "newWorks": sum(1 for w in works if w["verdict"] == "new"),
        "existsWorks": sum(1 for w in works if w["verdict"] == "exists"),
        "uncertainWorks": sum(1 for w in works if w["verdict"] == "uncertain"),
        "newFiles": sum(len(w["files"]) for w in works if w["verdict"] == "new"),
        "newBytes": sum(w["bytes"] for w in works if w["verdict"] == "new"),
        "libraryDirs": lib.count,
    }
    return {"scanned": len(all_files), "works": works, "summary": summary, "junk": junk[:50]}


def sync_hint_for(works: list[dict]) -> Optional[dict]:
    first = (works or [None])[0]
    if not first:
        return None
    type_dir = str(first.get("typeDir") or "")
    target_dir = str(first.get("targetDir") or "")
    under = target_dir[len(type_dir) + 1:] if type_dir and target_dir.startswith(type_dir + "/") else target_dir
    more = any(w.get("type") != first.get("type") or w.get("typeDir") != type_dir for w in works)
    return {"type": first.get("type"), "typeDir": type_dir, "under": under, "more": more}


__all__ = [
    "TYPE_DIR", "LIBRARY_TYPES", "ep_token", "title_prefix", "strip_type_dir",
    "is_video", "is_sub", "is_junk", "parse_dotted_work_name", "strip_release_tail",
    "parse_work_name", "bracket_resource_tag", "resource_tag", "guess_title",
    "parse_movie_file_name", "infer_type", "norm_key", "analyze_entries", "sync_hint_for",
]
