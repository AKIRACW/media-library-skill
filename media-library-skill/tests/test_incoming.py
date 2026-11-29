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


class TmdbStructureTest(unittest.TestCase):
    """季号/集号必须按 TMDB 的结构来（用户 2026-11-28 拍板的硬性规则）。"""

    WORK = "Incoming/Anime/Y 药屋少女的呢喃 1-3季"

    def _verify(self, media_type, title, original, year):
        return {"verified": True, "tmdb_id": 220542, "localized_title": "药屋少女的呢喃",
                "original_title": "薬屋のひとりごと", "release_year": "2023"}

    def _show_seasons(self, show_id):
        # TMDB 只有一季 60 集：三季 cours 全在 Season 01
        return [{"season_number": 0, "episode_count": 58}, {"season_number": 1, "episode_count": 60}]

    def _season_eps(self, show_id, season):
        if season == 0:
            return [{"episode_number": n} for n in range(1, 59)]
        if season == 1:
            return [{"episode_number": n} for n in range(1, 61)]
        return []

    def test_abs_episode_covers_group_namings(self):
        cases = {
            "31.mp4": 31,
            "[Nekomoe kissaten][Kusuriya no Hitorigoto][54][1080p][JPSC].mp4": 54,
            "[Nekomoe&LoliHouse] Kusuriya no Hitorigoto - 53 [WebRip 1080p].mkv": 53,
            "[BeanSub][Kusuriya no Hitorigoto S3][03_51][CHS][1080P].mp4": 51,
            "[Studio GreenTea] Kusuriya no Hitorigoto [53][WebRip].mp4": 53,
            "The.Apothecary.Diaries.S03E07.1080p.NF.WEB-DL.mkv": None,
        }
        for name, want in cases.items():
            self.assertEqual(incoming.abs_episode(name), want, name)
        self.assertEqual(incoming.inner_episode("The.Apothecary.Diaries.S03E07.1080p.NF.mkv"), 7)

    def test_version_group_is_deepest_source_dir(self):
        self.assertEqual(incoming.version_group(["W", "03 第三季（2026）", "31.mp4"]), "")
        self.assertEqual(
            incoming.version_group(["W", "03 第三季（2026）", "[喵萌奶茶屋][1080p]", "[喵萌&LoliHouse]", "49.mkv"]),
            "[喵萌&LoliHouse]")

    def test_collection_follows_tmdb_single_season(self):
        entries = [
            entry(f"{self.WORK}/01 第一季（2023）/01.mp4"),
            entry(f"{self.WORK}/02 第二季（2025）/25.mp4"),
            entry(f"{self.WORK}/03 第三季（2026）/[喵萌奶茶屋][1080p]（07）/[Nekomoe][Kusuriya][49][1080p].mp4"),
            entry(f"{self.WORK}/03 第三季（2026）/[豌豆字幕组]（09）/[BeanSub][Kusuriya S3][01_49][CHS].mp4"),
        ]
        result = incoming.analyze_entries(
            entries, self._verify, today=date(2026, 11, 28),
            season_episodes=self._season_eps, show_seasons=self._show_seasons)
        files = result["works"][0]["files"]
        # 全部落 Season 01，集号用绝对号（TMDB 的结构里没有 Season 02/03）
        self.assertEqual({f["season"] for f in files}, {1})
        self.assertEqual(sorted(f["episode"] for f in files), [1, 25, 49, 49])
        self.assertTrue(all("/Season 01/" in f["target"] for f in files))

    def test_prefer_chain_keeps_one_version_and_junks_rest(self):
        entries = [
            entry(f"{self.WORK}/03 第三季（2026）/[喵萌奶茶屋][1080p]（07）/[Nekomoe][Kusuriya][49][1080p].mp4"),
            entry(f"{self.WORK}/03 第三季（2026）/[喵萌奶茶屋][1080p]（07）/[Nekomoe][Kusuriya][50][1080p].mp4"),
            entry(f"{self.WORK}/03 第三季（2026）/[喵萌奶茶屋&LoliHouse]/[Nekomoe&LoliHouse] - 49 [WebRip].mkv"),
            entry(f"{self.WORK}/03 第三季（2026）/[豌豆字幕组]（09）/[BeanSub][Kusuriya S3][02_50][CHS].mp4"),
            entry(f"{self.WORK}/03 第三季（2026）/[豌豆字幕组]（09）/[BeanSub][Kusuriya S3][03_51][CHS].mp4"),
        ]
        result = incoming.analyze_entries(
            entries, self._verify, today=date(2026, 11, 28),
            season_episodes=self._season_eps, show_seasons=self._show_seasons,
            prefer_group="[喵萌奶茶屋][1080p],豌豆")
        files = result["works"][0]["files"]
        kept = sorted(f["episode"] for f in files if not f.get("junk"))
        junked = sorted(f["episode"] for f in files if f.get("junk"))
        # 49/50 有喵萌 → 留喵萌；51 没有喵萌 → 回落到豌豆
        self.assertEqual(kept, [49, 50, 51])
        self.assertEqual(junked, [49, 50])
        for f in files:
            if f.get("junk"):
                self.assertTrue(f["target"].startswith("_junk/"), f["target"])
                self.assertFalse(f["renamed"])


if __name__ == "__main__":
    unittest.main()
