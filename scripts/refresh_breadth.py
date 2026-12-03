"""Publish a provisional breadth snapshot without rewriting completed-session data."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

if __package__:
    from . import fetch_ema, process_ema
else:
    import fetch_ema
    import process_ema


def refresh(now=None):
    now = now or datetime.now(timezone.utc)
    captured_at = now.isoformat()
    day = now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    output = Path(process_ema.OUTPUT_FILE)
    existing = json.loads(output.read_text())
    if existing['meta']['date'] >= day:
        print('Completed snapshot is already current; no provisional override needed')
        return
    rows = fetch_ema.build_csv_rows(fetch_ema.fetch_data())
    with tempfile.TemporaryDirectory() as directory:
        snapshot = str(Path(directory) / 'snapshot.csv')
        fetch_ema.write_csv(rows, snapshot)
        stocks = [s for s in process_ema.parse_csv(snapshot) if process_ema.is_common_stock(s['symbol'])]
    stocks.sort(key=lambda s: s['mkt_cap_b'], reverse=True)
    stocks = stocks[:process_ema.TOP_N]
    if len(stocks) != process_ema.TOP_N:
        raise ValueError('Refusing incomplete provisional breadth universe')
    current = {}
    counts = {}
    for key, field in [('above_5d','sma5'),('above_20d','sma20'),('above_50d','sma50'),('above_200d','sma200')]:
        valid = [s for s in stocks if s.get(field) is not None and s[field] > 0]
        if len(valid) < 0.9 * len(stocks):
            raise ValueError(f'Insufficient moving-average coverage: {field}')
        counts[key] = len(valid)
        current[key] = round(100 * sum(s['price'] > s[field] for s in valid) / len(valid), 1)
    existing['breadth_preview'] = {
        **current, 'total_stocks': len(stocks), 'valid_counts': counts,
        'as_of': day, 'captured_at': captured_at, 'provisional': True,
        'history_basis': 'Provisional vendor snapshot; quotes may be delayed. Excluded from completed-session history.',
    }
    temporary = output.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(existing, indent=2))
    temporary.replace(output)
    print(f'Provisional breadth captured {captured_at}: {current}')


if __name__ == '__main__':
    refresh()
