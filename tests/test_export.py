"""导出脚本：四个模型 JSON、无变化不重写、变化后更新。"""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import export_stats  # noqa: E402
from trade import config, sim  # noqa: E402


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "trade.db"
        self.out_dir = Path(self.tmp.name) / "site"
        patcher = patch.object(config, "DB_PATH", str(self.db_path))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_exports_four_models_and_skips_unchanged(self):
        changed = export_stats.export(out_dir=self.out_dir)
        self.assertEqual(changed, ["4plus25", "ruleliq", "fav", "fav_dir"])
        files = sorted(p.name for p in self.out_dir.glob("*.json"))
        self.assertEqual(files, ["4plus25.json", "fav.json", "fav_dir.json", "ruleliq.json"])
        first = json.loads((self.out_dir / "4plus25.json").read_text(encoding="utf-8"))
        self.assertEqual(first["total"]["bets"], 0)
        self.assertEqual(first["recent"], [])

        self.assertEqual(export_stats.export(out_dir=self.out_dir), [])
        self.assertEqual(
            json.loads((self.out_dir / "4plus25.json").read_text(encoding="utf-8"))["updatedAt"],
            first["updatedAt"],
        )

    def test_resolved_bet_updates_json(self):
        export_stats.export(out_dir=self.out_dir)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO sim_bets (model, token_id, match_id, kickoff, home, away, line,"
            " price, odds, stake, shares, status, payout, pnl, note)"
            " VALUES ('4plus25','tok','m1','2026-12-27T12:00:00Z','主队','客队','2.5',"
            " 0.75, 1.333, 10, 13.3333, 'won', 13.3333, 3.3333, '赛果 2-2，总进球 4')"
        )
        conn.commit()
        conn.close()
        changed = export_stats.export(out_dir=self.out_dir)
        self.assertEqual(changed, ["4plus25"])
        data = json.loads((self.out_dir / "4plus25.json").read_text(encoding="utf-8"))
        self.assertEqual(data["total"]["won"], 1)
        self.assertAlmostEqual(data["total"]["pnl"], 3.33, places=2)
        self.assertEqual(data["recent"][0]["score"], "2-2")
        self.assertEqual(data["recent"][0]["goals"], 4)

    def test_fav_dir_row_exports_independently(self):
        export_stats.export(out_dir=self.out_dir)
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "INSERT INTO sim_bets (model, token_id, match_id, kickoff, home, away, league, line,"
            " price, odds, stake, shares, status, payout, pnl, note)"
            " VALUES ('fav_dir','tokd','m2','2026-12-27T12:00:00Z','主队','客队','英超','H',"
            " 0.60, 1.667, 10, 16.667, 'won', 16.667, 6.667, 'PM结算 YES=1')"
        )
        conn.commit()
        conn.close()
        changed = export_stats.export(out_dir=self.out_dir)
        self.assertEqual(changed, ["fav_dir"])
        data = json.loads((self.out_dir / "fav_dir.json").read_text(encoding="utf-8"))
        self.assertEqual(data["total"]["bets"], 1)
        self.assertEqual(data["recent"][0]["side"], "H")
        fav = json.loads((self.out_dir / "fav.json").read_text(encoding="utf-8"))
        self.assertEqual(fav["total"]["bets"], 0)


if __name__ == "__main__":
    unittest.main()
