"""Capture and verify a durable, completed-session stock scan."""

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
from datetime import datetime
from pathlib import Path

if __package__:
    from . import fetch_ema, process_ema
    from .market_sessions import equity_fetch_session, last_completed_session, utc_now
else:
    import fetch_ema
    import process_ema
    from market_sessions import equity_fetch_session, last_completed_session, utc_now

MANIFEST = "capture.json"


def stock_name(day):
    return f"Weekly EMA Values_{day}.csv"


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def get_coverage(path):
    stocks = process_ema.select_top_stocks(process_ema.parse_csv(path))
    if (
        len(stocks) != process_ema.TOP_N
        or len({s["symbol"] for s in stocks if s["symbol"]}) != process_ema.TOP_N
        or any(not math.isfinite(s["price"]) or s["price"] <= 0 for s in stocks)
    ):
        raise ValueError("Stock scan needs 300 distinct eligible stocks with valid prices")
    return {"total_stocks": len(stocks)}


def saved_meta():
    path = Path(process_ema.OUTPUT_FILE)
    return json.loads(path.read_text()).get("meta", {}) if path.is_file() else {}


def published(day):
    """Check that the live scanner is backed by the matching retained source."""
    source = Path(process_ema.CSV_DIR) / stock_name(day)
    meta = saved_meta()
    return meta.get("date") == day and source.is_file() and meta.get("source_sha256") == digest(source)


def capture(directory, clock=utc_now):
    started = clock()
    session = equity_fetch_session(started)
    if not session or published(session):
        print(f"No new equity capture required (session: {session})")
        return None
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / stock_name(session)
    rows = fetch_ema.build_csv_rows(fetch_ema.fetch_data())
    captured = clock()
    if equity_fetch_session(captured) != session:
        raise ValueError("Stock response arrived outside the intended session's capture window")
    fetch_ema.write_csv(rows, str(path))
    metadata = {
        "session": session,
        "captured_at": captured.isoformat(),
        "sha256": digest(path),
        **get_coverage(path),
    }
    (directory / MANIFEST).write_text(json.dumps(metadata, indent=2) + "\n")
    return session


def verify_package(manifest_path, now=None):
    now = utc_now(now)
    manifest_path = Path(manifest_path)
    manifest = json.loads(manifest_path.read_text())
    session = manifest["session"]
    captured = utc_now(datetime.fromisoformat(manifest["captured_at"]))
    if captured > now or equity_fetch_session(captured) != session:
        raise ValueError("Capture timestamp does not match a completed equity session")
    path = manifest_path.parent / stock_name(session)
    if digest(path) != manifest["sha256"]:
        raise ValueError("Stock scan checksum mismatch")
    coverage = get_coverage(path)
    if any(manifest[key] != value for key, value in coverage.items()):
        raise ValueError("Stock scan coverage does not match manifest")
    return manifest, path


def capture_context(directory, session, clock=utc_now):
    """Optional same-session scanner context, kept out of the critical capture."""
    if equity_fetch_session(clock()) != session:
        return
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    rows = fetch_ema.build_csv_rows(fetch_ema.fetch_index_data())
    if rows and equity_fetch_session(clock()) == session:
        fetch_ema.write_csv(rows, str(directory / f"Index_ETFs_{session}.csv"))
    if equity_fetch_session(clock()) == session:
        # Legacy VIX quote is auxiliary and is never part of stock validation.
        fetch_ema.CSV_DIR = str(directory)
        fetch_ema.fetch_vix_data(session)
        if equity_fetch_session(clock()) != session:
            (directory / f"VIX_{session}.json").unlink(missing_ok=True)


def publish(directory, now=None):
    """Process an exact verified artifact, or update BTC while keeping equities."""
    now = utc_now(now)
    directory = Path(directory)
    if not (directory / MANIFEST).is_file():
        process_ema.main(["--btc-only"], now=now)
        return
    manifest, path = verify_package(directory / MANIFEST, now)
    session = manifest["session"]
    if published(session) or (saved_meta().get("date") or "") > session:
        process_ema.main(["--btc-only"], now=now)
        return
    csv_dir = Path(process_ema.CSV_DIR)
    csv_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, csv_dir / path.name)
    for name in (f"Index_ETFs_{session}.csv", f"VIX_{session}.json"):
        if (directory / name).is_file():
            shutil.copyfile(directory / name, csv_dir / name)
    # The manifest stays outside the website's committed CSV tree. Its source
    # must resolve next to it, and is byte-identical to the file just installed.
    process_ema.main(["--verified-capture", str(directory / MANIFEST)], now=now)
    if not published(session):
        raise ValueError(f"Publish did not produce verified stock data for {session}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "context", "publish", "check-latest"))
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--session")
    args = parser.parse_args()
    if args.action == "check-latest":
        session = last_completed_session()
        if not published(session):
            parser.exit(1, f"No verified stock data capture for completed session {session}\n")
        print(f"Verified stock capture for completed session {session}")
    elif args.action == "capture":
        session = capture(args.directory)
        if session and os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
                print(f"session={session}", file=handle)
    elif args.action == "context":
        capture_context(args.directory, args.session)
    else:
        publish(args.directory)


if __name__ == "__main__":
    main()
