import unittest

import source


class FakeLP:
    """内存版 LitePan：list/resolve/move/rename/create-folder/delete。"""

    def __init__(self):
        self.nodes = {"": {"id": "", "name": "", "is_dir": True, "parent": None}}
        self.seq = 0
        for name in ("MEDIA", "其它"):
            self._add(name, "", True)
        media = self.find("MEDIA")
        for name in ("TV Shows", "Movies", "Incoming"):
            self._add(name, media, True)

    # ---- 内部
    def _add(self, name, parent, is_dir, size=0):
        self.seq += 1
        fid = str(self.seq)
        self.nodes[fid] = {"id": fid, "name": name, "is_dir": is_dir,
                           "parent": parent, "size": size}
        return fid

    def find(self, name, parent=None):
        for n in self.nodes.values():
            if n["name"] == name and (parent is None or n["parent"] == parent):
                return n["id"]
        return None

    def children(self, parent):
        return [n for n in self.nodes.values() if n["parent"] == parent]

    def path_of(self, fid):
        parts = []
        while fid:
            n = self.nodes[fid]
            parts.append(n["name"])
            fid = n["parent"]
        return "/".join(reversed(parts))

    # ---- API
    def get(self, path):
        assert path == "/api/admin/accounts"
        return {"success": True, "data": [{"id": 1, "name": "AZ115", "driver_type": "115_open"}]}

    def list_dir(self, account_id, parent_id="", force=False):
        return [{"id": n["id"], "name": n["name"], "is_dir": n["is_dir"], "size": n["size"]}
                for n in self.children(parent_id)]

    def resolve(self, account_id, start_fid, subpath):
        cur = start_fid
        for seg in [s for s in subpath.split("/") if s]:
            hit = [n for n in self.children(cur) if n["name"] == seg]
            if not hit:
                raise RuntimeError(f"not found: {seg}")
            cur = hit[0]["id"]
        return cur, subpath

    def post(self, path, body=None, **q):
        body = body or {}
        if path == "/api/files/create-folder":
            self._add(body["name"], body["parent_id"], True)
            return {"success": True}
        if path == "/api/files/move":
            for fid in body["file_ids"]:
                self.nodes[fid]["parent"] = body["target_parent_id"]
            return {"success": True}
        return {"success": False, "message": "unknown"}

    def _req(self, method, path, query=None, body=None):
        body = body or {}
        if path == "/api/files/rename":
            self.nodes[body["file_id"]]["name"] = body["new_name"]
            return {"success": True}
        if path == "/api/files/delete":
            for fid in body["file_ids"]:
                if self.children(fid):
                    return {"success": False, "message": "not empty"}
                self.nodes.pop(fid, None)
            return {"success": True}
        return {"success": False}


class CloudSourceTest(unittest.TestCase):
    def make(self):
        s = source.CloudSource("115")
        s._lp = FakeLP()
        s._account = 1
        s._media_fid = s._lp.find("MEDIA")
        return s

    def test_library_index(self):
        lp = FakeLP()
        show = lp._add("剧 A (2020) [tmdbid-111]", lp.find("TV Shows", lp.find("MEDIA")), True)
        lp._add("电影 B (2019) [tmdbid-222]", lp.find("Movies", lp.find("MEDIA")), True)
        s = source.CloudSource("115")
        s._lp, s._account, s._media_fid = lp, 1, lp.find("MEDIA")
        lib = s.library_index()
        self.assertIn("111", lib["tmdb_ids"])
        self.assertIn("222", lib["tmdb_ids"])
        self.assertTrue(show)

    def test_ensure_move_rename(self):
        lp = FakeLP()
        s = source.CloudSource("115")
        s._lp, s._account, s._media_fid = lp, 1, lp.find("MEDIA")
        incoming = lp.find("Incoming")
        src_fid = lp._add("a.mkv", incoming, False, 10)
        s.ensure_dir("TV Shows/剧 A (2020) [tmdbid-111]/Season 01")
        s.move("Incoming/a.mkv", "TV Shows/剧 A (2020) [tmdbid-111]/Season 01/剧A.S01E01.mkv")
        self.assertEqual(lp.path_of(src_fid),
                         "MEDIA/TV Shows/剧 A (2020) [tmdbid-111]/Season 01/剧A.S01E01.mkv")
        s.rename("TV Shows/剧 A (2020) [tmdbid-111]/Season 01/剧A.S01E01.mkv",
                 "剧A.S01E01.2160p.mkv")
        self.assertEqual(lp.nodes[src_fid]["name"], "剧A.S01E01.2160p.mkv")

    def test_quarantine_path(self):
        lp = FakeLP()
        s = source.CloudSource("115")
        s._lp, s._account, s._media_fid = lp, 1, lp.find("MEDIA")
        src_fid = lp._add("info.txt", lp.find("Incoming"), False, 1)
        target = s.quarantine("Incoming/info.txt", "Incoming", "")
        self.assertEqual(target, "_junk/Incoming/info.txt")
        s.move("Incoming/info.txt", target)
        self.assertEqual(lp.path_of(src_fid), "MEDIA/_junk/Incoming/info.txt")

    def test_cleanup_shared_parent_twice(self):
        """同目录两个文件先后移动，第二次清理不应因目录已删而崩溃。"""
        lp = FakeLP()
        s = source.CloudSource("115")
        s._lp, s._account, s._media_fid = lp, 1, lp.find("MEDIA")
        incoming = lp.find("Incoming")
        pack = lp._add("某合集", incoming, True)
        lp._add("a.mkv", pack, False, 1)
        lp._add("b.mkv", pack, False, 2)
        s.ensure_dir("TV Shows/剧 B (2021) [tmdbid-333]/Season 01")
        s.move("Incoming/某合集/a.mkv", "TV Shows/剧 B (2021) [tmdbid-333]/Season 01/a.mkv")
        s.move("Incoming/某合集/b.mkv", "TV Shows/剧 B (2021) [tmdbid-333]/Season 01/b.mkv")
        self.assertEqual(s.cleanup_empty_parents("Incoming/某合集/a.mkv"), ["Incoming/某合集"])
        self.assertEqual(s.cleanup_empty_parents("Incoming/某合集/b.mkv"), [])


if __name__ == "__main__":
    unittest.main()
