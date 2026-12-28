"""模拟投注统计：赛前 T-30 锁价。

4plus25：TTG4 4+ strict/core，大2.5，仅买入价 0.70–0.80，按 TTG4 单场页赛果结算。
ruleliq：全场 O/U 规则（见 rule.py），只锁 2.5，PM 结算优先。
fav：热门端 1X2（见 winner.py）。
"""

import base64
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, discover, settle, signals
from .match import match_signals
from .settle import GIVE_UP_DAYS, RECHECK, SETTLE_AFTER, now_iso as _now_iso, parse_iso as _parse_iso

CST = timezone(timedelta(hours=8))
MODELS = ("4plus25",)
LOCK_EARLY = 30.0  # 最早 T-30 锁价
LOCK_LATE = 24.0  # 晚于此不再补锁（避免偏离 T-30）
GOALS_RE = re.compile(r"赛果\s*(\d+)\s*-\s*(\d+)\s*[，,]\s*总进球\s*(\d+)")
NOTE_RESULT_RE = re.compile(r"赛果\s*(\d+)-(\d+)\s*[，,]\s*总进球\s*(\d+)")
NOTE_GOALS_RE = re.compile(r"总进球\s*(\d+)")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sim_bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL DEFAULT '4plus25',
    token_id TEXT,
    match_id TEXT,
    fixture_id TEXT,
    slug TEXT,
    market_id TEXT,
    kickoff TEXT,
    home TEXT,
    away TEXT,
    league TEXT,
    line TEXT,
    price REAL,
    odds REAL,
    stake REAL,
    shares REAL,
    status TEXT DEFAULT 'pending',
    payout REAL,
    pnl REAL,
    locked_at TEXT,
    settled_at TEXT,
    checked_at TEXT,
    note TEXT,
    UNIQUE(model, token_id)
)
"""

_COLUMNS = (
    "model, token_id, match_id, fixture_id, slug, market_id, kickoff, home, away,"
    " league, line, price, odds, stake, shares, status, payout, pnl,"
    " locked_at, settled_at, checked_at, note"
)


def _db():
    path = Path(config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA busy_timeout=8000")
    _migrate(conn)
    return conn


def _migrate(conn):
    def tables(name):
        return [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,))]

    cols = [row[1] for row in conn.execute("PRAGMA table_info(sim_bets)")]
    orphan = bool(tables("sim_bets_old"))
    if not cols:
        conn.execute(SCHEMA)
        if orphan:
            legacy = _COLUMNS.replace("model, ", "")
            conn.execute(
                f"INSERT OR IGNORE INTO sim_bets ({_COLUMNS}) SELECT '4plus', {legacy} FROM sim_bets_old"
            )
            conn.execute("DROP TABLE sim_bets_old")
        conn.commit()
        return
    if "model" in cols:
        if orphan:
            conn.execute("DROP TABLE sim_bets_old")
            conn.commit()
        return
    conn.execute("ALTER TABLE sim_bets RENAME TO sim_bets_old")
    conn.execute(SCHEMA)
    legacy = _COLUMNS.replace("model, ", "")
    conn.execute(f"INSERT INTO sim_bets ({_COLUMNS}) SELECT '4plus', {legacy} FROM sim_bets_old")
    conn.execute("DROP TABLE sim_bets_old")
    conn.commit()


def _sig_kickoff(sig):
    return datetime.strptime(sig["kickoff"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=CST)


def _insert(conn, now, model, item, market, line, fixture_id, note=None):
    price = market.get("price")
    if not price:
        return 0
    stake = config.SIM_STAKE
    cur = conn.execute(
        "INSERT OR IGNORE INTO sim_bets (model, token_id, match_id, fixture_id, slug, market_id,"
        " kickoff, home, away, league, line, price, odds, stake, shares, locked_at, note)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            model,
            market["token_id"],
            item.get("match_id"),
            fixture_id,
            item.get("event_slug"),
            market.get("market_id"),
            item.get("pm_kickoff"),
            item.get("home"),
            item.get("away"),
            item.get("league"),
            line,
            round(float(price), 4),
            round(1.0 / float(price), 3),
            stake,
            round(stake / float(price), 4),
            _now_iso(now),
            note,
        ),
    )
    return 1 if cur.rowcount else 0


def _due_signals(now, target):
    due = []
    for sig in signals.fetch_strict_core(target=target):
        try:
            minutes = (_sig_kickoff(sig) - now).total_seconds() / 60
        except (KeyError, TypeError, ValueError):
            continue
        if LOCK_LATE <= minutes <= LOCK_EARLY:
            due.append(sig)
    return due


def _lock_strict_core(now, target, specs):
    """specs: [(model, lines, price_range_or_None), ...]，一次匹配写入多个模型。"""
    all_lines = tuple(dict.fromkeys(line for _, lines, _ in specs for line in lines))
    due = _due_signals(now, target)
    if not due:
        return 0
    events = discover.events_for(due)
    matched = match_signals(due, events, all_lines)
    matched_ids = {item.get("match_id") for item in matched}
    label = "/".join(model for model, _, _ in specs)
    for sig in due:
        if sig.get("match_id") not in matched_ids:
            print(
                f"sim: unmatched {label} {sig.get('match_id')}"
                f" {sig.get('home')} vs {sig.get('away')} kickoff={sig.get('kickoff')}",
                file=sys.stderr,
                flush=True,
            )
    conn = _db()
    added = 0
    try:
        for item in matched:
            for model, lines, price_range in specs:
                for line in lines:
                    market = (item.get("markets") or {}).get(line)
                    if not market or not market.get("price"):
                        continue
                    if price_range is not None:
                        low, high = price_range
                        if not (low <= float(market["price"]) <= high):
                            continue
                    added += _insert(conn, now, model, item, market, line, item.get("event_id"))
        conn.commit()
    finally:
        conn.close()
    return added


def lock_due(now=None):
    """4plus25：TTG4 4+ 信号，大2.5，仅买价 0.70–0.80。"""
    now = now or datetime.now(timezone.utc)
    specs = [("4plus25", ("2.5",), (config.FOURPLUS25_MIN, config.FOURPLUS25_MAX))]
    return _lock_strict_core(now, 4, specs)


def _ttg4_get(path):
    url = f"{config.TTG4_BASE.rstrip('/')}{path}"
    headers = {"Accept": "text/html,application/xhtml+xml"}
    if config.TTG4_USER:
        token = base64.b64encode(f"{config.TTG4_USER}:{config.TTG4_PASS}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8", errors="replace")


def ttg4_result(match_id):
    """从 TTG4 单场页读 (主队进球, 客队进球, 总进球)；赛果未出返回 None。"""
    if not match_id:
        return None
    try:
        html = _ttg4_get("/match/" + urllib.parse.quote(str(match_id), safe="_"))
    except Exception:  # noqa: BLE001
        return None
    match = GOALS_RE.search(html)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def ttg4_goals(match_id):
    """从 TTG4 单场页读总进球；赛果未出返回 None。"""
    result = ttg4_result(match_id)
    return result[2] if result else None


def _result_for(row):
    result = ttg4_result(row["match_id"])
    return (result[0], result[1]) if result else None


def settle_due(now=None):
    now = now or datetime.now(timezone.utc)
    conn = _db()
    try:
        settled = settle.settle_pending(
            conn, "sim_bets", now, "stake", _result_for, models=("4plus25",)
        )
        conn.commit()
        return settled
    finally:
        conn.close()


def _note_result(note):
    text = str(note or "")
    match = NOTE_RESULT_RE.search(text)
    if match:
        return f"{match.group(1)}-{match.group(2)}", int(match.group(3))
    match = NOTE_GOALS_RE.search(text)
    return None, int(match.group(1)) if match else None


def stats(model="4plus25", recent_limit=20):
    if model not in MODELS + ("ruleliq",):
        raise ValueError(f"unknown model: {model}")
    conn = _db()
    try:
        rows = conn.execute("SELECT * FROM sim_bets WHERE model=?", (model,)).fetchall()
        recent = conn.execute(
            "SELECT * FROM sim_bets WHERE model=? ORDER BY id DESC LIMIT ?",
            (model, recent_limit),
        ).fetchall()
    finally:
        conn.close()

    def summary(items):
        won = sum(1 for r in items if r["status"] == "won")
        lost = sum(1 for r in items if r["status"] == "lost")
        void = sum(1 for r in items if r["status"] == "void")
        pending = sum(1 for r in items if r["status"] == "pending")
        staked = sum(float(r["stake"] or 0) for r in items if r["status"] in ("won", "lost", "void"))
        returned = sum(float(r["payout"] or 0) for r in items if r["status"] in ("won", "lost", "void"))
        pnl = returned - staked
        pending_stake = sum(float(r["stake"] or 0) for r in items if r["status"] == "pending")
        return {
            "bets": len(items),
            "pending": pending,
            "pending_stake": round(pending_stake, 2),
            "settled": won + lost + void,
            "won": won,
            "lost": lost,
            "void": void,
            "win_rate": round(won / (won + lost), 4) if won + lost else None,
            "staked": round(staked, 2),
            "returned": round(returned, 2),
            "pnl": round(pnl, 2),
            "roi": round(pnl / staked, 4) if staked else None,
        }

    wanted = {"4plus25": ("2.5",), "ruleliq": ("2.5",)}[model]
    lines = sorted({r["line"] for r in rows} | set(wanted))

    def recent_row(r):
        score, goals = _note_result(r["note"])
        return {
            "id": r["id"],
            "kickoff": r["kickoff"],
            "home": r["home"],
            "away": r["away"],
            "league": r["league"],
            "line": r["line"],
            "price": r["price"],
            "odds": r["odds"],
            "stake": r["stake"],
            "status": r["status"],
            "payout": r["payout"],
            "pnl": r["pnl"],
            "locked_at": r["locked_at"],
            "score": score,
            "goals": goals,
            "note": r["note"],
        }

    return {
        "model": model,
        "updatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "stake": config.SIM_STAKE,
        "lockMinutes": int(LOCK_EARLY),
        "lines": {line: summary([r for r in rows if r["line"] == line]) for line in lines},
        "total": summary(rows),
        "recent": [recent_row(r) for r in recent],
    }


def tick(now=None):
    now = now or datetime.now(timezone.utc)
    locked = lock_due(now)
    settled = settle_due(now)
    return {"locked": locked, "settled": settled}
