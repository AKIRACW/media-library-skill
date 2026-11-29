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


# 「- 49 [WebRip …]」「[BeanSub][…][06_54]」这类按全剧连续编号的绝对集号
_ABS_EP_RE = re.compile(r"(?:^|[\s_\-])[\[\(]?(\d{1,4})[\]\)]?(?:[\s_\-]|$)")
# 「S03E07.…」里的绝对集号（第 3 季第 7 集 → 49）
_SxEy_RE = re.compile(r"S(\d{1,2})E(\d{1,4})", re.I)
# 「01.mp4」「第07话」「EP12」这类季内序号
_PCT_EP_RE = re.compile(r"^(?:第)?\s*0*(\d{1,4})\s*(?:话|集|集数)?\s*(?:v\d)?$", re.I)


def ep_absolute(name: str) -> bool:
    """文件名是否带「全剧连续集号」：- 49 / [54] / S03E07（第 3 季第 7 集 = 49）。"""
    stem = re.sub(r"\.[^.]+$", "", str(name or ""))
    if _SxEy_RE.search(stem):
        return True
    return bool(_ABS_EP_RE.search(stem))


def ep_percent(name: str) -> Optional[int]:
    """季内序号：01.mp4 → 1；「第07话」→ 7；[06_54] → 6；S03E07 → 7；纯数字前缀取第一个。"""
    stem = re.sub(r"\.[^.]+$", "", str(name or "")).strip()
    m = _PCT_EP_RE.match(stem)
    if m:
        return int(m.group(1))
    m = _SxEy_RE.search(stem)
    if m:
        return int(m.group(2))
    m = re.match(r"\[([^\]]+)\]", stem)
    if m:
        nums = re.findall(r"\d{1,4}", m.group(1))
        if nums:
            return int(nums[0])
    m = _ABS_EP_RE.search(stem)
    if m:
        return int(m.group(1))
    return None


def abs_episode(name: str) -> Optional[int]:
    """从文件名里取出「全剧连续集号」，覆盖字幕组实际命名：

    `31.mp4` → 31；`[Nekomoe kissaten][Kusuriya no Hitorigoto][54][1080p].mp4` → 54；
    `[Nekomoe&LoliHouse] Kusuriya no Hitorigoto - 53 [WebRip 1080p].mkv` → 53；
    `[BeanSub][… S3][03_51][CHS][1080P].mp4` → 51（取下划线后的集号）；
    `[Studio GreenTea] Kusuriya no Hitorigoto [53][WebRip].mp4` → 53。
    SxxExx 只给季内号，由调用方按季基准折算，这里返回 None。"""
    stem = re.sub(r"\.[^.]+$", "", str(name or "")).strip()
    m = _PCT_EP_RE.match(stem)
    if m:
        return int(m.group(1))
    if _SxEy_RE.search(stem):
        return None
    for tok in reversed(re.findall(r"\[([^\]]+)\]", stem)):
        t = tok.strip()
        m = re.fullmatch(r"(\d{1,3})[_\s](\d{1,4})", t)      # 03_51 / 03 51
        if m:
            return int(m.group(2))
        if re.fullmatch(r"\d{1,4}", t):
            n = int(t)
            if 1 <= n <= 1200:
                return n
    m = re.search(r"[\s_\-]+(\d{1,4})(?:v\d)?(?:[\s_\-\[]|$)", stem)
    if m:
        n = int(m.group(1))
        if 1 <= n <= 1200:
            return n
    return None


def inner_episode(name: str) -> Optional[int]:
    """文件名里的季内集号：`31.mp4`→31、`S03E07`→7、`06_54`→6（下划线前）。"""
    stem = re.sub(r"\.[^.]+$", "", str(name or "")).strip()
    m = _PCT_EP_RE.match(stem)
    if m:
        return int(m.group(1))
    m = _SxEy_RE.search(stem)
    if m:
        return int(m.group(2))
    for tok in re.findall(r"\[([^\]]+)\]", stem):
        m = re.fullmatch(r"(\d{1,3})[_\s](\d{1,4})", tok.strip())
        if m:
            return int(m.group(1))
    return None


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


# ---------------------------------------------------------- 演唱会（规范第九章）
CONCERT_CATEGORY_DIRS = {
    "精选", "其他", "其它", "华语", "国语", "粤语", "欧美", "日韩", "日本", "韩国", "亚洲",
    "港台", "内地", "国外", "交响乐", "古典", "音乐", "合集", "合辑",
    "印度", "东南亚", "欧洲", "美洲", "非洲", "大陆", "香港", "台湾", "民乐", "摇滚",
    "流行", "爵士", "乡村", "金属", "电子", "说唱", "原声", "现场",
}
_CONCERT_TAG_RE = re.compile(
    r"(蓝光3D原盘|蓝光原盘|蓝光原盘中字|蓝光|原盘中字|原盘无中字|原盘|无中字|DIY简繁中字|DIY中字|DIY|"
    r"简繁中字|繁简中字|中文字幕|中字|国粤双语|国语|粤语|双语|港版|台版|双碟装|双碟|限量版|特别版|"
    r"豪华版|自购|卡拉OK|Karaoke|升级版|高码|加长版|收藏版|套装)", re.I)
_CONCERT_TECH_RE = re.compile(
    r"(?:^|[.\s_])(?:\d{3,4}[pi](?:[.\s_]|$)|4K|UHD|Blu-?Ray|BDRip|WEB-?DL|WEBRip|REMUX|AVC|VC-?1|HEVC|"
    r"H\.?26[45]|MPEG-?2|DTS(?:-HD)?|LPCM|TrueHD|DD(?:P)?5\.1|Atmos|1080i|1080p|720p)", re.I)
_CONCERT_GROUP_RE = re.compile(
    r"(?:[.\s_\-@]|^)(?:TTG|MTeam|CHDBits|HDSky|HDClub|HDC|HDArea|OurBits|HDTime|HDU|CMCT|HDBEE|BDArea|"
    r"JOMA|3201|weiwei2001|sony188|Anitafayer|OurDisc|Hon3yHD|HDRoad|SEPT|LeagueHD|Tiamo|XIAOZHUGEK|"
    r"kaola|碟痴痴|why1812|MT)\b.*$", re.I)
_CONCERT_DISC_RE = re.compile(
    r"(?:[.\s_\-]*(?:Disc|Disk|D|CD)\s*\d{1,2}(?![0-9])|第[一二三四五六七八九十\d]+辑)\s*$", re.I)
_CONCERT_SKIP_BLOCK_RE = re.compile(
    r"^(?:\d+(?:\.\d+)?\s*[GT]B?|原盘中字|原盘无中字|原盘|无中字|中字|简繁中字|繁简中字|DIY简繁中字|港版|台版|"
    r"双碟|双碟装|CD\d+|Disc\d+|BK|OST|.*?(?:1080|720|2160)[pi]?.*)$", re.I)


def concert_clean(text: str) -> str:
    """清洗演唱会名：「【蓝光原盘】某某演唱会.2020.1080i.Blu-ray.AVC…」→「某某演唱会 2020」。"""
    s = str(text or "").strip()
    s = re.sub(r"【[^】]*】", " ", s)
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = _CONCERT_TAG_RE.sub(" ", s)
    m = _CONCERT_TECH_RE.search(s)
    if m:
        s = s[:m.start()]
    s = _CONCERT_GROUP_RE.sub("", s)
    s = _CONCERT_DISC_RE.sub("", s)
    s = re.sub(r"[._]+", " ", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip(" .-_·|:,")


def concert_title_from_file(name: str) -> str:
    """从蓝光文件名取演出名，优先取第一个有意义的 [...] 块。"""
    stem = re.sub(r"\.[a-z0-9]+$", "", str(name), flags=re.I)
    if stem.lstrip().startswith("[") or stem.lstrip().startswith("【"):
        blocks = re.findall(r"\[([^\]]+)\]", stem) or re.findall(r"【([^】]+)】", stem)
        for b in blocks:
            if _CONCERT_SKIP_BLOCK_RE.match(b.strip()):
                continue
            cleaned = concert_clean(b)
            if len(cleaned) >= 2:
                return cleaned
    return concert_clean(stem)


CONCERT_TYPE_DIRS = {"演唱会", "音乐会", "演奏会", "concert", "concerts", "live", "演唱会现场"}
_CONCERT_SHOW_WORD_RE = re.compile(r"演唱会|音乐会|演奏会|巡回|巡演|Live|LIVE|Tour|Concert")
_CONCERT_RELEASE_RE = re.compile(
    r"蓝光|原盘|Blu-?Ray|BDRip|REMUX|WEB-?DL|1080|720|2160|4K|UHD|DIY|中字|简繁|双语|港版|台版|"
    r"Disc|DISC|碟|套装|限量|收藏版|豪华版", re.I)
_ARTIST_SUFFIX_RE = re.compile(r"(?:世界|巡回|经典)?(?:演唱会|音乐会|演奏会)\s*$")


def concert_artist_name(text: str) -> str:
    """目录名是「纯艺人名」时返回清洗结果，否则返回空串（宁可不分层，也不要错的艺人）。"""
    s = concert_clean(text)
    if not s or len(s) > 16:
        return ""
    if _CONCERT_SHOW_WORD_RE.search(s) or _CONCERT_RELEASE_RE.search(s):
        return ""
    if re.search(r"\d{2,}", s):
        return ""
    s = re.sub(r"\s{2,}", " ", s).strip(" .-_·|:,")
    if s.lower() in ("bluray", "bd", "iso", "bdmv", "unknown"):
        return ""
    return s


def concert_artist_guess(text: str) -> str:
    """从「吕方2007好情歌演唱会」这类文本里取艺人名（保守：只取开头连续汉字/字母）。"""
    s = re.sub(r"^【[^】]*】|^\[[^\]]*\]", "", str(text or "")).strip()
    m = re.match(r"^([\u4e00-\u9fa5]{2,8}|[A-Za-z][A-Za-z.&' -]{2,24}?)(?=\d{2,4}|[\u4e00-\u9fa5]|$)", s)
    if not m:
        return ""
    cand = m.group(1).strip(" .-_·")
    if len(cand) < 2 or cand.lower() in ("the", "live", "concert", "disc", "bluray"):
        return ""
    return cand


def parse_concert(rel_parts: list[str], file_name: str, fallback_title: str = "",
                  fallback_year: str = "") -> dict:
    """演唱会落盘信息 {artist, show, year}。

    规范第九章：`Concerts/<艺人>/<演出名 (年份)>/原文件名`。
    艺人层只在**能从目录名确定**时才加（宁缺毋错）；判定不出艺人时退化成
    `Concerts/<演出名 (年份)>/`，仍符合规范「按艺人、演出名称和年份管理」的要求。
    """
    parts = [str(p) for p in (rel_parts or [])]
    dirs = [p for p in parts[1:-1]
            if p not in CONCERT_CATEGORY_DIRS and p.lower() not in CONCERT_TYPE_DIRS]
    file_title = concert_title_from_file(file_name)
    fyear = rules.extract_year(file_name) or ""
    artist = show = ""
    deepest = dirs[-1] if dirs else ""
    prev = dirs[-2] if len(dirs) >= 2 else ""

    # 1) 演出名：最深目录本身带「演唱会/音乐会/巡回/Live/Tour」等字样时就用它
    deepest_clean = concert_clean(deepest) if deepest else ""
    if deepest and _CONCERT_SHOW_WORD_RE.search(deepest):
        show = deepest_clean
    # 2) 否则优先用文件名里的中文标题块，其次用最深目录名
    if not show or len(show) < 3 or _CONCERT_RELEASE_RE.search(show):
        if file_title and len(file_title) >= 3 and not _CONCERT_RELEASE_RE.fullmatch(file_title):
            show = file_title
    # 文件名是纯英文而目录名含中文时，用目录名（中文信息更全）
    if show and not re.search(r"[\u4e00-\u9fa5]", show) and re.search(r"[\u4e00-\u9fa5]", deepest_clean):
        show = deepest_clean
    if not show or len(show) < 3 or show in ("演唱会", "音乐会", "演奏会", "Live", "巡回演唱会"):
        if deepest_clean:
            show = deepest_clean
    if not show:
        show = concert_clean(fallback_title)
    if not show:
        show = file_title or "未知演出"

    # 3) 艺人层：上一级目录是「XXX演唱会」或纯艺人名时采用
    if prev:
        m = _ARTIST_SUFFIX_RE.search(prev)
        if m:
            head = concert_clean(prev[:m.start()])
            artist = head if head and len(head) <= 16 and not re.search(r"\d{2,}", head) else ""
        if not artist:
            artist = concert_artist_name(prev)
    if not artist and deepest and not _CONCERT_SHOW_WORD_RE.search(deepest):
        artist = concert_artist_name(deepest)

    # 4) 艺人前缀重复时从演出名里去掉（去掉后仍需 ≥4 字）
    if artist and show.startswith(artist):
        rest = show[len(artist):].strip(" .-_·:")
        if len(rest) >= 4:
            show = rest
    # 5) 演出名退化（为空/与艺人同名/只剩标点）时重挑
    if not show or show.strip(" ：:.-_·") == "" or (artist and show.strip() == artist.strip()):
        show = file_title or deepest_clean or "演唱会"

    rng = re.search(r"((?:19|20)\d{2})\s*[-–~]\s*(?:19|20)\d{2}", show)
    year = (rng.group(1) if rng else (rules.extract_year(show) or fyear or fallback_year or ""))
    if year:
        show = re.sub(r"(?:19|20)\d{2}", " ", show)
        show = re.sub(r"[\(\[（【]\s*[\)\]）】]", " ", show)
        show = re.sub(r"\s*[-–~—]\s*", " ", show)
        show = re.sub(r"(?:(?<=\s)|^)年", " ", show)
    show = re.sub(r"\s+(?:Blu|Bluray|Bu-ray|BDRip|4K|UHD)$", "", show, flags=re.I)
    show = re.sub(r"^[\s：:;；,，、.·\-_]+", "", show)
    show = re.sub(r"\s{2,}", " ", show).strip(" .-_·:,")
    return {"artist": artist.strip(" .-_·:"), "show": show, "year": str(year)}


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
    if re.search(r"演唱会|音乐会|演奏会|交响音乐会", joined):
        return "concert"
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
# 「Y 药屋少女的呢喃 1-3季」「某剧 S1-S3」：作品根目录本身就是多季合集
SEASON_HINT_RE = re.compile(r"(\d+\s*[-~－]\s*\d+\s*季|(?<![\w/])S\d{1,2}\s*[-~]\s*S\d{1,2}(?![\w]))", re.I)
# 子目录里的季号：「01 第一季（2023）」「02 第二季（2025）」「第三季」；不含「1-3季」这种合集写法
_SUB_SEASON_RE = re.compile(
    r"^(?=.{1,40}$)(?:\d{1,3}\s*[.、)\]_\-\s]\s*)?(?:第\s*([一二三四五六七八九十\d]{1,3})\s*季|"
    r"S(\d{1,2})(?![\d\-~])(?!\s*E))",
    re.I)
# 季号不在目录开头（「绝命毒师 第五季 更多请关注公众号【…】」）：兜底用，只认「第N季」
_SUB_SEASON_ANY_RE = re.compile(r"(?:^|[\s\[\(（【_\-])第\s*([一二三四五六七八九十\d]{1,3})\s*季")
# 子目录里可忽略的资源描述词与组名后缀
_SEASON_DESC_RE = re.compile(
    r"(全\s*\d+\s*集|合集|完结|内[嵌封]\S*字幕|简繁?日?\S*双语|中[简繁]\S*字幕|双语|字幕|"
    r"\d{3,4}\s*[pP]|[xX]26[45]|HEVC|10bit|AAC|Web-?Rip|Web-?DL|BluRay|BDRip|NF|"
    r"喵萌奶茶屋|LoliHouse|豌豆|绿茶|字幕组|Nekomoe|kissaten|BeanSub|GreenTea)", re.I)


def strip_season_hint(name: str) -> str:
    """「药屋少女的呢喃 1-3季」→「药屋少女的呢喃」；没有季标记时原样返回。"""
    s = (name or "").strip()
    m = re.search(r"\s*\d+\s*[-~－]\s*\d+\s*季\s*$", s)
    if m:
        return s[:m.start()].strip()
    m = re.search(r"\s*S\d{1,2}\s*[-~]\s*S\d{1,2}\s*$", s, re.I)
    if m:
        return s[:m.start()].strip()
    return s


def season_from_subdir(name: str):
    """从季子目录名里取季号：「01 第一季（2023）…」→ 1，取不到返回 None。

    也认「绝命毒师 第五季 更多请关注公众号【…】」这类**季号不在开头、后面还挂着广告尾巴**
    的目录（115 实盘常见），但不能把作品根的「1-5季全」当成某一季。"""
    s = (name or "").strip()
    m = _SUB_SEASON_RE.match(s)
    if not m:
        m = _SUB_SEASON_ANY_RE.search(s)
        if not m:
            return None
        raw = m.group(1) or ""
    else:
        raw = m.group(1) or m.group(2) or ""
    n = int(raw) if raw.isdigit() else _CN_NUM.get(raw)
    return n or None


def season_label(name: str) -> str:
    """季子目录的描述性尾巴：「02 第二季（2025）全24集 内嵌简日双语字幕 1080P（喵萌奶茶屋）」
    →「全24集 内嵌简日双语字幕 1080P」；「01 第一季（2023）」→「」。
    用于判断多季合集里重复出现的同一集，并把来源标签写进文件名。"""
    s = (name or "").strip()
    m = _SUB_SEASON_RE.match(s)
    tail = s[m.end():] if m else s
    tail = re.sub(r"[（(]\s*(19|20)\d{2}\s*[）)]", " ", tail)
    tail = tail.replace("：", " ").replace(":", " ")
    tail = _SEASON_DESC_RE.sub(" ", tail)
    tail = re.sub(r"[\[\]()（）{}【】]", " ", tail)
    tail = re.sub(r"\s{2,}", " ", tail).strip(" -_.、")
    return tail.strip()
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


def version_group(rel_parts: list[str]) -> str:
    """多来源目录里的「版本组」：紧贴文件的那层来源目录名（取最深一层，避免嵌套时父子同组）。

    rel_parts 形如 [作品根, 季子目录, 版本目录, …, 文件名]；文件直接挂在季目录/作品根下时返回空串。
    用于区分同一集的多个字幕组版本（豌豆 / NF / 喵萌 …），也用于把落选版本隔离到 _junk/。"""
    parts = [str(p) for p in (rel_parts or [])]
    if len(parts) < 3:
        return ""
    parent = parts[-2]
    if parent == parts[0] or season_from_subdir(parent) is not None:
        return ""
    return parent


def analyze_entries(
    entries: list[dict],
    verify: Callable[[str, str, str, str], dict],
    library: Optional[_Library] = None,
    today: Optional[date] = None,
    max_verify: int = 80,
    season_episodes: Optional[Callable[[Any, int], list[dict]]] = None,
    overrides: Optional[dict] = None,
    prefer_group: str = "",
    show_seasons: Optional[Callable[[Any], list[dict]]] = None,
) -> dict:
    """entries: [{rel,name,size,dir?}]，rel 以 Incoming/ 开头；verify(media_type,title,original,year)->dict。
    season_episodes(tmdb_id, season) 可选，用于把「10.15期-上」按播出日期映射成集号；
    show_seasons(tmdb_id) 可选，返回 [{season_number, episode_count}]，用于按 TMDB 实际季/集结构落盘。"""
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
        multi_season = bool(rel_parts) and SEASON_HINT_RE.search(rel_parts[0]) is not None
        series_dir_rel = "Incoming/" + rel_parts[0] if (len(rel_parts) > 1 or cn or multi_season) and rel_parts else ""
        ftype = infer_type(raw_parts, bool(ep))
        if cn:
            ftype = "variety"
        # 作品根目录是「1-5季全」这类多季合集时，只有带集号的文件才算剧集；
        # 否则夹在剧集目录里的剧场版/番外（如「绝命毒师续命之徒/El.Camino…mkv」）会被并进剧集，
        # 并把整个作品的类型带成 movie（2026-11-29 实踩）。
        ep_like = bool(ep) or bool(cn) or inner_episode(f["name"]) is not None
        is_series = (ftype in ("tv", "anime", "variety", "documentary") or bool(ep) or bool(cn)
                     or (multi_season and ep_like))
        if is_series and ftype == "movie":
            ftype = "tv"
        key = series_dir_rel if (is_series and series_dir_rel) else "file:" + f["rel"]
        if ftype == "concert":
            # 演唱会：同一来源目录 + 同一场演出才算一个作品。
            # 目录里可能散落多场不同演出（如「精选」根目录放了 38 个互不相关的原盘），
            # 只看目录会把它们并成一场、全部套用第一个文件的 targetDir，因此把解析结果并入 key。
            _pc = parse_concert(rel_parts, f["name"])
            key = "concert:%s|%s/%s|%s" % (f["dir"], _pc["artist"], _pc["show"], _pc["year"])
        g = groups.setdefault(
            key,
            {"key": key, "type": ftype, "is_series": is_series, "series_dir_rel": series_dir_rel,
             "dir_name": rel_parts[0] if series_dir_rel else "", "cn_season": cn[1] if cn else None,
             "multi_season": multi_season, "files": []},
        )
        g["files"].append({**f, "ep": ep, "rel_parts": rel_parts})

    # 作品根目录下有几个季子目录（「01 第一季」「02 第二季」），用于判定多季合集
    for g in groups.values():
        seasons = set()
        for f in g["files"]:
            if len(f["rel_parts"]) > 1:
                sn = season_from_subdir(f["rel_parts"][1])
                if sn:
                    seasons.add(sn)
        g["multi_seasons"] = seasons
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
        # 作品根目录本身是多季合集（「名称 1-3季」）：片名去掉季标记再查 TMDB
        multi = bool(g.get("multi_season")) or len(g.get("multi_seasons") or {}) > 1
        if g.get("multi_season") and title:
            title = strip_season_hint(title) or title
            if original:
                original = strip_season_hint(original) or original
                if original == title:
                    original = ""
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

        # 演唱会：规范第九章——按艺人 + 演出名 (年份) 归档，不强求 TMDB（禁止伪造 ID）
        is_concert = g["type"] == "concert"
        concert = {"artist": "", "show": "", "year": ""}
        if is_concert:
            concert = parse_concert(first["rel_parts"], first["name"], title, year)
            title = concert.get("show") or title
            original = ""
            year = concert.get("year") or year

        verified: dict = {"verified": False, "status": "skipped"}
        ck = f"{media_type}:{title.lower()}:{year}"
        if len(works) < max_verify and not is_concert:
            if ck in verify_cache:
                verified = verify_cache[ck]
            else:
                verified = verify(media_type, title, original, year) or verified
                verify_cache[ck] = verified

        type_dir = TYPE_DIR.get(g["type"], TYPE_DIR["tv" if g["is_series"] else "movie"])
        if is_concert:
            leaf = "%s (%s)" % (title, year) if year else title
            canonical_dir = "/".join(p for p in [concert.get("artist") or "", leaf] if p)
        else:
            canonical_dir = rules.dir_name(verified, year) or "" if (verified.get("verified") and verified.get("tmdb_id")) else ""
        # TMDB 真实季/集结构：合集里有多个季子目录时，按 TMDB 判定该进哪一季、集号是多少
        tmdb_seasons: dict = {}
        if multi and canonical_dir and show_seasons:
            try:
                seasons_meta = show_seasons(verified["tmdb_id"]) or []
            except Exception:
                seasons_meta = []
            for s in seasons_meta:
                sn = int(s.get("season_number") or 0)
                cnt = int(s.get("episode_count") or 0)
                if sn <= 0 or cnt <= 0:
                    continue
                nums = {int(e.get("episode_number") or 0)
                        for e in (season_episodes(verified["tmdb_id"], sn) or [])} if season_episodes else set()
                tmdb_seasons[sn] = {n for n in nums if n > 0} or set(range(1, cnt + 1))
        # 每个季子目录里最小的绝对集号，用作 SxxExx 命名的季基准（NF「S03E01」→ 绝对 49）
        season_base: dict = {}
        if multi:
            for f in g["files"]:
                parts = f["rel_parts"]
                sub0 = season_from_subdir(parts[1]) if len(parts) > 1 else None
                a0 = abs_episode(f["name"])
                if sub0 and a0 and (sub0 not in season_base or a0 < season_base[sub0]):
                    season_base[sub0] = a0
        # 综艺日期型命名（「10.15期-上」）：按 TMDB 播出日期把文件映射到 SxxEyy
        date_eps: dict = {}
        if season_episodes and verified.get("verified") and g["is_series"]:
            if any(parse_date_episode(f["name"]) for f in g["files"]):
                seasons = sorted(tmdb_seasons) or [1]
                for sn in seasons:
                    for e in season_episodes(verified["tmdb_id"], sn) or []:
                        ad = str(e.get("air_date") or "")
                        num = int(e.get("episode_number") or 0)
                        if len(ad) >= 10 and num > 0:
                            key = (int(ad[5:7]), int(ad[8:10]))
                            date_eps.setdefault(key, []).append((sn, num))
                for key in date_eps:
                    date_eps[key].sort(key=lambda x: x[1])
        files: list[dict] = []
        unknown_ep = 0

        for f in g["files"]:
            ext = posixpath.splitext(f["name"])[1]
            tag = bracket_resource_tag(f["name"]) if re.match(r"^\[[^\]]+\]", f["name"]) else resource_tag(f["name"], year)
            target_name = f["name"]
            season = episode = None
            episodes: Optional[list[int]] = None
            sub_season = season_from_subdir(f["rel_parts"][1]) if len(f["rel_parts"]) > 1 else None
            label = season_label(f["rel_parts"][1]) if len(f["rel_parts"]) > 1 else ""

            # 合集里每季都从头编号。季号与集号一律以 TMDB 实际季/集结构为准：
            # 该集号落在 TMDB 对应季里就用它；否则找包含它的季（本剧 TMDB 把三季都放在 Season 01）；
            # 都没有时按 TMDB 前序季集数折算成季内号；再不行才退回字幕组自己的季内号。
            mapped = None
            if multi and sub_season:
                a = abs_episode(f["name"])
                if a is None:
                    sm = _SxEy_RE.search(f["name"])
                    inner0 = inner_episode(f["name"])
                    base = season_base.get(sub_season)
                    if sm and inner0 is not None and base is not None and int(sm.group(1)) == sub_season:
                        a = base + inner0 - 1
                if a:
                    if a in tmdb_seasons.get(sub_season, ()):
                        mapped = (sub_season, a)
                    else:
                        for sn in sorted(tmdb_seasons):
                            if a in tmdb_seasons[sn]:
                                mapped = (sn, a)
                                break
                    if mapped is None and tmdb_seasons:
                        base_cnt = sum(len(v) for k, v in tmdb_seasons.items() if k < sub_season)
                        rel_ep = a - base_cnt
                        cnt = len(tmdb_seasons.get(sub_season) or ())
                        if rel_ep >= 1 and (not cnt or rel_ep <= cnt):
                            mapped = (sub_season, rel_ep)
                    if mapped is None:
                        mapped = (sub_season, a)

            if f["ep"]:
                season = f["ep"]["season"]
                episodes = f["ep"]["episodes"]
                episode = episodes[0]
                if mapped:
                    season, episodes, episode = mapped[0], [mapped[1]], mapped[1]
            elif mapped:
                season, episodes, episode = mapped[0], [mapped[1]], mapped[1]
            else:
                de = parse_date_episode(f["name"]) if date_eps else None
                if de and date_eps.get((de[0], de[1])):
                    cands = date_eps[(de[0], de[1])]
                    pick = cands[-1] if "下" in (de[2] or "") and len(cands) > 1 else cands[0]
                    season, episodes, episode = pick[0], [pick[1]], pick[1]
                else:
                    season_seg = next(
                        (p for p in reversed(f["rel_parts"][:-1]) if LOCAL_SEASON_DIR_RE.match(p)), None
                    )
                    if season_seg:
                        season = int(LOCAL_SEASON_DIR_RE.match(season_seg).group(1))
                    elif sub_season and multi:
                        season = sub_season
                    else:
                        unknown_ep += 1
            if canonical_dir and not is_concert:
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
                 "renamed": target_name != f["name"],
                 "group": version_group(f["rel_parts"]) if len(f["rel_parts"]) > 1 else "",
                 "_subdir": (
                     "%s.第%d季" % (label, sub_season)
                     if multi and sub_season and label else ""
                 )})

        # 多季合集：同一集在不同季子目录里重复出现（或按全剧连续集号命名）时，
        # 目标文件名会被 Season 目录区分，但季号重算后仍可能撞名；同时把来源描述写进资源标签，避免外观同名。
        if multi:
            clash = {}
            for x in files:
                if x["episode"] is not None:
                    clash.setdefault((x["season"], x["episode"]), []).append(x)
            for (season_no, _ep), group in clash.items():
                if len(group) > 1 and canonical_dir:
                    for x in group:
                        sub = x.get("_subdir") or ""
                        if not sub:
                            continue
                        ext = posixpath.splitext(x["name"])[1]
                        new_tag = re.sub(r"\s{2,}", " ", sub).strip(" ._-")
                        new_name = rules.episode_file_name(
                            verified, season_no, [x["episode"]], new_tag or None, ext, year
                        )
                        if new_name:
                            x["target"] = x["target"].rsplit("/", 1)[0] + "/" + new_name
                            x["renamed"] = new_name != x["name"]
        for x in files:
            x.pop("_subdir", None)

        # 每个「(季, 集)」只留一个版本：按 prefer_group 的优先级（可逗号分隔多级）留库，
        # 落选标记 junk（调用方据此隔离到 _junk/）
        if prefer_group:
            prefs = [p.strip().lower() for p in str(prefer_group).split(",") if p.strip()]
            by_ep: dict = {}
            for x in files:
                if x.get("episode") is None:
                    continue
                key_ep = (x.get("season"), x.get("episode"))
                by_ep.setdefault(key_ep, []).append(x)
            for (_sn, _ep), group in by_ep.items():
                if len(group) < 2:
                    continue
                best, best_rank = None, None
                for x in group:
                    gname = (x.get("group") or "").lower()
                    for rank, pref in enumerate(prefs):
                        if pref in gname and (best_rank is None or rank < best_rank):
                            best, best_rank = x, rank
                            break
                keep = [best] if best is not None else group
                for x in group:
                    if any(x is k for k in keep):
                        continue
                    x["junk"] = True
                    x["junkReason"] = "版本落选（保留 %s）" % (best.get("group") or "首个版本")
                    # 目标就是 _junk 下的原路径：表格与 JSON 都与实际移动一致
                    x["target"] = rules.QUARANTINE_ROOT + "/" + str(x["source"]).replace("\\", "/").lstrip("/")
                    x["renamed"] = False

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

        # 落选版本自带的字幕（含其子目录）一起进 _junk，不在 Incoming 里留孤儿字幕
        junk_dirs = {posixpath.dirname(x["source"]) for x in files if x.get("junk")}
        if junk_dirs:
            known = {x["source"] for x in files} | {c["source"] for c in companions}
            for s in subs:
                if s["rel"] in known:
                    continue
                d = s["dir"]
                if any(d == jd or d.startswith(jd + "/") for jd in junk_dirs):
                    companions.append({"source": s["rel"], "size": s["size"], "name": s["name"],
                                       "target": rules.QUARANTINE_ROOT + "/" + s["rel"], "junk": True,
                                       "junkReason": "跟随落选版本"})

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
        if is_concert:
            verdict, reason = "new", "演唱会：按规范第九章以艺人+演出名归档（不写 TMDB ID）"
            if not canonical_dir:
                verdict, reason = "uncertain", "演唱会名称解析失败，需人工确认"
            elif lib_key and lib.has_key(lib_key):
                verdict, reason = "exists", "库里已有同名同年的演出"
        else:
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
