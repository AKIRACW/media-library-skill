import unittest
from datetime import date

import incoming


def entry(rel, size=1000):
    return {"rel": rel, "name": rel.rsplit("/", 1)[-1], "size": size}


SHOW = "Incoming/TV Shows/Show (2020) 2160p"


def series_entries():
    return [
        entry(f"{SHOW}/Season 01/Show.S01E01.2160p.WEB-DL.mkv"),
        entry(f"{SHOW}/Season 01/Show.S01E01.zh-CN.srt"),
        entry(f"{SHOW}/Season 01/Show.S01E01.nfo"),
        entry(f"{SHOW}/Season 01/Show.S01E01.jpg"),
        entry(f"{SHOW}/poster.jpg"),
        entry(f"{SHOW}/info.txt"),
    ]


def fake_verify(media_type, title, original, year):
    if title.lower().startswith("show"):
        return {"verified": True, "tmdb_id": 1, "localized_title": "剧名",
                "original_title": "Show", "release_year": "2020"}
    if "EVANGELION 1.11" in title.upper():
        return {"verified": True, "tmdb_id": 15137, "localized_title": "福音战士新剧场版：序",
                "original_title": "ヱヴァンゲリヲン新劇場版：序", "release_year": "2007"}
    if "EVANGELION 2.22" in title.upper():
        return {"verified": True, "tmdb_id": 22843, "localized_title": "福音战士新剧场版：破",
                "original_title": "ヱヴァンゲリヲン新劇場版：破", "release_year": "2009"}
    return {"verified": False, "status": "not_found", "reason": "未找到"}


class IncomingTest(unittest.TestCase):
    def test_strip_type_dir(self):
        self.assertEqual(incoming.strip_type_dir(["TV Shows", "剧", "Season 01"]), ["剧", "Season 01"])
        self.assertEqual(incoming.strip_type_dir(["剧", "Season 01"]), ["剧", "Season 01"])
        self.assertEqual(incoming.strip_type_dir(["TV Shows", "x"]), ["TV Shows", "x"])

    def test_parse_work_name_strips_release_tail(self):
        info = incoming.parse_work_name("Blade Runner 2099 (2026) 2160p.WEB-DL.H265")
        self.assertEqual(info["title"], "Blade Runner 2099")
        self.assertEqual(info["year"], "2026")
        self.assertEqual(incoming.strip_release_tail("4K Heritage (2024)"), "4K Heritage (2024)")

    def test_parse_movie_file_name(self):
        name = "[POPGO][EVANGELION_1.11_YOU_ARE_(NOT)_ALONE][AV1_OPUS][2160P][UHDrip][CHS][CA6F08B2].mkv"
        info = incoming.parse_movie_file_name(name)
        self.assertIn("EVANGELION 1.11", info["title"])
        self.assertNotIn("[", info["title"])

    def test_series_plan_and_companions(self):
        result = incoming.analyze_entries(series_entries(), fake_verify, today=date(2026, 11, 28))
        self.assertEqual(result["summary"]["works"], 1)
        work = result["works"][0]
        self.assertEqual(work["verdict"], "new")
        self.assertEqual(work["targetDir"], "TV Shows/剧名 (Show) (2020) [tmdbid-1]")
        video = next(f for f in work["files"] if f["name"].endswith(".mkv"))
        self.assertEqual(
            video["target"],
            "TV Shows/剧名 (Show) (2020) [tmdbid-1]/Season 01/剧名.Show.2020.S01E01.2160p.WEB-DL.mkv",
        )
        sub = next(c for c in work["companions"] if c["source"].endswith(".srt"))
        self.assertEqual(sub["target"], video["target"][:-4] + ".zh-CN.srt")
        nfo = next(c for c in work["companions"] if c["source"].endswith(".nfo"))
        self.assertEqual(nfo["target"], video["target"][:-4] + ".nfo")
        thumb = next(c for c in work["companions"] if c["source"].endswith(".jpg") and "thumb" not in c["target"])
        # 剧集级图片变成 -thumb，作品级 poster 留在作品根
        ep_img = next(c for c in work["companions"] if c["source"].endswith("Show.S01E01.jpg"))
        self.assertEqual(ep_img["target"], video["target"][:-4] + "-thumb.jpg")
        self.assertTrue(any(c["source"].endswith("poster.jpg") and c["target"].endswith("/poster.jpg")
                            for c in work["companions"]))
        self.assertNotIn("info.txt", [c["source"].split("/")[-1] for c in work["companions"]])

    def test_movie_collection_titles_from_files(self):
        base = "Incoming/Movies/[POPGO][EVANGELION][Movies][AV1][CHS_hardsub]"
        entries = [
            entry(f"{base}/[POPGO][EVANGELION_1.11_YOU_ARE_(NOT)_ALONE][AV1_OPUS][2160P][UHDrip][CHS][CA6F08B2].mkv"),
            entry(f"{base}/[POPGO][EVANGELION_2.22_YOU_CAN_(NOT)_ADVANCE][AV1_OPUS][2160P][UHDrip][CHS][AA6F08B2].mkv"),
        ]
        result = incoming.analyze_entries(entries, fake_verify, today=date(2026, 11, 28))
        self.assertEqual(result["summary"]["works"], 2)
        titles = sorted(w["title"] for w in result["works"])
        self.assertEqual(titles, ["福音战士新剧场版：序", "福音战士新剧场版：破"])
        for w in result["works"]:
            self.assertEqual(len(w["files"]), 1)
            self.assertTrue(w["files"][0]["target"].startswith("Movies/"))

    def test_exists_verdict(self):
        lib = incoming._Library(tmdb_ids={1})
        result = incoming.analyze_entries(series_entries(), fake_verify, library=lib, today=date(2026, 11, 28))
        self.assertEqual(result["works"][0]["verdict"], "exists")

    def test_sync_hint(self):
        result = incoming.analyze_entries(series_entries(), fake_verify, today=date(2026, 11, 28))
        hint = incoming.sync_hint_for(result["works"])
        self.assertEqual(hint["type"], "tv")
        self.assertEqual(hint["typeDir"], "TV Shows")
        self.assertEqual(hint["under"], "剧名 (Show) (2020) [tmdbid-1]")

    def test_uncertain_goes_unsorted(self):
        entries = [entry("Incoming/Movies/Unknown.Movie.2020.1080p.mkv")]
        result = incoming.analyze_entries(entries, fake_verify, today=date(2026, 11, 28))
        self.assertEqual(result["works"][0]["verdict"], "uncertain")
        self.assertEqual(result["works"][0]["targetDir"], "Unsorted/_待确认")

    def test_date_prefixed_file_titles_are_not_used(self):
        queries = []

        def spy(media_type, title, original, year):
            queries.append(title)
            if title == "10":
                # 旧 bug：把 "10.15期-上" 的前缀 "10" 拿去搜 TMDB，会误命中别的电影
                return {"verified": True, "tmdb_id": 940721, "localized_title": "哥斯拉-1.0",
                        "original_title": "ゴジラ-1.0", "release_year": "2023"}
            return {"verified": False, "status": "not_found"}

        entries = [
            entry("Incoming/一年一度喜剧大赛第一季/10.15期-上.mp4"),
            entry("Incoming/一年一度喜剧大赛第一季/10.15期-下.mp4"),
        ]
        result = incoming.analyze_entries(entries, spy, today=date(2026, 11, 28))
        self.assertNotIn("10", queries)
        self.assertTrue(all(w["verdict"] == "uncertain" for w in result["works"]))
        self.assertTrue(all(w["targetDir"] == "Unsorted/_待确认" for w in result["works"]))


    def test_variety_date_episodes_map_to_season_episodes(self):
        def verify(media_type, title, original, year):
            if title == "一年一度喜剧大赛":
                return {"verified": True, "tmdb_id": 136503, "localized_title": "一年一度喜剧大赛",
                        "original_title": "一年一度喜剧大赛", "release_year": "2021"}
            return {"verified": False, "status": "not_found"}

        def season_eps(show_id, season):
            self.assertEqual(show_id, 136503)
            self.assertEqual(season, 1)
            return [
                {"episode_number": 1, "air_date": "2021-10-15", "name": "第1期上"},
                {"episode_number": 2, "air_date": "2021-10-15", "name": "第1期下"},
                {"episode_number": 3, "air_date": "2021-10-22", "name": "第2期上"},
            ]

        entries = [
            entry("Incoming/一年一度喜剧大赛第一季/10.15期-上.mp4"),
            entry("Incoming/一年一度喜剧大赛第一季/10.15期-下.mp4"),
        ]
        result = incoming.analyze_entries(entries, verify, today=date(2026, 11, 28),
                                          season_episodes=season_eps)
        self.assertEqual(result["summary"]["works"], 1)
        work = result["works"][0]
        self.assertEqual(work["typeDir"], "Variety Shows")
        self.assertEqual(work["targetDir"], "Variety Shows/一年一度喜剧大赛 (2021) [tmdbid-136503]")
        eps = sorted(f["episode"] for f in work["files"])
        self.assertEqual(eps, [1, 2])
        self.assertTrue(work["files"][0]["target"].endswith((".S01E01.mp4", ".S01E02.mp4")))


    def test_title_override_reverifies(self):
        seen = []

        def verify(media_type, title, original, year):
            seen.append(title)
            return {"verified": False, "status": "not_found"}

        entries = [entry("Incoming/一年一度喜剧大赛第一季/10.15期-上.mp4")]
        incoming.analyze_entries(
            entries, verify, today=date(2026, 11, 28),
            overrides={"Incoming/一年一度喜剧大赛第一季": {"title": "正确片名", "year": "2021"}},
        )
        self.assertEqual(seen, ["正确片名"])


if __name__ == "__main__":
    unittest.main()
