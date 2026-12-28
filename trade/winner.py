"""Polymarket 足球 1X2 热门端模拟（Favorite-Longshot Bias）。

策略来源：https://leolabs.me/blog/reverse-engineer-5m/
- Polymarket 足球胜平负被拆成每队一个 2-way 市场（Will X win? Yes/No），
  热门端（0.45–0.85）被系统性低估，冷门端被高估。
- 只买热门端 YES，持有到结算，不提前卖出。
- 参考板内（竞彩 ∪ 欧洲、区间内）且 PM 价格落在区间内即模拟买入。
- FAV_ALL_LEAGUES=1 时不按 FAV_LEAGUES 过滤，但必须命中参考板；
  参考板不可用时仍回退 FAV_LEAGUES。
- fav_dir 为独立对照分支：同一热门信号内，主队热门仅买 0.55–<0.65，
  客队热门仅买 ≥0.65；原有 fav 分支保持不变。

锁价口径与 sim.py 一致（开球前 T-30..T-24）；赛果取 43.139 推荐台 feed 的完场比分。
参考线（平博去水）仅供脚本诊断，不参与锁单。
本模块只写 sim_bets（模拟盘），不涉及真实下单。
"""

import re
import sys
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

from . import config, favboard, feed, polymarket as pm, sim
from .match import to_zh
from .settle import GIVE_UP_DAYS, RECHECK, SETTLE_AFTER, now_iso, parse_iso

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import match_ttg4  # noqa: E402
import update as site_update  # noqa: E402

CST = timezone(timedelta(hours=8))
MODELS = ("fav", "fav_dir")
LOCK_EARLY = sim.LOCK_EARLY
LOCK_LATE = sim.LOCK_LATE
BAND_WIDTH = 0.05


def fav_dir_qualifies(side, price):
    """主队热门 0.55–<0.65；客队热门 ≥0.65；两者仍需在 FAV_MIN..FAV_MAX 内。"""
    try:
        value = float(price)
    except (TypeError, ValueError):
        return False
    if not config.FAV_MIN <= value <= config.FAV_MAX:
        return False
    if side == "H":
        return config.FAV_DIR_HOME_MIN <= value < config.FAV_DIR_HOME_MAX
    if side == "A":
        return value >= config.FAV_DIR_AWAY_MIN
    return False

DRAW_RE = re.compile(r"^\s*(draw|tie|平局)\s*$", re.I)
WIN_Q = re.compile(r"\bwill\s+(.+?)\s+win\b", re.I)
SKIP_Q = re.compile(
    r"(half|corner|card|booking|goalscorer|total goal|both teams|exact score|halftime|"
    r"handicap|shots|fouls|offside|penalty|qualif|to advance|top ?\d|relegat|"
    r"score first|first to score|clean sheet|win to nil|team total)",
    re.I,
)
TEAM_SUFFIX = re.compile(r"\b(fc|afc|cf|sc|ac|as|ss|ssc|rc|cd|ca|club|sl|sk|sv|vfl|vfb|tsg|us|ud|fk|if|bk|afc)$")


def _norm_team(name):
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = TEAM_SUFFIX.sub("", s).strip()
    return s


def _side_of(name, home, away):
    n = _norm_team(name)
    if not n:
        return None
    h, a = _norm_team(home), _norm_team(away)

    def same(x, y):
        if not x or not y:
            return False
        if x == y or (len(x) >= 4 and x in y) or (len(y) >= 4 and y in x):
            return True
        return SequenceMatcher(None, x, y).ratio() >= 0.86

    if same(n, h) and not same(n, a):
        return "H"
    if same(n, a) and not same(n, h):
        return "A"
    if same(n, h) and same(n, a):
        return "H" if SequenceMatcher(None, n, h).ratio() >= SequenceMatcher(None, n, a).ratio() else "A"
    return None


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def winner_markets(event, include_closed=False):
    """解析事件的 1X2 队胜市场 → {side: info}。

    兼容两种结构：每队独立 Yes/No 市场；三选一 moneyline（含 Draw）。
    """
    teams = pm.parse_teams(event.get("title"))
    if not teams:
        return {}
    home_en, away_en = teams
    found = {}
    for market in event.get("markets") or []:
        if not isinstance(market, dict):
            continue
        if market.get("closed") and not include_closed:
            continue
        question = str(market.get("question") or "")
        if SKIP_Q.search(question):
            continue
        outcomes = pm._json_list(market.get("outcomes"))
        tokens = pm._json_list(market.get("clobTokenIds"))
        final_prices = pm._json_list(market.get("outcomePrices"))
        if not outcomes or len(outcomes) != len(tokens):
            continue
        low = [str(o).strip().lower() for o in outcomes]
        group = re.sub(r"\s*\(.*?\)$", "", str(market.get("groupItemTitle") or "")).strip()

        if len(outcomes) == 2 and set(low) == {"yes", "no"}:
            hit = WIN_Q.search(question)
            if not hit:
                continue
            team = group or hit.group(1)
            team = re.sub(r"\s*\(.*?\)$", "", team).strip(" ?.")
            if not team or DRAW_RE.match(team):
                continue
            side = _side_of(team, home_en, away_en)
            if not side:
                continue
            idx = low.index("yes")
            found[side] = {
                "side": side,
                "team": team,
                "kind": "yesno",
                "token_id": tokens[idx],
                "market_id": market.get("id"),
                "question": question,
                "neg_risk": bool(market.get("negRisk")),
                "final": _num(final_prices[idx]) if idx < len(final_prices) else None,
            }
        elif len(outcomes) >= 3:
            for idx, outcome in enumerate(outcomes):
                name = str(outcome).strip()
                if DRAW_RE.match(name) or "draw" in name.lower():
                    continue
                side = _side_of(name, home_en, away_en)
                if not side:
                    continue
                found[side] = {
                    "side": side,
                    "team": name,
                    "kind": "moneyline",
                    "token_id": tokens[idx],
                    "market_id": market.get("id"),
                    "question": question,
                    "neg_risk": bool(market.get("negRisk")),
                    "final": _num(final_prices[idx]) if idx < len(final_prices) else None,
                }
    return found


def league_of(event):
    try:
        return site_update.resolve_league(event)
    except Exception:  # noqa: BLE001
        return "Football"


_FEED = {"ts": 0.0, "rows": []}


def feed_rows(max_age=90):
    now = time.time()
    if _FEED["ts"] and now - _FEED["ts"] <= max_age:
        return _FEED["rows"]
    try:
        rows = feed.rows()
    except Exception:  # noqa: BLE001
        return _FEED["rows"]
    _FEED.update(ts=now, rows=rows)
    return rows


def _find_feed(rows, home_zh, away_zh, kickoff_cst):
    best = None
    for match in rows:
        dt = feed.kickoff(match)
        if not dt:
            continue
        if abs((dt - kickoff_cst).total_seconds()) > 3 * 3600:
            continue
        s_home = match_ttg4.team_score(home_zh, {"zh": str(match.get("home") or "")})
        s_away = match_ttg4.team_score(away_zh, {"zh": str(match.get("away") or "")})
        pair = (s_home + s_away) / 2
        if pair >= 0.70 and min(s_home, s_away) >= 0.62 and (best is None or pair > best[0]):
            best = (pair, match)
    return best[1] if best else None


def ref_probs(feed_match):
    """参考线概率：sharp（锐彩去水）→ pInit → 平均欧赔去水。"""
    if not feed_match:
        return None
    for key in ("sharp", "pInit"):
        obj = feed_match.get(key) or {}
        try:
            h, d, a = float(obj["h"]), float(obj["d"]), float(obj["a"])
        except (KeyError, TypeError, ValueError):
            continue
        total = h + d + a
        if h > 0 and d > 0 and a > 0 and total > 0:
            return {"H": h / total, "D": d / total, "A": a / total, "src": key}
    try:
        h, d, a = float(feed_match["avgH"]), float(feed_match["avgD"]), float(feed_match["avgA"])
        inv = [1.0 / h, 1.0 / d, 1.0 / a]
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None
    if min(h, d, a) <= 1:
        return None
    total = sum(inv)
    return {"H": inv[0] / total, "D": inv[1] / total, "A": inv[2] / total, "src": "avg"}


def _ask(token_id):
    try:
        price, _odds, _depth = pm.over_price(token_id)
    except Exception:  # noqa: BLE001
        return None
    return price


def lock_due(now=None):
    """开球前 T-30..T-24 锁价：热门端 YES 价格落在 [FAV_MIN, FAV_MAX]。"""
    now = now or datetime.now(timezone.utc)
    if not config.FAV_ENABLE:
        return 0
    try:
        events = pm.fetch_events(
            windows=[(now, now + timedelta(minutes=LOCK_EARLY + 10))], max_pages=8, limit=50
        )
    except Exception:  # noqa: BLE001
        return 0
    if not events:
        return 0
    leagues = {str(x).strip().lower() for x in config.FAV_LEAGUES}
    board = favboard.load()
    rows = feed_rows()
    added = 0
    for event in events:
        try:
            league = league_of(event)
            if (board is None or not config.FAV_ALL_LEAGUES) and league.lower() not in leagues:
                continue
            kickoff = pm.event_kickoff(event)
            if not kickoff:
                continue
            minutes = (kickoff - now).total_seconds() / 60
            if not LOCK_LATE <= minutes <= LOCK_EARLY:
                continue
            markets = winner_markets(event)
            if len(markets) < 2:
                continue
            teams = pm.parse_teams(event.get("title"))
            if not teams:
                continue
            home_zh, away_zh = to_zh(teams[0]), to_zh(teams[1])
            kickoff_cst = kickoff.astimezone(CST)
            if board is not None:
                board_match = favboard.match_row(board, home_zh, away_zh, kickoff_cst)
                if not board_match:
                    continue
                fixture = favboard.fixture(board_match)
            else:
                feed_match = _find_feed(rows, home_zh, away_zh, kickoff_cst)
                fixture = f"{feed_match.get('date')} {feed_match.get('ko')}" if feed_match else None

            prices = {}
            for side, info in markets.items():
                price = _ask(info["token_id"])
                if price and 0 < price < 1:
                    prices[side] = float(price)
            if len(prices) < 2:
                continue
            fav_side = max(prices, key=lambda s: prices[s])
            fav_price = prices[fav_side]
            if not config.FAV_MIN <= fav_price <= config.FAV_MAX:
                continue

            item = {
                "match_id": event.get("id"),
                "event_slug": event.get("slug"),
                "pm_kickoff": kickoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "home": home_zh,
                "away": away_zh,
                "league": league,
            }
            info = markets[fav_side]
            market = {
                "token_id": info["token_id"],
                "market_id": info["market_id"],
                "price": round(fav_price, 4),
            }
            conn = sim._db()
            try:
                models = ["fav"]
                if fav_dir_qualifies(fav_side, fav_price):
                    models.append("fav_dir")
                for model in models:
                    added += sim._insert(conn, now, model, item, market, fav_side, fixture)
                conn.commit()
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            continue
    return added


def _pm_market(market_id, cache):
    mid = str(market_id or "").strip()
    if not mid:
        return None
    if mid not in cache:
        try:
            cache[mid] = pm.http_json(f"{config.GAMMA}/markets/{mid}", timeout=15, retries=0)
        except Exception:  # noqa: BLE001
            cache[mid] = None
    return cache[mid]


def _pm_settlement(row, data):
    """返回 (kind, won)：derivative=应退款作废，resolved=按 PM 结果结算。"""
    if not isinstance(data, dict):
        return None, None
    outcomes = [str(x).strip().lower() for x in pm._json_list(data.get("outcomes"))]
    tokens = [str(x) for x in pm._json_list(data.get("clobTokenIds"))]
    prices = pm._json_list(data.get("outcomePrices"))
    if len(outcomes) == 2 and set(outcomes) == {"yes", "no"}:
        if not WIN_Q.search(str(data.get("question") or "")):
            return "derivative", None
    if not data.get("closed"):
        return None, None
    try:
        idx = tokens.index(str(row["token_id"]))
        price = float(prices[idx])
    except (ValueError, IndexError, TypeError):
        return None, None
    if price >= 0.99:
        return "resolved", True
    if price <= 0.01:
        return "resolved", False
    return None, None


def settle_due(now=None):
    now = now or datetime.now(timezone.utc)
    conn = sim._db()
    settled = 0
    try:
        pending = conn.execute(
            "SELECT * FROM sim_bets WHERE model IN ('fav','fav_dir') AND status='pending'"
            " AND julianday(kickoff) < julianday(?) - ?",
            (now_iso(now), SETTLE_AFTER / 1440.0),
        ).fetchall()
        if not pending:
            return 0
        rows = feed_rows(0)
        pm_cache = {}
        for row in pending:
            checked = row["checked_at"]
            if checked:
                try:
                    if (now - parse_iso(checked)).total_seconds() < RECHECK:
                        continue
                except ValueError:
                    pass
            pm_kind, pm_won = _pm_settlement(row, _pm_market(row["market_id"], pm_cache))
            if pm_kind == "derivative":
                conn.execute(
                    "UPDATE sim_bets SET status='void', payout=?, pnl=0, settled_at=?, checked_at=?, note=?"
                    " WHERE id=?",
                    (
                        float(row["stake"] or 0),
                        now_iso(now),
                        now_iso(now),
                        "非胜平负市场（先进球等），退款作废",
                        row["id"],
                    ),
                )
                settled += 1
                continue
            if pm_kind == "resolved":
                payout = round(float(row["shares"] or 0), 4) if pm_won else 0.0
                conn.execute(
                    "UPDATE sim_bets SET status=?, payout=?, pnl=?, settled_at=?, checked_at=?, note=?"
                    " WHERE id=?",
                    (
                        "won" if pm_won else "lost",
                        payout,
                        round(payout - float(row["stake"] or 0), 4),
                        now_iso(now),
                        now_iso(now),
                        f"PM结算 YES={1 if pm_won else 0}",
                        row["id"],
                    ),
                )
                settled += 1
                continue
            try:
                kickoff_cst = parse_iso(row["kickoff"]).astimezone(CST)
            except (TypeError, ValueError):
                kickoff_cst = now.astimezone(CST)
            match = _find_feed(rows, row["home"], row["away"], kickoff_cst)
            result = None
            if match and match.get("status") == "finished":
                try:
                    result = (int(match.get("sh")), int(match.get("sa")))
                except (TypeError, ValueError):
                    result = None
            if result is not None:
                home_goals, away_goals = result
                winner = "H" if home_goals > away_goals else "A" if away_goals > home_goals else "D"
                won = row["line"] == winner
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
                        f"赛果 {home_goals}-{away_goals}，"
                        + ("主胜" if winner == "H" else "客胜" if winner == "A" else "平局"),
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
                    (float(row["stake"] or 0), now_iso(now), now_iso(now), "超时无赛果，按退款处理", row["id"]),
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


def _get(row, key, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return default
    return default if value is None else value


def _summary(items):
    won = sum(1 for r in items if _get(r, "status") == "won")
    lost = sum(1 for r in items if _get(r, "status") == "lost")
    void = sum(1 for r in items if _get(r, "status") == "void")
    pending = sum(1 for r in items if _get(r, "status") == "pending")
    done = [r for r in items if _get(r, "status") in ("won", "lost", "void")]
    staked = sum(float(_get(r, "stake") or 0) for r in done)
    returned = sum(float(_get(r, "payout") or 0) for r in done)
    pnl = returned - staked
    pending_stake = sum(float(_get(r, "stake") or 0) for r in items if _get(r, "status") == "pending")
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


def _band_of(price):
    if price is None:
        return None
    value = float(price)
    index = int((value - config.FAV_MIN) / BAND_WIDTH)
    if index < 0:
        index = 0
    return round(config.FAV_MIN + index * BAND_WIDTH, 2)


def _band_label(low):
    return f"{low:.2f}–{low + BAND_WIDTH:.2f}"


def aggregate(items):
    """按入场价分桶 + 分联赛聚合；items 可来自 sqlite Row 或 dict。"""
    done = [r for r in items if _get(r, "status") in ("won", "lost", "void")]
    bands, leagues = {}, {}
    for row in done:
        band = _band_of(_get(row, "price"))
        if band is not None:
            bands.setdefault(band, []).append(row)
        leagues.setdefault(str(_get(row, "league") or "-"), []).append(row)

    band_rows = []
    for low in sorted(bands):
        rows = bands[low]
        summary = _summary(rows)
        prices = [float(_get(r, "price") or 0) for r in rows if _get(r, "status") in ("won", "lost")]
        implied = sum(prices) / len(prices) if prices else None
        actual = summary["win_rate"]
        band_rows.append(
            {
                "band": _band_label(low),
                "implied": round(implied, 4) if implied is not None else None,
                "actual": actual,
                "edge": round(actual - implied, 4) if actual is not None and implied is not None else None,
                "settled": summary["settled"],
                "won": summary["won"],
                "lost": summary["lost"],
                "staked": summary["staked"],
                "pnl": summary["pnl"],
                "roi": summary["roi"],
            }
        )
    league_rows = [{"league": name, **_summary(rows)} for name, rows in sorted(leagues.items())]
    return {"bands": band_rows, "leagues": league_rows, "total": _summary(items)}


def _recent(row):
    side = _get(row, "line")
    team = _get(row, "home") if side == "H" else _get(row, "away") if side == "A" else "-"
    return {
        "id": _get(row, "id"),
        "kickoff": _get(row, "kickoff"),
        "home": _get(row, "home"),
        "away": _get(row, "away"),
        "side": side,
        "team": team,
        "price": _get(row, "price"),
        "odds": _get(row, "odds"),
        "stake": _get(row, "stake"),
        "status": _get(row, "status"),
        "payout": _get(row, "payout"),
        "pnl": _get(row, "pnl"),
        "locked_at": _get(row, "locked_at"),
        "note": _get(row, "note"),
    }


def stats(model="fav", recent_limit=25):
    if model not in MODELS:
        raise ValueError(f"unknown model: {model}")
    conn = sim._db()
    try:
        rows = conn.execute("SELECT * FROM sim_bets WHERE model=?", (model,)).fetchall()
        recent = conn.execute(
            "SELECT * FROM sim_bets WHERE model=? ORDER BY id DESC LIMIT ?", (model, recent_limit)
        ).fetchall()
    finally:
        conn.close()
    data = aggregate(rows)
    data.update(
        model=model,
        stake=config.FAV_STAKE,
        lockMinutes=int(LOCK_EARLY),
        updatedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        filters={
            "leagues": list(config.FAV_LEAGUES),
            "allLeagues": bool(config.FAV_ALL_LEAGUES),
            "min": config.FAV_MIN,
            "max": config.FAV_MAX,
        },
        recent=[_recent(r) for r in recent],
    )
    return data


def tick(now=None):
    return {"locked": lock_due(now), "settled": settle_due(now)}
