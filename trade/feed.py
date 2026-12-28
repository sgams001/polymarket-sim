"""43.139 推荐台 feed：fav 锁单/结算与规则结算兜底共用。"""

import json
import urllib.request
from datetime import datetime, timedelta, timezone

from . import config

CST = timezone(timedelta(hours=8))


def rows():
    req = urllib.request.Request(
        config.O25_FEED,
        headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 pm-trade"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.load(resp)
    return payload.get("matches") or [] if isinstance(payload, dict) else []


def kickoff(match):
    date = str(match.get("date") or "")
    ko = str(match.get("ko") or "")
    if not date or not ko:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(f"{date} {ko}", fmt).replace(tzinfo=CST)
        except ValueError:
            continue
    return None
