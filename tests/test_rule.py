"""ruleliq：规则过滤、T-30 锁单、PM 优先结算与 feed 兜底。"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import rule  # noqa: E402

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
KICKOFF = NOW + timedelta(minutes=28)


class QualifyTest(unittest.TestCase):
    def test_good_for_ruleliq(self):
        self.assertTrue(rule._qualify("ruleliq", 0.72, 0.50, 0.02, 50, 5000, "UAE Pro League"))

    def test_only_ruleliq_enabled(self):
        self.assertFalse(rule._qualify("rule", 0.72, 0.50, 0.02, 50, 5000, "Premier League"))
        self.assertFalse(rule._qualify("ruleliq80", 0.72, 0.50, 0.02, 50, 5000, "UAE Pro League"))

    def test_liquidity_mode_needs_2000(self):
        self.assertFalse(rule._qualify("ruleliq", 0.72, 0.50, 0.02, 50, 1500, "Premier League"))
        self.assertTrue(rule._qualify("ruleliq", 0.72, 0.50, 0.02, 50, 2000, "Premier League"))

    def test_price_bounds(self):
        self.assertFalse(rule._qualify("ruleliq", 0.69, 0.50, 0.02, 50, 5000, "Premier League"))
        self.assertFalse(rule._qualify("ruleliq", 0.95, 0.50, 0.02, 50, 5000, "Premier League"))

    def test_coherence_filters(self):
        self.assertFalse(rule._qualify("ruleliq", 0.72, 0.45, 0.02, 50, 5000, "Premier League"))
        self.assertFalse(rule._qualify("ruleliq", 0.80, 0.40, 0.02, 50, 5000, "Premier League"))
        self.assertFalse(rule._qualify("ruleliq", 0.72, 0.50, 0.05, 50, 5000, "Premier League"))
        self.assertFalse(rule._qualify("ruleliq", 0.72, 0.50, 0.02, 5, 5000, "Premier League"))
        self.assertFalse(rule._qualify("ruleliq", 0.72, 0.50, None, 50, 5000, "Premier League"))


def event(league_event=True):
    start = KICKOFF.strftime("%Y-%m-%dT%H:%M:%SZ")
    markets = []
    for line, token in (("2.5", "tok25"), ("3.5", "tok35")):
        markets.append(
            {
                "id": f"m{line}",
                "question": f"Arsenal vs Chelsea: O/U {line}",
                "outcomes": ["Over", "Under"],
                "clobTokenIds": [token, token + "U"],
                "closed": False,
                "liquidity": "5000",
            }
        )
    return {
        "id": "e1",
        "slug": "arsenal-chelsea",
        "title": "Arsenal vs Chelsea",
        "gameStartTime": start,
        "markets": markets,
    }


def books(token):
    if token == "tok25":
        return {"ask": 0.72, "bid": 0.70, "spread": 0.02, "depth": 50.0, "notional": 500.0}
    return {"ask": 0.50, "bid": 0.48, "spread": 0.02, "depth": 30.0, "notional": 300.0}


class LockDueTest(unittest.TestCase):
    def run_lock(self, league="Premier League", liq=5000):
        calls = []

        def fake_insert(conn, now, model, item, market, line, fixture_id, note=None):
            calls.append({"model": model, "line": line, "price": market["price"], "note": note})
            return 1

        ev = event()
        for market in ev["markets"]:
            market["liquidity"] = liq
        with patch.object(rule.pm, "fetch_events", return_value=[ev]), \
                patch.object(rule.pm, "book_metrics", side_effect=books), \
                patch.object(rule.winner, "league_of", return_value=league), \
                patch.object(rule.sim, "_db", return_value=MagicMock()), \
                patch.object(rule.sim, "_insert", side_effect=fake_insert):
            added = rule.lock_due(now=NOW)
        return added, calls

    def test_top_league_buys_ruleliq(self):
        added, calls = self.run_lock()
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["ruleliq"])
        self.assertEqual(calls[0]["line"], "2.5")
        self.assertIn("p2.5=0.72", calls[0]["note"])

    def test_low_liquidity_skips(self):
        added, calls = self.run_lock(liq=1500)
        self.assertEqual(added, 0)
        self.assertEqual(calls, [])

    def test_other_league_buys_ruleliq(self):
        added, calls = self.run_lock(league="UAE Pro League")
        self.assertEqual(added, 1)
        self.assertEqual([c["model"] for c in calls], ["ruleliq"])


class FakeCursor:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    def execute(self, sql, params=()):
        if sql.lstrip().startswith("SELECT"):
            return FakeCursor(self.rows)
        self.updates.append((sql, params))
        return FakeCursor()

    def commit(self):
        pass

    def close(self):
        pass


def pending_row(kickoff=KICKOFF - timedelta(hours=3), token="tokOver"):
    return {
        "id": 1,
        "status": "pending",
        "checked_at": None,
        "kickoff": kickoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "home": "阿森纳",
        "away": "切尔西",
        "line": "2.5",
        "stake": 10.0,
        "shares": 13.8889,
        "market_id": "m1",
        "token_id": token,
    }


def market(prices=("1", "0"), closed=True):
    return {
        "closed": closed,
        "clobTokenIds": '["tokOver", "tokUnder"]',
        "outcomePrices": f'["{prices[0]}", "{prices[1]}"]',
    }


class SettleDueTest(unittest.TestCase):
    def run_settle(self, row, data, feed=None, matched=None):
        conn = FakeConn([row])
        with patch.object(rule.sim, "_db", return_value=conn), \
                patch.object(rule.pm, "http_json", return_value=data), \
                patch.object(rule.feed, "rows", return_value=feed or []), \
                patch.object(rule.winner, "_find_feed", return_value=matched):
            settled = rule.settle_due(now=NOW)
        return settled, conn.updates

    def test_pm_win(self):
        settled, updates = self.run_settle(pending_row(), market())
        self.assertEqual(settled, 1)
        sql, params = updates[0]
        self.assertIn("status=?", sql)
        self.assertEqual(params[:2], ("won", 13.8889))
        self.assertAlmostEqual(params[2], 3.8889)
        self.assertEqual(params[5], "PM结算 Over=1")

    def test_pm_loss(self):
        settled, updates = self.run_settle(pending_row(), market(("0", "1")))
        self.assertEqual(settled, 1)
        _, params = updates[0]
        self.assertEqual(params[:2], ("lost", 0.0))
        self.assertAlmostEqual(params[2], -10.0)

    def test_feed_fallback_three_goals_wins(self):
        matched = {"status": "finished", "sh": 2, "sa": 1}
        settled, updates = self.run_settle(
            pending_row(), market(closed=False), feed=[matched], matched=matched
        )
        self.assertEqual(settled, 1)
        _, params = updates[0]
        self.assertEqual(params[:2], ("won", 13.8889))
        self.assertIn("赛果 2-1", params[5])

    def test_feed_fallback_one_goal_loses(self):
        matched = {"status": "finished", "sh": 1, "sa": 0}
        settled, updates = self.run_settle(
            pending_row(), market(closed=False), feed=[matched], matched=matched
        )
        self.assertEqual(settled, 1)
        _, params = updates[0]
        self.assertEqual(params[:2], ("lost", 0.0))
        self.assertIn("总进球 1", params[5])

    def test_no_result_waits(self):
        settled, updates = self.run_settle(pending_row(), market(closed=False))
        self.assertEqual(settled, 0)
        self.assertEqual(len(updates), 1)
        self.assertIn("等待赛果", updates[0][1])

    def test_old_bet_voids(self):
        settled, updates = self.run_settle(
            pending_row(kickoff=NOW - timedelta(days=8)), market(closed=False)
        )
        self.assertEqual(settled, 1)
        sql, params = updates[0]
        self.assertIn("status='void'", sql)
        self.assertEqual(params[0], 10.0)

    def test_tick(self):
        with patch.object(rule, "lock_due", return_value=2), \
                patch.object(rule, "settle_due", return_value=1):
            self.assertEqual(rule.tick(NOW), {"locked": 2, "settled": 1})


if __name__ == "__main__":
    unittest.main()
