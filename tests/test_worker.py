"""worker：site/data 变化后派发 Pages 部署。"""

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts import worker  # noqa: E402


class CaptureLog:
    def __init__(self):
        self.errors = []

    def __call__(self, message):
        self.errors.append(message)

    def error(self, key, message):
        self.errors.append(message)


class WorkerPagesDispatchTest(unittest.TestCase):
    def _run_cycle(self, sync_paths, dispatch_effect=None):
        log = CaptureLog()
        with patch.object(worker, "_state_fingerprint", return_value=("x",)), \
                patch.object(worker.refresh_matches, "refresh", return_value=False), \
                patch.object(worker.sim_tick_github, "run", return_value={}), \
                patch.object(worker.export_stats, "export", return_value=["fav"]), \
                patch.object(worker, "sync", return_value=sync_paths), \
                patch.object(worker, "dispatch_workflow", side_effect=dispatch_effect) as dispatch:
            worker.run_cycle(
                log=log,
                last_refresh=time.monotonic(),
                repo="sgams001/polymarket-sim",
                token="tok",
            )
        return dispatch, log.errors

    def test_dispatches_pages_when_site_data_committed(self):
        dispatch, errors = self._run_cycle(["state/trade.db", "site/data/fav.json"])
        dispatch.assert_called_once_with("sgams001/polymarket-sim", "main", "pages.yml", "tok")
        self.assertEqual(errors, [])

    def test_skips_pages_when_only_state_committed(self):
        dispatch, errors = self._run_cycle(["state/trade.db"])
        dispatch.assert_not_called()
        self.assertEqual(errors, [])

    def test_pages_dispatch_failure_is_logged(self):
        dispatch, errors = self._run_cycle(
            ["site/data/fav.json"], dispatch_effect=RuntimeError("boom")
        )
        dispatch.assert_called_once()
        self.assertEqual(errors, ["[worker] pages dispatch: boom"])


if __name__ == "__main__":
    unittest.main()
