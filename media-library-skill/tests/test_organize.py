import os
import tempfile
import unittest
from pathlib import Path

import mediactl


def touch(p: Path, data=b"x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


class OrganizeFixSubsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.season = self.root / "Show" / "Season 01"
        for ep in (25, 26, 27):
            touch(self.season / f"Show.S01E{ep:02d}.2160p.mkv")
        for ep in (49, 50, 51):
            touch(self.season / f"Show.S01E{ep:02d}.zh-CN.ass")
        self._old_home = os.environ.get("MEDIA_CONSOLE_HOME")
        os.environ["MEDIA_CONSOLE_HOME"] = str(self.root / "home")

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("MEDIA_CONSOLE_HOME", None)
        else:
            os.environ["MEDIA_CONSOLE_HOME"] = self._old_home
        self.tmp.cleanup()

    def names(self):
        return sorted(p.name for p in self.season.iterdir())

    def test_offset_apply(self):
        rc = mediactl.main(["organize", "fix-subs", "--root", str(self.root),
                            "--dir", "Show/Season 01", "--delta", "-24", "--apply"])
        self.assertEqual(rc, 0)
        names = self.names()
        self.assertIn("Show.S01E25.zh-CN.ass", names)
        self.assertIn("Show.S01E26.zh-CN.ass", names)
        self.assertIn("Show.S01E27.zh-CN.ass", names)
        self.assertNotIn("Show.S01E49.zh-CN.ass", names)

    def test_guard_blocks_bad_offset(self):
        rc = mediactl.main(["organize", "fix-subs", "--root", str(self.root),
                            "--dir", "Show/Season 01", "--delta", "-1", "--apply"])
        self.assertEqual(rc, 1)
        names = self.names()
        self.assertIn("Show.S01E49.zh-CN.ass", names)
        self.assertIn("Show.S01E50.zh-CN.ass", names)


if __name__ == "__main__":
    unittest.main()
