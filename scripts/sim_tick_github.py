#!/usr/bin/env python3
"""单次 tick：4plus25 + ruleliq + fav/fav_dir，单个模型异常不影响其他模型。"""

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import rule, sim, winner  # noqa: E402

MODULES = (("4plus25", sim), ("ruleliq", rule), ("fav", winner))


def _stderr(message):
    print(message, file=sys.stderr, flush=True)


def run(now=None, log=None):
    now = now or datetime.now(timezone.utc)
    log = log or _stderr
    result = {}
    for name, module in MODULES:
        try:
            values = module.tick(now)
            result[name] = values if isinstance(values, dict) else {"ok": True}
        except Exception as exc:  # noqa: BLE001
            result[name] = {"error": f"{type(exc).__name__}: {exc}"}
            log(f"[sim_tick] {name}: {type(exc).__name__}: {exc}")
    return result


def main():
    result = run()
    if any("error" in value for value in result.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
