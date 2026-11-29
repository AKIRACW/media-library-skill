"""数据源适配器：先支持本地/UNC，云端（LitePan）适配后续接入。

约定：所有路径都是「媒体库根」下的相对路径（POSIX 风格），与 mfetch/WebUI 一致。
写入动作一律禁止覆盖：目标已存在就抛 SourceConflict。
"""

from __future__ import annotations

import os
import posixpath
import shutil
from pathlib import Path
from typing import Optional

import rules


class SourceError(RuntimeError):
    pass


class SourceConflict(SourceError):
    pass


class SourceNotFound(SourceError):
    pass


def _norm(rel: str) -> str:
    rel = str(rel or "").replace("\\", "/").strip("/")
    return rel


# 云端类型 → (LitePan driver_type 集合, 账号名关键字)。
# 百度网盘在 LitePan 里的 driver_type 实测为 baidu_open（2026-11-28 AZBD 账号）。
CLOUD_ACCOUNTS = {
    "115": ({"115_open", "115"}, ("115",)),
    "quark": ({"quark"}, ("夸克", "quark")),
    "baidu": ({"baidu_open", "baidu", "bdpan"}, ("百度", "baidu", "bd")),
}


class LocalSource:
    kind = "local"

    def __init__(self, root: str):
        self.root = Path(root).resolve()

    # ------------------------------------------------------------ 读

    def _abs(self, rel: str) -> Path:
        rel = _norm(rel)
        if rel.startswith("../") or "/../" in rel or rel == "..":
            raise SourceError(f"路径越界：{rel}")
        p = (self.root / rel).resolve()
        if self.root != p and self.root not in p.parents:
            raise SourceError(f"路径越界：{rel}")
        return p

    def exists(self, rel: str) -> bool:
        return self._abs(rel).exists()

    def list_dir(self, rel: str) -> list[dict]:
        p = self._abs(rel)
        if not p.is_dir():
            raise SourceNotFound(f"目录不存在：{rel}")
        out = []
        with os.scandir(p) as it:
            for ent in it:
                try:
                    st = ent.stat()
                except OSError:
                    continue
                out.append(
                    {
                        "name": ent.name,
                        "is_dir": ent.is_dir(follow_symlinks=False),
                        "size": 0 if ent.is_dir() else st.st_size,
                        "mtime": int(st.st_mtime),
                        "id": "",
                    }
                )
        out.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
        return out

    def walk(self, start: str = "Incoming", max_files: int = 6000, max_depth: int = 6) -> list[dict]:
        out: list[dict] = []
        stack = [(_norm(start), 0)]
        while stack:
            rel, depth = stack.pop()
            try:
                entries = self.list_dir(rel)
            except SourceError:
                continue
            for ent in entries:
                child = f"{rel}/{ent['name']}" if rel else ent["name"]
                if ent["is_dir"]:
                    if depth < max_depth:
                        stack.append((child, depth + 1))
                    continue
                out.append(
                    {"rel": child, "name": ent["name"], "size": ent["size"],
                     "dir": rel, "depth": depth, "id": ent.get("id") or ""}
                )
                if len(out) >= max_files:
                    return out
        return out

    def library_index(self) -> dict:
        from incoming import LIBRARY_TYPES, TYPE_DIR, norm_key

        tmdb_ids: set[str] = set()
        name_keys: set[str] = set()
        count = 0
        for t in LIBRARY_TYPES:
            base = TYPE_DIR.get(t)
            if not base:
                continue
            try:
                ents = self.list_dir(base)
            except SourceNotFound:
                continue
            for ent in ents:
                if not ent["is_dir"]:
                    continue
                count += 1
                import re
                m = re.search(r"\[tmdbid-(\d+)\]", ent["name"], re.I)
                if m:
                    tmdb_ids.add(m.group(1))
                key = norm_key(ent["name"])
                if key:
                    name_keys.add(key)
        return {"tmdb_ids": tmdb_ids, "name_keys": name_keys, "count": count}

    # ------------------------------------------------------------ 写

    def ensure_dir(self, rel: str) -> None:
        self._abs(rel).mkdir(parents=True, exist_ok=True)

    def move(self, src_rel: str, dst_rel: str) -> None:
        src, dst = self._abs(src_rel), self._abs(dst_rel)
        if not src.exists():
            raise SourceNotFound(f"源不存在：{src_rel}")
        if dst.exists():
            raise SourceConflict(f"目标已存在，禁止覆盖：{dst_rel}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))

    def rename(self, rel: str, new_name: str) -> None:
        if "/" in new_name or "\\" in new_name:
            raise SourceError("new_name 不能含路径分隔符")
        src = self._abs(rel)
        if not src.exists():
            raise SourceNotFound(f"源不存在：{rel}")
        dst = src.with_name(new_name)
        if dst.exists():
            raise SourceConflict(f"目标已存在，禁止覆盖：{new_name}")
        src.rename(dst)

    def remove_empty_dir(self, rel: str) -> bool:
        p = self._abs(rel)
        if not p.is_dir():
            return False
        try:
            p.rmdir()
            return True
        except OSError:
            return False

    def cleanup_empty_parents(self, rel: str, stop_at: str = "Incoming") -> list[str]:
        removed: list[str] = []
        stop = _norm(stop_at)
        cur = posixpath.dirname(_norm(rel))
        while cur and cur != stop and cur.startswith(stop + "/"):
            if not self.remove_empty_dir(cur):
                break
            removed.append(cur)
            cur = posixpath.dirname(cur)
        return removed

    def quarantine(self, rel: str, flow: str = "Incoming", scope: str = "") -> str:
        return rules.quarantine_path(flow, scope, _norm(rel))


class CloudSource:
    """LitePan 云盘数据源（115 / 夸克），当前只读：枚举 + 分析，不写。

    依赖 `deploy/mfetch/mfetch.py` 的 LitePan 客户端（复用其登录与 cookie）。
    账号按 driver_type 选：115_open → 115，quark → 夸克；媒体库根优先找名为
    `MEDIA` / `Media` 的顶层目录，找不到则用账号根。
    """

    def __init__(self, kind: str):
        self.kind = kind.lower()
        self._lp = None
        self._account = None
        self._media_fid = None

    # ---- 连接

    @property
    def lp(self):
        if self._lp is None:
            import sys
            from pathlib import Path as _P
            mfetch_dir = _P(__file__).resolve().parent.parent / "deploy" / "mfetch"
            if str(mfetch_dir) not in sys.path:
                sys.path.insert(0, str(mfetch_dir))
            import mfetch  # type: ignore
            lp = mfetch.LitePan()
            lp.login()
            self._lp = lp
        return self._lp

    def _pick_account(self) -> int:
        if self._account is not None:
            return self._account
        d = self.lp.get("/api/admin/accounts")
        if not d.get("success"):
            raise SourceError(f"取账号失败：{d.get('message')}")
        want = CLOUD_ACCOUNTS.get(self.kind)
        if not want:
            raise SourceError(f"未知云端类型：{self.kind}")
        drivers, aliases = want
        for acc in d.get("data") or []:
            dtype = str(acc.get("driver_type") or "").lower()
            name = str(acc.get("name") or "")
            if dtype in drivers or any(a.lower() in name.lower() for a in aliases):
                self._account = int(acc["id"])
                return self._account
        raise SourceError(f"没有可用的 {self.kind} 账号")

    def _root_fid(self) -> str:
        if self._media_fid is not None:
            return self._media_fid
        aid = self._pick_account()
        root = self.lp.list_dir(aid, "", force=True)
        media = [i for i in root if i.get("is_dir") and str(i.get("name", "")).lower() in ("media", "media库")]
        self._media_fid = str(media[0]["id"]) if media else ""
        return self._media_fid

    def _is_root_item(self, item) -> bool:
        """百度网盘返回的是路径式 fid（/Media/Incoming）：没有 name 时用路径末段判断是否顶层媒体库。"""
        name = str(item.get("name") or "").strip()
        if name:
            return True
        raw = str(item.get("id") or "").replace("\\", "/").rstrip("/")
        return posixpath.basename(raw).lower() in ("media", "media库")

    def _resolve(self, rel: str) -> str:
        aid = self._pick_account()
        cur = self._root_fid()
        walked = []
        for seg in [s for s in str(rel).replace("\\", "/").split("/") if s]:
            walked.append(seg)
            items = self.lp.list_dir(aid, cur, force=True)
            hit = [i for i in items if i["name"] == seg]
            if not hit:
                near = [i["name"] for i in items if seg[:4] and seg[:4] in i["name"]][:5]
                raise SourceNotFound(f"目录 {'/'.join(walked[:-1]) or '(根)'} 下找不到 {seg!r}"
                                     + (f"；相近：{'、'.join(near)}" if near else ""))
            cur = str(hit[0]["id"])
        return cur

    # ---- 只读接口（与 LocalSource 同名）

    def exists(self, rel: str) -> bool:
        try:
            self._resolve(rel)
            return True
        except Exception:
            return False

    def list_dir(self, rel: str) -> list[dict]:
        aid = self._pick_account()
        items = self.lp.list_dir(aid, self._resolve(rel), force=True)
        out = []
        for it in items:
            out.append({"name": it["name"], "is_dir": bool(it.get("is_dir")),
                        "size": int(it.get("size") or 0), "id": str(it.get("id") or "")})
        return out

    def walk(self, start: str = "Incoming", max_files: int = 6000, max_depth: int = 6) -> list[dict]:
        aid = self._pick_account()
        root = self._resolve(start)
        files = self.lp.walk(aid, root, root_label=start, max_dirs=max(64, max_files // 50))
        out = []
        for rel, meta in files.items():
            out.append({"rel": rel, "name": posixpath.basename(rel),
                        "size": int(meta.get("size") or 0), "is_dir": False})
            if len(out) >= max_files:
                break
        return out

    def library_index(self) -> dict:
        from incoming import TYPE_DIR, norm_key
        import re
        aid = self._pick_account()
        tmdb_ids: set[str] = set()
        name_keys: set[str] = set()
        count = 0
        type_names = {str(v).lower() for v in TYPE_DIR.values() if v and "/" not in str(v)}
        for ent in self.list_dir(""):
            if not ent["is_dir"] or str(ent["name"]).lower() not in type_names:
                continue
            for sub in self.list_dir(ent["name"]):
                if not sub["is_dir"]:
                    continue
                count += 1
                m = re.search(r"\[tmdbid-(\d+)\]", sub["name"], re.I)
                if m:
                    tmdb_ids.add(m.group(1))
                key = norm_key(sub["name"])
                if key:
                    name_keys.add(key)
        return {"tmdb_ids": tmdb_ids, "name_keys": name_keys, "count": count}

    # ---- 写操作（先建目录、禁覆盖；115 删除/移动有异步延迟）

    def _fid(self, rel: str) -> str:
        return self._resolve(rel)

    def _name(self, rel: str) -> str:
        return posixpath.basename(str(rel).replace("\\", "/").rstrip("/"))

    def ensure_dir(self, rel: str) -> str:
        import time
        aid = self._pick_account()
        segs = [s for s in str(rel).replace("\\", "/").split("/") if s]
        cur = self._root_fid()
        walked = []
        for seg in segs:
            walked.append(seg)
            items = self.lp.list_dir(aid, cur, force=True)
            hit = [i for i in items if i.get("is_dir") and i["name"] == seg]
            if hit:
                cur = str(hit[0]["id"])
                continue
            d = self.lp.post("/api/files/create-folder",
                             {"account_id": aid, "parent_id": str(cur), "name": seg})
            if not d.get("success"):
                raise SourceError(f"建目录失败 {'/'.join(walked)}：{d.get('message')}")
            items = self.lp.list_dir(aid, cur, force=True)
            hit = [i for i in items if i.get("is_dir") and i["name"] == seg]
            if not hit:
                raise SourceError(f"建目录后仍找不到 {'/'.join(walked)}")
            cur = str(hit[0]["id"])
            time.sleep(0.3)
        return cur

    def move(self, src_rel: str, dst_rel: str) -> None:
        import time
        aid = self._pick_account()
        src = str(src_rel).replace("\\", "/").strip("/")
        dst = str(dst_rel).replace("\\", "/").strip("/")
        if src.lower() == dst.lower():
            return
        if self.exists(dst):
            raise SourceConflict(f"目标已存在，禁止覆盖：{dst_rel}")
        parent = posixpath.dirname(dst)
        target_fid = self.ensure_dir(parent) if parent else self._root_fid()
        src_fid = self._fid(src)
        d = self.lp.post("/api/files/move",
                         {"account_id": aid, "file_ids": [src_fid],
                          "target_parent_id": str(target_fid)})
        if not d.get("success"):
            raise SourceError(f"移动失败 {src_rel} -> {dst_rel}：{d.get('message')}")
        name = posixpath.basename(src)
        want = posixpath.basename(dst)
        if name != want:
            # 百度/115 的部分驱动用「路径」当 file_id，移动后旧 id 立刻失效（百度报 12 未知错误），
            # 必须按移动后的新路径重新取 id 再改名。
            moved = f"{parent}/{name}" if parent else name
            new_fid = src_fid
            try:
                new_fid = self._fid(moved)
            except Exception:
                new_fid = src_fid
            d = self.lp._req("PUT", "/api/files/rename",
                             body={"account_id": aid, "file_id": new_fid, "new_name": want})
            if not d.get("success"):
                raise SourceError(f"移动后改名失败 {dst_rel}：{d.get('message')}")
        time.sleep(0.6)
        if not self.exists(dst):
            # 115 偶发 990019：稍后确认一次
            time.sleep(1.2)
            if not self.exists(dst):
                raise SourceError(f"移动后未在目标找到：{dst_rel}")

    def rename(self, rel: str, new_name: str) -> None:
        if "/" in new_name or "\\" in new_name:
            raise SourceError("new_name 不能含路径分隔符")
        aid = self._pick_account()
        path = str(rel).replace("\\", "/").strip("/")
        parent = posixpath.dirname(path)
        dst = f"{parent}/{new_name}" if parent else new_name
        if self.exists(dst):
            raise SourceConflict(f"目标已存在，禁止覆盖：{new_name}")
        d = self.lp._req(
            "PUT", "/api/files/rename",
            body={"account_id": aid, "file_id": self._fid(path), "new_name": new_name})
        if not d.get("success"):
            raise SourceError(f"改名失败 {rel} -> {new_name}：{d.get('message')}")

    def remove_dir(self, rel: str) -> bool:
        """空目录**不删除**：整体挪到 `_junk/<原路径>` 保留结构（用户 2026-11-29 定规）。

        云端删除接口在 115 上本来也常失败（`990003 操作失败`），统一改成搬运既稳妥又可回滚。"""
        items = self.list_dir(rel)
        if items:
            return False
        path = str(rel).replace("\\", "/").strip("/")
        junk = rules.QUARANTINE_ROOT + "/" + path
        if self.exists(junk):
            return False
        self.move(path, junk)
        return True

    def cleanup_empty_parents(self, rel: str, stop_at: str = "Incoming") -> list[str]:
        """把搬空后的父目录收进 `_junk/`（不是删除，可回滚）。"""
        removed = []
        stop = stop_at
        cur = posixpath.dirname(str(rel).replace("\\", "/").strip("/"))
        while cur and cur != stop and cur.startswith(stop + "/"):
            try:
                if not self.remove_dir(cur):
                    break
            except SourceNotFound:
                # 多个文件共享同一父目录时，前一个已经搬走了；继续往上收
                cur = posixpath.dirname(cur)
                continue
            removed.append(cur)
            cur = posixpath.dirname(cur)
        return removed

    def quarantine(self, rel: str, flow: str = "Incoming", scope: str = "") -> str:
        tail = str(rel).replace("\\", "/").lstrip("/")
        if tail.startswith(flow + "/"):
            tail = tail[len(flow) + 1:]
        return rules.quarantine_path(flow, scope, tail)

    def open_source(self):
        return self


def open_source(root: str, ds: Optional[dict] = None):
    """按数据源选择适配器：本地/UNC 或 115/夸克（只读）。"""
    if ds:
        kind = ds.get("kind") if isinstance(ds, dict) else str(ds)
        return CloudSource(kind)
    return LocalSource(root)


__all__ = ["SourceError", "SourceConflict", "SourceNotFound", "LocalSource", "CloudSource", "open_source"]
