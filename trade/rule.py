"""O/U 规则模拟 ruleliq：p2.5 0.70–0.90 且 p3.5≥0.50，只买 2.5，T-30 锁价。

ruleliq：不限联赛，按 Gamma 流动性（RULE_LIQ_MIN=2000）过滤。
"""

from datetime import datetime, timedelta, timezone

from . import config, feed, polymarket as pm, sim, winner
from .match import to_zh
from .settle import GIVE_UP_DAYS, RECHECK, SETTLE_AFTER, now_iso, parse_iso

CST = timezone(timedelta(hours=8))
MODELS = ("ruleliq",)


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _qualify(model, p25, p35, spread, depth, liq, league):
    if model != "ruleliq":
        return False
    if not (config.RULE_MIN_25 <= p25 <= config.RULE_MAX_25):
        return False
    if p35 < config.RULE_MIN_35:
        return False
    diff = p25 - p35
    if not (config.RULE_MIN_DIFF <= diff <= config.RULE_MAX_DIFF):
        return False
    if spread is None or spread > config.RULE_MAX_SPREAD:
        return False
    if depth is None or depth < config.RULE_MIN_DEPTH:
        return False
    if liq is None or liq < config.RULE_MIN_LIQ:
        return False
    return liq >= config.RULE_LIQ_MIN


def lock_due(now=None):
    now = now or datetime.now(timezone.utc)
    if not config.RULE_ENABLE:
        return 0
    try:
        events = pm.fetch_events(
            windows=[(now, now + timedelta(minutes=sim.LOCK_EARLY + 10))],
            max_pages=8,
            limit=50,
        )
    except Exception:  # noqa: BLE001
        return 0
    if not events:
        return 0
    conn = sim._db()
    added = 0
    try:
        for event in events:
            try:
                kickoff = pm.event_kickoff(event)
                if not kickoff:
                    continue
                minutes = (kickoff - now).total_seconds() / 60
                if not sim.LOCK_LATE <= minutes <= sim.LOCK_EARLY:
                    continue
                markets = pm.goals_markets(event)
                m25, m35 = markets.get("2.5"), markets.get("3.5")
                if not m25 or not m35:
                    continue
                teams = pm.parse_teams(event.get("title"))
                if not teams:
                    continue
                b25 = pm.book_metrics(m25["token_id"])
                b35 = pm.book_metrics(m35["token_id"])
                if not b25 or not b35:
                    continue
                p25, p35 = b25["ask"], b35["ask"]
                if not p25 or not p35:
                    continue
                liq = _num(m25.get("liquidity"))
                if liq is None:
                    liq = _num(m35.get("liquidity"))
                league = winner.league_of(event)
                liq_val = liq or 0.0
                spread = b25["spread"]
                note = (
                    f"p2.5={p25:.2f} p3.5={p35:.2f} diff={p25 - p35:.3f}"
                    f" spread={spread if spread is not None else 'NA'}"
                    f" liq={liq_val:.0f} lg={league}"
                )
                item = {
                    "match_id": event.get("id"),
                    "event_slug": event.get("slug"),
                    "pm_kickoff": kickoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "home": to_zh(teams[0]),
                    "away": to_zh(teams[1]),
                    "league": league,
                }
                market = {
                    "token_id": m25["token_id"],
                    "market_id": m25["market_id"],
                    "price": p25,
                }
                for model in MODELS:
                    if not _qualify(model, p25, p35, spread, b25["depth"], liq, league):
                        continue
                    added += sim._insert(
                        conn, now, model, item, market, "2.5", event.get("id"), note=note
                    )
            except Exception:  # noqa: BLE001
                continue
        conn.commit()
    finally:
        conn.close()
    return added


def _pm_outcome(row, cache):
    mid = str(row["market_id"] or "").strip()
    if not mid:
        return None
    if mid not in cache:
        try:
            cache[mid] = pm.http_json(f"{config.GAMMA}/markets/{mid}", timeout=15, retries=0)
        except Exception:  # noqa: BLE001
            cache[mid] = None
    data = cache[mid]
    if not isinstance(data, dict) or not data.get("closed"):
        return None
    tokens = [str(x) for x in pm._json_list(data.get("clobTokenIds"))]
    prices = pm._json_list(data.get("outcomePrices"))
    try:
        idx = tokens.index(str(row["token_id"]))
        price = float(prices[idx])
    except (ValueError, IndexError, TypeError):
        return None
    if price >= 0.99:
        return True
    if price <= 0.01:
        return False
    return None


def settle_due(now=None, models=MODELS):
    now = now or datetime.now(timezone.utc)
    models = tuple(models)
    if not models:
        return 0
    conn = sim._db()
    settled = 0
    try:
        pending = conn.execute(
            "SELECT * FROM sim_bets WHERE model IN ({}) AND status='pending'"
            " AND julianday(kickoff) < julianday(?) - ?".format(
                ",".join("?" * len(models))
            ),
            (*models, now_iso(now), SETTLE_AFTER / 1440.0),
        ).fetchall()
        if not pending:
            return 0
        pm_cache = {}
        feed_rows = None
        for row in pending:
            checked = row["checked_at"]
            if checked:
                try:
                    if (now - parse_iso(checked)).total_seconds() < RECHECK:
                        continue
                except ValueError:
                    pass
            won = _pm_outcome(row, pm_cache)
            note = None
            if won is not None:
                note = f"PM结算 Over={1 if won else 0}"
            else:
                if feed_rows is None:
                    try:
                        feed_rows = feed.rows()
                    except Exception:  # noqa: BLE001
                        feed_rows = []
                try:
                    kickoff_cst = parse_iso(row["kickoff"]).astimezone(CST)
                except (TypeError, ValueError):
                    kickoff_cst = now.astimezone(CST)
                match = winner._find_feed(feed_rows, row["home"], row["away"], kickoff_cst)
                result = None
                if match and match.get("status") == "finished":
                    try:
                        result = (int(match.get("sh")), int(match.get("sa")))
                    except (TypeError, ValueError):
                        result = None
                if result is not None:
                    total = result[0] + result[1]
                    won = total > float(row["line"])
                    note = f"赛果 {result[0]}-{result[1]}，总进球 {total}"
            if won is not None:
                payout = round(float(row["shares"] or 0), 4) if won else 0.0
                conn.execute(
                    "UPDATE sim_bets SET status=?, payout=?, pnl=?, settled_at=?, checked_at=?, note=?"
                    " WHERE id=?",
                    (
                        "won" if won else "lost",
                        payout,
                        round(payout - float(row["stake"] or 0), 4),
                        now_iso(now),
                        now_iso(now),
                        note,
                        row["id"],
                    ),
                )
                settled += 1
                continue
            try:
                opened = parse_iso(row["kickoff"])
            except (TypeError, ValueError):
                opened = now
            if now - opened > timedelta(days=GIVE_UP_DAYS):
                conn.execute(
                    "UPDATE sim_bets SET status='void', payout=?, pnl=0, settled_at=?, checked_at=?, note=?"
                    " WHERE id=?",
                    (
                        float(row["stake"] or 0),
                        now_iso(now),
                        now_iso(now),
                        "超时无赛果，按退款处理",
                        row["id"],
                    ),
                )
                settled += 1
                continue
            conn.execute(
                "UPDATE sim_bets SET checked_at=?, note=? WHERE id=?",
                (now_iso(now), "等待赛果", row["id"]),
            )
        conn.commit()
        return settled
    finally:
        conn.close()


def tick(now=None):
    return {"locked": lock_due(now), "settled": settle_due(now)}
