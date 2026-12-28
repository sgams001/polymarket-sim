"""combo-kit 热门参考板（fav-board.json）读取 / 赛程对齐 / 参考线。

参考板由 football-combo-kit 的 scripts/build-fav-board.py 每 5 分钟生成，
字段：tid/jc/league/home/away/kickoff/status/sharp/pin/pinAt/pinInit/
pinAgeMinutes/rawAt/rawAgeMinutes/avg/favSide/favProb/inBand/verifiedLeague。

本模块只读不写；FAV_BOARD 未配置时 winner 走旧的 feed+titan 路径。
"""

import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import match_ttg4  # noqa: E402

CST = timezone(timedelta(hours=8))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) polymarket-trade/favboard"
_CACHE = {"ts": 0.0, "payload": None, "last_ok": None, "error": None}


def reset_cache():
    _CACHE.update(ts=0.0, payload=None, last_ok=None, error=None)


def _read(src):
    src = str(src).strip()
    if src.startswith(("http://", "https://")):
        req = urllib.request.Request(
            src, headers={"User-Agent": UA, "Cache-Control": "no-cache", "Accept": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.load(resp)
    return json.loads(Path(src).read_text(encoding="utf-8-sig"))


def load(max_age=None, source=None):
    """读取参考板；失败时返回上一次成功的数据（可能为 None）。"""
    src = str(source or config.FAV_BOARD or "").strip()
    if not src:
        return None
    ttl = config.FAV_BOARD_TTL if max_age is None else max_age
    now = time.time()
    if _CACHE["payload"] is not None and now - _CACHE["ts"] <= ttl:
        return _CACHE["payload"]
    try:
        payload = _read(src)
        if not isinstance(payload, dict):
            raise ValueError("fav-board 顶层不是对象")
    except Exception as exc:  # noqa: BLE001
        _CACHE["error"] = str(exc)
        return _CACHE["last_ok"]
    _CACHE.update(ts=now, payload=payload, last_ok=payload, error=None)
    return payload


def last_error():
    return _CACHE["error"]


def matches(payload):
    return (payload or {}).get("matches") or []


def parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=CST)


def kickoff_of(row):
    return parse_dt((row or {}).get("kickoff"))


def fixture(row):
    kickoff = kickoff_of(row)
    return kickoff.astimezone(CST).strftime("%Y-%m-%d %H:%M") if kickoff else None


def match_row(payload, home_zh, away_zh, kickoff_cst, max_diff=3 * 3600):
    """按中文队名双端 + 开球 ±3h 对齐参考板行，阈值与 winner._find_feed 一致。"""
    best = None
    for row in matches(payload):
        kickoff = kickoff_of(row)
        if not kickoff:
            continue
        if abs((kickoff.astimezone(CST) - kickoff_cst).total_seconds()) > max_diff:
            continue
        s_home = match_ttg4.team_score(home_zh, {"zh": str(row.get("home") or "")})
        s_away = match_ttg4.team_score(away_zh, {"zh": str(row.get("away") or "")})
        pair = (s_home + s_away) / 2
        if pair >= 0.70 and min(s_home, s_away) >= 0.62 and (best is None or pair > best[0]):
            best = (pair, row)
    return best[1] if best else None


def _probs(obj):
    try:
        h, d, a = float(obj["h"]), float(obj["d"]), float(obj["a"])
    except (KeyError, TypeError, ValueError):
        return None
    total = h + d + a
    if h <= 0 or d <= 0 or a <= 0 or total <= 0:
        return None
    return h / total, d / total, a / total


def reference(payload, row, now=None):
    """参考线：优先平博 T-30；否则平博 latest（sharp）。

    fresh=True 仅当 T-30 流水存在、非初盘、eu.js 抓取未超
    FAV_RAW_MAX_AGE 分钟且参考板未超 FAV_BOARD_MAX_AGE 分钟——
    该标记仅用于诊断参考线时效，不参与锁单。
    """
    if not row:
        return None
    now = now or datetime.now(CST)
    pin = row.get("pin") or {}
    probs = _probs(pin.get("prob") or {})
    if probs:
        at = parse_dt(row.get("pinAt") or pin.get("at"))
        raw_at = parse_dt(row.get("rawAt"))
        board_at = parse_dt((payload or {}).get("updatedAt"))
        age = (now - at).total_seconds() / 60 if at else None
        raw_age = (now - raw_at).total_seconds() / 60 if raw_at else age
        board_age = (now - board_at).total_seconds() / 60 if board_at else None
        fresh = (
            not row.get("pinInit")
            and raw_age is not None
            and raw_age <= config.FAV_RAW_MAX_AGE
            and (board_age is None or board_age <= config.FAV_BOARD_MAX_AGE)
        )
        return {
            "H": probs[0],
            "D": probs[1],
            "A": probs[2],
            "src": "pin",
            "fresh": bool(fresh),
            "ageMinutes": round(max(0.0, age), 1) if age is not None else None,
            "rawAgeMinutes": round(max(0.0, raw_age), 1) if raw_age is not None else None,
            "boardAgeMinutes": round(max(0.0, board_age), 1) if board_age is not None else None,
            "at": row.get("pinAt") or pin.get("at"),
            "rawAt": row.get("rawAt"),
            "init": bool(row.get("pinInit")),
        }
    probs = _probs(row.get("sharp") or {})
    if probs:
        return {
            "H": probs[0],
            "D": probs[1],
            "A": probs[2],
            "src": "sharp",
            "fresh": False,
            "ageMinutes": None,
            "rawAgeMinutes": None,
            "boardAgeMinutes": None,
            "at": None,
            "rawAt": None,
            "init": False,
        }
    return None
