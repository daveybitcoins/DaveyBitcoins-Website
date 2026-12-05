#!/usr/bin/env python3
"""Refresh completed Coinbase BTC-USD UTC daily candles, never live quotes."""
import csv
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def completed_closes(candles, start, end):
    """Require every requested completed day before changing the dataset."""
    closes = {}
    for candle in candles:
        stamp, low, high, opening, close, volume = candle
        day = datetime.fromtimestamp(stamp, timezone.utc)
        if not start <= day < end:
            continue
        if day != day.replace(hour=0, minute=0, second=0, microsecond=0):
            raise ValueError("Daily candle is not aligned to midnight UTC")
        if not all(math.isfinite(float(v)) and float(v) > 0 for v in (low, high, opening, close)):
            raise ValueError("Invalid candle price")
        if not low <= close <= high:
            raise ValueError("Close outside candle range")
        closes[day.date().isoformat()] = f"{close:.2f}"
    expected = {(start + timedelta(days=i)).date().isoformat()
                for i in range((end - start).days)}
    if set(closes) != expected:
        raise ValueError(f"Incomplete daily candles: missing {sorted(expected - set(closes))}")
    return closes


def main():
    path = ROOT / "data.csv"
    with path.open(newline="") as handle:
        rows = {row["date"]: row["price"] for row in csv.DictReader(handle)}
    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    # Repair recent provisional entries; preserve older model history.
    start = min(end - timedelta(days=30),
                datetime.fromisoformat(max(rows)).replace(tzinfo=timezone.utc))
    if (end - start).days > 299:
        raise ValueError("History is over 299 days stale; a paginated backfill is required")
    query = urlencode({"granularity": 86400, "start": start.isoformat(), "end": end.isoformat()})
    url = "https://api.exchange.coinbase.com/products/BTC-USD/candles?" + query
    request = Request(url, headers={"User-Agent": "DaveyBitcoins-daily-closes"})
    with urlopen(request, timeout=30) as response:
        candles = json.load(response)
    closes = completed_closes(candles, start, end)
    # Exclude today's still-open UTC candle, including any legacy live entry.
    rows = {day: price for day, price in rows.items() if day < end.date().isoformat()}
    rows.update(closes)
    temporary = path.with_suffix(".csv.tmp")
    with temporary.open("w", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["date", "price"])
        writer.writerows(sorted(rows.items()))
    temporary.replace(path)
    print(f"BTC completed UTC close: {max(closes)} = ${closes[max(closes)]}")


if __name__ == "__main__":
    main()
