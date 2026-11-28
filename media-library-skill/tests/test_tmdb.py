import unittest
from unittest import mock

import tmdb


def detail(**kw):
    d = {"id": 1, "title": "", "name": "", "original_title": "", "original_name": "",
         "release_date": "", "first_air_date": ""}
    d.update(kw)
    return d


class TmdbPureTest(unittest.TestCase):
    def test_pick_chinese_priority(self):
        d = detail(name="Blade Runner 2099", original_name="Blade Runner 2099")
        translations = {"translations": [
            {"iso_639_1": "zh", "iso_3166_1": "HK", "data": {"name": "銀翼殺手2099"}},
            {"iso_639_1": "zh", "iso_3166_1": "SG", "data": {"name": "银翼杀手 2099"}},
        ]}
        got = tmdb.pick_chinese_title(d, translations)
        self.assertEqual(got["title"], "银翼杀手 2099")
        self.assertEqual(got["language"], "zh-SG")

    def test_pick_chinese_none_keeps_original(self):
        d = detail(name="Blade Runner 2099", original_name="Blade Runner 2099")
        got = tmdb.pick_chinese_title(d, {"translations": []})
        self.assertEqual(got["title"], "Blade Runner 2099")
        self.assertEqual(got["language"], "")

    def test_detail_already_chinese(self):
        d = detail(name="银翼杀手 2099", original_name="Blade Runner 2099")
        got = tmdb.pick_chinese_title(d, {"translations": []})
        self.assertEqual(got["title"], "银翼杀手 2099")


class TmdbVerifyTest(unittest.TestCase):
    def fake_cached(self, path, params, cred):
        if path.startswith("/search/"):
            return {"results": self.candidates}
        if path.endswith("/translations"):
            return {"translations": [
                {"iso_639_1": "zh", "iso_3166_1": "SG", "data": {"name": "银翼杀手 2099"}},
            ]}
        if path.startswith("/tv/") or path.startswith("/movie/"):
            return self.detail_data
        if "/season/" in path:
            return self.season_data
        return {}

    def test_verify_ok(self):
        self.candidates = [{"id": 171802, "name": "Blade Runner 2099", "first_air_date": "2026-01-01"}]
        self.detail_data = detail(id=171802, name="Blade Runner 2099",
                                  original_name="Blade Runner 2099", first_air_date="2026-01-01")
        with mock.patch.object(tmdb, "_cached", side_effect=self.fake_cached):
            meta = tmdb.verify("tv", "Blade Runner 2099", "", "2026", cred={"key": "x", "mode": "v3"})
        self.assertTrue(meta["verified"])
        self.assertEqual(meta["tmdb_id"], 171802)
        self.assertEqual(meta["localized_title"], "银翼杀手 2099")
        self.assertEqual(meta["release_year"], "2026")

    def test_verify_ambiguous(self):
        self.candidates = [
            {"id": 1, "name": "Show", "first_air_date": "2020-01-01"},
            {"id": 2, "name": "Show", "first_air_date": "2020-01-01"},
        ]
        self.detail_data = detail(id=1, name="Show", original_name="Show", first_air_date="2020-01-01")
        with mock.patch.object(tmdb, "_cached", side_effect=self.fake_cached):
            meta = tmdb.verify("tv", "Show", "", "2020", cred={"key": "x", "mode": "v3"})
        self.assertTrue(meta.get("ambiguous"))
        self.assertEqual(len(meta["ambiguous_candidates"]), 2)

    def test_verify_episode(self):
        self.season_data = {"episodes": [{"episode_number": 1, "name": "E1"}, {"episode_number": 2}]}
        with mock.patch.object(tmdb, "season_details", return_value=self.season_data):
            self.assertTrue(tmdb.verify_episode(1, 1, 2)["ok"])
            self.assertFalse(tmdb.verify_episode(1, 1, 3)["ok"])


if __name__ == "__main__":
    unittest.main()
