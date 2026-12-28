"""winner.settle_due：PM 已结算优先、错误市场退款、feed 兜底。"""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import winner  # noqa: E402

NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
KICKOFF = NOW - timedelta(hours=3)


class FakeCursor:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []
        self.selects = []

    def execute(self, sql, params=()):
        if sql.lstrip().startswith("SELECT"):
            self.selects.append(sql)
            return FakeCursor(self.rows)
        self.updates.append((sql, params))
        return FakeCursor()

    def commit(self):
        pass

    def close(self):
        pass


def pending_row(token="t1", market="m1"):
    return {
        "id": 1,
        "status": "pending",
        "checked_at": None,
        "kickoff": KICKOFF.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "home": "阿森纳",
        "away": "切尔西",
        "line": "H",
        "stake": 10.0,
        "shares": 20.0,
        "market_id": market,
        "token_id": token,
    }


def market(question, prices=("1", "0"), closed=True, tokens=("t1", "t2")):
    return {
        "question": question,
        "outcomes": '["Yes", "No"]',
        "clobTokenIds": f'["{tokens[0]}", "{tokens[1]}"]',
        "outcomePrices": f'["{prices[0]}", "{prices[1]}"]',
        "closed": closed,
    }


class SettleDueTest(unittest.TestCase):
    def run_settle(self, row, data, feed=None):
        conn = FakeConn([row])
        with patch.object(winner.sim, "_db", return_value=conn), \
                patch.object(winner, "feed_rows", return_value=feed or []), \
                patch.object(winner, "_pm_market", return_value=data):
            settled = winner.settle_due(now=NOW)
        return settled, conn.updates

    def test_pm_win_settles(self):
        settled, updates = self.run_settle(pending_row(), market("Will Arsenal FC win?"))
        self.assertEqual(settled, 1)
        sql, params = updates[0]
        self.assertIn("status=?", sql)
        self.assertEqual(params[:2], ("won", 20.0))
        self.assertAlmostEqual(params[2], 10.0)
        self.assertEqual(params[5], "PM结算 YES=1")

    def test_pm_loss_settles(self):
        settled, updates = self.run_settle(pending_row(), market("Will Arsenal FC win?", prices=("0", "1")))
        self.assertEqual(settled, 1)
        _, params = updates[0]
        self.assertEqual(params[:2], ("lost", 0.0))
        self.assertAlmostEqual(params[2], -10.0)
        self.assertEqual(params[5], "PM结算 YES=0")

    def test_derivative_market_voids(self):
        settled, updates = self.run_settle(pending_row(), market("Arsenal FC to score first?"))
        self.assertEqual(settled, 1)
        sql, params = updates[0]
        self.assertIn("status='void'", sql)
        self.assertEqual(params[0], 10.0)
        self.assertEqual(params[3], "非胜平负市场（先进球等），退款作废")

    def test_pm_unresolved_falls_back_to_feed(self):
        feed = [{
            "date": KICKOFF.astimezone(winner.CST).strftime("%Y-%m-%d"),
            "ko": KICKOFF.astimezone(winner.CST).strftime("%H:%M"),
            "home": "阿森纳",
            "away": "切尔西",
            "status": "finished",
            "sh": 2,
            "sa": 1,
        }]
        settled, updates = self.run_settle(
            pending_row(), market("Will Arsenal FC win?", closed=False), feed=feed
        )
        self.assertEqual(settled, 1)
        _, params = updates[0]
        self.assertEqual(params[:2], ("won", 20.0))
        self.assertIn("赛果 2-1", params[5])

    def test_fav_dir_pending_is_selected_and_settled(self):
        conn = FakeConn([dict(pending_row(), model="fav_dir")])
        with patch.object(winner.sim, "_db", return_value=conn), \
                patch.object(winner, "feed_rows", return_value=[]), \
                patch.object(winner, "_pm_market", return_value=market("Will Arsenal FC win?")):
            settled = winner.settle_due(now=NOW)
        self.assertEqual(settled, 1)
        self.assertIn("'fav','fav_dir'", conn.selects[0])
        _, params = conn.updates[0]
        self.assertEqual(params[:2], ("won", 20.0))


if __name__ == "__main__":
    unittest.main()
