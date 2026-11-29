#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mfetch - 媒体下载流水线（变更驱动的扫描 / 刮削）

用法:
  python mfetch.py tasks                          列出 STRM 任务（id / 账号 / 根 fid / 模式）
  python mfetch.py ls tv@qk [子路径] [--force]     按 fid 逐级列目录
  python mfetch.py delta tv@qk [--under 子路径]    只看变更集，不执行任何写操作
  python mfetch.py sync tv@qk [--under 子路径]     变更 → 扫描 → 刮削 → 刷 Jellyfin
  python mfetch.py add --title "鱿鱼游戏" --type tv     按片名补剧：反查 TMDB → 查缺口 → 搜源
  python mfetch.py add 93405 --season 1 [--magnet URL]   已知 TMDB ID 时跳过反查
  python mfetch.py add --title "片名" --type movie       电影：查在不在库 → 搜源
  python mfetch.py add --title "片名" --share URL --to "目录"  走夸克 skill 转存到指定目录

  作品类型 --type（对应规范第三章的媒体根目录）:
    movie=电影  tv=剧集  anime=动漫  variety=综艺节目
    documentary=纪录片  concert=演唱会  kids=儿童影音
  片名 --title 是唯一必填项；TMDB ID / 季 / 期望季集 / 落盘参数全部可选。
  python mfetch.py verify 93405                    核对 Jellyfin 每季集数
  python mfetch.py doctor                         四端连通性体检

核心原则:
  * 先算 Δ 再动手。Δ 为空时**一次扫描、一次刮削、一次刷库都不发**。
  * 扫描只用 task 级接口 + `?mode=` 查询参数；刮削是**剧集级**，不是分集级。
  * 绝不调用 `/api/admin/strm/generate-current-directory`：
    它是「对齐式剪枝」，会删掉目标目录下所有它认为不该存在的 strm。
    实测：对剧集根目录调用一次，直接删掉了 15 个 strm（含 S01 全季 + S03 全季）。

环境变量:
  LITEPAN_URL    LitePan 地址。未设置时读 services.json，仍无则报错退出
                 （2026-11-29 起不再内置任何内网地址，避免随仓库泄露拓扑）
  LITEPAN_USER   默认 admin
  LITEPAN_PASS   未设置环境变量时读 secrets.json（%APPDATA%\\media-console\\secrets.json）
  JELLYFIN_URL   Jellyfin 地址；取值顺序同上，未配置即报错
  JELLYFIN_TOKEN 未设置环境变量时读 secrets.json
  PANSOU_URL     pansou 地址；取值顺序同上，未配置即报错
  TMDB_API_KEY / TMDB_API_READ_ACCESS_TOKEN 环境变量优先，其次 secrets.json
"""
import http.cookiejar
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

# ---------------------------------------------------------------- 配置

def _secrets_path():
    """密钥文件位置：MEDIA_CONSOLE_SECRETS 优先，否则 %APPDATA%\\media-console\\secrets.json。"""
    p = os.environ.get("MEDIA_CONSOLE_SECRETS", "").strip()
    if p:
        return p
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    return os.path.join(base, "media-console", "secrets.json")


def _secret_cfg(section, field):
    """读 secrets.json（由 WebUI 的 lib/secrets.js 写入）。读不到就返回空串。"""
    try:
        with open(_secrets_path(), encoding="utf-8") as f:
            return str(((json.load(f) or {}).get(section) or {}).get(field) or "").strip()
    except Exception:
        return ""


def _file_cfg(section, field):
    """读 services.json（由 WebUI 设置页在保存时生成）。读不到就返回空串。"""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "services.json"),
                  encoding="utf-8") as f:
            return str(((json.load(f) or {}).get(section) or {}).get(field) or "").strip()
    except Exception:
        return ""


def _svc(section, field, env_name, default=""):
    """取值优先级：环境变量 > services.json > 内置默认（默认为空）。

    这样「设置页改了」与「命令行跑」用的是同一套地址，不会出现网页里测试通过、
    命令行却连旧地址的情况。地址类配置默认一律留空，缺了由 _need() 报可操作错误。
    """
    return os.environ.get(env_name, "").strip() or _file_cfg(section, field) or default


def _need(url, section, env_name):
    """地址没配就明确报错，别拿空串去拼 URL 撞 404 / 连到本机。"""
    if url:
        return url
    die("%s 地址未配置：请设置环境变量 %s，或在设置页（services.json 的 %s.url）填写；"
        "2026-11-29 起不再内置内网默认地址" % (section, env_name, section.lower()))


LP = _svc("litepan", "url", "LITEPAN_URL").rstrip("/")
LP_USER = _svc("litepan", "user", "LITEPAN_USER", "admin")
LP_PASS = os.environ.get("LITEPAN_PASS", "").strip() or _secret_cfg("litepan", "password") or _file_cfg("litepan", "password")

JF = _svc("jellyfin", "url", "JELLYFIN_URL").rstrip("/")
JF_TOKEN = os.environ.get("JELLYFIN_TOKEN", "").strip() or _secret_cfg("jellyfin", "token") or _file_cfg("jellyfin", "token")

PS = _svc("pansou", "url", "PANSOU_URL").rstrip("/")

# TMDB 两种凭证：v3 API Key（拼在 query）或 Bearer Token（放 Authorization 头）
_tmdb_secret_key = _secret_cfg("tmdb", "key")
_tmdb_secret_mode = _secret_cfg("tmdb", "mode")
TMDB_KEY = (os.environ.get("TMDB_API_KEY", "").strip()
            or ("" if _tmdb_secret_mode == "bearer" else _tmdb_secret_key)
            or _file_cfg("tmdb", "key"))
TMDB_BEARER = (os.environ.get("TMDB_API_READ_ACCESS_TOKEN", "").strip()
               or (_tmdb_secret_key if _tmdb_secret_mode == "bearer" else "")
               or _file_cfg("tmdb", "token"))
# api.themoviedb.org 在境内常被 DNS 污染（解析到 Facebook 的 IPv6 段），
# api.tmdb.org 实测可达且返回等价数据，故优先用它；TMDB_HOST 可覆盖。
TMDB_HOSTS = [h for h in (os.environ.get("TMDB_HOST", "").strip(),
                          "api.tmdb.org", "api.themoviedb.org") if h]


# 作品类型 → 《家庭影音媒体库整理标准作业规范 V2.2》第三章的媒体根目录 + TMDB 检索口径 + strm 任务组。
# 规范里「剧集/动漫/综艺/系列纪录片」走 /search/tv，电影走 /search/movie。
# 音乐与音乐视频（Music / Music Videos）是音频载体，补片流程不适用，故不在此表。
# 任务标签默认 115；换数据源用 MEDIA_TASK_TAG 覆盖（如 baidu / qk / nas），不必改代码。
TASK_TAG = os.environ.get("MEDIA_TASK_TAG", "").strip() or "115"
WORK_TYPES = {
    "movie":       {"label": "电影",   "root": "Movies",        "tmdb": "movie", "task": "movie@" + TASK_TAG},
    "tv":          {"label": "剧集",   "root": "TV Shows",      "tmdb": "tv",    "task": "tv@" + TASK_TAG},
    "anime":       {"label": "动漫",   "root": "Anime",         "tmdb": "tv",    "task": "anime@" + TASK_TAG},
    "variety":     {"label": "综艺节目", "root": "Variety Shows", "tmdb": "tv",  "task": "tv@" + TASK_TAG},
    "documentary": {"label": "纪录片", "root": "Documentary",   "tmdb": "tv",    "task": "documentary@" + TASK_TAG},
    "concert":     {"label": "演唱会", "root": "Concerts",      "tmdb": "movie", "task": "concerts@" + TASK_TAG},
    "kids":        {"label": "儿童影音", "root": "Kids",        "tmdb": "tv",    "task": "tv@" + TASK_TAG},
}
DEFAULT_TYPE = "tv"
# 该 tag 上没有对应任务时的兜底任务（例如 Variety Shows），至少别落错类型
TASK_FALLBACK = "tv@" + TASK_TAG

def state_dir() -> str:
    """状态目录：MEDIA_STATE_DIR 环境变量优先，默认脚本同目录 state/。

    这样在只读/沙箱环境下可以把快照写到工作区，避免 save_state 抛 PermissionError
    中断 sync 流程。
    """
    override = os.environ.get("MEDIA_STATE_DIR", "").strip()
    return override or os.path.join(os.path.dirname(os.path.abspath(__file__)), "state")


STATE_DIR = state_dir()

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# 平台权重：能直接落到自己盘里的优先，避免夸克/百度把 115、磁力挤掉
KIND_BONUS = {"115": 25, "magnet": 12, "quark": 6, "xunlei": 2, "uc": 0,
              "mobile": 0, "baidu": 0, "aliyun": 0, "other": 0}
CAND_PER_KIND = 6
CAND_MAX = 30

# pansou 搜源范围：WebUI 设置页写入 source-filter.json；CLI 也可用 --kinds / --include-others 覆盖。
SOURCE_KINDS = ("magnet", "115", "quark")
SOURCE_FILTER = {"kinds": list(SOURCE_KINDS), "includeOthers": False}
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "source-filter.json"),
              encoding="utf-8") as _sf:
        _sfd = json.load(_sf)
    if isinstance(_sfd, dict):
        _k = [k for k in _sfd.get("kinds", []) if k in SOURCE_KINDS]
        if _k:
            SOURCE_FILTER["kinds"] = _k
        SOURCE_FILTER["includeOthers"] = bool(_sfd.get("includeOthers"))
except Exception:
    pass

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".mov", ".ts", ".m2ts", ".wmv", ".flv", ".rmvb", ".webm", ".m4v", ".iso"}

# 统一规则：WebUI 启动时把 lib/rules.js 导出为 rules.json，Python 侧只读同一份数据。
# 文件缺失时退回内置集合，不让 mfetch 单独运行直接崩。
RULES = {}
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "rules.json"),
              encoding="utf-8") as _rf:
        RULES = json.load(_rf)
except Exception:
    RULES = {}


def _ext_set(key, default):
    vals = RULES.get(key)
    if isinstance(vals, list) and vals:
        return {str(v).lower() for v in vals}
    return {str(v).lower() for v in (default or [])}


VIDEO_EXT = _ext_set("video_ext", VIDEO_EXT)
SUB_EXT = _ext_set("subtitle_ext", {".srt", ".ass", ".ssa", ".vtt", ".sub", ".sup", ".idx"})
AUDIO_EXT = _ext_set("audio_ext", {".mp3", ".flac", ".wav", ".aac", ".m4a", ".ogg", ".opus", ".ape", ".dts", ".ac3"})
NFO_EXT = _ext_set("nfo_ext", {".nfo"})
IMAGE_EXT = _ext_set("image_ext", {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"})
ARTWORK_NAMES = {str(x).lower() for x in (RULES.get("artwork_names") or [])}
ARTWORK_STEMS = {str(x).lower() for x in (RULES.get("artwork_stems") or [])}
if not ARTWORK_NAMES:
    # rules.json 还没生成时（例如单独跑 mfetch）的兜底，避免把标准海报当垃圾
    ARTWORK_NAMES = {"poster.jpg", "poster.jpeg", "poster.png", "poster.webp",
                     "fanart.jpg", "fanart.jpeg", "fanart.png", "fanart.webp",
                     "backdrop.jpg", "backdrop.jpeg", "backdrop.png", "backdrop.webp",
                     "banner.jpg", "banner.png", "logo.png", "logo.jpg",
                     "clearlogo.png", "clearlogo.jpg", "thumb.jpg", "thumb.png",
                     "landscape.jpg", "landscape.png", "movie.nfo", "tvshow.nfo",
                     "season.nfo", "show.nfo", "poster.nfo"}
    ARTWORK_STEMS = {"poster", "fanart", "backdrop", "banner", "logo", "clearlogo",
                     "thumb", "landscape", "folder"}
JUNK_NAMES = {str(x).lower() for x in (RULES.get("junk_names") or [])}
try:
    JUNK_NAME_RE = re.compile(RULES.get("junk_name_re") or r"$^", re.I)
except re.error:
    JUNK_NAME_RE = re.compile(r"$^")
try:
    SEASON_ART_RE = re.compile(RULES.get("season_art_re") or r"^season[\s._-]*\d{1,2}[\s._-]*(poster|banner|thumb|logo)?\.(jpg|jpeg|png|webp)$", re.I)
except re.error:
    SEASON_ART_RE = re.compile(r"$^")
try:
    EP_STILL_RE = re.compile(RULES.get("ep_still_re") or r"S\d{2}E\d{2}", re.I)
except re.error:
    EP_STILL_RE = re.compile(r"$^")


def is_artwork(name):
    low = os.path.basename(name or "").lower()
    if low in ARTWORK_NAMES:
        return True
    if SEASON_ART_RE.search(low):
        return True
    ext = os.path.splitext(low)[1]
    if ext in IMAGE_EXT and EP_STILL_RE.search(low):
        return True  # 剧集剧照/缩略图（文件名含 SxxEyy）
    stem = os.path.splitext(low)[0]
    return stem in ARTWORK_STEMS and ext in IMAGE_EXT

SCAN_MODES = {
    "auto": "自动（跟随任务配置）",
    "incremental_missing": "补缺",
    "incremental_update": "更新",
    "full_sync": "全量",
}


# ---------------------------------------------------------------- 输出

# --json 时输出 NDJSON 事件流（一行一个 JSON 对象），供 WebUI / 其他程序解析。
# 不加 --json 时行为与原来完全一致，CLI 直接用人读的排版。
JSON_MODE = False


def emit(ev, **kw):
    """在 JSON 模式下输出一个结构化事件；文本模式下静默。"""
    if JSON_MODE:
        payload = {"ev": ev}
        payload.update(kw)
        print(json.dumps(payload, ensure_ascii=False), flush=True)


def hr(ch="─", n=72):
    if not JSON_MODE:
        print(ch * n)


def head(t):
    if JSON_MODE:
        emit("head", title=t)
        return
    print()
    hr("═")
    print("  " + t)
    hr("═")


def ok(t):
    if JSON_MODE:
        emit("ok", text=t)
        return
    print("  [OK]   " + t)


def warn(t):
    if JSON_MODE:
        emit("warn", text=t)
        return
    print("  [警告] " + t)


def err(t):
    if JSON_MODE:
        emit("err", text=t)
        return
    print("  [错误] " + t)


def info(t):
    if JSON_MODE:
        emit("info", text=t)
        return
    print("  " + t)


def die(t, code=1):
    if JSON_MODE:
        emit("fatal", text=t, code=code)
    else:
        err(t)
    sys.exit(code)


def phase(key, label, state="start", **data):
    """流水线阶段事件，供 WebUI 高亮当前阶段。"""
    emit("phase", key=key, label=label, state=state, data=data)


def _w(s):
    """终端显示宽度（CJK 算 2）"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in (s or ""))


def pad(s, w):
    s = s or ""
    return s + " " * max(0, w - _w(s))


# ---------------------------------------------------------------- HTTP

class LitePan:
    """LitePan 客户端。会话 cookie + 表单登录（JSON 登录会被拒）。"""

    def __init__(self):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.logged_in = False

    def login(self):
        base = _need(LP, "LitePan", "LITEPAN_URL")
        body = urllib.parse.urlencode({"username": LP_USER, "password": LP_PASS}).encode()
        req = urllib.request.Request(
            base + "/api/auth/login", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            with self.op.open(req, timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            die("登录请求失败 HTTP %s" % e.code)
        except Exception as e:
            die("连不上 LitePan（%s）：%s" % (base, e))
        if not d.get("success"):
            die("登录失败：%s" % d.get("message"))
        self.logged_in = True

    def _req(self, method, path, query=None, body=None):
        url = _need(LP, "LitePan", "LITEPAN_URL") + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.op.open(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                return json.loads(raw)
            except Exception:
                return {"success": False, "message": "HTTP %s %s" % (e.code, raw[:200])}

    def get(self, path, **q):
        return self._req("GET", path, query=q or None)

    def post(self, path, body=None, **q):
        return self._req("POST", path, query=q or None, body=body if body is not None else {})

    # ---- 业务封装

    def tasks(self):
        d = self.get("/api/admin/strm/tasks")
        if not d.get("success"):
            die("取任务列表失败：%s" % d.get("message"))
        return d["data"]

    def task(self, key):
        """按 id 或名字取任务。"""
        ts = self.tasks()
        for t in ts:
            if str(t["id"]) == str(key) or t["name"] == key:
                return t
        names = "、".join("%s(%s)" % (t["name"], t["id"]) for t in ts)
        die("没有名为 %r 的任务。现有：%s" % (key, names))

    def list_dir(self, account_id, parent_id="", force=False):
        q = {"account_id": account_id}
        if parent_id:
            q["parent_id"] = parent_id
        if force:
            q["force_refresh"] = "true"
        d = self.get("/api/files/list", **q)
        if not d.get("success"):
            die("列目录失败（parent_id=%s）：%s" % (parent_id or "(根)", d.get("message")))
        return d["data"].get("items", [])

    def resolve(self, account_id, start_fid, subpath, quiet=False):
        """从某个 fid 出发，按名字逐级下钻。返回 (fid, display_path)。"""
        cur = start_fid
        segs = [s for s in (subpath or "").split("/") if s]
        walked = []
        for seg in segs:
            items = self.list_dir(account_id, cur)
            hit = [i for i in items if i["name"] == seg]
            if not hit:
                low = seg.lower()
                hit = [i for i in items if i["name"].lower() == low]
            if not hit:
                near = [i["name"] for i in items if seg[:4] and seg[:4] in i["name"]][:6]
                msg = "目录 %r 下找不到 %r" % ("/".join(walked) or "(任务根)", seg)
                if near:
                    msg += "；相近的：%s" % "、".join(near)
                die(msg + "\n  用 `python mfetch.py ls %s` 看实际结构" % (subpath.split("/")[0] if subpath else ""))
            cur = hit[0]["id"]
            walked.append(hit[0]["name"])
        return cur, "/".join(walked)

    def walk(self, account_id, root_fid, root_label="", force_leaf=True, max_dirs=4000):
        """递归遍历一个子树，返回 {相对路径: {size, mtime, is_dir}}（只收文件）。"""
        out = {}
        stack = [(root_fid, "")]
        dirs_seen = 0
        while stack:
            fid, rel = stack.pop()
            dirs_seen += 1
            if dirs_seen > max_dirs:
                warn("目录数超过 %d，停止遍历（可用 --under 缩小范围）" % max_dirs)
                break
            items = self.list_dir(account_id, fid, force=(force_leaf and not stack))
            for it in items:
                p = (rel + "/" + it["name"]) if rel else it["name"]
                if it.get("is_dir"):
                    stack.append((it["id"], p))
                else:
                    out[p] = {"size": it.get("size", 0), "mtime": it.get("mod_time", "")}
        if root_label:
            out = {(root_label + "/" + k if root_label else k): v for k, v in out.items()}
        return out

    def scan(self, task_id, mode="auto"):
        d = self.post("/api/admin/strm/tasks/%d/run" % task_id, {}, mode=mode)
        if not d.get("success"):
            die("触发扫描失败：%s" % d.get("message"))

    def wait_scan(self, task_id, timeout=900):
        """等扫描结束，返回该任务最新的状态字典。"""
        t0 = time.time()
        started = False
        while time.time() - t0 < timeout:
            t = [x for x in self.tasks() if x["id"] == task_id][0]
            if t.get("is_scanning"):
                started = True
            elif started:
                return t
            elif time.time() - t0 > 8:
                return t
            time.sleep(2)
        warn("扫描等待超时（%ds），按当前状态继续" % timeout)
        return [x for x in self.tasks() if x["id"] == task_id][0]

    def scrape(self, task_id, write_mode="missing_only"):
        d = self.post("/api/admin/strm-scrape/run",
                      {"strm_task_id": task_id, "write_mode": write_mode})
        if not d.get("success"):
            die("触发刮削失败：%s" % d.get("message"))
        return d.get("data") or {}

    def wait_scrape(self, timeout=900):
        t0 = time.time()
        time.sleep(2)
        last = {}
        while time.time() - t0 < timeout:
            d = self.get("/api/admin/strm-scrape/progress")
            p = d.get("data") or {}
            last = p
            if not p.get("running"):
                return p
            time.sleep(3)
        warn("刮削等待超时（%ds）" % timeout)
        return last


class Jellyfin:
    def __init__(self):
        self.h = {"Authorization": 'MediaBrowser Token="%s"' % JF_TOKEN,
                  "Accept": "application/json"}

    def call(self, path, **q):
        url = _need(JF, "Jellyfin", "JELLYFIN_URL") + path + ("?" + urllib.parse.urlencode(q) if q else "")
        req = urllib.request.Request(url, headers=self.h)
        with urllib.request.urlopen(req, timeout=90) as r:
            raw = r.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw else {}

    def post(self, path):
        req = urllib.request.Request(_need(JF, "Jellyfin", "JELLYFIN_URL") + path,
                                     data=b"", headers=self.h, method="POST")
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status

    def all_series(self):
        d = self.call("/Items", Recursive="true", IncludeItemTypes="Series",
                      Fields="ProviderIds,ProductionYear,Path", Limit=5000)
        return d.get("Items", [])

    def all_episodes(self):
        d = self.call("/Items", Recursive="true", IncludeItemTypes="Episode",
                      Fields="SeriesId,ParentIndexNumber,IndexNumber,Path", Limit=50000)
        return d.get("Items", [])

    def find(self, tmdb):
        return [s for s in self.all_series()
                if (s.get("ProviderIds") or {}).get("Tmdb") == str(tmdb)]

    def find_movie(self, tmdb):
        """电影没有季集，只能查「这条 tmdb 记录在不在库里」。"""
        d = self.call("/Items", Recursive="true", IncludeItemTypes="Movie",
                      Fields="ProviderIds,ProductionYear,Path", Limit=5000)
        return [m for m in d.get("Items", [])
                if (m.get("ProviderIds") or {}).get("Tmdb") == str(tmdb)]

    def season_counts(self, series_id, episodes=None):
        eps = episodes if episodes is not None else self.all_episodes()
        m = {}
        for e in eps:
            if e.get("SeriesId") != series_id:
                continue
            s = e.get("ParentIndexNumber")
            m[s if s is not None else -1] = m.get(s if s is not None else -1, 0) + 1
        return dict(sorted(m.items()))

    def refresh_item(self, item_id):
        """条目级刷新；失败返回 False，由调用方兜底整库刷新。"""
        try:
            self.post("/Items/%s/Refresh?metadataRefreshMode=Default&imageRefreshMode=Default"
                      "&replaceAllMetadata=false" % item_id)
            return True
        except Exception:
            return False

    def refresh_library(self):
        return self.post("/Library/Refresh")


# ---------------------------------------------------------------- 状态

def state_path(task_id):
    return os.path.join(state_dir(), "inventory-%d.json" % task_id)


def load_state(task_id):
    p = state_path(task_id)
    if not os.path.exists(p):
        return {"task_id": task_id, "scanned_at": None, "items": {}}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        warn("状态文件损坏，按空快照处理：%s" % p)
        return {"task_id": task_id, "scanned_at": None, "items": {}}


def save_state(task_id, items, under=""):
    sdir = state_dir()
    p = state_path(task_id)
    s = load_state(task_id)
    merged = s.get("items") or {}
    if under:
        merged = {k: v for k, v in merged.items() if not k.startswith(under.rstrip("/") + "/")}
    merged.update(items)
    s.update({"task_id": task_id, "scanned_at": datetime.now().isoformat(timespec="seconds"),
              "items": merged})
    try:
        if not os.path.isdir(sdir):
            os.makedirs(sdir, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=1)
    except OSError as e:
        # 只读/沙箱目录下写快照失败不应中断扫描→刮削→刷库主流程
        warn("状态快照写入失败（已跳过，不影响本次同步）：%s（%s）" % (p, e))
        return None
    return p


def compute_delta(prev, now):
    added = [p for p in now if p not in prev]
    deleted = [p for p in prev if p not in now]
    modified = [p for p in now if p in prev and now[p] != prev[p]]
    return {"added": sorted(added), "modified": sorted(modified), "deleted": sorted(deleted)}


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXT


# ---------------------------------------------------------------- 命令：探索

def cmd_tasks(args):
    lp = LitePan(); lp.login()
    ts = lp.tasks()
    if JSON_MODE:
        items = [{
            "id": t["id"], "name": t["name"], "account_id": t["account_id"],
            "parent_id": t.get("parent_id") or "", "scan_mode": t.get("scan_mode", ""),
            "path": t.get("path") or "",
            "generated": t.get("generated_count", 0), "updated": t.get("updated_count", 0),
            "removed": t.get("removed_count", 0),
            "last_scan": t.get("last_scan") or "", "last_scan_status": t.get("last_scan_status") or "",
            "is_scanning": bool(t.get("is_scanning"))
        } for t in ts]
        emit("tasks", items=items)
        return 0
    head("STRM 任务（%d 个）" % len(ts))
    print("  " + pad("ID", 4) + pad("名称", 17) + pad("账号", 5) + pad("根 fid", 34) +
          pad("模式", 20) + "上轮 gen/upd/rem")
    hr()
    for t in ts:
        print("  " + pad(str(t["id"]), 4) + pad(t["name"], 17) + pad(str(t["account_id"]), 5) +
              pad((t.get("parent_id") or "")[:32], 34) + pad(t.get("scan_mode", ""), 20) +
              "%d/%d/%d  %s" % (t.get("generated_count", 0), t.get("updated_count", 0),
                                t.get("removed_count", 0), (t.get("last_scan") or "")[:19]))
    print("\n  账号：1=115  2=NAS(WebDAV)  3=夸克")
    print("  提示：任务对象里的 parent_id 就是该任务根的 fid，可直接拿来下钻，不必从盘根走。")


def cmd_ls(args):
    pos = [a for a in args if not a.startswith("--")]
    if not pos:
        die("用法：python mfetch.py ls <任务名或id> [子路径] [--force]")
    force = "--force" in args
    lp = LitePan(); lp.login()
    t = lp.task(pos[0])
    sub = pos[1] if len(pos) > 1 else ""
    fid, label = lp.resolve(t["account_id"], t["parent_id"], sub)
    items = lp.list_dir(t["account_id"], fid, force=force)
    if JSON_MODE:
        emit("listing", task=t["name"], account_id=t["account_id"], fid=fid, label=label,
             dirs=[{"id": i["id"], "name": i["name"]} for i in items if i.get("is_dir")],
             files=[{"id": i["id"], "name": i["name"], "size": i.get("size", 0)}
                    for i in items if not i.get("is_dir")])
        return 0
    head("%s / %s  （%d 项）" % (t["name"], label or "(根)", len(items)))
    dirs = [i for i in items if i.get("is_dir")]
    files = [i for i in items if not i.get("is_dir")]
    for i in dirs:
        print("  DIR   %-58s %s" % (i["name"][:58], i["id"][:12]))
    for i in files:
        print("  %6.1fG %-50s %s" % (i.get("size", 0) / 1073741824.0,
                                     i["name"][:50], i["id"][:12]))
    print("\n  fid 根：%s" % fid)


def cmd_delta(args):
    task_key, under, force, _as_json = _parse_scope(args)
    lp = LitePan(); lp.login()
    t = lp.task(task_key)
    aid = t["account_id"]
    start_fid, label = lp.resolve(aid, t["parent_id"], under)
    if under and not label:
        die("子路径未解析成功")
    if not JSON_MODE:
        info("取源清单：%s / %s" % (t["name"], label or "(全任务)"))
    phase("delta", "变更检测", "start")
    now = lp.walk(aid, start_fid, root_label=label, force_leaf=True)
    st = load_state(t["id"])
    prev_all = st.get("items") or {}
    prev = {k: v for k, v in prev_all.items()
            if (not under) or k.startswith(label + "/")}
    d = compute_delta(prev, now)
    phase("delta", "变更检测", "done", total=len(now), added=len(d["added"]),
          modified=len(d["modified"]), deleted=len(d["deleted"]),
          baseline=bool(st.get("scanned_at")), snapshot_at=st.get("scanned_at") or "")

    if JSON_MODE:
        emit("delta", task=t["name"], task_id=t["id"], scope=label,
             total=len(now), baseline=bool(st.get("scanned_at")),
             snapshot_at=st.get("scanned_at") or "",
             delta=d)
        emit("result", ok=True, action="delta", task=t["name"], task_id=t["id"], scope=label,
             total=len(now), added=len(d["added"]), modified=len(d["modified"]),
             deleted=len(d["deleted"]), dry_run=True, delta=d)
        return 0

    head("变更集：%s / %s" % (t["name"], label or "(全任务)"))
    if not st.get("scanned_at"):
        warn("这是第一次快照，全部 %d 个文件都会算作 added（请先 sync --save-only 建立基线）" % len(now))
    info("快照时间：%s　当前文件数：%d" % (st.get("scanned_at") or "无", len(now)))
    hr()
    print("  added    : %d" % len(d["added"]))
    print("  modified : %d" % len(d["modified"]))
    print("  deleted  : %d" % len(d["deleted"]))
    for tag in ("added", "modified", "deleted"):
        if d[tag]:
            print("\n  ~~ %s ~~" % tag)
            for p in d[tag][:25]:
                print("     %s" % p)
            if len(d[tag]) > 25:
                print("     ... 共 %d 项" % len(d[tag]))
    print()
    if not (d["added"] or d["modified"] or d["deleted"]):
        ok("Δ 为空 → sync 会直接退出，不触发扫描 / 刮削 / 刷库")


def _parse_scope(args):
    task_key = None
    under = ""
    for i, a in enumerate(args):
        if a == "--under":
            under = args[i + 1] if i + 1 < len(args) else ""
        elif not a.startswith("--") and task_key is None:
            task_key = a
    if not task_key:
        die("需要指定任务，例如：mfetch.py sync tv@qk --under \"剧名\"")
    return task_key, under.strip("/"), ("--force" in args), ("--json" in args)


# ---------------------------------------------------------------- 命令：sync

def cmd_sync(args):
    task_key, under, force, as_json = _parse_scope(args)
    dry = "--dry-run" in args
    save_only = "--save-only" in args
    assume_yes = "--yes" in args or dry or save_only

    lp = LitePan(); lp.login()
    t = lp.task(task_key)
    tid, aid = t["id"], t["account_id"]
    start_fid, label = lp.resolve(aid, t["parent_id"], under)

    head("mfetch sync · %s%s" % (t["name"], (" / " + label) if label else ""))
    info("任务 #%d　账号 %d　范围：%s" % (tid, aid, label or "整个任务"))

    # 落盘后常见广告小文件（.doc/.txt/带 www 的小视频），先挪进 _junk，
    # 否则它们也会生成 strm 进媒体库，Jellyfin 里就是一堆脏条目。
    if not save_only and under:
        moved = sweep_junk(lp, t, start_fid, label, dry=dry)
        if moved:
            info("已处理 %d 个广告/无关文件（%s/）" % (moved, JUNK_DIR))

    # ---- 1. 取源清单 + 算 Δ
    t0 = time.time()
    phase("delta", "变更检测", "start")
    info("① 取源清单（force_refresh）…")
    now = lp.walk(aid, start_fid, root_label=label, force_leaf=True)
    st = load_state(tid)
    prev_all = st.get("items") or {}
    prev = {k: v for k, v in prev_all.items() if (not under) or k.startswith(label + "/")}
    d = compute_delta(prev, now)
    n_add, n_mod, n_del = len(d["added"]), len(d["modified"]), len(d["deleted"])
    info("   %d 个文件，Δ = +%d ~%d -%d（%.1fs）" % (len(now), n_add, n_mod, n_del, time.time() - t0))
    phase("delta", "变更检测", "done", total=len(now), added=n_add, modified=n_mod,
          deleted=n_del, baseline=bool(st.get("scanned_at")),
          snapshot_at=st.get("scanned_at") or "", delta=d)

    if save_only:
        p = save_state(tid, now, under=label)
        ok("仅建立基线，未做任何扫描：%s" % p)
        emit("result", ok=True, action="sync", mode="save-only", skipped="基线已保存",
             total=len(now), added=0, modified=0, deleted=0, state=p)
        return 0

    # 范围首次出现时容易把「没基线」误判成「全是新增」，会触发一次无谓的全量扫描
    if under and not prev and st.get("items"):
        warn("范围 %r 还没有基线（快照里只有别处的 %d 项）" % (label, len(st["items"])))
        info("先把当前状态记下来再跑：python mfetch.py sync %s --under \"%s\" --save-only" % (task_key, label))
        info("若确认该范围确实全是新内容，加 --allow-new-scope 放行")
        if "--allow-new-scope" not in args:
            emit("result", ok=False, action="sync", code=3, reason="new-scope",
                 text="该范围还没有基线，已停止以免误触发全量扫描",
                 scope=label, added=n_add, modified=n_mod, deleted=n_del)
            return 3

    # ---- 2. Δ 为空 → 退出（核心优化）
    if not (n_add or n_mod or n_del):
        ok("Δ 为空 → 跳过扫描、刮削、刷库（0 次写操作）")
        emit("result", ok=True, action="sync", skipped="no-change", total=len(now),
             added=0, modified=0, deleted=0, elapsed=round(time.time() - t0, 1))
        return 0

    if dry:
        warn("--dry-run：以下动作不会执行")
        if not JSON_MODE:
            print("   扫描  POST /api/admin/strm/tasks/%d/run?mode=auto" % tid)
            if n_add:
                print("   刮削  POST /api/admin/strm-scrape/run {strm_task_id:%d, write_mode:missing_only}" % tid)
            print("   刷库  POST /Items/{id}/Refresh 或 /Library/Refresh")
            print("   验库  Jellyfin 每季集数核对")
            _print_delta(d)
        emit("result", ok=True, action="sync", dry_run=True, total=len(now),
             added=n_add, modified=n_mod, deleted=n_del, delta=d)
        return 0

    if n_del and not assume_yes:
        warn("本次有 %d 个文件将从源消失，扫描会同步删除对应 strm（进回收站，可重建）" % n_del)

    # ---- 3. 扫描（只跑这个 task）
    phase("scan", "定向扫描", "start")
    info("② 扫描（只跑 #%d，不做全库）…" % tid)
    before_scan = t.get("last_scan")
    lp.scan(tid, mode="auto")
    t2 = lp.wait_scan(tid)
    gen, upd, rem = t2.get("generated_count", 0), t2.get("updated_count", 0), t2.get("removed_count", 0)
    info("   generated=%d updated=%d removed=%d　status=%s" %
         (gen, upd, rem, t2.get("last_scan_status")))
    phase("scan", "定向扫描", "done", generated=gen, updated=upd, removed=rem,
          status=t2.get("last_scan_status") or "", mode="auto")

    expect = n_add + n_mod + n_del
    produced = gen + upd + rem
    allow_noop = "--allow-noop" in args
    if expect and produced == 0 and not allow_noop:
        warn("Δ 有 %d 项，但扫描什么也没产出" % expect)
        warn("常见原因：① 目录缓存未刷新（cache_ttl=30 分钟）② strm 早已存在，只是 mtime 变了")
        warn("已停止：本轮不刮削、不刷库、**不更新快照**，下次会重新检测同一批变更")
        info("确认是第 ② 种情况（无需重建）时，加 --allow-noop 放行并落基线")
        info("怀疑缓存问题则重跑一次；仍无效可试 mode=full_sync")
        phase("scan", "定向扫描", "error", generated=gen, updated=upd, removed=rem)
        emit("result", ok=False, action="sync", code=3, reason="no-output",
             text="Δ 非空但扫描零产出，已停止且未写快照",
             added=n_add, modified=n_mod, deleted=n_del)
        return 3
    if expect and produced < expect:
        info("   产出 %d < Δ %d，差额通常是字幕/图片等非媒体文件或冲突跳过，属正常" % (produced, expect))

    # ---- 4. 刮削（剧集级，只在有新增/修改时发）
    if n_add or n_mod:
        phase("scrape", "定向刮削", "start")
        info("③ 刮削（write_mode=missing_only，只补缺元数据的剧）…")
        lp.scrape(tid, "missing_only")
        p = lp.wait_scrape()
        info("   total=%s done=%s skipped=%s failed=%s　%s" % (
            p.get("total"), p.get("done"), p.get("skipped"), p.get("failed"), p.get("message", "")))
        phase("scrape", "定向刮削", "done" if not p.get("failed") else "error",
              total=p.get("total") or 0, done=p.get("done") or 0,
              skipped=p.get("skipped") or 0, failed=p.get("failed") or 0,
              message=p.get("message") or "")
        if p.get("failed"):
            warn("有 %s 项刮削失败，可对单剧用 strm-scrape/rematch 重匹配" % p.get("failed"))
    else:
        info("③ 本次只有删除，跳过刮削")
        phase("scrape", "定向刮削", "skip", reason="only-deleted")

    # ---- 5. 刷 Jellyfin（条目级优先）
    phase("jellyfin", "刷新媒体库", "start")
    info("④ 刷新 Jellyfin…")
    jf = None
    refreshed = []
    library_code = None
    try:
        jf = Jellyfin()
        jf.all_series()
    except Exception as e:
        warn("Jellyfin 不可用，跳过刷库：%s" % e)
        jf = None
    if jf:
        tmdb_ids = _tmdb_from_paths(t["name"], label)
        done = 0
        for tmd in tmdb_ids:
            for s in jf.find(tmd):
                if label and label not in (s.get("Path") or ""):
                    continue  # 同名剧在其他源也有记录时，只刷本次范围这条
                if jf.refresh_item(s["Id"]):
                    done += 1
                    refreshed.append({"name": s.get("Name"), "tmdb": tmd})
                    info("   条目刷新：%s (tmdb:%s)" % (s.get("Name"), tmd))
                else:
                    warn("   条目刷新失败，稍后整库兜底")
        if not tmdb_ids:
            info("   未能从路径解析 tmdbid → 走整库刷新")
        if not done:
            code = jf.refresh_library()
            library_code = code
            info("   整库刷新已投递 HTTP %s（异步，10–60 秒可见）" % code)
        else:
            library_code = jf.refresh_library()
            info("   另已投递整库刷新兜底")
        phase("jellyfin", "刷新媒体库", "done", items=refreshed,
              library_code=library_code, mode="item" if refreshed else "library")
    else:
        phase("jellyfin", "刷新媒体库", "skip", reason="unavailable")

    # ---- 6. 落快照（验收通过才写）
    phase("snapshot", "落基线", "start")
    p = save_state(tid, now, under=label)
    ok("⑤ 快照已更新：%s" % p)
    phase("snapshot", "落基线", "done")
    emit("result", ok=True, action="sync", task=t["name"], task_id=tid, scope=label,
         total=len(now), added=n_add, modified=n_mod, deleted=n_del,
         scan={"generated": gen, "updated": upd, "removed": rem},
         refresh=refreshed, state=p, elapsed=round(time.time() - t0, 1))
    if JSON_MODE:
        return 0
    print()
    hr()
    print("  完成：+%d ~%d -%d　耗时 %.1fs" % (n_add, n_mod, n_del, time.time() - t0))
    hr()
    return 0


def _print_delta(d):
    for tag in ("added", "modified", "deleted"):
        if d[tag]:
            print("\n   ~~ %s (%d) ~~" % (tag, len(d[tag])))
            for p in d[tag][:15]:
                print("      %s" % p)


def _tmdb_from_paths(task_name, label):
    m = re.search(r"\[tmdbid-(\d+)\]", label or "")
    return [m.group(1)] if m else []


# ---------------------------------------------------------------- 命令：add

SPEC_RULES = [
    (r"nf[.\s_-]?web[.\s_-]?dl", 40, "NF WEB-DL"),
    (r"web[.\s_-]?dl", 20, "WEB-DL"),
    (r"2160p|4k|uhd", 30, "2160p"),
    (r"1080p", 15, "1080p"),
    (r"hdr10|dovi|dolby[.\s_-]?vision|hdr", 10, "HDR"),
    (r"atmos|ddp[.\s_-]?5[.\s_-]?1|truehd", 8, "DDP5.1/Atmos"),
    (r"hevc|h[.\s_-]?265|x265", 8, "HEVC"),
    (r"hhweb|sweet?sub|frds|wiki|cmct", 6, "熟压制组"),
]
SPEC_BAN = [
    (r"webrip", "WEBRip"),
    (r"hdtv", "HDTV"),
    (r"超分|upscale|ai[.\s_-]?4k", "AI 超分"),
    (r"remux.*rip|重编码", "重编码"),
]


def score_candidate(note):
    low = note.lower()
    score, tags, banned = 0, [], []
    for pat, pts, name in SPEC_RULES:
        if re.search(pat, low):
            score += pts
            tags.append(name)
    for pat, name in SPEC_BAN:
        if re.search(pat, low):
            banned.append(name)
    if banned:
        score -= 50
    return score, tags, banned


def season_match(note, target):
    """判断标题里写的是不是目标季。返回 True/False/None(无法判断)。"""
    low = note.lower()
    hits = set()
    for m in re.finditer(r"(?:^|[^a-z0-9])s(\d{1,2})(?![0-9])", low):
        hits.add(int(m.group(1)))
    for m in re.finditer(r"(?:season|第)\s*(\d{1,2})\s*季?", low):
        hits.add(int(m.group(1)))
    cn = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
    for m in re.finditer(r"第([一二三四五六七八九十])季", note):
        hits.add(cn.get(m.group(1), -99))
    # "1-5季"/"全系列"这类合集不判错
    if re.search(r"\d\s*[-~至]\s*\d\s*季|全\s*\d*\s*季|全集|全系列", note):
        return True
    if not hits:
        return None
    return target in hits


def pansou_search(kw, timeout=60):
    url = _need(PS, "pansou", "PANSOU_URL") + "/api/search?" + urllib.parse.urlencode({"kw": kw})
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            raw = r.read().decode("utf-8", errors="replace")
        d = json.loads(raw)
    except Exception as e:
        warn("检索失败（%s）：%s" % (kw, e))
        return []
    data = d.get("data") or {}
    out = []
    for kind, items in (data.get("merged_by_type") or {}).items():
        for it in items or []:
            note = it.get("note") or ""
            sc, tags, ban = score_candidate(note)
            out.append({"kind": kind, "url": it.get("url"), "note": note,
                        "pwd": it.get("password") or "", "score": sc,
                        "tags": tags, "ban": ban,
                        "source": it.get("source", "")})
    return out


def _tmdb_get(path, params=None, timeout=25):
    """带域名回退的 TMDB GET。返回 (dict, host) 或 (None, 失败原因)。

    注意：在境内网络下 api.themoviedb.org 会被 DNS 污染
    （实测解析到 2a03:2880:f10a:83:face:b00c:0:25de，属 Facebook 的 IPv6 段），
    代理发起 CONNECT 后直接回 502。而 api.tmdb.org 同源可用，实测返回同样的 JSON，
    所以这里按顺序回退，不把鸡蛋放一个篮子。
    """
    if not TMDB_KEY and not TMDB_BEARER:
        return None, "未配置 TMDB 凭证"
    q = dict(params or {})
    q.setdefault("language", "zh-CN")
    last = None
    for host in TMDB_HOSTS:
        if TMDB_BEARER:
            url = "https://%s/3%s?%s" % (host, path, urllib.parse.urlencode(q))
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + TMDB_BEARER})
        else:
            q2 = dict(q)
            q2["api_key"] = TMDB_KEY
            url = "https://%s/3%s?%s" % (host, path, urllib.parse.urlencode(q2))
            req = urllib.request.Request(url)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8")), host
        except Exception as e:
            last = e
            continue
    return None, last


def tmdb_search(title, kind="tv", year="", timeout=25):
    """按片名反查 TMDB ID —— 片名是唯一必填项，这条路径必须稳。

    同名片与衍生综艺很多（搜「鱿鱼游戏」可能先返回综艺），
    所以名字完全一致的排前面，其余按热度排。
    """
    path = "/search/movie" if kind == "movie" else "/search/tv"
    params = {"query": title, "include_adult": "false"}
    if year:
        params["year" if kind == "movie" else "first_air_date_year"] = str(year)
    d, host = _tmdb_get(path, params, timeout=timeout)
    if not d:
        warn("TMDB 检索失败：%s" % host)
        return []
    out = []
    for it in (d.get("results") or [])[:12]:
        name = it.get("title") if kind == "movie" else it.get("name")
        orig = it.get("original_title") if kind == "movie" else it.get("original_name")
        date = (it.get("release_date") if kind == "movie" else it.get("first_air_date")) or ""
        out.append({"id": str(it.get("id") or ""), "name": (name or orig or "").strip(),
                    "original": (orig or "").strip(), "year": date[:4],
                    "popularity": it.get("popularity") or 0})
    t = (title or "").strip().lower()
    for c in out:
        c["exact"] = c["name"].lower() == t or c["original"].lower() == t
        c["rank"] = 0 if c["exact"] else 1
    out.sort(key=lambda c: (c["rank"], -c["popularity"]))
    return out


def _has_cjk(s):
    return bool(re.search(r"[\u4e00-\u9fff]", s or ""))


def _pick_zh(translations):
    """与 WebUI 同口径：zh-CN > zh-SG > zh-HK > zh-TW，必须含中文才采用。"""
    by = {}
    for t in translations or []:
        data = t.get("data") or {}
        title = (data.get("title") or data.get("name") or "").strip()
        if title:
            by[(t.get("iso_639_1"), t.get("iso_3166_1"))] = title
    for key in (("zh", "CN"), ("zh", "SG"), ("zh", "HK"), ("zh", "TW")):
        v = by.get(key)
        if v and _has_cjk(v):
            return v
    for (lang, _region), v in by.items():
        if lang == "zh" and _has_cjk(v):
            return v
    return ""


def _localize(meta, tmdb, kind):
    """TMDB zh-CN 常回退成英文；此时查 translations 取中文名（不限定死 zh-CN）。"""
    if not meta or not meta.get("name"):
        return meta
    name = meta.get("name") or ""
    if _has_cjk(name) and name != (meta.get("original") or ""):
        return meta
    path = ("/tv/%s/translations" if kind != "movie" else "/movie/%s/translations") % tmdb
    d, _host = _tmdb_get(path)
    if not d:
        return meta
    zh = _pick_zh(d.get("translations"))
    if zh:
        meta["name"] = zh
        meta["localized_lang"] = "zh"
    return meta


def tmdb_detail(tmdb, kind="tv", timeout=25):
    """按类型取元数据。电影没有季集概念（seasons 留空），用 runtime 表示时长。"""
    if kind != "movie":
        m = tmdb_seasons(tmdb, timeout=timeout)
        if m:
            m["kind"] = "tv"
        return m
    d, host = _tmdb_get("/movie/%s" % tmdb, timeout=timeout)
    if not d:
        warn("TMDB 查询失败：%s（可用 --expect 手工指定）" % host)
        return None
    meta = {"kind": "movie",
            "name": d.get("title") or d.get("original_title") or "",
            "original": d.get("original_title") or "",
            "year": (d.get("release_date") or "")[:4],
            "seasons": {}, "runtime": d.get("runtime"), "host": host}
    return _localize(meta, tmdb, "movie")


def tmdb_seasons(tmdb, timeout=25):
    """查 TMDB 官方季集（剧集口径，保留给 doctor 与旧调用）。"""
    if not TMDB_KEY and not TMDB_BEARER:
        return None
    d, host = _tmdb_get("/tv/%s" % tmdb, timeout=timeout)
    if not d:
        warn("TMDB 查询失败：%s（已试 %s，可用 --expect 手工指定）" % (host, "/".join(TMDB_HOSTS)))
        return None
    out = {}
    for s in d.get("seasons", []):
        n = s.get("season_number")
        if n and n > 0:
            out["S%02d" % n] = s.get("episode_count")
    if not out:
        warn("TMDB 返回里没有季数据")
        return None
    meta = {"name": d.get("name"), "original": d.get("original_name") or "",
            "year": (d.get("first_air_date") or "")[:4],
            "seasons": out, "host": host}
    return _localize(meta, tmdb, "tv")


def parse_expect(s):
    out = {}
    for part in re.split(r"[,;\s]+", s or ""):
        if not part:
            continue
        m = re.match(r"[Ss]?(\d+)[:：=](\d+)$", part)
        if not m:
            die("--expect 格式应为 S01:9,S02:7，收到：%s" % part)
        out["S%02d" % int(m.group(1))] = int(m.group(2))
    return out


def resolve_type(s):
    """作品类型既接受键名（tv/anime/...），也接受规范里的中文名（动漫/纪录片/...）。"""
    v = (s or "").strip()
    if not v:
        return DEFAULT_TYPE
    if v.lower() in WORK_TYPES:
        return v.lower()
    for key, w in WORK_TYPES.items():
        if v == w["label"]:
            return key
    return None


def suggest_target(wtype, meta, tmdb, season="", root_path=""):
    """按 V2.2 的目录命名模板推一个目标目录，只作提示，不自动落盘。

    root_path 传任务的真实根路径（115 是 /MEDIA/Movies 这种），拿不到就按类型硬推。
    电影：<根>/中文片名 (原名) (年份) [tmdbid-数字]
    剧集：<根>/剧名 (原名) (年份) [tmdbid-数字]/Season 01
    取不到 TMDB 名称时返回空串（宁可不说，也别给个错路径）。
    """
    if not meta or not meta.get("name"):
        return ""
    W = WORK_TYPES.get(wtype, WORK_TYPES[DEFAULT_TYPE])
    root = (root_path or "").rstrip("/") or ("/MEDIA/" + W["root"])
    dirname = canonical_dir_name(meta, tmdb)
    if meta.get("kind") == "movie":
        return "%s/%s" % (root, dirname)
    if season and str(season).isdigit():
        return "%s/%s/Season %02d" % (root, dirname, int(season))
    return "%s/%s" % (root, dirname)


def cmd_add(args):
    # 参数解析：--key value 成对取，其余归位置参数。
    # （不能只按 "以 -- 开头" 过滤位置参数——那样 --title 的值也会被当成 TMDB ID）
    opts = {}
    pos = []
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--"):
            if i + 1 < len(args) and not args[i + 1].startswith("--"):
                opts[a] = args[i + 1]
                i += 2
                continue
            opts[a] = True
            i += 1
            continue
        pos.append(a)
        i += 1

    def opt(name, default=""):
        v = opts.get(name, default)
        return default if v is True or v is None else v

    tmdb = (pos[0] if pos else "").strip()
    if tmdb and not tmdb.isdigit():
        die("TMDB ID 应为纯数字，收到：%s（片名请用 --title）" % tmdb)
    # 片名是唯一必填：既能反查 TMDB ID，也直接当 pansou 关键词
    title = (opt("--title") or opt("--query")).strip()
    query = opt("--query").strip() or title
    wtype = resolve_type(opt("--type"))
    if not wtype:
        die("未知作品类型：%s\n可用：%s" % (
            opt("--type"), ", ".join("%s(%s)" % (k, v["label"]) for k, v in WORK_TYPES.items())))
    W = WORK_TYPES[wtype]
    kind = W["tmdb"]
    year = opt("--year").strip()
    season = opt("--season").strip()
    expect = parse_expect(opt("--expect"))
    magnet = opt("--magnet")
    share = opt("--share")
    dry = "--dry-run" in args
    kinds_opt = opt("--kinds").strip()
    include_others = ("--include-others" in args) or SOURCE_FILTER["includeOthers"]
    allowed_kinds = set(SOURCE_FILTER["kinds"])
    if kinds_opt:
        allowed_kinds = {k.strip().lower() for k in kinds_opt.split(",") if k.strip()}

    if not tmdb and not title:
        die("用法：python mfetch.py add --title \"片名\" [--type tv] [--tmdb 93405] [--season 1] ...\n"
            "片名必填（用于反查 TMDB ID 与搜源关键词）；TMDB ID、季、期望季集、落盘参数都可省。")
    if kind == "movie" and expect:
        warn("电影没有季集概念，--expect 已忽略")
        expect = {}

    head("mfetch add · %s  [%s]" % (title or ("tmdb:%s" % tmdb), W["label"]))

    # ---- 0. 片名 → TMDB ID（片名必填的意义就在这）
    if not tmdb:
        head("反查 TMDB（片名 → %s）" % ("/search/movie" if kind == "movie" else "/search/tv"))
        found = tmdb_search(title, kind, year)
        emit("resolve", query=title, type=wtype, kind=kind,
             candidates=[{"id": c["id"], "name": c["name"], "year": c["year"], "exact": c["exact"]}
                         for c in found[:8]],
             picked=(found[0]["id"] if found else None))
        if found:
            tmdb = found[0]["id"]
            ok("采用 %s (%s) · tmdb:%s%s" % (found[0]["name"], found[0]["year"] or "?", tmdb,
                                            "" if found[0]["exact"] else "（非精确同名）"))
            if len(found) > 1:
                info("其他候选：" + "；".join("%s(%s) tmdb:%s" % (c["name"], c["year"] or "?", c["id"])
                                             for c in found[1:4]))
        else:
            warn("TMDB 搜不到「%s」。可改填 TMDB ID，或换个更准确的片名" % title)

    # ---- 1. 期望季集
    meta = tmdb_detail(tmdb, kind) if tmdb else None
    if meta and not title:
        title = meta.get("name") or ""
    if meta and not query:
        query = meta.get("name") or title
    if expect:
        want = expect
        info("期望季集（来自 --expect）：%s" % ", ".join("%s:%d" % kv for kv in sorted(want.items())))
    elif meta and kind != "movie":
        want = meta["seasons"]
        info("期望季集（来自 TMDB）：%s  %s(%s)" %
             (", ".join("%s:%d" % kv for kv in sorted(want.items())), meta["name"], meta["year"]))
    else:
        want = {}
        if kind != "movie":
            warn("没有 TMDB 季集数据，也没有 --expect，无法判断缺几集")
            info("补法一：在设置页配置 TMDB 凭证")
            info("补法二：--expect S01:9,S02:7")
    if kind == "movie" and meta:
        info("电影：%s (%s)%s" % (meta["name"], meta["year"] or "?",
                                 "  %d 分钟" % meta["runtime"] if meta.get("runtime") else ""))

    if season and want:
        key = "S%02d" % int(season)
        if key in want:
            want = {key: want[key]}

    # ---- 2.5 目标目录建议（按规范命名模板推，只提示，不自动落盘）
    root_path = ""
    try:
        lp0 = LitePan()
        lp0.login()
        t0 = find_task(lp0, W["task"]) or find_task(lp0, TASK_FALLBACK)
        root_path = (t0 or {}).get("path") or ""
    except (SystemExit, Exception):
        root_path = ""
    target = suggest_target(wtype, meta, tmdb, season, root_path)
    if target:
        emit("target", path=target, type=wtype, root=W["root"])
        if not JSON_MODE:
            info("目标目录建议：%s" % target)

    # ---- 2. Jellyfin 现状（电影看「在不在库」，剧集看逐季集数）
    have = {}
    jf = None
    series = []
    total_gap = 0
    gap_rows = []
    present = False
    try:
        jf = Jellyfin()
        if kind == "movie":
            if tmdb:
                series = jf.find_movie(tmdb)
                present = bool(series)
        else:
            series = jf.find(tmdb) if tmdb else []
            eps = jf.all_episodes()
            for s in series:
                sc = jf.season_counts(s["Id"], eps)
                for k, v in sc.items():
                    kk = "S%02d" % (k if k >= 0 else 0)
                    have[kk] = have.get(kk, 0) + v
    except Exception as e:
        warn("Jellyfin 查询失败：%s" % e)

    if kind == "movie":
        total_gap = 0 if present else 1
        emit("gap", kind="movie", movie=True, tmdb=tmdb, name=(meta or {}).get("name") or title,
             year=(meta or {}).get("year") or "", want={}, have={}, rows=[],
             total_gap=total_gap, present=present, duplicates=len(series))
        if present:
            ok("库里已有这部电影，无需下载：%s" % (series[0].get("Path") or ""))
            emit("result", ok=True, action="add", tmdb=tmdb, title=title, skipped="complete",
                 kind="movie", type=wtype, type_label=W["label"],
                 name=(meta or {}).get("name") or title, text="库里已有，无需下载", gap=0)
            return 0
        if tmdb:
            info("库里没有这部电影（tmdb:%s），可以补" % tmdb)
    elif want:
        for k in sorted(want):
            g = max(0, want[k] - have.get(k, 0))
            total_gap += g
            gap_rows.append({"season": k, "want": want[k], "have": have.get(k, 0), "gap": g})
        if not JSON_MODE:
            hr()
            print("  %-6s %-8s %-8s %s" % ("季", "期望", "现有", "缺口"))
            hr()
            for r in gap_rows:
                print("  %-6s %-8d %-8d %s" % (r["season"], r["want"], r["have"],
                                               "OK" if r["gap"] == 0 else ("缺 %d" % r["gap"])))
            hr()
        emit("gap", tmdb=tmdb, kind="tv", name=(meta or {}).get("name") or title,
             year=(meta or {}).get("year") or "",
             want=want, have=have, rows=gap_rows, total_gap=total_gap,
             duplicates=len(series) if jf else 0)
        if total_gap == 0:
            ok("全部集数已齐，无需下载")
            emit("result", ok=True, action="add", tmdb=tmdb, title=title, skipped="complete",
                 kind="tv", type=wtype, type_label=W["label"],
                 name=(meta or {}).get("name") or title, text="全部集数已齐，无需下载", gap=0)
            return 0
        info("共缺 %d 集" % total_gap)
    elif have:
        info("现有：%s" % ", ".join("%s:%d" % kv for kv in sorted(have.items())))


    # ---- 3. 搜源（片名搜一次，按季分配；季号明确不符的剔除）
    head("搜源（pansou）")
    cands = []
    dropped = 0
    if not query:
        warn("没有可用的搜源关键词（片名）：pansou 只做字面匹配，拿 tmdb 号搜不出东西")
        info("示例：python mfetch.py add --title \"片名\" --type tv")
    elif kind == "movie":
        # 电影没有季的概念，搜到就是全片，不做季号剔除
        base = list(pansou_search(query))
        info("检索：%s" % query)
        info("   命中 %d 条" % len(base))
        if not base:
            for kw in ("%s 2160p" % query, "%s 1080p" % query):
                more = pansou_search(kw)
                info("检索：%s → %d 条" % (kw, len(more)))
                base.extend(more)
        cands = [dict(c, season="-") for c in base]
    else:
        seasons = sorted(want) if want else ["S01"]
        cache = {}

        def ps(kw):
            """同一关键词只打一次 pansou：补多季时按季重复搜同一片名纯属浪费。"""
            if kw not in cache:
                info("检索：%s" % kw)
                cache[kw] = pansou_search(kw)
                info("   命中 %d 条" % len(cache[kw]))
            return cache[kw]

        base = list(ps(query))
        if not base:
            # 片名单独搜不到时，才补带规格的关键词
            for k in seasons:
                base.extend(ps("%s %s 2160p" % (query, k)))
        dropped_urls = set()
        for k in seasons:
            sn = int(k[1:])
            for c in base:
                sm = season_match(c["note"], sn)
                if sm is False:
                    dropped_urls.add(c["url"])
                    continue
                cc = dict(c)
                cc["season"] = k if sm else "?"
                cands.append(cc)
        dropped = len(dropped_urls)
        if dropped:
            info("   已剔除 %d 条明确属于其他季的（如查 S01 却给 S04）" % dropped)

    if cands and not include_others:
        before = len(cands)
        cands = [c for c in cands if c.get("kind") in allowed_kinds]
        filtered = before - len(cands)
        if filtered:
            info("   已按来源范围过滤 %d 条（仅 %s）" % (filtered, "/".join(sorted(allowed_kinds))))

    if cands:
        cands.sort(key=lambda x: -(x["score"] + KIND_BONUS.get(x["kind"], 0)))
        # 展示按「平台配额」取：每个网盘最多 6 条。
        # 以前是全局取前 18，夸克/百度一多就把 115 和磁力整条挤掉（实测银翼杀手2099 的 115 分享就是这么丢的）。
        seen, picked = set(), []
        by_kind = {}
        for c in cands:
            if c["url"] in seen:
                continue
            seen.add(c["url"])
            by_kind.setdefault(c["kind"], []).append(c)
        kinds = {k: len(v) for k, v in by_kind.items()}
        order = sorted(by_kind, key=lambda k: (-KIND_BONUS.get(k, 0), -len(by_kind[k])))
        for n in range(CAND_PER_KIND):
            for k in order:
                if len(by_kind[k]) > n:
                    picked.append(by_kind[k][n])
            if len(picked) >= CAND_MAX:
                break
        picked = sorted(picked[:CAND_MAX], key=lambda x: -(x["score"] + KIND_BONUS.get(x["kind"], 0)))
        best = [c for c in cands if not c["ban"] and c["score"] >= 40][:3]
        emit("candidates", total=len(cands), dropped=dropped, kinds=kinds,
             shown=len(picked), max=CAND_MAX,
             items=[{"score": c["score"], "season": c.get("season", "?"), "kind": c["kind"],
                     "ban": c["ban"], "note": c["note"], "url": c["url"], "pwd": c.get("pwd", "")}
                    for c in picked],
             best=[{"score": c["score"], "kind": c["kind"], "note": c["note"],
                    "url": c["url"], "pwd": c.get("pwd", "")} for c in best])
        if not JSON_MODE:
            info("平台分布：" + "、".join("%s %d 条" % (k, kinds[k]) for k in order))
        if not JSON_MODE:
            hr()
            print("  " + pad("分数", 6) + pad("季", 4) + pad("平台", 9) + pad("禁用", 6) + "标题")
            hr()
            for c in picked:
                print("  " + pad(str(c["score"]), 6) + pad(c.get("season", "?"), 4) +
                      pad(c["kind"][:8], 9) + pad(",".join(c["ban"])[:5] or "-", 6) + c["note"][:60])
            hr()
            if best:
                print("\n  推荐首选：")
                for c in best:
                    print("    [%s %d分] %s" % (c["kind"], c["score"], c["note"][:60]))
                    print("      %s%s" % (c["url"], ("  密码:" + c["pwd"]) if c["pwd"] else ""))
        if not best:
            warn("没有高分候选（≥40 且无禁用项），可能需要换关键词或降规格")
    else:
        warn("未检索到候选。pansou 的关键词匹配很严格，建议 --query 用「中文名」或「原名」单写")

    # ---- 4. 落盘
    head("落盘")
    land = None
    to = opt("--to").strip()
    if magnet:
        land = {"kind": "magnet", "result": _land_magnet(magnet, tmdb, dry, wtype, meta, to)}
    elif share:
        if re.search(r"(?i)115(cdn)?\.com", share):
            # 115 没有可用的转存接口（开放平台无 share、LitePan 无路由、desktop MCP 也没有），
            # 改成人工转存 + WebUI 后续处理，别给个跑不通的自动通道。
            code = (re.search(r"/s/([A-Za-z0-9]+)", share) or [None, share])[1]
            warn("115 分享不支持自动转存，请手工转存")
            info("1) 打开 115 网盘，转存分享 %s 到：%s" % (code, target or "<按规范建目录>"))
            info("2) 回到 WebUI「增量同步」，选 115 任务、范围填该剧目录，执行同步")
            info("3) 目录名/文件名不规范时跑：python mfetch.py fix <任务> --under \"<目录>\"")
            land = {"kind": "manual", "result": {
                "ok": True, "manual": True, "code": code,
                "target": target or "", "share": share,
                "message": "115 分享需手工转存，转存后用「增量同步」收口"}}
        else:
            if not to:
                if target:
                    warn("夸克转存需要目标目录，按规范推出：%s" % target)
                    info("确认无误就把它填进 --to；不确认就别落盘（避免建错目录）")
                else:
                    warn("夸克转存需要 --to 目标目录（没取到 TMDB 名称，无法推荐）")
            land = {"kind": "share", "result": _land_share(share, to, opt("--passcode"), dry)}
    else:
        info("未指定落盘方式。选一条：")
        info("  --magnet \"magnet:?xt=...\"   走 115 离线秒传（已实测）")
        info("  --share  \"https://pan.quark.cn/s/...\"   夸克分享（需手工转存）")
        info("落盘之后再执行：python mfetch.py sync <任务> --under \"<剧名> [tmdbid-%s]\"" % (tmdb or "?"))
        land = {"kind": "none", "result": {"ok": True, "pending": True}}
    if land:
        emit("land", kind=land["kind"], result=land["result"])
    emit("result", ok=True, action="add", tmdb=tmdb, title=title,
         type=wtype, type_label=W["label"], kind=kind,
         name=(meta or {}).get("name") or "", year=(meta or {}).get("year") or "",
         target=target, gap=total_gap, present=(present if kind == "movie" else None),
         candidates=len(cands), best_count=len([c for c in cands if not c["ban"] and c["score"] >= 40]),
         dropped=dropped, land=land)
    return 0


# ---------------------------------------------------------------- 规范命名 / 落盘目录

# 规范里的「原始资源标签」从分辨率开始；之前的片名、年份都算重复信息
QUALITY_RE = re.compile(r"(2160p|1080p|720p|480p|8K|4K|UHD)", re.I)
SEASON_EP_RE = re.compile(r"[Ss](\d{1,2})[.\-_ ]?[Ee](\d{1,3})")
# 多集：S01E01E02 / S01E01-E02 / S01E01-02（第二集必须带 E 或以 - 连接，避免把 .720p/.5.1 误判）
MULTI_EP_RE = re.compile(r"[Ss](\d{1,2})[.\-_ ]?[Ee](\d{1,3})(?:\s*[-–]\s*[Ee]?|[Ee])(\d{1,3})(?!\d)")
AD_WORDS = ("【", "】", "www.", "http", "更多", "高清影视之家", "公众号", "微信群",
            "无水印", "首发", "论坛", "QQ群")


def _sanitize(s):
    s = re.sub(r'[\\/:*?"<>|]', "", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def _sanitize_dot(s):
    s = re.sub(r'[\\/:*?"<>|]', "", str(s or ""))
    s = re.sub(r"\s+", ".", s.strip())
    return re.sub(r"\.{2,}", ".", s).strip(".")


def canonical_dir_name(meta, tmdb):
    """规范目录名：中文名 (原名) (年份) [tmdbid-数字]，没有原名就省略括号段。"""
    if not meta or not meta.get("name"):
        return ""
    cn = _sanitize(meta["name"])
    orig = _sanitize(meta.get("original") or "")
    year = _sanitize(meta.get("year") or "")
    if not cn:
        return ""
    core = cn if (not orig or orig == cn) else "%s (%s)" % (cn, orig)
    if year:
        core += " (%s)" % year
    return "%s [tmdbid-%s]" % (core, tmdb)


def spec_video_name(meta, old_name):
    """规范文件名：{中文名}.{原名}.{年份}.SxxEyy.{原始资源标签}.{扩展名}。

    与 WebUI 的 rules.movieFileName/episodeFileName 同一口径：
    片名/年份取自 TMDB（已做中文回退），资源标签原样保留，多集编号写成 S01E01-E02。
    """
    stem, ext = os.path.splitext(old_name or "")
    stem = re.sub(r"^(\s*【[^】]*】)+", "", stem).strip()
    # 多集：S01E01E02 / S01E01-E02 / S01E01-02 → S01E01-E02
    multi = MULTI_EP_RE.search(stem)
    epcode = ""
    if multi:
        s, e1, e2 = int(multi.group(1)), int(multi.group(2)), int(multi.group(3))
        epcode = "S%02dE%02d-E%02d" % (s, e1, e2)
        tail = stem[multi.end():]
    else:
        epm = SEASON_EP_RE.search(stem)
        if epm:
            epcode = "S%02dE%02d" % (int(epm.group(1)), int(epm.group(2)))
            tail = stem[epm.end():]
        else:
            m = QUALITY_RE.search(stem)
            tail = stem[m.start():] if m else ""
    cn = _sanitize_dot((meta or {}).get("name") or "")
    orig = _sanitize_dot((meta or {}).get("original") or "")
    year = _sanitize_dot((meta or {}).get("year") or "")
    tail = _sanitize_dot(tail)
    parts = [p for p in (cn, orig if orig and orig != cn else "", year, epcode, tail) if p]
    return ".".join(parts) + ext if parts else old_name


def find_task(lp, key):
    """按 id 或名字找任务，找不到返回 None（不 die，方便做兜底）。"""
    try:
        for t in lp.tasks():
            if str(t.get("id")) == str(key) or t.get("name") == key:
                return t
    except Exception:
        return None
    return None


def ensure_dir(lp, task, segments, create=True):
    """在任务根下逐级找目录，缺的按需创建。返回 (fid, 展示路径)；不创建且缺则 (None, 路径)。"""
    return ensure_dir_from(lp, task["account_id"], task["parent_id"],
                           (task.get("path") or "").rstrip("/"), segments, create=create)


def ensure_dir_from(lp, account_id, parent_fid, base_label, segments, create=True):
    """从任意 fid 出发逐级找/建目录。返回 (fid, 展示路径)。"""
    parent = parent_fid
    base = (base_label or "").rstrip("/")
    walked = []
    for seg in [s for s in segments if s]:
        items = lp.list_dir(account_id, parent, force=True)
        hit = next((i for i in items if (i.get("name") or "") == seg and i.get("is_dir")), None)
        if not hit:
            if not create:
                return None, base + "/" + "/".join(walked + [seg])
            d = lp.post("/api/files/create-folder",
                        {"account_id": account_id, "parent_id": str(parent), "name": seg})
            if not d.get("success"):
                die("建目录 %r 失败：%s" % (seg, d.get("message")))
            data = d.get("data") or {}
            fid = data.get("file_id") or data.get("id") or data.get("fid")
            if not fid:
                # 有些实现只回 ok，落回列表查一遍
                items = lp.list_dir(account_id, parent, force=True)
                hit = next((i for i in items if (i.get("name") or "") == seg), None)
                fid = (hit or {}).get("id")
            if not fid:
                die("建目录 %r 成功但拿不到 fid：%s" % (seg, json.dumps(data, ensure_ascii=False)[:160]))
            info("已建目录：%s" % seg)
            hit = {"id": fid, "name": seg}
        parent = hit["id"]
        walked.append(seg)
    return parent, base + "/" + "/".join(walked)


def split_under(under, task):
    """把用户给的 --under / --to 规整成「相对任务根的段列表」。

    允许三种写法：绝对路径（/MEDIA/Movies/xxx）、从媒体根开始（Movies/xxx）、纯目录名。
    """
    p = (under or "").strip().replace("\\", "/")
    p = _norm_quark_path(p)
    base = (task.get("path") or "").rstrip("/")
    if base and p.lower().startswith(base.lower()):
        p = p[len(base):]
    # 去掉 /MEDIA/Movies 这类「库根前缀」
    segs = [s for s in p.split("/") if s]
    root = (WORK_TYPES.get(_type_of_task(task), {}) or {}).get("root") or ""
    if segs and root and segs[0].lower() == root.lower():
        segs = segs[1:]
    if segs and segs[0].lower() in ("media", "media library"):
        segs = segs[1:]
    return segs


def _type_of_task(task):
    name = (task.get("name") or "").lower()
    for k, w in WORK_TYPES.items():
        if (w.get("task") or "").lower() == name:
            return k
    if name.startswith("movie"):
        return "movie"
    return "tv"


# 隔离目录名只有一处来源：skill 的 rules.QUARANTINE_ROOT，经 rules.json 的 quarantine_root 传过来
JUNK_DIR = str(RULES.get("quarantine_root") or "_junk").strip("/") or "_junk"


def is_junk(name, size=0):
    """与 WebUI 同一套判定：视频/字幕/音频/NFO 永不判垃圾；标准海报/剧照保留；其余非媒体文件隔离。"""
    low = os.path.basename(name or "").lower()
    ext = os.path.splitext(low)[1]
    if ext in VIDEO_EXT or ext in SUB_EXT or ext in AUDIO_EXT or ext in NFO_EXT:
        return False
    if ext in IMAGE_EXT:
        return not is_artwork(low)
    if low in JUNK_NAMES:
        return True
    if JUNK_NAME_RE.search(os.path.splitext(low)[0]):
        return True
    if ext and ext not in (VIDEO_EXT | SUB_EXT | AUDIO_EXT | NFO_EXT | IMAGE_EXT):
        return True
    return False


def junk_base(lp, task):
    """垃圾目录放在 /MEDIA/_junk（媒体库根下的 _junk）。

    不能放在 /MEDIA/Movies/_junk 这种任务根里面——strm 任务是递归扫描的，
    放里面照样会生成 strm 进媒体库。拿不到 MEDIA 才退回任务根。
    """
    try:
        for it in lp.list_dir(task["account_id"], ""):
            if (it.get("name") or "").upper() == "MEDIA" and it.get("is_dir"):
                return it["id"], "/MEDIA"
    except Exception:
        pass
    warn("找不到 /MEDIA，垃圾目录退回任务根")
    return task["parent_id"], (task.get("path") or "").rstrip("/")


def move_junk(lp, task, folder_name, files, dry=False):
    """把垃圾文件挪到 /MEDIA/_junk/Mfetch/<任务>/<目录>/，不删除（留在盘上可回看，媒体库不受影响）。"""
    if not files:
        return 0
    base_fid, base_label = junk_base(lp, task)
    scope = re.sub(r'[\\/:*?"<>|]', "", task.get("name") or "task")
    target = "/".join([JUNK_DIR, "Mfetch", scope, folder_name or "root"])
    if dry:
        info("预演：%d 个垃圾文件 → %s/%s/" % (len(files), base_label, target))
        return len(files)
    fid, disp = ensure_dir_from(lp, task["account_id"], base_fid, base_label,
                                [JUNK_DIR, "Mfetch", scope, folder_name or "root"])
    d = lp.post("/api/files/move", {"account_id": task["account_id"],
                                    "file_ids": [str(f["id"]) for f in files],
                                    "target_parent_id": str(fid)})
    if not d.get("success"):
        warn("垃圾文件搬移失败：%s（保留原样）" % d.get("message"))
        return 0
    ok("%d 个垃圾文件 → %s" % (len(files), disp))
    return len(files)


def sweep_junk(lp, task, start_fid, start_label="", dry=False, max_depth=3, max_dirs=80):
    """在某个子树里找垃圾文件并搬到 _junk（跳过 _junk 自己）。返回搬走的数量。

    目录数有上限：整任务扫一遍要几千次 list 调用，太慢，宁可不扫。
    """
    found = []
    dirs = 0
    stack = [(start_fid, start_label or "", 0)]
    while stack:
        cur, rel, depth = stack.pop()
        dirs += 1
        if depth > max_depth or dirs > max_dirs:
            if dirs > max_dirs:
                warn("目录数超过 %d，停止找垃圾文件（可用 --under 缩小范围）" % max_dirs)
            break
        try:
            items = lp.list_dir(task["account_id"], cur, force=False)
        except SystemExit:
            raise
        except Exception:
            continue
        for it in items:
            name = it.get("name") or ""
            if it.get("is_dir"):
                if name == JUNK_DIR:
                    continue
                stack.append((it["id"], (rel + "/" + name) if rel else name, depth + 1))
            elif is_junk(name, it.get("size") or 0):
                found.append({"id": it["id"], "name": name, "rel": rel})
    if not found:
        return 0
    label = (start_label or task["name"]).split("/")[-1]
    return move_junk(lp, task, label, found, dry=dry)


def _delete_files(lp, account_id, ids):
    """【已停用】网盘一律不删除（用户 2026-11-29 定规），垃圾只挪进 _junk。

    保留函数只为兼容旧调用方；不要再在任何流程里启用它。"""
    raise RuntimeError("网盘禁止删除：请改用 move_junk 挪到 _junk")


def _rename(lp, account_id, file_id, new_name):
    d = lp._req("PUT", "/api/files/rename",
                body={"account_id": account_id, "file_id": str(file_id), "new_name": new_name})
    if not d.get("success"):
        warn("重命名失败 %s → %s：%s" % (file_id, new_name, d.get("message")))
        return False
    return True


def cmd_fix(args):
    """把已经落进媒体库、但名字不合规的条目改成规范名（并可选清掉广告垃圾文件）。

    用法：python mfetch.py fix movie@115 --under "空枪" [--tmdb 123] [--delete-junk] [--dry-run]
    """
    pos = [a for a in args if not a.startswith("--")]

    def opt(name, default=""):
        if name in args:
            i = args.index(name)
            return args[i + 1] if i + 1 < len(args) else default
        return default

    if not pos:
        die("用法：python mfetch.py fix <任务> --under \"目录名片段\" [--tmdb N] [--delete-junk] [--dry-run]")
    task_key = pos[0]
    under = opt("--under").strip()
    tmdb_arg = re.sub(r"\D", "", opt("--tmdb"))
    to_task = opt("--to-task").strip()
    delete_junk = "--delete-junk" in args
    if delete_junk:
        # 用户 2026-11-29 定规：网盘一律不删除，垃圾文件只能挪进 _junk。
        warn("--delete-junk 已废弃：网盘不做删除操作，垃圾文件改为移动到 _junk/")
        delete_junk = False
    dry = "--dry-run" in args

    lp = LitePan()
    lp.login()
    task = lp.task(task_key)
    wtype = resolve_type(opt("--type")) if opt("--type") else _type_of_task(task)
    if not wtype:
        die("未知作品类型：%s" % opt("--type"))
    kind = WORK_TYPES[wtype]["tmdb"]
    head("mfetch fix · %s / %s  [%s]" % (task["name"], under or "(任务根)", WORK_TYPES[wtype]["label"]))

    # ---- 1. 定位目标目录（列出任务根，按名字片段或 tmdb id 匹配）
    segs = split_under(under, task)
    parent, _ = ensure_dir(lp, task, segs[:-1], create=False) if len(segs) > 1 else (task["parent_id"], "")
    if parent is None:
        die("目录不存在：%s" % under)
    items = lp.list_dir(task["account_id"], parent, force=True)
    want = segs[-1] if segs else ""
    hits = [i for i in items if i.get("is_dir") and want and want in (i.get("name") or "")]
    if not hits and tmdb_arg:
        hits = [i for i in items if i.get("is_dir") and ("tmdbid-%s" % tmdb_arg) in (i.get("name") or "")]
    if not hits and not want:
        die("--under 不能为空：fix 必须指定要修哪个目录")
    if not hits:
        near = [i.get("name") for i in items if i.get("is_dir")][:8]
        die("任务 %s 下找不到包含 %r 的目录。相近的：%s" % (task["name"], want, "、".join(near)))
    if len(hits) > 1:
        warn("匹配到 %d 个目录，取第一个：%s" % (len(hits), " / ".join(h.get("name") for h in hits[:4])))
    folder = hits[0]
    fid = folder["id"]
    old_name = folder.get("name") or ""

    # ---- 2. TMDB 元数据（目录名里带 tmdbid 就以它为准）
    m = re.search(r"tmdbid-(\d+)", old_name)
    tmdb = tmdb_arg or (m.group(1) if m else "")
    if not tmdb:
        die("这个目录名里没有 [tmdbid-N]，请用 --tmdb 指定")
    meta = tmdb_detail(tmdb, kind)
    if not meta:
        die("拿不到 TMDB 元数据，无法按规范命名（检查 TMDB 连通性）")
    new_name = canonical_dir_name(meta, tmdb)
    info("TMDB：%s / %s / %s" % (meta.get("name"), meta.get("original") or "-", meta.get("year") or "-"))

    actions = []
    # ---- 2.5 换到正确的任务（例如电影误落进 tv@115）
    if to_task and to_task != task["name"]:
        tgt = find_task(lp, to_task)
        if not tgt:
            die("没有任务 %r" % to_task)
        actions.append({"op": "move", "from": task["name"], "to": tgt["name"]})
        if not dry:
            d = lp.post("/api/files/move", {"account_id": task["account_id"],
                                            "file_ids": [str(fid)],
                                            "target_parent_id": str(tgt["parent_id"])})
            if not d.get("success"):
                die("移动到 %s 失败：%s" % (tgt["name"], d.get("message")))
            ok("已移到 %s（%s）" % (tgt["name"], tgt.get("path") or ""))
        else:
            info("预演：移到 %s（%s）" % (tgt["name"], tgt.get("path") or ""))
        task = tgt

    # ---- 3. 目录改名
    if new_name and new_name != old_name:
        actions.append({"op": "rename-dir", "from": old_name, "to": new_name})
        if not dry:
            if _rename(lp, task["account_id"], fid, new_name):
                ok("目录 → %s" % new_name)
        else:
            info("预演：目录 → %s" % new_name)
    else:
        info("目录名已合规：%s" % old_name)

    # ---- 4. 逐个文件改名 + 挑垃圾
    files = []
    stack = [(fid, "")]
    while stack:
        cur, rel = stack.pop()
        for it in lp.list_dir(task["account_id"], cur, force=True):
            if it.get("is_dir"):
                if (it.get("name") or "") == JUNK_DIR:
                    continue
                stack.append((it["id"], rel + "/" + it["name"]))
            else:
                files.append({"id": it["id"], "name": it["name"], "rel": rel,
                              "size": it.get("size") or 0})

    junk, videos = [], []
    for f in files:
        (junk if is_junk(f["name"], f["size"]) else videos).append(f)

    for f in videos:
        stem, ext = os.path.splitext(f["name"])
        m2 = SEASON_EP_RE.search(stem)
        if SEASON_EP_RE.search(f["name"]) and meta.get("kind") != "movie":
            s, e = int(m2.group(1)), int(m2.group(2))
            q = QUALITY_RE.search(stem)
            tail = stem[q.start():] if q else ""
            tag = "S%02dE%02d" % (s, e)
            parts = [p for p in (meta["name"], meta.get("original") if meta.get("original") != meta["name"] else "",
                                 meta.get("year") or "", tag, tail) if p]
            new_file = ".".join(parts) + ext
        else:
            new_file = spec_video_name(meta, f["name"])
        if new_file == f["name"]:
            info("文件已合规：%s" % f["name"])
            continue
        actions.append({"op": "rename-file", "from": f["name"], "to": new_file})
        if not dry:
            if _rename(lp, task["account_id"], f["id"], new_file):
                ok("文件 → %s" % new_file)
        else:
            info("预演：文件 → %s" % new_file)

    if junk:
        names = [j["name"] for j in junk]
        keep = "--keep-junk" in args
        # 网盘永不删除（用户 2026-11-29 定规）：只有「保留原样」和「挪进 _junk」两种处理。
        actions.append({"op": "junk", "names": names, "count": len(junk),
                        "mode": "keep" if keep else "move"})
        if keep:
            info("保留 %d 个非视频/广告文件：%s" % (len(junk), "、".join(names[:4])))
        else:
            n = move_junk(lp, task, new_name or old_name, junk, dry=dry)
            if n and not dry:
                info("已挪到 %s/%s/，媒体库扫描不会带上它们" % (JUNK_DIR, new_name or old_name))

    emit("fix", task=task["name"], tmdb=tmdb, dir_from=old_name, dir_to=new_name,
         actions=actions, dry=dry, junk=len(junk))
    if actions and not dry:
        info("改名后要让 strm 跟上：python mfetch.py sync %s --under \"%s\"" % (task["name"], new_name))
    emit("result", ok=True, action="fix", task=task["name"], tmdb=tmdb,
         dir=old_name, new_dir=new_name, actions=len(actions), junk=len(junk), dry=dry)
    return 0

def _suggest_target(tmdb):
    return "/Media/TV Shows/<剧名> (年份) [tmdbid-%s]/Season XX" % tmdb


def quark_cli():
    """定位夸克网盘 skill 的 CLI 入口。"""
    cand = [
        os.path.expanduser("~/.workbuddy/skills/quarkclouddrive/scripts/quark-drive.cjs"),
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     ".workbuddy/skills/quarkclouddrive/scripts/quark-drive.cjs"),
    ]
    for p in cand:
        if os.path.exists(p):
            return p
    return None


def _norm_quark_path(p):
    """修正 Git Bash 的 POSIX→Windows 路径转换。

    MSYS 会把 `/Media/TV Shows/x` 这种以斜杠开头的参数改写成
    `C:/Program Files/Git/Media/TV Shows/x` 再传给原生程序，
    这里把盘内根目录之前的部分裁掉。
    """
    if not p:
        return p
    for root in ("/Media/", "/MEDIA/"):
        i = p.find(root)
        if i > 0:
            return p[i:]
    return p


def _land_share(share, to_path, passcode, dry):
    """走夸克网盘 skill 的 saveas 转存分享链接。

    依赖：~/.workbuddy/skills/quarkclouddrive 已安装并完成授权。
    目标目录用 --to 传夸克内的完整路径，例如
      "/Media/TV Shows/鱿鱼游戏 (오징어 게임) (2021) [tmdbid-93405]/Season 01"
    """
    import subprocess

    cli = quark_cli()
    if not cli:
        err("没找到夸克网盘 CLI：~/.workbuddy/skills/quarkclouddrive/scripts/quark-drive.cjs")
        info("先安装 skill 并授权：bash ~/.workbuddy/skills/quarkclouddrive/scripts/install.sh")
        return {"ok": False, "reason": "no-cli"}

    if not to_path:
        warn("缺少 --to 目标目录。夸克转存必须指定落到哪，否则会进默认位置，LitePan 扫不到")
        info("用法：--share \"%s\" --to \"%s\"" % (share, _suggest_target("xxx")))
        info("也可以先 ls 一下确认季目录存在：python mfetch.py ls tv@qk \"<剧名> [tmdbid-...]\"")
        info("提示：Git Bash 下建议用 MSYS_NO_PATHCONV=1 前缀，或把路径写成 //Media/... 避免被改写")
        return {"ok": False, "reason": "no-target"}

    to_path = _norm_quark_path(to_path)

    cmd = ["node", cli, "saveas", "--url", share, "--to-pdir-path", to_path,
           "--session-input", "mfetch: transfer share into library",
           "--session-id", "mfetch-%d" % int(time.time())]
    if passcode:
        cmd += ["--passcode", passcode]
    info("执行：node quark-drive.cjs saveas --url %s --to-pdir-path %s" % (share[:46], to_path))
    if dry:
        warn("--dry-run：不实际提交转存")
        return {"ok": True, "dry": True, "to": to_path}

    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=300)
    except Exception as e:
        err("调用夸克 CLI 失败：%s" % e)
        return {"ok": False, "reason": "spawn-failed", "error": str(e)}

    lines = [l for l in (p.stdout or "").splitlines() if l.strip().startswith("{")]
    body = None
    for l in lines:
        try:
            j = json.loads(l)
        except Exception:
            continue
        if j.get("type") == "result" or "code" in j:
            body = j
    if not body:
        err("CLI 没有返回可解析结果")
        info((p.stdout or p.stderr or "")[:400])
        return {"ok": False, "reason": "unparsable"}
    if body.get("code") == 0:
        ok("转存成功：%s" % body.get("msg", ""))
        data = body.get("data") or {}
        if data.get("save_path"):
            info("落盘位置：%s" % data["save_path"])
        info("接着跑：python mfetch.py sync tv@qk --under \"<剧名> [tmdbid-...]\"")
        return {"ok": True, "path": data.get("save_path") or to_path,
                "message": body.get("msg") or ""}
    err("转存失败 code=%s：%s" % (body.get("code"), body.get("msg")))
    if "未授权" in str(body.get("msg")) or "认证" in str(body.get("msg")):
        info("先授权：node %s login" % cli)
    return {"ok": False, "code": body.get("code"), "message": body.get("msg") or ""}


def _land_magnet(magnet, tmdb, dry, wtype="tv", meta=None, to=""):
    """115 离线落盘。必须按作品类型选任务、按规范建目录，否则会进错库（曾把电影塞进 TV Shows）。"""
    W = WORK_TYPES.get(wtype, WORK_TYPES[DEFAULT_TYPE])
    lp = LitePan()
    lp.login()
    cap = lp.get("/api/files/offline-download/capabilities", account_id=1)
    if not (cap.get("data") or {}).get("supported"):
        die("115 账号不支持离线下载：%s" % cap.get("message"))
    info("115 离线能力：magnet=%s  batch=%s" % (
        "magnet" in (cap["data"].get("url_schemes") or []),
        cap["data"].get("supports_batch_urls")))

    task = find_task(lp, W["task"])
    if not task:
        task = find_task(lp, TASK_FALLBACK)
        warn("没有 %r 任务，暂落到 %r（会进错媒体库，请先建任务）" % (W["task"], TASK_FALLBACK))
    if not task:
        die("找不到 115 上的任务 %r，也没有兜底 %r" % (W["task"], TASK_FALLBACK))
    info("落盘任务：%s（根 %s）" % (task["name"], task.get("path") or task["parent_id"]))

    segs = split_under(to, task) if to else []
    if not segs:
        segs = [canonical_dir_name(meta, tmdb)] if meta else []
    if not segs or not segs[0]:
        die("没有 TMDB 元数据推不出目录名；用 --to 指定目标目录")
    fid, disp = ensure_dir(lp, task, segs, create=not dry)
    if dry:
        warn("--dry-run：不提交（目录会是 %s）" % disp)
        return {"ok": True, "dry": True, "task": task["name"], "to": disp}
    info("目标目录：%s  fid=%s" % (disp, str(fid)[:14]))

    info("提交磁力（file_name 留空由 115 解析）")
    body = {"account_id": 1, "provider_kind": "native", "urls": [magnet],
            "file_name": "", "target_parent_id": str(fid), "target_display_path": disp}
    d = lp.post("/api/files/offline-download/urls", body)
    if d.get("success"):
        data = d.get("data") or {}
        ok("已提交：task_id=%s status=%s" % (data.get("task_id"), data.get("status")))
        info("115 秒传通常 10–30 秒。下完后跑 fix 把文件名改成规范格式：")
        info("  python mfetch.py sync %s --under \"%s\"" % (task["name"], segs[-1]))
        info("  python mfetch.py fix  %s --under \"%s\"" % (task["name"], segs[-1]))
        return {"ok": True, "task": task["name"], "to": disp, "data": data}
    err("提交失败：%s" % d.get("message"))
    return {"ok": False, "message": d.get("message") or "", "to": disp}


# ---------------------------------------------------------------- 命令：verify

def cmd_verify(args):
    pos = [a for a in args if not a.startswith("--")]
    if not pos:
        die("用法：python mfetch.py verify <tmdbid>")
    tmdb = pos[0]
    expect = {}
    if "--expect" in args:
        expect = parse_expect(args[args.index("--expect") + 1])
    jf = Jellyfin()
    series = jf.find(tmdb)
    if not series:
        if JSON_MODE:
            emit("verify", tmdb=tmdb, series=[], total=0, expect=expect, checks=[],
                 ok=False, reason="not-found")
            return 2
        head("Jellyfin 核对 · tmdb:%s" % tmdb)
        err("Jellyfin 里没有 tmdb:%s 的记录" % tmdb)
        return 2
    eps = jf.all_episodes()
    rows = []
    total = 0
    for s in series:
        sc = jf.season_counts(s["Id"], eps)
        n = sum(sc.values())
        total += n
        rows.append({"id": s["Id"], "name": s.get("Name"), "year": s.get("ProductionYear"),
                     "path": s.get("Path") or "", "episodes": n,
                     "seasons": {"S%02d" % (k if k >= 0 else 0): v for k, v in sorted(sc.items())}})
    checks = []
    passed = True
    if expect:
        for k in sorted(expect):
            got = 0
            for s in series:
                sc = jf.season_counts(s["Id"], eps)
                got += sc.get(int(k[1:]), 0)
            good = got >= expect[k]
            passed = passed and good
            checks.append({"season": k, "want": expect[k], "have": got, "ok": good})
    if JSON_MODE:
        emit("verify", tmdb=tmdb, series=rows, total=total, expect=expect,
             checks=checks, ok=passed, duplicates=len(series))
        return 0 if passed else 4

    head("Jellyfin 核对 · tmdb:%s" % tmdb)
    for r in rows:
        info("%s (%s)" % (r["name"], r["year"]))
        info("   路径：%s" % (r["path"] or "-"))
        info("   分集：%d  [%s]" % (r["episodes"],
                                   " ".join("%s:%d" % kv for kv in r["seasons"].items())))
    print()
    if len(series) > 1:
        warn("同一 tmdb 出现 %d 条记录（跨源/跨目录），Jellyfin 无合并功能" % len(series))
    ok("合计 %d 集" % total)
    for c in checks:
        mark = "OK" if c["ok"] else "缺 %d" % (c["want"] - c["have"])
        info("   %s 期望 %d 现有 %d → %s" % (c["season"], c["want"], c["have"], mark))
    if expect:
        info("   期望合计 %d / 实际 %d" % (sum(expect.values()), total))
    return 0 if passed else 4


# ---------------------------------------------------------------- 命令：doctor

def cmd_doctor(args):
    checks = []
    if not JSON_MODE:
        head("连通性体检")
    lp = LitePan()
    if not LP:
        checks.append({"name": "LitePan", "target": "", "ok": False,
                       "detail": "未配置 LITEPAN_URL / services.json litepan.url"})
        if not JSON_MODE:
            err("LitePan —— 未配置地址：设环境变量 LITEPAN_URL，或在本机 services.json 的 litepan.url 填写")
        emit("doctor", checks=checks, state=STATE_DIR, ok=False)
        return 1
    try:
        lp.login()
        ts = lp.tasks()
        checks.append({"name": "LitePan", "target": LP, "ok": True,
                       "detail": "登录成功，%d 个任务" % len(ts)})
        if not JSON_MODE:
            ok("LitePan %s —— 登录成功，%d 个任务" % (LP, len(ts)))
    except SystemExit:
        checks.append({"name": "LitePan", "target": LP, "ok": False, "detail": "不可用"})
        if not JSON_MODE:
            err("LitePan %s —— 不可用" % LP)
        emit("doctor", checks=checks, state=STATE_DIR, ok=False)
        return 1
    try:
        if not JF:
            raise RuntimeError("未配置：设环境变量 JELLYFIN_URL，或 services.json 的 jellyfin.url")
        jf = Jellyfin()
        s = jf.all_series()
        checks.append({"name": "Jellyfin", "target": JF, "ok": True,
                       "detail": "%d 部剧" % len(s)})
        if not JSON_MODE:
            ok("Jellyfin %s —— %d 部剧" % (JF, len(s)))
    except Exception as e:
        checks.append({"name": "Jellyfin", "target": JF, "ok": False, "detail": str(e)})
        if not JSON_MODE:
            err("Jellyfin %s —— %s" % (JF, e))
    try:
        if not PS:
            raise RuntimeError("未配置：设环境变量 PANSOU_URL，或 services.json 的 pansou.url")
        r = urllib.request.urlopen(PS + "/api/search?" + urllib.parse.urlencode({"kw": "test"}), timeout=40)
        checks.append({"name": "pansou", "target": PS, "ok": True, "detail": "HTTP %s" % r.status})
        if not JSON_MODE:
            ok("pansou %s —— HTTP %s" % (PS, r.status))
    except Exception as e:
        checks.append({"name": "pansou", "target": PS, "ok": False, "detail": str(e)})
        if not JSON_MODE:
            err("pansou %s —— %s" % (PS, e))
    if TMDB_KEY or TMDB_BEARER:
        m = tmdb_seasons("93405")
        if m:
            checks.append({"name": "TMDB", "target": TMDB_HOSTS[0], "ok": True, "detail": "可用"})
            if not JSON_MODE:
                ok("TMDB —— 可用")
        else:
            checks.append({"name": "TMDB", "target": TMDB_HOSTS[0], "ok": False,
                           "detail": "不可用（网络不通或 key 无效）"})
            if not JSON_MODE:
                warn("TMDB —— 不可用（网络不通或 key 无效），add 请改用 --expect")
    else:
        checks.append({"name": "TMDB", "target": TMDB_HOSTS[0], "ok": False,
                       "detail": "未配置 TMDB_API_KEY"})
        if not JSON_MODE:
            warn("TMDB —— 未配置 TMDB_API_KEY（add 需用 --expect）")
    state_files = []
    if os.path.isdir(STATE_DIR):
        for f in sorted(os.listdir(STATE_DIR)):
            p = os.path.join(STATE_DIR, f)
            state_files.append({"name": f, "size": os.path.getsize(p),
                                "mtime": datetime.fromtimestamp(os.path.getmtime(p)).strftime("%m-%d %H:%M")})
    if JSON_MODE:
        emit("doctor", checks=checks, state=STATE_DIR, state_files=state_files,
             ok=all(c["ok"] for c in checks))
        return 0
    print()
    info("状态目录：%s" % STATE_DIR)
    if state_files:
        for f in state_files:
            info("   %-28s %.1f KB  %s" % (f["name"], f["size"] / 1024.0, f["mtime"]))
    else:
        info("   尚未建立快照")
    return 0


# ---------------------------------------------------------------- 入口

def main():
    global JSON_MODE
    if len(sys.argv) < 2:
        print(__doc__)
        return
    JSON_MODE = "--json" in sys.argv
    cmd, args = sys.argv[1], sys.argv[2:]
    table = {
        "tasks": cmd_tasks, "ls": cmd_ls, "delta": cmd_delta,
        "sync": cmd_sync, "add": cmd_add, "verify": cmd_verify,
        "doctor": cmd_doctor, "fix": cmd_fix,
    }
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return
    fn = table.get(cmd)
    if not fn:
        if JSON_MODE:
            emit("fatal", text="未知命令：%s" % cmd, code=2)
        else:
            print("未知命令：%s\n" % cmd)
            print(__doc__)
        sys.exit(2)
    try:
        rc = fn(args)
        emit("done", rc=rc or 0, cmd=cmd)
        sys.exit(rc or 0)
    except KeyboardInterrupt:
        emit("fatal", text="已中断", code=130)
        if not JSON_MODE:
            print("\n已中断")
        sys.exit(130)


if __name__ == "__main__":
    main()
