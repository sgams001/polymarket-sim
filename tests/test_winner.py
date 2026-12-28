"""winner 模块离线单元测试（不触网）。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import winner  # noqa: E402


def yesno_market(q, group, yes_token, no_token):
    return {
        "question": q,
        "groupItemTitle": group,
        "outcomes": '["Yes", "No"]',
        "clobTokenIds": f'["{yes_token}", "{no_token}"]',
        "outcomePrices": '["0", "1"]',
        "closed": False,
    }


def event(title, markets):
    return {"title": title, "markets": markets}


class WinnerMarketsTest(unittest.TestCase):
    def test_per_team_yesno_and_filters(self):
        ev = event(
            "Arsenal FC vs. Chelsea FC",
            [
                yesno_market("Will Arsenal FC win on 2026-12-13?", "Arsenal FC", "t-ars-yes", "t-ars-no"),
                yesno_market("Will Chelsea FC win on 2026-12-13?", "Chelsea FC", "t-che-yes", "t-che-no"),
                yesno_market("Will the match end in a draw?", "Draw", "t-draw-yes", "t-draw-no"),
                yesno_market("Will Arsenal FC win the first half?", "Arsenal FC 1H", "t-1h-yes", "t-1h-no"),
                {
                    "question": "Arsenal FC vs. Chelsea FC: O/U 2.5",
                    "outcomes": '["Over", "Under"]',
                    "clobTokenIds": '["t-over", "t-under"]',
                    "closed": False,
                },
            ],
        )
        found = winner.winner_markets(ev)
        self.assertEqual(set(found), {"H", "A"})
        self.assertEqual(found["H"]["token_id"], "t-ars-yes")
        self.assertEqual(found["A"]["token_id"], "t-che-yes")

    def test_score_first_market_filtered(self):
        ev = event(
            "Arsenal FC vs. Chelsea FC",
            [
                yesno_market("Will Arsenal FC win on 2026-12-13?", "Arsenal FC", "t-ars-yes", "t-ars-no"),
                yesno_market("Arsenal FC to score first vs. Chelsea FC?", "Arsenal FC", "t-first", "t-first-no"),
            ],
        )
        found = winner.winner_markets(ev)
        self.assertEqual(set(found), {"H"})
        self.assertEqual(found["H"]["token_id"], "t-ars-yes")
        derivative = event("Arsenal FC vs. Chelsea FC", [ev["markets"][1]])
        self.assertEqual(winner.winner_markets(derivative), {})

    def test_three_way_moneyline(self):
        ev = event(
            "Inter vs. AC Milan",
            [
                {
                    "question": "Inter vs. AC Milan",
                    "outcomes": '["Inter", "Draw", "AC Milan"]',
                    "clobTokenIds": '["t-int", "t-draw", "t-mil"]',
                    "outcomePrices": '["0", "0", "1"]',
                    "closed": True,
                }
            ],
        )
        found = winner.winner_markets(ev, include_closed=True)
        self.assertEqual(set(found), {"H", "A"})
        self.assertEqual(found["A"]["token_id"], "t-mil")
        self.assertEqual(found["A"]["final"], 1.0)
        self.assertEqual(winner.winner_markets(ev), {})

    def test_side_mapping_variants(self):
        self.assertEqual(winner._side_of("Manchester United", "Manchester United FC", "Aston Villa FC"), "H")
        self.assertEqual(winner._side_of("Paris Saint-Germain", "Toulouse FC", "Paris Saint-Germain FC"), "A")
        self.assertIsNone(winner._side_of("Draw", "A FC", "B FC"))


class FavDirRuleTest(unittest.TestCase):
    def test_direction_price_boundaries(self):
        self.assertTrue(winner.fav_dir_qualifies("H", 0.55))
        self.assertTrue(winner.fav_dir_qualifies("H", 0.6499))
        self.assertFalse(winner.fav_dir_qualifies("H", 0.5499))
        self.assertFalse(winner.fav_dir_qualifies("H", 0.65))
        self.assertFalse(winner.fav_dir_qualifies("A", 0.6499))
        self.assertTrue(winner.fav_dir_qualifies("A", 0.65))
        self.assertTrue(winner.fav_dir_qualifies("A", 0.85))
        self.assertFalse(winner.fav_dir_qualifies("A", 0.8501))
        self.assertFalse(winner.fav_dir_qualifies("D", 0.60))
        self.assertFalse(winner.fav_dir_qualifies("H", None))


class RefProbsTest(unittest.TestCase):
    def test_sharp_wins(self):
        ref = winner.ref_probs({"sharp": {"h": 0.5, "d": 0.25, "a": 0.25}, "avgH": 0, "avgD": 0, "avgA": 0})
        self.assertAlmostEqual(ref["H"], 0.5)
        self.assertEqual(ref["src"], "sharp")

    def test_avg_devig(self):
        ref = winner.ref_probs({"avgH": 2.0, "avgD": 4.0, "avgA": 4.0})
        self.assertAlmostEqual(ref["H"], 0.5)
        self.assertEqual(ref["src"], "avg")


class AggregateTest(unittest.TestCase):
    def test_bands(self):
        rows = [
            {"price": 0.65, "stake": 10, "status": "won", "payout": 10 / 0.65, "pnl": 10 / 0.65 - 10, "league": "Serie A"},
            {"price": 0.66, "stake": 10, "status": "lost", "payout": 0, "pnl": -10, "league": "Serie A"},
            {"price": 0.72, "stake": 10, "status": "won", "payout": 10 / 0.72, "pnl": 10 / 0.72 - 10, "league": "La Liga"},
        ]
        data = winner.aggregate(rows)
        self.assertEqual(data["total"]["bets"], 3)
        self.assertEqual(len(data["bands"]), 2)
        first = data["bands"][0]
        self.assertEqual(first["band"], "0.65–0.70")
        self.assertEqual(first["settled"], 2)
        self.assertAlmostEqual(first["implied"], 0.655)
        self.assertAlmostEqual(first["actual"], 0.5)
        self.assertEqual(len(data["leagues"]), 2)


if __name__ == "__main__":
    unittest.main()
