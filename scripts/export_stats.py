#!/usr/bin/env python3
"""导出四个模型的统计 JSON 到 site/data/，内容未变时不重写文件。"""

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from trade import sim, winner  # noqa: E402

SITE_DATA = ROOT / "site" / "data"


def _load_previous(path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    payload = dict(payload)
    payload.pop("updatedAt", None)
    return payload


def _strip_timestamp(payload):
    data = dict(payload)
    data.pop("updatedAt", None)
    return data


def collect():
    return {
        "4plus25": sim.stats("4plus25", recent_limit=20),
        "ruleliq": sim.stats("ruleliq", recent_limit=20),
        "fav": winner.stats("fav", recent_limit=25),
        "fav_dir": winner.stats("fav_dir", recent_limit=25),
    }


def export(out_dir=None):
    """写出发生变化的模型 JSON，返回变化的模型名列表。"""
    out = Path(out_dir) if out_dir else SITE_DATA
    out.mkdir(parents=True, exist_ok=True)
    changed = []
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for model, stats in collect().items():
        path = out / f"{model}.json"
        if _load_previous(path) == _strip_timestamp(stats):
            continue
        payload = dict(stats)
        payload["updatedAt"] = now_iso
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        tmp.replace(path)
        changed.append(model)
    return changed


def main():
    changed = export()
    if changed:
        print("changed=" + ",".join(changed))


if __name__ == "__main__":
    main()
