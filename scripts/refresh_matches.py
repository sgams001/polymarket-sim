#!/usr/bin/env python3
"""刷新 data/matches.json：从赛程站仓库读取，失败时保留本地旧文件。"""

import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MATCHES = ROOT / "data" / "matches.json"
UA = "pm-sim-worker/1.0"


def _token():
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""


def _candidates():
    repo = os.environ.get("MATCHES_REPO", "sgams001/polymarket-football-fixtures")
    branch = os.environ.get("MATCHES_BRANCH", "main")
    custom = os.environ.get("MATCHES_URL", "").strip()
    items = []
    if custom:
        items.append((custom, {}))
    items.append((f"https://raw.githubusercontent.com/{repo}/{branch}/data/matches.json", {}))
    headers = {"Accept": "application/vnd.github.raw"}
    if _token():
        headers["Authorization"] = f"Bearer {_token()}"
    items.append((f"https://api.github.com/repos/{repo}/contents/data/matches.json", headers))
    return items


def _fetch(url, headers):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/json",
            **headers,
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.load(resp)
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise ValueError("invalid matches payload")
    if not payload["matches"]:
        raise ValueError("empty matches payload")
    return payload


def _local_matches():
    try:
        payload = json.loads(MATCHES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload.get("matches") if isinstance(payload, dict) else None


def refresh():
    """拉取新赛程并原子写入；仅 matches 内容变化时重写，失败抛异常。"""
    errors = []
    for url, headers in _candidates():
        try:
            payload = _fetch(url, headers)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{url}: {type(exc).__name__}: {exc}")
            continue
        if _local_matches() == payload.get("matches"):
            return False
        MATCHES.parent.mkdir(parents=True, exist_ok=True)
        tmp = MATCHES.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        tmp.replace(MATCHES)
        return True
    raise RuntimeError("refresh matches failed: " + " | ".join(errors[-2:]))


def main():
    try:
        changed = refresh()
    except Exception as exc:  # noqa: BLE001
        print(f"[refresh_matches] {exc}", file=sys.stderr)
        raise SystemExit(1)
    if changed:
        print("matches updated")


if __name__ == "__main__":
    main()
