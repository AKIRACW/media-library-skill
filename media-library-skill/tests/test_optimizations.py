"""回归测试：对应 P0/P1/P2 优化项。先写测试，后写实现。"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path

import incoming
import mediactl
import rules
import source


SKILL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL_DIR.parent
MFETCH_DIR = REPO_ROOT / "deploy" / "mfetch"


def entry(rel, size=1000, name=None):
    return {"rel": rel, "name": name or rel.rsplit("/", 1)[-1], "size": size}


class StateDirTest(unittest.TestCase):
    """P0-1: mfetch STATE_DIR 支持环境变量覆盖，且写失败降级不中断。"""

    def test_state_dir_env_override(self):
        code = (
            "import os,sys;sys.path.insert(0,r'%s');"
            "os.environ['MEDIA_STATE_DIR']=r'%s';"
            "import mfetch;print(mfetch.state_dir())" % (MFETCH_DIR, str(REPO_ROOT / "state-test"))
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           cwd=str(MFETCH_DIR))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), str(REPO_ROOT / "state-test"))

    def test_save_state_succeeds_when_state_dir_override_writable(self):
        # STATE_DIR 指向工作区内可写目录时，保存应成功并返回路径
        target = REPO_ROOT / ".state-test"
        code = (
            "import os,sys;sys.path.insert(0,r'%s');"
            "os.environ['MEDIA_STATE_DIR']=r'%s';"
            "import mfetch;p=mfetch.save_state(998,{'a.mkv':1});"
            "print(p);assert p and p.endswith('inventory-998.json')" % (MFETCH_DIR, str(target))
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           cwd=str(MFETCH_DIR))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("inventory-998.json", r.stdout)


class SubtitleLanguageTest(unittest.TestCase):
    """P0-2: 依据字幕正文/样式判定语言。"""

    def test_detect_simplified_chinese_ass(self):
        text = (
            "[Script Info]\n"
            "Style: Q66标准_3,微软雅黑,20\n"
            "Dialogue: 0,0:01:00.58,0:01:02.48,Q66标准_3,,0,0,0,,"
            "这里有一些食物！ 快的！\\N{\\fn微软雅黑\\fs14}There's some food over here! Quick!\n"
            "Dialogue: 0,0:01:14.46,0:01:15.49,Q66标准_3,,0,0,0,,快点！\\N{\\fn微软雅黑\\fs14}Come on!\n"
        )
        self.assertEqual(rules.detect_subtitle_language(text), "zh-CN")

    def test_detect_traditional_chinese_ass(self):
        text = ("Style: 字幕,PMingLiU,18\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,字幕,,0,0,0,,"
                "你好世界\\N{\\fnPMingLiU}Hello world\n")
        self.assertEqual(rules.detect_subtitle_language(text), "zh-TW")

    def test_detect_japanese_ass(self):
        text = ("Style: JP,MS Gothic,18\n"
                "Dialogue: 0,0:00:01.00,0:00:03.00,JP,,0,0,0,,"
                "こんにちは世界\\N{\\fnMS Gothic}Hello world\n")
        self.assertEqual(rules.detect_subtitle_language(text), "ja")

    def test_detect_english_srt(self):
        self.assertEqual(rules.detect_subtitle_language("1\n00:00:01,000 --> 00:00:03,000\nHello world\n"), "en")

    def test_detect_unknown_empty(self):
        self.assertEqual(rules.detect_subtitle_language(""), "unknown")

    def test_subtitle_suffix_from_detected_language(self):
        self.assertEqual(rules.detected_language_suffix("zh-CN"), ".zh-CN")
        self.assertEqual(rules.detected_language_suffix("en"), ".en")


class VarietyDateEpisodeTest(unittest.TestCase):
    """P0-3: 综艺日期型文件名自动映射集数 + 标题前缀清洗。"""

    def test_parse_compact_date_with_issue(self):
        self.assertEqual(incoming.parse_date_episode("20241212-第8期上.mp4"), (12, 12, "上"))
        self.assertEqual(incoming.parse_date_episode("20241212-第8期下.mp4"), (12, 12, "下"))

    def test_parse_work_name_strips_bracket_prefixes(self):
        info = incoming.parse_work_name("[综艺]喜剧大会[大陆][2024]")
        self.assertEqual(info["title"], "喜剧大会")
        self.assertEqual(info["year"], "2024")
        self.assertEqual(info["original"], "")

    def test_variety_date_auto_maps_season_episode(self):
        def verify(media_type, title, original, year):
            if title == "喜剧大会":
                return {"verified": True, "tmdb_id": 275176, "localized_title": "喜剧大会",
                        "original_title": "喜剧大会", "release_year": "2024"}
            return {"verified": False, "status": "not_found"}

        def season_eps(show_id, season):
            self.assertEqual(show_id, 275176)
            return [{"episode_number": 15, "air_date": "2024-12-12", "name": "第8期上"},
                    {"episode_number": 16, "air_date": "2024-12-12", "name": "第8期下"}]

        entries = [
            entry("Incoming/[综艺]喜剧大会[大陆][2024]/20241212-第8期上.mp4"),
            entry("Incoming/[综艺]喜剧大会[大陆][2024]/20241212-第8期下.mp4"),
        ]
        result = incoming.analyze_entries(entries, verify, today=date(2026, 11, 28),
                                          season_episodes=season_eps)
        work = result["works"][0]
        self.assertEqual(work["verdict"], "new")
        self.assertEqual(sorted(f["episode"] for f in work["files"]), [15, 16])
        self.assertTrue(all(".S01E" in f["target"] for f in work["files"]))


class Utf8StdoutTest(unittest.TestCase):
    """P1-4: mediactl 在 GBK 终端下不因打印 ✓ 崩溃。"""

    def test_import_reconfigures_stdout_to_utf8(self):
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "gbk"
        code = "import sys;sys.path.insert(0,r'%s');import mediactl;print(sys.stdout.encoding)" % SKILL_DIR
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           cwd=str(SKILL_DIR), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().lower(), "utf-8")


class VerifyWaitTest(unittest.TestCase):
    """P1-5: verify --wait 轮询，避免 Jellyfin 异步刷新假阴性。"""

    def test_wait_until_succeeds_after_retries(self):
        calls = []

        def check():
            calls.append(1)
            return {"total": 64} if len(calls) >= 3 else None

        self.assertEqual(mediactl.wait_until(check, timeout=1, interval=0), {"total": 64})
        self.assertEqual(len(calls), 3)

    def test_wait_until_times_out(self):
        self.assertIsNone(mediactl.wait_until(lambda: None, timeout=0, interval=0))


class DryRunQuarantineTest(unittest.TestCase):
    """P1-6: 预演时不要把已计划移动的文件当作待隔离垃圾。"""

    def test_planned_moves_excluded_from_quarantine(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wd = root / "Incoming" / "综艺" / "喜剧大会"
            wd.mkdir(parents=True)
            (wd / "ep.mp4").write_bytes(b"x" * 10)
            (wd / "info.txt").write_text("junk", encoding="utf-8")
            src = source.LocalSource(str(root))
            all_files = src.walk("Incoming")
            planned = {"Incoming/综艺/喜剧大会/ep.mp4"}
            junk = mediactl.quarantine_candidates(src, all_files, planned)
            sources = [f["rel"] for f in junk]
            self.assertNotIn("Incoming/综艺/喜剧大会/ep.mp4", sources)
            self.assertIn("Incoming/综艺/喜剧大会/info.txt", sources)


class BadFileNameRepairTest(unittest.TestCase):
    """P2-7: 缺扩展名点的坏文件名自动修复。"""

    def test_repair_missing_dot_before_video_ext(self):
        self.assertEqual(rules.repair_file_name("20241212-第8期上mp4"), "20241212-第8期上.mp4")
        self.assertEqual(rules.repair_file_name("20241230-喜剧小会mp4"), "20241230-喜剧小会.mp4")
        self.assertEqual(rules.repair_file_name("20241230-喜剧小会mkv"), "20241230-喜剧小会.mkv")

    def test_repair_keeps_valid_names(self):
        self.assertEqual(rules.repair_file_name("Show.S01E01.2160p.mkv"), "Show.S01E01.2160p.mkv")
        self.assertEqual(rules.repair_file_name("movie.mp4"), "movie.mp4")

    def test_repaired_name_used_for_target_while_source_kept(self):
        def verify(media_type, title, original, year):
            if title.startswith("喜剧大会"):
                return {"verified": True, "tmdb_id": 275176, "localized_title": "喜剧大会",
                        "original_title": "喜剧大会", "release_year": "2024"}
            return {"verified": False, "status": "not_found"}

        def season_eps(show_id, season):
            return [{"episode_number": 15, "air_date": "2024-12-12", "name": "第8期上"}]

        entries = [entry("Incoming/[综艺]喜剧大会[大陆][2024]/20241212-第8期上mp4",
                         name="20241212-第8期上mp4")]
        result = incoming.analyze_entries(entries, verify, today=date(2026, 11, 28),
                                          season_episodes=season_eps)
        work = result["works"][0]
        self.assertEqual(work["verdict"], "new")
        self.assertTrue(work["files"][0]["target"].endswith(".mp4"))
        self.assertIn(".S01E15", work["files"][0]["target"])


class CrossSourceDuplicateTest(unittest.TestCase):
    """P2-9: 同一 tmdb 在另一个源已存在时给出提示。"""

    def test_cross_source_warning(self):
        lib = incoming._Library(tmdb_ids=["275176"], name_keys=[],
                                locations={"275176": ["quark:Variety Shows/喜剧大会"]})
        work = {"tmdbId": 275176, "title": "喜剧大会", "ds": "115"}
        note = incoming.cross_source_warning(work, lib)
        self.assertIn("quark", note)
        self.assertIn("重复", note)

    def test_no_warning_for_single_source(self):
        lib = incoming._Library(tmdb_ids=["275176"], name_keys=[],
                                locations={"275176": ["115:Variety Shows/喜剧大会"]})
        work = {"tmdbId": 275176, "title": "喜剧大会", "ds": "115"}
        self.assertIsNone(incoming.cross_source_warning(work, lib))


if __name__ == "__main__":
    unittest.main()
