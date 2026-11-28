import unittest

import rules


class RulesTest(unittest.TestCase):
    def test_junk_classification(self):
        self.assertFalse(rules.is_junk("movie.mkv"))
        self.assertFalse(rules.is_junk("sub.zh-CN.srt"))
        self.assertFalse(rules.is_junk("poster.jpg"))
        self.assertFalse(rules.is_junk("fanart.png"))
        self.assertFalse(rules.is_junk("Season01-poster.jpg"))
        self.assertFalse(rules.is_junk("Show.S01E01-thumb.jpg"))
        self.assertTrue(rules.is_junk("Thumbs.db"))
        self.assertTrue(rules.is_junk("info.txt"))
        self.assertTrue(rules.is_junk("screenshot.jpg"))
        self.assertIn("系统/说明文件", rules.junk_reason("readme.txt"))

    def test_artwork(self):
        self.assertTrue(rules.is_artwork("poster.jpg"))
        self.assertTrue(rules.is_artwork("clearlogo.png"))
        self.assertTrue(rules.is_artwork("season 1-poster.jpg"))
        self.assertTrue(rules.is_artwork("剧名.S01E02-thumb.jpg"))
        self.assertFalse(rules.is_artwork("QQ截图.jpg"))

    def test_sanitize(self):
        self.assertEqual(rules.sanitize('a/b:c*d?e"f<g>h|i'), "abcdefghi")
        self.assertEqual(rules.sanitize_dot("A B  C"), "A.B.C")
        self.assertEqual(rules.sanitize_dot(".A..B."), "A.B")

    def test_episodes(self):
        p = rules.parse_episodes("Show.S01E03.1080p.mkv")
        self.assertEqual((p["season"], p["episodes"]), (1, [3]))
        self.assertEqual(p["code"], "S01E03")
        p = rules.parse_episodes("Show.S02E03E05.mkv")
        self.assertEqual(p["episodes"], [3, 4, 5])
        p = rules.parse_episodes("Show.S01E01-E02.mkv")
        self.assertEqual(p["code"], "S01E01-E02")
        self.assertIsNone(rules.parse_episodes("Show.2020.1080p.mkv"))

    def test_naming(self):
        meta = {"verified": True, "tmdb_id": 123, "localized_title": "银翼杀手 2099",
                "original_title": "Blade Runner 2099", "release_year": "2026"}
        self.assertEqual(rules.dir_name(meta), "银翼杀手 2099 (Blade Runner 2099) (2026) [tmdbid-123]")
        self.assertEqual(
            rules.episode_file_name(meta, 1, [1], "2160p.WEB-DL", ".mkv"),
            "银翼杀手.2099.Blade.Runner.2099.2026.S01E01.2160p.WEB-DL.mkv",
        )
        self.assertEqual(
            rules.movie_file_name(meta, "2160P.UHDRIP.AV1.OPUS.CHS", ".mkv"),
            "银翼杀手.2099.Blade.Runner.2099.2026.2160P.UHDRIP.AV1.OPUS.CHS.mkv",
        )
        self.assertIsNone(rules.dir_name({"verified": False}))

    def test_language(self):
        self.assertEqual(rules.subtitle_language("a.zh-CN.srt"), "zh-CN")
        self.assertEqual(rules.subtitle_language("a.chs.ass"), "zh-CN")
        self.assertEqual(rules.subtitle_language("a.cht.srt"), "zh-TW")
        self.assertEqual(rules.subtitle_language("a.en.srt"), "en")
        self.assertEqual(rules.subtitle_language("a.srt"), "unknown")
        self.assertEqual(rules.normalize_subtitle_suffix(".chs"), ".zh-CN")

    def test_quarantine(self):
        self.assertEqual(rules.quarantine_root("Incoming", ""), "_junk/Incoming")
        self.assertEqual(
            rules.quarantine_path("Organize", "abc123", "TV Shows/A/b.txt"),
            "_junk/Organize/abc123/TV Shows/A/b.txt",
        )

    def test_mfetch_spec(self):
        spec = rules.mfetch_spec()
        self.assertIn(".mkv", spec["video_ext"])
        self.assertIn("poster.jpg", spec["artwork_names"])
        self.assertEqual(spec["quarantine_root"], "_junk")

    def test_v22_name(self):
        self.assertTrue(rules.is_v22_file_name("银翼杀手.2026.2160p.mkv"))
        self.assertTrue(rules.is_v22_file_name("银翼杀手.2026.S01E01.2160p.mkv", "tv"))
        self.assertFalse(rules.is_v22_file_name("银翼杀手.S01E01.mkv", "tv"))


if __name__ == "__main__":
    unittest.main()
