"""Capture and verify a durable, completed-session source for Top 300 breadth."""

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

MIN_VALID = 270  # 90% of the defined 300-stock universe, for every horizon.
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
        raise ValueError("Breadth capture needs 300 distinct eligible stocks with valid prices")
    _, counts = process_ema.measure_breadth(stocks)
    if min(counts.values()) < MIN_VALID:
        raise ValueError(f"Inadequate breadth coverage (need {MIN_VALID} per SMA): {counts}")
    return {"total_stocks": len(stocks), "valid_counts": counts}


def published(day, csv_dir=None, history=None):
    """True only when all three durable repository records agree."""
    csv_dir = Path(csv_dir or process_ema.CSV_DIR)
    history = Path(history or process_ema.BREADTH_HISTORY)
    source = csv_dir / stock_name(day)
    provenance = history.with_suffix(".provenance.json")
    if not (source.is_file() and history.is_file() and provenance.is_file()):
        return False
    with history.open(newline="") as handle:
        row = next((r for r in csv.DictReader(handle) if r["date"] == day), None)
    if not row:
        return False
    return any(
        entry["date"] == day and entry["snapshot"] == f"csv/{source.name}"
        and entry["sha256"] == digest(source)
        for entry in json.loads(provenance.read_text())["sources"]
    )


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
        raise ValueError("Breadth capture checksum mismatch")
    coverage = get_coverage(path)
    if any(manifest[key] != value for key, value in coverage.items()):
        raise ValueError("Breadth capture coverage does not match manifest")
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
        # Legacy VIX quote is auxiliary and is never part of the breadth guard.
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
    if published(session):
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
        raise ValueError(f"Publish did not produce verified breadth for {session}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("capture", "context", "publish", "check-latest"))
    parser.add_argument("directory", nargs="?", type=Path)
    parser.add_argument("--session")
    args = parser.parse_args()
    if args.action == "check-latest":
        session = last_completed_session()
        if not published(session):
            parser.exit(1, f"No verified breadth capture for completed session {session}\n")
        print(f"Verified breadth capture for completed session {session}")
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
