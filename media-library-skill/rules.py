"""统一规则模块（从 WebUI lib/rules.js 移植）。

这份文件是 skill 侧的唯一规则来源：文件分类、垃圾判定、语言、命名、隔离区。
任何需要「判定」的地方都应 import 本模块，不要再各写一套扩展名/正则。
"""

from __future__ import annotations

import os
import re
from datetime import date
from typing import Any, Iterable, Optional

# ---------------------------------------------------------------- 扩展名集合

VIDEO_EXT = {
    ".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts", ".wmv", ".flv", ".mov",
    ".rmvb", ".rm", ".webm", ".iso", ".mpg", ".mpeg", ".mts", ".vob",
}
SUB_EXT = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".sup", ".idx"}
AUDIO_EXT = {
    ".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".opus", ".ape", ".dts", ".ac3",
}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
NFO_EXT = {".nfo"}

# 标准作品级 artwork / NFO 文件名（小写，含扩展名）
ARTWORK_NAMES = {
    "poster.jpg", "poster.jpeg", "poster.png", "poster.webp",
    "fanart.jpg", "fanart.jpeg", "fanart.png", "fanart.webp",
    "backdrop.jpg", "backdrop.jpeg", "backdrop.png", "backdrop.webp",
    "banner.jpg", "banner.png", "logo.png", "logo.jpg", "clearlogo.png", "clearlogo.jpg",
    "thumb.jpg", "thumb.png", "landscape.jpg", "landscape.png",
    "movie.nfo", "tvshow.nfo", "season.nfo", "show.nfo", "poster.nfo",
    "poster", "fanart", "backdrop", "logo", "clearlogo",
}
ARTWORK_STEMS = {
    "poster", "fanart", "backdrop", "banner", "logo", "clearlogo", "thumb", "landscape", "folder",
}
SEASON_ART_RE = re.compile(
    r"^season[\s._-]*\d{1,2}[\s._-]*(poster|banner|thumb|logo)?\.(jpg|jpeg|png|webp)$", re.I
)
EP_STILL_RE = re.compile(r"S\d{2}E\d{2}", re.I)

JUNK_NAME_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:广告|垃圾|广告招租|二维码|qrcode|成人|博彩|赌博|色情|成人内容|fake|spam|"
    r"sample|samples|预览|预告片示例|demo|readme|说明|使用前|破解|补丁|keygen|crack|torrent|种子|"
    r"bt种子|999|\d{3,}[pP]ics|website|官网|推广|代孕|贷款|办证|加v|微信|qq群|telegram)(?:[^a-z0-9]|$)",
    re.I,
)
JUNK_EXT = {
    ".txt", ".url", ".html", ".htm", ".php", ".js", ".exe", ".bat", ".cmd",
    ".msi", ".scr", ".pif", ".dll", ".sys", ".ini", ".cfg", ".conf", ".log",
    ".tmp", ".temp", ".bak", ".old", ".part", ".crdownload", ".torrent", ".magnet",
    ".7z", ".zip", ".rar", ".tar", ".gz", ".bz2", ".xz", ".cab", ".doc", ".docx",
    ".apk", ".db", ".lnk",
}
JUNK_NAMES = {"thumbs.db", "desktop.ini", ".ds_store", "readme.txt", "sample.mkv"}

LANG_MAP = {
    "chs": "zh-CN", "hans": "zh-CN", "sc": "zh-CN", "zhcn": "zh-CN", "zh-cn": "zh-CN",
    "zh": "zh-CN", "chi": "zh-CN",
    "cht": "zh-TW", "hant": "zh-TW", "tc": "zh-TW", "zhtw": "zh-TW", "zh-tw": "zh-TW",
    "zh-hk": "zh-TW", "zh-sg": "zh-CN",
    "jp": "ja", "jpn": "ja", "eng": "en", "en": "en", "kor": "ko", "ko": "ko",
    "fre": "fr", "fra": "fr", "fr": "fr", "ger": "de", "deu": "de", "de": "de",
}
SUPPORTED_LANGS = {"zh-CN", "zh-TW", "en", "ja", "ko", "fr", "de"}
FORBIDDEN_RE = re.compile(r'[\\/:*?"<>|]')

EP_SOURCE = r"S(\d{1,2})[ ._-]?E(\d{1,3})(?:[ ._-]?(?:-|E)(\d{1,3}))?"
EP_RE = re.compile(r"(?:^|[.\s_\-])" + EP_SOURCE + r"(?:[.\s_\-]|$)", re.I)
SEASON_DIR_RE = re.compile(r"^Season\s*(\d{1,2})$", re.I)

# ---------------------------------------------------------------- 基础工具


def ext_of(name: str) -> str:
    return os.path.splitext(str(name or ""))[1].lower()


def base_of(name: str) -> str:
    return re.sub(r"\.[a-z0-9]+$", "", str(name or ""), flags=re.I)


def norm_base(name: str) -> str:
    s = base_of(name).lower()
    s = re.sub(r"[\s._\-]+", "", s)
    return re.sub(r"[\[\](){}]", "", s)


def kind_of(name: str) -> str:
    ext = ext_of(name)
    if ext in VIDEO_EXT:
        return "video"
    if ext in SUB_EXT:
        return "subtitle"
    if ext in AUDIO_EXT:
        return "audio"
    if ext in NFO_EXT:
        return "nfo"
    if ext in IMAGE_EXT:
        return "image"
    return "other"


def is_video(name: str) -> bool:
    return ext_of(name) in VIDEO_EXT


def is_subtitle(name: str) -> bool:
    return ext_of(name) in SUB_EXT


def is_audio(name: str) -> bool:
    return ext_of(name) in AUDIO_EXT


def is_nfo(name: str) -> bool:
    return ext_of(name) in NFO_EXT


def is_image(name: str) -> bool:
    return ext_of(name) in IMAGE_EXT


def is_artwork(name: str) -> bool:
    lower = str(name or "").lower()
    if lower in ARTWORK_NAMES:
        return True
    if SEASON_ART_RE.search(name):
        return True
    if EP_STILL_RE.search(name) and is_image(name):
        return True
    return base_of(lower) in ARTWORK_STEMS and is_image(name)


def is_season_dir(name: str) -> bool:
    return bool(SEASON_DIR_RE.match(str(name or "").strip()))


def is_special_season(name: str) -> bool:
    m = SEASON_DIR_RE.match(str(name or "").strip())
    return bool(m) and int(m.group(1)) == 0


# ---------------------------------------------------------------- 垃圾判定


def junk_reason(name: str) -> Optional[str]:
    """返回垃圾原因；非垃圾返回 None。

    视频/字幕/音频/NFO 永不判垃圾；图片先看 artwork/剧照；其余按名字/扩展名。
    """
    kind = kind_of(name)
    if kind in ("video", "subtitle", "audio", "nfo"):
        return None
    lower = str(name or "").lower()
    if lower in JUNK_NAMES:
        return "系统/说明文件"
    if kind == "image":
        if is_artwork(name):
            return None
        if JUNK_NAME_RE.search(base_of(name)):
            return "图片文件名命中垃圾广告特征"
        return "非作品海报/截图（未识别的海报命名）"
    if JUNK_NAME_RE.search(base_of(name)):
        return "文件名命中垃圾广告/无关内容特征"
    ext = ext_of(name)
    if ext in JUNK_EXT:
        return f"非媒体库文件类型（{ext}）"
    if kind == "other":
        return f"无法识别的非媒体库文件（{ext or '无扩展名'}）"
    return None


def is_junk(name: str) -> bool:
    return junk_reason(name) is not None


def is_protected(name: str) -> bool:
    return not is_junk(name)


# ---------------------------------------------------------------- 语言


def normalize_language(raw: str) -> str:
    key = str(raw or "").lower().replace("_", "-")
    return LANG_MAP.get(key, "")


def subtitle_language(name: str) -> str:
    m = re.search(
        r"\.([a-zA-Z]{2,3}(?:[-_][a-zA-Z]{2,4})?)(?:\.(?:sdh|forced|full|cc))?\.(?:srt|ass|ssa|vtt|sub|sup|idx)$",
        str(name),
        re.I,
    )
    return (normalize_language(m.group(1)) or "unknown") if m else "unknown"


def normalize_subtitle_suffix(suffix: str) -> str:
    s = str(suffix or "")
    m = re.match(r"^\.([a-zA-Z]{2,3}(?:[-_][a-zA-Z]{2,4})?)(.*)$", s)
    if not m:
        return s
    lang = normalize_language(m.group(1))
    if not lang:
        return s
    return "." + lang + m.group(2)


# ---------------------------------------------------------------- 清洗 / 年份 / 标签


def sanitize(value: Any) -> str:
    s = "" if value is None else str(value)
    s = FORBIDDEN_RE.sub("", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def sanitize_dot(value: Any) -> str:
    s = "" if value is None else str(value)
    s = FORBIDDEN_RE.sub("", s)
    s = re.sub(r"\s+", ".", s)
    s = re.sub(r"\.{2,}", ".", s)
    return s.strip(".").strip()


def extract_year(name: str) -> str:
    m = re.search(r"\((19\d{2}|20\d{2})\)|(?:^|[.\s_-])(19\d{2}|20\d{2})(?:[.\s_-]|$)", str(name))
    return (m.group(1) or m.group(2)) if m else ""


def extract_resource_tag(name: str, year: str = "") -> str:
    s = re.sub(r"\.[a-z0-9]+$", "", str(name), flags=re.I)
    if year and year in s:
        idx = s.index(year)
        s = s[idx + len(year):]
    s = re.sub(r"^[.\s_-]+", "", s)
    s = re.sub(r"^[\[(]tmdbid-\d+[\])]", "", s, flags=re.I)
    return s.strip()


# ---------------------------------------------------------------- 季集


def parse_episodes(name: str) -> Optional[dict]:
    m = EP_RE.search(str(name or ""))
    if not m:
        return None
    season = int(m.group(1))
    episodes = [int(m.group(2))]
    if m.group(3):
        last = int(m.group(3))
        episodes.extend(range(episodes[0] + 1, last + 1))
    return {
        "season": season,
        "episodes": episodes,
        "code": ep_code(season, episodes),
        "index": m.start(),
        "length": len(m.group(0)),
        "match": m.group(0),
    }


def ep_code(season: int, episodes: Iterable[int] | int) -> str:
    lst = list(episodes) if isinstance(episodes, (list, tuple)) else [int(episodes)]
    if not lst:
        return ""
    code = "S%02dE%02d" % (season, lst[0])
    if len(lst) == 2:
        code += "-E%02d" % lst[1]
    elif len(lst) > 2:
        code += "-" + "".join("E%02d" % e for e in lst[1:])
    return code


# ---------------------------------------------------------------- 命名


def dir_name(meta: dict, fallback_year: str = "") -> Optional[str]:
    if not meta or meta.get("verified") is False or not meta.get("tmdb_id"):
        return None
    cn = meta.get("localized_title") or ""
    orig = meta.get("original_title") or ""
    year = meta.get("release_year") or fallback_year or ""
    en = orig if (orig and orig != cn) else ""
    core = cn or en
    if not core:
        return None
    name = f"{cn} ({en})" if (en and cn) else core
    if year:
        name += f" ({year})"
    name += f" [tmdbid-{meta['tmdb_id']}]"
    return sanitize(name)


def _video_name_parts(meta: dict, fallback_year: str, code: str) -> list[str]:
    cn = sanitize_dot(meta.get("localized_title") or "")
    orig = sanitize_dot(meta.get("original_title") or "")
    year = meta.get("release_year") or fallback_year or ""
    parts: list[str] = []
    if cn:
        parts.append(cn)
    en = orig if (orig and orig != cn) else ""
    if en:
        parts.append(en)
    if year:
        parts.append(str(year))
    if code:
        parts.append(code)
    return parts


def movie_file_name(meta: dict, resource_tag: str, ext: str, fallback_year: str = "") -> Optional[str]:
    if not meta or meta.get("verified") is False:
        return None
    parts = _video_name_parts(meta, fallback_year, "")
    tag = sanitize_dot(resource_tag or "")
    if tag:
        parts.append(tag)
    if not parts:
        return None
    name = ".".join(parts)
    if ext:
        name += ext if str(ext).startswith(".") else "." + str(ext)
    return name


def episode_file_name(
    meta: dict, season: int, episodes: Iterable[int] | int, resource_tag: str, ext: str, fallback_year: str = ""
) -> Optional[str]:
    if not meta or meta.get("verified") is False:
        return None
    code = ep_code(season, episodes)
    parts = _video_name_parts(meta, fallback_year, code)
    tag = sanitize_dot(resource_tag or "")
    if tag:
        parts.append(tag)
    if not parts:
        return None
    name = ".".join(parts)
    if ext:
        name += ext if str(ext).startswith(".") else "." + str(ext)
    return name


def subtitle_name(video_file_name: str, lang: str, ext: str) -> str:
    base = re.sub(r"\.[a-z0-9]+$", "", str(video_file_name), flags=re.I)
    return f"{base}.{lang or 'unknown'}{ext if str(ext).startswith('.') else ('.' + str(ext))}"


def is_v22_file_name(name: str, media_type: str = "") -> bool:
    base = re.sub(r"\.[a-z0-9]+$", "", str(name or ""), flags=re.I)
    if not re.search(r"\.(19\d{2}|20\d{2})(\.|$)", base):
        return False
    if media_type == "tv":
        return bool(parse_episodes(base))
    return True


# ---------------------------------------------------------------- 隔离区

QUARANTINE_ROOT = "_junk"


def _quarantine_clean(v: Any) -> str:
    s = FORBIDDEN_RE.sub("_", "" if v is None else str(v))
    return "" if re.fullmatch(r"\.+", s) else s


def quarantine_root(flow: str, scope: str = "") -> str:
    parts = [QUARANTINE_ROOT, _quarantine_clean(flow) or "Other", _quarantine_clean(scope)]
    return "/".join(p for p in parts if p)


def quarantine_path(flow: str, scope: str, rel_path: str) -> str:
    rel = str(rel_path or "").replace("\\", "/").lstrip("/")
    return quarantine_root(flow, scope) + "/" + rel


# ---------------------------------------------------------------- 对外数据


def mfetch_spec() -> dict:
    return {
        "version": 1,
        "video_ext": sorted(VIDEO_EXT),
        "subtitle_ext": sorted(SUB_EXT),
        "audio_ext": sorted(AUDIO_EXT),
        "image_ext": sorted(IMAGE_EXT),
        "nfo_ext": sorted(NFO_EXT),
        "artwork_names": sorted(ARTWORK_NAMES),
        "artwork_stems": sorted(ARTWORK_STEMS),
        "season_art_re": SEASON_ART_RE.pattern,
        "ep_still_re": EP_STILL_RE.pattern,
        "junk_ext": sorted(JUNK_EXT),
        "junk_names": sorted(JUNK_NAMES),
        "junk_name_re": JUNK_NAME_RE.pattern,
        "lang_map": dict(LANG_MAP),
        "supported_langs": sorted(SUPPORTED_LANGS),
        "forbidden": '\\\\/:*?"<>|',
        "ep_source": EP_SOURCE,
        "season_dir_re": SEASON_DIR_RE.pattern,
        "quarantine_root": QUARANTINE_ROOT,
    }


__all__ = [
    "VIDEO_EXT", "SUB_EXT", "AUDIO_EXT", "IMAGE_EXT", "NFO_EXT",
    "ARTWORK_NAMES", "ARTWORK_STEMS", "SEASON_ART_RE", "EP_STILL_RE",
    "JUNK_NAME_RE", "JUNK_EXT", "JUNK_NAMES", "LANG_MAP", "SUPPORTED_LANGS",
    "FORBIDDEN_RE", "EP_RE", "EP_SOURCE", "SEASON_DIR_RE", "QUARANTINE_ROOT",
    "ext_of", "base_of", "norm_base", "kind_of", "is_artwork", "is_video",
    "is_subtitle", "is_audio", "is_nfo", "is_image", "is_season_dir",
    "is_special_season", "junk_reason", "is_junk", "is_protected",
    "normalize_language", "subtitle_language", "normalize_subtitle_suffix",
    "sanitize", "sanitize_dot", "extract_year", "extract_resource_tag",
    "parse_episodes", "ep_code", "dir_name", "movie_file_name",
    "episode_file_name", "subtitle_name", "is_v22_file_name",
    "quarantine_root", "quarantine_path", "mfetch_spec",
]
