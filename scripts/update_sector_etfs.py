"""Publish completed-session prices and trend metrics for Select Sector SPDR ETFs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path

if __package__:
    from .market_sessions import exchange_calendar
    from .update_genesis_watch import NY, provider, ready_session
else:
    from market_sessions import exchange_calendar
    from update_genesis_watch import NY, provider, ready_session

ROOT = Path(__file__).resolve().parents[1]
SECTORS = {
    "XLC": "Communication Services", "XLY": "Consumer Discretionary",
    "XLP": "Consumer Staples", "XLE": "Energy", "XLF": "Financials",
    "XLV": "Health Care", "XLI": "Industrials", "XLB": "Materials",
    "XLRE": "Real Estate", "XLK": "Technology", "XLU": "Utilities",
}


def ema(values, length):
    if len(values) < length:
        raise ValueError("insufficient weekly history")
    value = sum(values[:length]) / length
    for close in values[length:]:
        value += (close - value) * 2 / (length + 1)
    return value


def sector_row(symbol, result, regular, high_start):
    meta = result["meta"]
    if (meta.get("symbol"), meta.get("currency"), meta.get("exchangeTimezoneName")) != (symbol, "USD", "America/New_York"):
        raise ValueError("unexpected ticker, currency, or exchange time zone")
    ts = result["timestamp"]
    series = result["indicators"]["quote"][0]
    if not (len(ts) == len(series["high"]) == len(series["close"])):
        raise ValueError("incomplete price history")
    bars = {}
    for stamp, high, close in zip(ts, series["high"], series["close"]):
        day = datetime.fromtimestamp(stamp, NY).date().isoformat()
        if day not in regular:
            continue
        if regular[day] != stamp or day in bars:
            raise ValueError(f"invalid regular-session timestamp for {day}")
        if not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in (close, high)) or close > high + .001:
            raise ValueError(f"invalid OHLC values for {day}")
        bars[day] = (high, close)
    if len(bars) != len(regular):
        raise ValueError(f"only {len(bars)}/{len(regular)} valid daily bars")
    days = sorted(bars)
    closes = [bars[day][1] for day in days]
    close = closes[-1]
    high = max(bars[day][0] for day in days if day >= high_start)
    weekly = {}
    for day in days:
        cal = date.fromisoformat(day).isocalendar()
        weekly[(cal.year, cal.week)] = bars[day][1]
    values = list(weekly.values())
    e8, e13, e21 = (ema(values, i) for i in (8, 13, 21))
    trend = "Bullish" if close > e8 > e13 > e21 else "Bearish" if close < e8 < e13 < e21 else "Mixed"
    pct = lambda base: round(100 * (close / base - 1), 6)
    return dict(symbol=symbol, name=SECTORS[symbol], price=round(close, 6),
                high_52w=round(high, 6), from_high_pct=pct(high), chg_1d=pct(closes[-2]),
                chg_5d=pct(closes[-6]), chg_21d=pct(closes[-22]),
                ema8=round(e8, 6), ema13=round(e13, 6), ema21=round(e21, 6), trend=trend)


def build_snapshot(session, fetch=provider):
    end = date.fromisoformat(session)
    start = (end - timedelta(days=1096)).isoformat()
    high_start = (end - timedelta(weeks=52)).isoformat()
    calendar = exchange_calendar(start, session)
    regular = {day.strftime("%Y-%m-%d"): int(calendar.session_open(day).timestamp())
               for day in calendar.sessions_in_range(start, session)}
    def capture(symbol):
        try:
            return sector_row(symbol, fetch({"symbol": symbol, "anchor": start}, session), regular, high_start)
        except (ValueError, KeyError, IndexError, TypeError, OSError) as exc:
            raise ValueError(f"{symbol}: {exc}") from exc
    with ThreadPoolExecutor(max_workers=4) as executor:
        rows = list(executor.map(capture, SECTORS))
    return dict(as_of=session, rows=sorted(rows, key=lambda row: (-row["from_high_pct"], row["symbol"])))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "data/sector_etfs.json")
    args = parser.parse_args()
    session = ready_session(datetime.now(timezone.utc))
    if args.output.exists():
        old = json.loads(args.output.read_text())
        if old.get("as_of", "") >= session and len(old.get("rows", [])) == len(SECTORS):
            print(f"Sector ETFs already current: {old['as_of']}")
            return
    snapshot = build_snapshot(session)
    if ready_session(datetime.now(timezone.utc)) != session:
        raise ValueError("Session changed; retain prior verified data")
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(snapshot, indent=2, allow_nan=False) + "\n")
    temp.replace(args.output)
    print(f"{session}: verified {len(snapshot['rows'])} sector ETFs")


if __name__ == "__main__":
    main()

