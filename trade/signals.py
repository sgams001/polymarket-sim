"""TTG4 strict/core 信号拉取（按日期做跨进程 TTL 缓存）。

每次调用原本要串行请求 5 个日期；auto/sim/网页各自调用会成倍放大。
这里把每个日期的返回缓存到 data/ttg4-signals-cache.json，默认
config.SIGNAL_TTL 秒内直接复用（跨进程共享），拉取失败时回退到旧缓存。
"""

import base64
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

CST = timezone(timedelta(hours=8))
WANTED_TIERS = {"strict", "core"}
TIER_ORDER = {"strict": 0, "core": 1}
CACHE = Path(config.ROOT) / "data" / "ttg4-signals-cache.json"
KEEP_DAYS = 10


def _fetch(date_str: str):
    url = f"{config.TTG4_BASE.rstrip('/')}/api/signals?date={date_str}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    if config.TTG4_USER:
        token = base64.b64encode(f"{config.TTG4_USER}:{config.TTG4_PASS}".encode()).decode()
        req.add_header("Authorization", f"Basic {token}")
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.load(resp)


def _load_cache():
    try:
        payload = json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    days = payload.get("days") if isinstance(payload, dict) else None
    return days if isinstance(days, dict) else {}


def _save_cache(days):
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(
            json.dumps(
                {
                    "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "days": days,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        tmp.replace(CACHE)
    except OSError:
        pass


def _payload_for(date_str, days, now_ts, max_age):
    entry = days.get(date_str)
    fresh = isinstance(entry, dict) and now_ts - float(entry.get("ts") or 0) <= max_age
    if fresh:
        return entry.get("payload"), False
    try:
        payload = _fetch(date_str)
    except Exception:  # noqa: BLE001
        stale = entry.get("payload") if isinstance(entry, dict) else None
        return stale, False
    days[date_str] = {"ts": now_ts, "payload": payload}
    return payload, True


def _prune(days, used, now_ts):
    keep = set(used)
    recent = {
        k: v
        for k, v in days.items()
        if isinstance(v, dict) and now_ts - float(v.get("ts") or 0) < 86400
    }
    merged = {k: v for k, v in days.items() if k in keep}
    merged.update({k: v for k, v in recent.items() if k not in merged})
    if len(merged) > KEEP_DAYS:
        oldest = sorted(merged.items(), key=lambda item: float(item[1].get("ts") or 0))
        merged = dict(oldest[-KEEP_DAYS:])
    return merged


def fetch_strict_core(days_back: int = 1, days_ahead: int = 3, target: int = 4, max_age=None):
    """strict_core 过滤：只保留 target（4=4+、3=3+）的 strict/core 信号。

    max_age 为缓存 TTL（秒），默认 config.SIGNAL_TTL；传 0 强制刷新。
    """
    max_age = config.SIGNAL_TTL if max_age is None else float(max_age)
    now_ts = time.time()
    days = _load_cache()
    today = datetime.now(CST).date()
    seen, result, used, dirty = set(), [], [], False
    for offset in range(-days_back, days_ahead + 1):
        date_str = (today + timedelta(days=offset)).isoformat()
        used.append(date_str)
        payload, fetched = _payload_for(date_str, days, now_ts, max_age)
        dirty = dirty or fetched
        for sig in (payload or {}).get("signals") or []:
            rules = [
                r
                for r in sig.get("rules") or []
                if r.get("tier") in WANTED_TIERS
                and int(r.get("target") or 4) == target
            ]
            if not rules:
                continue
            match_id = sig.get("match_id")
            if match_id in seen:
                continue
            seen.add(match_id)
            tier = min(rules, key=lambda r: TIER_ORDER.get(r["tier"], 9))["tier"]
            result.append(
                {
                    "match_id": match_id,
                    "kickoff": sig.get("kickoff"),
                    "league": sig.get("league"),
                    "home": sig.get("home_team"),
                    "away": sig.get("away_team"),
                    "tier": tier,
                    "rules": rules,
                    "market_p4p": sig.get("market_p4p"),
                    "model_p4p": sig.get("model_p4p"),
                    "xg_total": sig.get("xg_total"),
                }
            )
    if dirty:
        _save_cache(_prune(days, used, now_ts))
    result.sort(key=lambda s: s["kickoff"] or "")
    return result
