"""winner.lock_due 参考板模式：命中参考板且价格在区间内即锁 fav。"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import winner  # noqa: E402

CST = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)  # 北京 18:00
KICKOFF = NOW + timedelta(minutes=28)


def event():
    start = KICKOFF.strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": "e1",
        "slug": "arsenal-chelsea",
        "title": "Arsenal vs Chelsea",
        "gameStartTime": start,
        "markets": [
            {
                "question": "Will Arsenal win?",
                "groupItemTitle": "Arsenal",
                "outcomes": ["Yes", "No"],
                "clobTokenIds": ["tokH", "tokN1"],
                "closed": False,
            },
            {
                "question": "Will Chelsea win?",
                "groupItemTitle": "Chelsea",
                "outcomes": ["Yes", "No"],
                "clobTokenIds": ["tokA", "tokN2"],
                "closed": False,
            },
        ],
    }


def payload(pin_at="2026-12-11T17:50:00+08:00", pin_init=False, raw_at="2026-12-11T17:55:00+08:00"):
    return {
        "updatedAt": "2026-12-11T18:00:00+08:00",
        "matches": [
            {
                "tid": "1001",
                "league": "英超",
                "home": "阿森纳",
                "away": "切尔西",
                "kickoff": KICKOFF.astimezone(CST).isoformat(),
                "pin": {"h": 1.7, "d": 3.6, "a": 5.0, "prob": {"h": 0.62, "d": 0.23, "a": 0.15}},
                "pinAt": pin_at,
                "pinInit": pin_init,
                "rawAt": raw_at,
                "sharp": {"h": 0.60, "d": 0.24, "a": 0.16},
            }
        ],
    }


class LockDueBoardTest(unittest.TestCase):
    def run_lock(self, board, league="Premier League", all_leagues=False):
        calls = []

        def fake_insert(conn, now, model, item, market, side, fixture):
            calls.append({"model": model, "side": side, "fixture": fixture, "price": market["price"]})
            return 1

        with patch.object(winner.pm, "fetch_events", return_value=[event()]), \
                patch.object(winner, "league_of", return_value=league), \
                patch.object(winner, "to_zh", side_effect=lambda x: {"Arsenal": "阿森纳", "Chelsea": "切尔西"}.get(x, x)), \
                patch.object(winner, "_ask", side_effect=lambda tok: {"tokH": 0.55, "tokA": 0.45}.get(tok)), \
                patch.object(winner, "feed_rows", return_value=[]), \
                patch.object(winner.favboard, "load", return_value=board), \
                patch.object(winner.config, "FAV_ALL_LEAGUES", all_leagues), \
                patch.object(winner.sim, "_db", return_value=MagicMock()), \
                patch.object(winner.sim, "_insert", side_effect=fake_insert):
            added = winner.lock_due(now=NOW)
        return added, calls

    def test_fresh_pin_buys_fav(self):
        added, calls = self.run_lock(payload())
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["fav"])
        self.assertEqual(calls[0]["side"], "H")
        self.assertEqual(calls[0]["fixture"], "2026-12-11 18:28")
        self.assertEqual(calls[0]["price"], 0.55)

    def test_old_pin_fresh_raw_buys_fav(self):
        added, calls = self.run_lock(payload(pin_at="2026-12-11T15:00:00+08:00"))
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["fav"])

    def test_stale_raw_only_fav(self):
        added, calls = self.run_lock(payload(raw_at="2026-12-11T15:00:00+08:00"))
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["fav"])

    def test_init_pin_only_fav(self):
        added, calls = self.run_lock(payload(pin_at=None, pin_init=True))
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["fav"])

    def test_no_board_match_skips(self):
        board = {"updatedAt": "2026-12-11T18:00:00+08:00", "matches": []}
        added, calls = self.run_lock(board)
        self.assertEqual(added, 0)
        self.assertEqual(calls, [])

    def test_all_leagues_needs_board_match(self):
        added, calls = self.run_lock(payload(), league="Serie B", all_leagues=True)
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["fav"])

        added, _ = self.run_lock({"updatedAt": "2026-12-11T18:00:00+08:00", "matches": []},
                                 league="Serie B", all_leagues=True)
        self.assertEqual(added, 0)

    def test_all_leagues_falls_back_to_filter_without_board(self):
        added, _ = self.run_lock(None, league="Serie B", all_leagues=True)
        self.assertEqual(added, 0)
        added, calls = self.run_lock(None, league="Premier League", all_leagues=True)
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["fav"])


if __name__ == "__main__":
    unittest.main()
