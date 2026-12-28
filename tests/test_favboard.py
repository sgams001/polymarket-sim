"""favboard 参考板适配单元测试（不触网）。"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import config, favboard  # noqa: E402

CST = timezone(timedelta(hours=8))


def payload(updated="2026-12-12T02:30:00+08:00", **over):
    match = {
        "tid": "1001",
        "jc": "周六012",
        "league": "英超",
        "home": "阿森纳",
        "away": "切尔西",
        "kickoff": "2026-12-12T03:00:00+08:00",
        "status": "upcoming",
        "sharp": {"h": 0.55, "d": 0.25, "a": 0.20},
        "pin": {"h": 1.70, "d": 3.60, "a": 5.00, "prob": {"h": 0.55, "d": 0.26, "a": 0.19}},
        "pinAt": "2026-12-12T02:20:00+08:00",
        "pinInit": False,
        "pinAgeMinutes": 10,
        "rawAt": "2026-12-12T02:25:00+08:00",
        "rawAgeMinutes": 5,
        "favSide": "H",
        "favProb": 0.55,
        "inBand": True,
        "verifiedLeague": True,
    }
    match.update(over)
    return {"updatedAt": updated, "cutoffMinutes": 30, "windowHours": 36, "matches": [match]}


class MatchRowTest(unittest.TestCase):
    def setUp(self):
        self.data = payload()
        self.ko = datetime(2026, 12, 12, 3, 0, tzinfo=CST)

    def test_normal_match(self):
        row = favboard.match_row(self.data, "阿森纳", "切尔西", self.ko)
        self.assertIsNotNone(row)
        self.assertEqual(row["tid"], "1001")
        self.assertEqual(favboard.fixture(row), "2026-12-12 03:00")

    def test_wrong_team_or_time(self):
        self.assertIsNone(favboard.match_row(self.data, "利物浦", "切尔西", self.ko))
        self.assertIsNone(favboard.match_row(self.data, "阿森纳", "切尔西", self.ko + timedelta(hours=4)))


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 12, 2, 30, tzinfo=CST)
        self.data = payload()

    def test_fresh_pin(self):
        ref = favboard.reference(self.data, self.data["matches"][0], now=self.now)
        self.assertEqual(ref["src"], "pin")
        self.assertTrue(ref["fresh"])
        self.assertAlmostEqual(ref["H"] + ref["D"] + ref["A"], 1.0, places=6)
        self.assertEqual(ref["ageMinutes"], 10)
        self.assertEqual(ref["rawAgeMinutes"], 5)

    def test_old_raw_not_fresh(self):
        row = payload(rawAt="2026-12-11T20:00:00+08:00")["matches"][0]
        ref = favboard.reference(self.data, row, now=self.now)
        self.assertFalse(ref["fresh"])
        self.assertGreater(ref["rawAgeMinutes"], config.FAV_RAW_MAX_AGE)

    def test_old_pin_with_fresh_raw_is_fresh(self):
        row = payload(pinAt="2026-12-11T20:00:00+08:00")["matches"][0]
        ref = favboard.reference(self.data, row, now=self.now)
        self.assertTrue(ref["fresh"])

    def test_init_pin_not_fresh(self):
        row = payload(pinInit=True, pinAt=None)["matches"][0]
        ref = favboard.reference(self.data, row, now=self.now)
        self.assertEqual(ref["src"], "pin")
        self.assertFalse(ref["fresh"])
        self.assertTrue(ref["init"])

    def test_stale_board_not_fresh(self):
        data = payload(updated="2026-12-11T18:00:00+08:00")
        ref = favboard.reference(data, data["matches"][0], now=self.now)
        self.assertFalse(ref["fresh"])
        self.assertGreater(ref["boardAgeMinutes"], config.FAV_BOARD_MAX_AGE)

    def test_sharp_fallback(self):
        row = payload(pin=None, pinAt=None)["matches"][0]
        ref = favboard.reference(self.data, row, now=self.now)
        self.assertEqual(ref["src"], "sharp")
        self.assertFalse(ref["fresh"])

    def test_no_reference(self):
        row = payload(pin=None, sharp=None, pinAt=None)["matches"][0]
        self.assertIsNone(favboard.reference(self.data, row, now=self.now))
        self.assertIsNone(favboard.reference(self.data, None, now=self.now))


class LoadTest(unittest.TestCase):
    def setUp(self):
        favboard.reset_cache()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "fav-board.json"

    def tearDown(self):
        favboard.reset_cache()
        self.tmp.cleanup()

    def test_file_load_and_cache(self):
        self.path.write_text(json.dumps(payload(), ensure_ascii=False), encoding="utf-8")
        with patch.object(config, "FAV_BOARD", str(self.path)), patch.object(config, "FAV_BOARD_TTL", 120):
            data = favboard.load(0)
            self.assertEqual(data["matches"][0]["tid"], "1001")
            data["matches"][0]["tid"] = "cached"
            self.assertEqual(favboard.load(120)["matches"][0]["tid"], "cached")

    def test_bad_file_returns_last_good(self):
        self.path.write_text(json.dumps(payload(), ensure_ascii=False), encoding="utf-8")
        with patch.object(config, "FAV_BOARD", str(self.path)):
            self.assertIsNotNone(favboard.load(0))
            self.path.write_text("{broken", encoding="utf-8")
            self.assertIsNotNone(favboard.load(0))
            self.path.unlink()
            self.assertIsNotNone(favboard.load(0))

    def test_unconfigured(self):
        with patch.object(config, "FAV_BOARD", ""):
            self.assertIsNone(favboard.load(0))


if __name__ == "__main__":
    unittest.main()
