"""Publish a dated, +/-10% listing-VWAP watch from a fixed research universe."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import statistics
import time
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

if __package__:
    from .market_sessions import exchange_calendar, last_completed_session, utc_now
else:
    from market_sessions import exchange_calendar, last_completed_session, utc_now

ROOT = Path(__file__).resolve().parents[1]
NY = ZoneInfo("America/New_York")
BAND = 10
MIN_COVERAGE = 0.95
MIN_DAILY_DOLLARS = 5_000_000


def ready_session(now):
    # Wait for the provider's regular-session daily bar to finish settling.
    return last_completed_session(utc_now(now) - timedelta(minutes=40))


def bar_dates(result, start, end, expected_open):
    if result["meta"]["exchangeTimezoneName"] != "America/New_York" or result["meta"].get("currency") != "USD":
        raise ValueError("not US dollar regular-session history")
    quote_data = result["indicators"]["quote"][0]
    ts = result["timestamp"]
    values = [quote_data[k] for k in ("high", "low", "close", "volume")]
    if not ts or any(len(col) != len(ts) for col in values):
        raise ValueError("incomplete history arrays")
    rows = {}
    for t, h, l, c, v in zip(ts, *values):
        day = datetime.fromtimestamp(t, NY).date().isoformat()
        if not start <= day <= end:
            continue
        if day == end and t != expected_open:
            raise ValueError("latest bar did not open at the regular-session time")
        if any(not isinstance(x, (float, int)) or isinstance(x, bool) or not math.isfinite(x) or x <= 0 for x in (h, l, c, v)):
            if day == end:
                raise ValueError("no final usable regular-session bar")
            continue
        if day in rows or h < l or c > h + 0.02 or c < l - 0.02:
            raise ValueError("inconsistent daily history")
        rows[day] = (h, l, c, v)
    if end not in rows or len(rows) < 20:
        raise ValueError("missing latest dated bar or sufficient history")
    # Detect truncation without rejecting the handful of anchors whose first
    # session was a vendor placeholder with price but zero volume.
    first = min(rows)
    if (date.fromisoformat(first) - date.fromisoformat(start)).days > 14:
        raise ValueError("history starts too late for its listing anchor")
    return [rows[day] for day in sorted(rows)]


def summary(item, result, session, expected_open):
    if result["meta"].get("symbol") != item["symbol"]:
        raise ValueError("symbol mismatch")
    bars = bar_dates(result, item["anchor"], session, expected_open)
    close = bars[-1][2]
    genesis = math.fsum((h + l + c) / 3 * v for h, l, c, v in bars) / math.fsum(row[3] for row in bars)
    cap = item["shares_b"] * close
    distance = 100 * (close / genesis - 1)
    eligible = 0.5 <= cap <= 15 and statistics.median(c * v for _, _, c, v in bars[-20:]) >= MIN_DAILY_DOLLARS
    if not eligible:
        return False, None
    if not -BAND - 1e-9 <= distance <= BAND + 1e-9:
        return True, None
    return True, dict(symbol=item["symbol"], name=item["name"], anchor=item["anchor"],
                      price=round(close, 6), genesis=round(genesis, 6),
                      mkt_cap_b=round(cap, 6), distance_pct=round(distance, 6))


def provider(item, session):
    start = datetime.fromisoformat(item["anchor"]).replace(tzinfo=timezone.utc)
    stop = datetime.fromisoformat(session).replace(tzinfo=timezone.utc) + timedelta(days=1)
    query = urlencode(dict(period1=int(start.timestamp()), period2=int(stop.timestamp()), interval="1d"))
    ticker = quote(item["symbol"], safe="")
    errors = []
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            req = Request(f"https://{host}/v8/finance/chart/{ticker}?{query}",
                          headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urlopen(req, timeout=18) as response:
                return json.load(response)["chart"]["result"][0]
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            errors.append(str(exc))
            time.sleep(0.3)
    raise ValueError("; ".join(errors))


def build_snapshot(universe, session, expected_open, fetch=provider, workers=5):
    def one(item):
        try:
            ok, row = summary(item, fetch(item, session), session, expected_open)
            return ok, row, None
        except (ValueError, KeyError, IndexError, OSError, TypeError) as exc:
            return False, None, (item["symbol"], str(exc))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(one, universe))
    errors = sorted(error for _, _, error in results if error)
    for symbol, error in errors:
        print(f"{symbol}: {error}", flush=True)
    if not universe or len(errors) / len(universe) > 1 - MIN_COVERAGE + 1e-9:
        raise ValueError(f"Only {len(universe) - len(errors)}/{len(universe)} verified; retain last good snapshot")
    rows = sorted((row for _, row, _ in results if row),
                  key=lambda row: (abs(row["distance_pct"]), row["symbol"]))
    return dict(as_of=session, screened=len(universe)-len(errors),
                universe=len(universe), eligible=sum(ok for ok, _, _ in results),
                band_pct=BAND, unavailable=[symbol for symbol, _ in errors], rows=rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "data/genesis_watch.json")
    args = parser.parse_args()
    session = ready_session(datetime.now(timezone.utc))
    if args.output.is_file():
        existing = json.loads(args.output.read_text())
        if existing.get("band_pct") == BAND and existing.get("as_of", "") >= session:
            print(f"Genesis Watch already has the latest verified session: {session}")
            return
    calendar = exchange_calendar(session, session)
    expected_open = int(calendar.session_open(session).timestamp())
    universe = json.loads((ROOT / "data/genesis_universe.json").read_text())
    if len({item["symbol"] for item in universe}) != len(universe):
        raise ValueError("duplicate ticker in the Genesis universe")
    snapshot = build_snapshot(universe, session, expected_open)
    if ready_session(datetime.now(timezone.utc)) != session:
        raise ValueError("Exchange session changed during capture; retain latest verified data")
    tmp = args.output.with_suffix(".tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"), allow_nan=False)+"\n")
    tmp.replace(args.output)
    print(f"{session}: {len(snapshot['rows'])} names inside the band; {snapshot['screened']}/{len(universe)} histories verified")


if __name__ == "__main__":
    main()
