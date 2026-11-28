"""TMDB 客户端（skill 版，纯标准库）。

职责：搜索、详情、翻译回退、季集核验。只读，不抓图片（P0-4）。

凭证顺序：环境变量（TMDB_API_KEY / TMDB_API_READ_ACCESS_TOKEN）
        > ~/.media-console/secrets.json（tmdb.key / tmdb.mode）
        > 旧 config.tmdb（兼容 WebUI 迁移）。
中文名：zh-CN > zh-SG > zh-HK > zh-TW，结果必须含 CJK；否则保留原名。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

API_HOST = "api.tmdb.org"
REQUEST_INTERVAL = 0.3


class TmdbError(RuntimeError):
    pass


def _secrets_path() -> Optional[Path]:
    explicit = os.environ.get("MEDIA_CONSOLE_SECRETS")
    if explicit:
        return Path(explicit)
    home = os.environ.get("MEDIA_CONSOLE_HOME")
    if home:
        return Path(home) / "secrets.json"
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "media-console" / "secrets.json"
    return None


def _load_secret_tmdb() -> dict:
    p = _secrets_path()
    if not p or not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    tm = data.get("tmdb") or {}
    if isinstance(tm, dict) and tm.get("key"):
        return {"key": tm["key"], "mode": "bearer" if tm.get("mode") == "bearer" else "v3"}
    return {}


def resolve_credential() -> dict:
    token = os.environ.get("TMDB_API_READ_ACCESS_TOKEN")
    key = os.environ.get("TMDB_API_KEY")
    if token:
        return {"key": token, "mode": "bearer", "source": "env"}
    if key:
        return {"key": key, "mode": "v3", "source": "env"}
    sec = _load_secret_tmdb()
    if sec:
        sec["source"] = "secrets"
        return sec
    return {"key": "", "mode": "v3", "source": "none"}


_last_call = 0.0


def _request(path: str, params: dict, cred: dict) -> dict:
    global _last_call
    wait = REQUEST_INTERVAL - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    q = {"language": "zh-CN", **params}
    url = f"https://{API_HOST}/3{path}?{urllib.parse.urlencode(q)}"
    req = urllib.request.Request(url)
    if cred["mode"] == "bearer":
        req.add_header("Authorization", f"Bearer {cred['key']}")
    else:
        sep = "&" if "?" in url else "?"
        url = url + sep + urllib.parse.urlencode({"api_key": cred["key"]})
        req = urllib.request.Request(url)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "media-library-skill/0.1")
    _last_call = time.time()
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:  # 网络/鉴权/限流统一抛出，由调用方降级
        raise TmdbError(str(e)) from e


_cache: dict[str, dict] = {}


def _cached(path: str, params: dict, cred: dict) -> dict:
    key = path + "?" + urllib.parse.urlencode(sorted(params.items()))
    if key in _cache:
        return _cache[key]
    data = _request(path, params, cred)
    _cache[key] = data
    return data


CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def has_cjk(s: str) -> bool:
    return bool(CJK_RE.search(str(s or "")))


def pick_chinese_title(detail: dict, translations: dict) -> dict:
    """从详情 + translations 里挑中文标题；返回 {title, language}。"""
    detail = detail or {}
    base_title = detail.get("title") or detail.get("name") or ""
    base_orig = detail.get("original_title") or detail.get("original_name") or ""
    # 先看详情本身是否已是中文
    if has_cjk(base_title) and base_title != base_orig:
        return {"title": base_title, "language": "zh"}
    priority = {"zh": 1, "zh-CN": 2, "zh-SG": 3, "zh-HK": 4, "zh-TW": 5}
    best: Optional[tuple[int, str, str]] = None
    for row in ((translations or {}).get("translations") or []):
        lang = str(row.get("iso_639_1") or "")
        region = str(row.get("iso_3166_1") or "")
        lang_key = lang if not region else f"{lang}-{region}"
        data = row.get("data") or {}
        title = data.get("title") or data.get("name") or ""
        if lang != "zh" or not title or not has_cjk(title):
            continue
        score = priority.get(lang_key) or (1 if lang == "zh" else 99)
        cand = (score, lang_key, title)
        if best is None or cand[0] < best[0]:
            best = cand
    if best:
        return {"title": best[2], "language": best[1]}
    return {"title": base_title, "language": ""}


def localize(media_type: str, detail: dict, cred: dict) -> dict:
    """给详情补上 localized_title / localized_language。"""
    translations = {}
    if detail.get("id"):
        try:
            translations = _cached(f"/{media_type}/{detail['id']}/translations", {}, cred)
        except TmdbError:
            translations = {}
    picked = pick_chinese_title(detail, translations)
    out = dict(detail)
    out["localized_title"] = picked["title"]
    out["localized_language"] = picked["language"]
    return out


def _norm_title(s: str) -> str:
    return re.sub(r"[^a-z0-9\u3400-\u9fff]+", "", str(s or "").lower())


def search(media_type: str, title: str, year: str = "", cred: Optional[dict] = None) -> list[dict]:
    cred = cred or resolve_credential()
    params = {"query": title}
    if year:
        params["year" if media_type == "movie" else "first_air_date_year"] = str(year)
    data = _cached(f"/search/{media_type}", params, cred)
    return data.get("results") or []


def details(media_type: str, tmdb_id: Any, cred: Optional[dict] = None) -> dict:
    cred = cred or resolve_credential()
    return _cached(f"/{media_type}/{tmdb_id}", {}, cred)


def season_details(tv_id: Any, season_number: int, cred: Optional[dict] = None) -> dict:
    cred = cred or resolve_credential()
    return _cached(f"/tv/{tv_id}/season/{int(season_number)}", {}, cred)


def verify(media_type: str, title: str, original: str = "", year: str = "", cred: Optional[dict] = None) -> dict:
    """按「片名 → 详情 → 翻译 → 歧义」核验，返回与 WebUI 兼容的 meta。"""
    cred = cred or resolve_credential()
    if not cred.get("key"):
        return {"verified": False, "status": "unavailable", "reason": "TMDB 未配置凭证"}
    queries = [q for q in [title, original] if q]
    seen: set[Any] = set()
    candidates: list[dict] = []
    for q in queries:
        try:
            for row in search(media_type, q, year, cred):
                if row.get("id") not in seen:
                    seen.add(row.get("id"))
                    candidates.append(row)
        except TmdbError as e:
            return {"verified": False, "status": "unavailable", "reason": f"TMDB 请求失败：{e}"}
        if candidates:
            break
    if not candidates:
        return {"verified": False, "status": "not_found", "reason": "TMDB 未找到候选"}

    def year_of(row: dict) -> str:
        d = row.get("release_date") or row.get("first_air_date") or ""
        return d[:4]

    best = candidates[0]
    if year:
        exact = [c for c in candidates if year_of(c) == str(year)]
        if exact:
            best = exact[0]
    try:
        detail = localize(media_type, details(media_type, best["id"], cred), cred)
    except TmdbError as e:
        return {"verified": False, "status": "unavailable", "reason": f"TMDB 详情失败：{e}"}

    out = {
        "verified": True,
        "status": "verified",
        "tmdb_id": detail.get("id"),
        "tmdb_url": f"https://www.themoviedb.org/{media_type}/{detail.get('id')}",
        "localized_title": detail.get("localized_title") or detail.get("title") or detail.get("name") or "",
        "localized_language": detail.get("localized_language") or "",
        "original_title": detail.get("original_title") or detail.get("original_name") or "",
        "release_year": (detail.get("release_date") or detail.get("first_air_date") or "")[:4],
        "match_notes": "",
    }
    # 同名同年歧义：前两个候选归一化标题相同，年份相同或都空
    if len(candidates) >= 2:
        a, b = candidates[0], candidates[1]
        na = _norm_title(a.get("name") or a.get("title") or "")
        nb = _norm_title(b.get("name") or b.get("title") or "")
        ya, yb = year_of(a), year_of(b)
        if na and na == nb and (ya == yb or not ya or not yb):
            out["ambiguous"] = True
            out["ambiguous_candidates"] = [
                {"tmdb_id": c.get("id"), "title": c.get("name") or c.get("title") or "",
                 "year": year_of(c)} for c in candidates[:2]
            ]
            out["match_notes"] = "存在同名同年的多个候选，按规范列入待确认"
    return out


def verify_episode(tv_id: Any, season: int, episode: int, cred: Optional[dict] = None) -> dict:
    """季集核验：这一集在 TMDB 该季里是否存在。"""
    cred = cred or resolve_credential()
    try:
        data = season_details(tv_id, season, cred)
    except TmdbError as e:
        return {"ok": False, "reason": f"季信息获取失败：{e}"}
    eps = data.get("episodes") or []
    hit = next((e for e in eps if int(e.get("episode_number") or -1) == int(episode)), None)
    if not hit:
        return {"ok": False, "reason": f"TMDB 第 {season} 季没有第 {episode} 集"}
    return {
        "ok": True,
        "name": hit.get("name") or "",
        "air_date": hit.get("air_date") or "",
    }


def image_url(path: Optional[str], size: str = "w780") -> str:
    return f"https://image.tmdb.org/t/p/{size}{path}" if path else ""


def info(cred: Optional[dict] = None) -> dict:
    cred = cred or resolve_credential()
    return {"configured": bool(cred.get("key")), "mode": cred.get("mode"), "source": cred.get("source"), "host": API_HOST}


__all__ = [
    "TmdbError", "resolve_credential", "has_cjk", "pick_chinese_title", "localize",
    "search", "details", "season_details", "verify", "verify_episode", "image_url", "info",
]
