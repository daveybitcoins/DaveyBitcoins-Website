"""Bind TradingView scanner rows to dated, completed US regular-session bars."""

import math
from datetime import datetime, timedelta, timezone

if __package__:
    from .market_sessions import exchange_calendar, last_completed_session, utc_now
else:
    from market_sessions import exchange_calendar, last_completed_session, utc_now

# TradingView's stock screener supplies a 15-minute delayed US feed.
CLOSE_BUFFER = timedelta(minutes=16)
BAR_TIME = "Regular Bar Open (UTC epoch)"
BAR_OFFSET = "Regular Bar Offset"
DAILY_FIELDS = (
    "close", "change", "volume", "price_52_week_high", "SMA5", "SMA20",
    "SMA50", "SMA200", "Perf.W", "Perf.1M", "Perf.YTD",
)
WEEKLY_PERIODS = (8, 13, 21)
DATES_AND_LOOKBACKS = [
    "time", "time[1]", "time|1W", "time[1]|1W", "close|1W", "close[1]|1W",
    "average_volume_10d_calc[2]",
] + [f"{field}[1]" for field in DAILY_FIELDS] + [f"EMA{n}[1]|1W" for n in WEEKLY_PERIODS]


def ready_session(now=None):
    now = utc_now(now)
    day = last_completed_session(now)
    market_close = exchange_calendar(day, day).session_close(day).to_pydatetime()
    return day if now >= market_close + CLOSE_BUFFER else None


def utc_open(day):
    return int(exchange_calendar(day, day).session_open(day).timestamp())


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def positive(value):
    result = number(value)
    return result if result is not None and result > 0 else None


def week(epoch):
    value = positive(epoch)
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc).date().isocalendar()[:2]
    except (ValueError, OSError, OverflowError):
        return None


def same_close(first, second):
    return bool(first and second and math.isclose(first, second, abs_tol=0.0001))


def snapshots(frame, session):
    """Use [1] only when it explicitly names the requested prior regular bar."""
    calendar = exchange_calendar(session, session)
    target = int(calendar.session_open(session).timestamp())
    following = calendar.next_session(session)
    following_open = int(calendar.session_open(following).timestamp())
    target_week = week(target)
    out = []
    for row in frame.to_dict(orient="records"):
        current = number(row.get("time"))
        row[BAR_TIME] = None
        row[BAR_OFFSET] = None
        if current == target and same_close(positive(row.get("close")), positive(row.get("close|1W"))) and week(row.get("time|1W")) == target_week:
            row[BAR_TIME], row[BAR_OFFSET] = target, 0
        elif current == following_open and number(row.get("time[1]")) == target:
            prior = positive(row.get("close[1]"))
            current_week = week(current)
            weekly_close = positive(row.get("close|1W"))
            observed_close = positive(row.get("close"))
            expected = {}
            if prior and week(row.get("time|1W")) == current_week:
                if current_week == target_week and same_close(weekly_close, observed_close):
                    if week(row.get("time[1]|1W")) and week(row.get("time[1]|1W")) < target_week:
                        for n in WEEKLY_PERIODS:
                            base = positive(row.get(f"EMA{n}[1]|1W"))
                            latest = positive(row.get(f"EMA{n}|1W"))
                            weight = 2 / (n + 1)
                            if base and latest and same_close(latest, base * (1 - weight) + observed_close * weight):
                                expected[f"EMA{n}|1W"] = base * (1 - weight) + prior * weight
                elif current_week != target_week and week(row.get("time[1]|1W")) == target_week and same_close(positive(row.get("close[1]|1W")), prior):
                    expected = {f"EMA{n}|1W": positive(row.get(f"EMA{n}[1]|1W")) for n in WEEKLY_PERIODS}
            if len(expected) == len(WEEKLY_PERIODS) and all(expected.values()):
                for field in DAILY_FIELDS:
                    row[field] = number(row.get(f"{field}[1]"))
                # Relative volume uses the ten daily bars before the target bar,
                # not the partial overnight volume from the following bar.
                average = positive(row.get("average_volume_10d_calc[2]"))
                row["relative_volume"] = row["volume"] / average if average and row["volume"] is not None else None
                row.update(expected)
                row[BAR_TIME], row[BAR_OFFSET] = target, 1
        out.append(row)
    return frame.__class__(out, columns=[*frame.columns, BAR_TIME, BAR_OFFSET])
