#!/usr/bin/env python3
"""Reconcile recent completed daily QQQ or VIX closes without publishing intraday quotes."""
import argparse
import csv
import math
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from market_sessions import exchange_sessions, last_completed_session, utc_now

ROOT = Path(__file__).resolve().parents[1]
# Allow daily-close dissemination to settle; VIX's options session is longer
# than the equity session, including NYSE early-close days.
FEEDS = {
    "qqq": ("QQQ", "data_qqq.csv", 20),
    "vix": ("^VIX", "data_vix.csv", 35),
}
LOOKBACK_DAYS = 60
# Cboe's official Dec. 7, 2026 restatement (C2026120701), page 1:
# https://cdn.cboe.com/resources/release_notes/2026/Announcement_Regarding_Restated_Values_VIX_and_Related_Indices.pdf
# Yahoo continued to return the originally published closes on Dec. 26.
# Accept the original or corrected quote; fail closed on any other value
# until a new official restatement can be checked.
VIX_RESTATEMENTS = {
    date(2026, 11, 27): ("23.81", "23.76"),
    date(2026, 11, 30): ("21.96", "21.85"),
    date(2026, 12, 1): ("19.26", "19.08"),
    date(2026, 12, 2): ("18.38", "18.21"),
}


def completed_cutoff(feed, now=None):
    """Anchor against a single pre-fetch clock using a conservative close buffer."""
    return date.fromisoformat(last_completed_session(
        utc_now(now) - timedelta(minutes=FEEDS[feed][2])
    ))


def read_history(path):
    existing = {}
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["date", "price"]:
            raise ValueError(f"{path}: unexpected header")
        for row in reader:
            d = date.fromisoformat(row["date"])
            p = float(row["price"])
            if d in existing or not math.isfinite(p) or p <= 0:
                raise ValueError(f"{path}: duplicate date or bad close for {d}")
            existing[d] = row["price"]
    if not existing:
        raise ValueError(f"{path}: empty existing history")
    return existing


def reconcile(existing, frame, feed, start, cutoff):
    """Require every completed equity session; permit extra valid VIX observations.

    An absent or null expected bar must not be repaired with an old stored value,
    since that value may itself be provisional. No partial output is emitted.
    """
    if frame.empty or "Close" not in frame.columns.get_level_values(0):
        raise RuntimeError(f"{feed}: missing close data; existing history preserved")
    if not frame.index.is_unique or not frame.index.is_monotonic_increasing:
        raise RuntimeError(f"{feed}: duplicate or unsorted source dates")
    series = frame["Close"]
    if hasattr(series, "columns"):
        if len(series.columns) != 1:
            raise RuntimeError(f"{feed}: expected a single ticker")
        series = series.iloc[:, 0]
    expected = set(map(date.fromisoformat, exchange_sessions(start.isoformat(), cutoff.isoformat())))
    incoming = {}
    seen = set()
    for timestamp, val in series.items():
        d = timestamp.date()
        if not start <= d <= cutoff:
            continue  # includes any currently open session
        if d in seen:
            raise RuntimeError(f"{feed}: duplicate session {d}")
        seen.add(d)
        # Index values can appear on some equity holidays. Never invent them,
        # and never require an observation merely because a holiday exists.
        if d not in expected and (feed != "vix" or d.weekday() >= 5):
            continue
        try:
            p = float(val)
        except (TypeError, ValueError):
            p = math.nan
        if math.isfinite(p) and p > 0:
            incoming[d] = f"{p:.2f}"
    missing = sorted(expected - incoming.keys())
    if missing:
        raise RuntimeError(f"{feed}: missing/invalid completed closes {missing}; existing history preserved")
    # A premature row written by an older updater cannot be treated as final.
    # Keep the last-known file untouched until it can be reconciled safely.
    if max(existing) > cutoff:
        raise RuntimeError(f"{feed}: stored data extends beyond completed cutoff {cutoff}; retry after close")
    if feed == "vix":
        for d, (original, corrected) in VIX_RESTATEMENTS.items():
            if d not in incoming:
                continue  # Do not synthesize a missing source observation.
            if incoming[d] not in (original, corrected):
                raise RuntimeError(f"vix: unexpected close for restated date {d}; verify Cboe bulletin")
            incoming[d] = corrected
    merged = dict(existing)
    for d, p in incoming.items():
        if d not in existing or float(existing[d]) != float(p):
            merged[d] = p
    return merged


def refresh(feed, download, now=None, root=ROOT):
    """Refresh a bounded rolling window, extending it if the existing file is older."""
    _, filename, _ = FEEDS[feed]
    path = Path(root) / filename
    existing = read_history(path)
    cutoff = completed_cutoff(feed, now)
    start = max(min(existing), min(max(existing), cutoff - timedelta(days=LOOKBACK_DAYS - 1)))
    frame = download(start=start.isoformat(), end=(cutoff + timedelta(days=1)).isoformat())
    merged = reconcile(existing, frame, feed, start, cutoff)
    changed = sum(existing.get(d) != p for d, p in merged.items())
    content = "date,price\n" + "".join(f"{d},{merged[d]}\n" for d in sorted(merged))
    if content != path.read_text(encoding="utf-8"):
        # Atomic replacement only after the entire source window is verified.
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
                f.write(content)
                tmp = f.name
            os.replace(tmp, path)
        finally:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
    print(f"{feed}: verified {start} through {cutoff}, {changed} added/corrected closes")
    return merged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    feed = parser.add_mutually_exclusive_group(required=True)
    feed.add_argument("--qqq", dest="feed", action="store_const", const="qqq")
    feed.add_argument("--vix", dest="feed", action="store_const", const="vix")
    args = parser.parse_args()
    import yfinance as yf

    ticker = FEEDS[args.feed][0]
    refresh(
        args.feed,
        lambda **kwargs: yf.download(
            ticker, interval="1d", auto_adjust=False, progress=False, **kwargs
        ),
        now=datetime.now(timezone.utc),
    )


if __name__ == "__main__":
    main()
