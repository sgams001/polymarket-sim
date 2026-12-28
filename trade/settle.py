"""结算公共逻辑：开赛后查赛果 → 输赢/走水，sim 与 auto 共用。

两边的差异只有表名、金额列和赛果来源（TTG4 单场页 / 大2.5 推荐台），
由调用方传入 result_for(row) -> (主队进球, 客队进球) 或 None。
"""

from datetime import datetime, timedelta, timezone

SETTLE_AFTER = 120  # 开赛后多少分钟开始查赛果（含中场/补时）
RECHECK = 20 * 60  # 同一单两次查询结算的最小间隔（秒）
GIVE_UP_DAYS = 7


def now_iso(now):
    return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def settle_pending(conn, table, now, amount_col, result_for, models=None):
    """结算 table 中 pending 且已过结算时间的行，返回本次结算条数。

    注意：table/amount_col 只来自模块内常量，不接收外部输入。
    models 给定时只结算这些 model 值（表需含 model 列）。
    """
    sql = (
        f"SELECT * FROM {table} WHERE status='pending'"
        " AND julianday(kickoff) < julianday(?) - ?"
    )
    params = [now_iso(now), SETTLE_AFTER / 1440.0]
    if models:
        sql += f" AND model IN ({','.join('?' * len(models))})"
        params.extend(models)
    rows = conn.execute(sql, params).fetchall()
    settled = 0
    for row in rows:
        checked = row["checked_at"]
        if checked:
            try:
                if (now - parse_iso(checked)).total_seconds() < RECHECK:
                    continue
            except ValueError:
                pass

        result = result_for(row)
        amount = float(row[amount_col] or 0)
        if result is not None:
            home, away = result
            goals = home + away
            won = goals > float(row["line"])
            payout = round(float(row["shares"] or 0), 4) if won else 0.0
            conn.execute(
                f"UPDATE {table} SET status=?, payout=?, pnl=?, settled_at=?,"
                " checked_at=?, note=? WHERE id=?",
                (
                    "won" if won else "lost",
                    payout,
                    round(payout - amount, 4),
                    now_iso(now),
                    now_iso(now),
                    f"赛果 {home}-{away}，总进球 {goals}",
                    row["id"],
                ),
            )
            settled += 1
            continue

        opened = parse_iso(row["kickoff"])
        if now - opened > timedelta(days=GIVE_UP_DAYS):
            conn.execute(
                f"UPDATE {table} SET status='void', payout=?, pnl=0, settled_at=?,"
                " checked_at=?, note=? WHERE id=?",
                (amount, now_iso(now), now_iso(now), "超时无赛果，按退款处理", row["id"]),
            )
            settled += 1
            continue
        conn.execute(
            f"UPDATE {table} SET checked_at=?, note=? WHERE id=?",
            (now_iso(now), "等待赛果", row["id"]),
        )
    return settled
