import sys
import pathlib
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import mediactl  # noqa: E402


def sample_plan():
    return {
        "root": "quark:/MEDIA",
        "ds": "quark",
        "label": "quark 云端",
        "summary": {"files": 2, "videos": 2, "works": 1, "newFiles": 2,
                    "newBytes": 3 * 1024 ** 3, "newWorks": 1,
                    "existsWorks": 0, "uncertainWorks": 0},
        "works": [{
            "key": "S01-2集",
            "type": "variety",
            "typeDir": "Variety Shows",
            "title": "一年一度喜剧大赛",
            "year": "2021",
            "tmdbId": "136503",
            "targetDir": "Variety Shows/一年一度喜剧大赛 (2021) [tmdbid-136503]",
            "verdict": "new",
            "bytes": 3 * 1024 ** 3,
            "files": [
                {"source": "Incoming/一年一度喜剧大赛第一季/10.15期-上.mp4",
                 "target": "Variety Shows/一年一度喜剧大赛 (2021) [tmdbid-136503]/Season 01/一年一度喜剧大赛.2021.S01E01.mp4",
                 "name": "10.15期-上.mp4", "size": 2 * 1024 ** 3, "season": 1, "episode": 1},
                {"source": "Incoming/一年一度喜剧大赛第一季/10.15期-下.mp4",
                 "target": "Variety Shows/一年一度喜剧大赛 (2021) [tmdbid-136503]/Season 01/一年一度喜剧大赛.2021.S01E02.mp4",
                 "name": "10.15期-下.mp4", "size": 1 * 1024 ** 3, "season": 1, "episode": 2},
            ],
            "companions": [{"source": "Incoming/一年一度喜剧大赛第一季/poster.jpg",
                            "target": "Variety Shows/一年一度喜剧大赛 (2021) [tmdbid-136503]/poster.jpg"}],
            "reason": "按播出日期映射集号",
        }],
        "review": {"works": {}},
    }


class PlanTableTest(unittest.TestCase):
    def test_contains_work_summary_and_file_map(self):
        out = mediactl.plan_table(sample_plan())
        self.assertIn("作品汇总", out)
        self.assertIn("一年一度喜剧大赛", out)
        self.assertIn("136503", out)
        self.assertIn("S01 · 2 集", out)
        self.assertIn("新增", out)
        self.assertIn("文件明细", out)
        self.assertIn("10.15期-上.mp4", out)
        self.assertIn("S01E01.mp4", out)
        self.assertIn("伴随文件", out)
        self.assertIn("poster.jpg", out)
        self.assertIn("未确认", out)

    def test_pending_hint_disappears_when_confirmed(self):
        plan = sample_plan()
        plan["review"] = {"works": {"S01-2集": {"confirmed": True}}}
        out = mediactl.plan_table(plan)
        self.assertNotIn("未确认", out)
        self.assertIn("已全部确认", out)

    def test_markdown_escapes_pipe(self):
        plan = sample_plan()
        plan["works"][0]["title"] = "A|B"
        self.assertIn("A\\|B", mediactl.plan_table(plan))

    def test_no_new_works_footer(self):
        plan = sample_plan()
        plan["works"][0]["verdict"] = "uncertain"
        out = mediactl.plan_table(plan)
        self.assertIn("没有可写入的新增作品", out)
        self.assertNotIn("已全部确认", out)


if __name__ == "__main__":
    unittest.main()
