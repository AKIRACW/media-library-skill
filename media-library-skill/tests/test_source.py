import os
import tempfile
import unittest
from pathlib import Path

import source


class LocalSourceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "Incoming" / "Show" / "Season 01").mkdir(parents=True)
        (self.root / "Incoming" / "Show" / "Season 01" / "a.mkv").write_bytes(b"x" * 10)
        (self.root / "Incoming" / "Show" / "info.txt").write_text("junk", encoding="utf-8")
        self.src = source.LocalSource(str(self.root))

    def tearDown(self):
        self.tmp.cleanup()

    def test_walk(self):
        files = self.src.walk("Incoming")
        rels = sorted(f["rel"] for f in files)
        self.assertEqual(
            rels,
            ["Incoming/Show/Season 01/a.mkv", "Incoming/Show/info.txt"],
        )

    def test_move_and_conflict(self):
        self.src.move("Incoming/Show/Season 01/a.mkv", "TV Shows/Show/Season 01/a.mkv")
        self.assertTrue(self.src.exists("TV Shows/Show/Season 01/a.mkv"))
        (self.root / "Incoming" / "Show" / "Season 01" / "a.mkv").write_bytes(b"y")
        with self.assertRaises(source.SourceConflict):
            self.src.move("Incoming/Show/Season 01/a.mkv", "TV Shows/Show/Season 01/a.mkv")

    def test_rename(self):
        self.src.rename("Incoming/Show/Season 01/a.mkv", "b.mkv")
        self.assertTrue(self.src.exists("Incoming/Show/Season 01/b.mkv"))
        (self.root / "Incoming" / "Show" / "Season 01" / "a.mkv").write_bytes(b"z")
        with self.assertRaises(source.SourceConflict):
            self.src.rename("Incoming/Show/Season 01/a.mkv", "b.mkv")

    def test_cleanup_empty_parents(self):
        self.src.move("Incoming/Show/Season 01/a.mkv", "TV Shows/a.mkv")
        removed = self.src.cleanup_empty_parents("Incoming/Show/Season 01/a.mkv")
        self.assertIn("Incoming/Show/Season 01", removed)
        self.assertTrue(self.src.exists("Incoming"))
        self.assertTrue(self.src.exists("Incoming/Show/info.txt"))

    def test_path_traversal_blocked(self):
        with self.assertRaises(source.SourceError):
            self.src.list_dir("../")


if __name__ == "__main__":
    unittest.main()
