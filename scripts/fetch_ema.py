#!/usr/bin/env python3
"""
Automated Weekly EMA Data Fetcher
Pulls data from TradingView's scanner API and outputs a CSV
compatible with process_ema.py.

Replaces the manual TradingView screener CSV export.

Usage:
    python3 scripts/fetch_ema.py              # fetch only
    python3 scripts/fetch_ema.py --process    # fetch + run process_ema.py
"""

import argparse
import csv
import json
import os
import subprocess
import sys
if __package__:
    from .market_sessions import equity_fetch_session
else:
    from market_sessions import equity_fetch_session

import time
import urllib.error
import urllib.request
import pandas as pd


def scan_tradingview(fields, filters, limit, sort=None):
    """Query the scanner directly without the unavailable third-party wrapper."""
    payload = {
        "markets": ["america"],
        "symbols": {"query": {"types": []}, "tickers": []},
        "options": {"lang": "en"},
        "columns": fields, "filter": filters, "range": [0, limit],
    }
    if sort:
        payload["sort"] = {"sortBy": sort, "sortOrder": "desc", "nullsFirst": False}
    request = urllib.request.Request(
        "https://scanner.tradingview.com/america/scan",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                 "Origin": "https://www.tradingview.com"},
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                result = json.load(response)
            break
        except (urllib.error.URLError, TimeoutError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in (429, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** (attempt + 1))
    if not isinstance(result.get("totalCount"), int) or not isinstance(result.get("data"), list):
        raise ValueError("Invalid TradingView scanner response")
    rows = []
    for row in result["data"]:
        if not isinstance(row.get("s"), str) or not isinstance(row.get("d"), list) or len(row["d"]) != len(fields):
            raise ValueError("Invalid TradingView scanner row")
        rows.append([row["s"], *row["d"]])
    return result["totalCount"], pd.DataFrame(rows, columns=["ticker", *fields])


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
CSV_DIR = os.path.join(PROJECT_DIR, "csv")

# TradingView API fields → CSV column names expected by process_ema.py
API_FIELDS = [
    "name",                 # Symbol (ticker symbol like NVDA)
    "description",          # Company name
    "price_52_week_high",    # 52-week intraday high
    "close",                # Price
    "change",               # Price Change % 1 day
    "volume",               # Volume 1 day
    "relative_volume",      # Relative Volume 1 day
    "market_cap_basic",     # Market capitalization
    "sector",               # Sector
    "recommendation_mark",  # Analyst consensus rating (1-5 scale)
    "EMA8|1W",              # Exponential Moving Average (8) 1 week
    "EMA13|1W",             # Exponential Moving Average (13) 1 week
    "EMA21|1W",             # Exponential Moving Average (21) 1 week
    "Perf.W",               # Close-to-close performance % 1 week
    "Perf.1M",              # Performance % 1 month
    "Perf.YTD",             # Performance % Year-to-Date
    "SMA5",                 # Simple Moving Average (5 days)
    "SMA20",                # Simple Moving Average (20 days)
    "SMA50",                # Simple Moving Average (50 days)
    "SMA200",               # Simple Moving Average (200 days)
    "price_earnings_ttm",   # Trailing P/E ratio
    "earnings_per_share_forecast_next_fy",  # Next fiscal-year EPS forecast
    "earnings_per_share_diluted_yoy_growth_ttm",  # EPS growth YoY (TTM) for PEG
]

CSV_COLUMNS = [
    "Symbol",
    "Description",
    "Price",
    "52 Week High",
    "Price - Currency",
    "Price Change % 1 day",
    "Volume 1 day",
    "Relative Volume 1 day",
    "Market capitalization",
    "Market capitalization - Currency",
    "Sector",
    "Analyst Rating",
    "Exponential Moving Average (8) 1 week",
    "Exponential Moving Average (13) 1 week",
    "Exponential Moving Average (21) 1 week",
    "Performance % 1 week",
    "Performance % 1 month",
    "Performance % YTD",
    "SMA 5",
    "SMA 20",
    "SMA 50",
    "SMA 200",
    "PE Ratio TTM",
    "EPS Forecast Next FY",
    "EPS Growth YoY TTM",
]

# Batch size for API requests (API max is ~5000 per request)
BATCH_SIZE = 1000


def recommendation_to_text(value):
    """Convert TradingView's recommendation_mark (1-5 scale) to text rating.

    Scale: 1 = Strong buy, 2 = Buy, 3 = Neutral, 4 = Sell, 5 = Strong sell
    """
    if value is None or (isinstance(value, float) and value != value):
        return ""
    if value < 1.5:
        return "Strong buy"
    elif value < 2.5:
        return "Buy"
    elif value < 3.5:
        return "Neutral"
    elif value < 4.5:
        return "Sell"
    else:
        return "Strong sell"


def fetch_data(extra_fields=()):
    """Fetch stock data from TradingView scanner API."""
    print("Fetching data from TradingView scanner API...")

    try:
        count, df = scan_tradingview([*API_FIELDS, *extra_fields], [
            {"left": "market_cap_basic", "operation": "greater", "right": 1_000_000_000},
            {"left": "is_primary", "operation": "equal", "right": True},
            {"left": "exchange", "operation": "in_range", "right": ["NYSE", "NASDAQ", "AMEX", "CBOE"]},
            {"left": "type", "operation": "equal", "right": "stock"},
        ], BATCH_SIZE, sort="market_cap_basic")
    except Exception as e:
        print(f"  TradingView API error: {e}")
        raise SystemExit(1)

    print(f"  API returned {len(df)} stocks (of {count} matching)")
    return df


def build_csv_rows(df, bar_columns=()):
    """Convert API DataFrame to CSV rows matching TradingView export format."""
    rows = []
    skipped = 0

    if bar_columns:
        df = df.astype(object).where(pd.notna(df), None)
    for _, row in df.iterrows():
        # Extract symbol from ticker (e.g., "NASDAQ:NVDA" → "NVDA")
        ticker = row.get("ticker", "")
        symbol = ticker.split(":")[-1] if ":" in ticker else ticker

        # Skip rows missing EMA data
        ema8 = row.get("EMA8|1W")
        ema13 = row.get("EMA13|1W")
        ema21 = row.get("EMA21|1W")
        if any(v is None or (isinstance(v, float) and v != v) for v in [ema8, ema13, ema21]):
            skipped += 1
            continue

        csv_row = {
            "Symbol": symbol,
            "Description": row.get("description", ""),
            "Price": row.get("close", ""),
            "52 Week High": row.get("price_52_week_high", ""),
            "Price - Currency": "USD",
            "Price Change % 1 day": row.get("change", 0) or 0,
            "Volume 1 day": int(row.get("volume", 0) or 0),
            "Relative Volume 1 day": row.get("relative_volume"),
            "Market capitalization": row.get("market_cap_basic", 0) or 0,
            "Market capitalization - Currency": "USD",
            "Sector": (row.get("sector", "") or "").capitalize(),
            "Analyst Rating": recommendation_to_text(row.get("recommendation_mark")),
            "Exponential Moving Average (8) 1 week": ema8,
            "Exponential Moving Average (13) 1 week": ema13,
            "Exponential Moving Average (21) 1 week": ema21,
            "Performance % 1 week": row.get("Perf.W", 0) or 0,
            "Performance % 1 month": row.get("Perf.1M", 0) or 0,
            "Performance % YTD": row.get("Perf.YTD", 0) or 0,
            "SMA 5": row.get("SMA5", "") or "",
            "SMA 20": row.get("SMA20", "") or "",
            "SMA 50": row.get("SMA50", "") or "",
            "SMA 200": row.get("SMA200", "") or "",
            "PE Ratio TTM": row.get("price_earnings_ttm", "") or "",
            "EPS Forecast Next FY": row.get("earnings_per_share_forecast_next_fy", "") or "",
            "EPS Growth YoY TTM": row.get("earnings_per_share_diluted_yoy_growth_ttm", "") or "",
        }
        for field in bar_columns:
            value = row.get(field)
            csv_row[field] = int(value) if pd.notna(value) else ""
        rows.append(csv_row)

    if skipped:
        print(f"  Skipped {skipped} stocks with missing EMA data")

    return rows


def write_csv(rows, filepath, extra_columns=()):
    """Write rows to CSV file."""
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=[*CSV_COLUMNS, *extra_columns])
        writer.writeheader()
        writer.writerows(rows)
    print(f"  Wrote {len(rows)} stocks to {os.path.basename(filepath)}")


INDEX_TICKERS = ["SPY", "QQQ"]


def fetch_index_data(extra_fields=()):
    """Fetch index ETF data (SPY, QQQ) from TradingView scanner API,
    falling back to yfinance if TradingView returns nothing."""
    print("Fetching index ETF data (SPY, QQQ)...")

    count, df = scan_tradingview([*API_FIELDS, *extra_fields], [
        {"left": "name", "operation": "in_range", "right": INDEX_TICKERS},
    ], 10)

    print(f"  API returned {len(df)} index ETFs")

    if len(df) == 0 and not extra_fields:
        print("  TradingView returned 0 — falling back to yfinance...")
        df = _fetch_index_yfinance()

    return df


def _fetch_index_yfinance():
    """Fetch SPY/QQQ data from yfinance as a fallback.
    Calculates weekly EMAs from historical data to match TradingView format."""
    try:
        import yfinance as yf
        import pandas as pd

        rows = []
        for symbol in INDEX_TICKERS:
            tk = yf.Ticker(symbol)
            # Five years reduces EMA21 seed influence below 1e-10.
            hist = tk.history(period="5y", interval="1wk", auto_adjust=False)
            daily = tk.history(period="5d", interval="1d", auto_adjust=False)
            if hist.empty or daily.empty:
                print(f"    {symbol}: no data from yfinance, skipping")
                continue

            # Current price and daily stats from the latest daily bar
            last_daily = daily.iloc[-1]
            prev_daily = daily.iloc[-2] if len(daily) >= 2 else last_daily
            price = float(last_daily["Close"])
            change_pct = ((price - float(prev_daily["Close"])) / float(prev_daily["Close"])) * 100
            volume = int(last_daily["Volume"])

            # Relative volume: today's volume vs 20-day average
            vol_hist = tk.history(period="1mo", interval="1d", auto_adjust=False)
            if not vol_hist.empty and len(vol_hist) >= 5:
                avg_vol = float(vol_hist["Volume"].iloc[:-1].tail(20).mean())
                rel_vol = volume / avg_vol if avg_vol > 0 else 1.0
            else:
                rel_vol = 1.0

            # Weekly EMAs from weekly close data
            weekly_close = hist["Close"].astype(float)
            ema8 = float(weekly_close.ewm(span=8, adjust=False).mean().iloc[-1])
            ema13 = float(weekly_close.ewm(span=13, adjust=False).mean().iloc[-1])
            ema21 = float(weekly_close.ewm(span=21, adjust=False).mean().iloc[-1])

            # Close-to-close weekly performance, matching TradingView Perf.W.
            previous_week_close = float(weekly_close.iloc[-2]) if len(weekly_close) >= 2 else price
            perf_1w = ((price - previous_week_close) / previous_week_close) * 100 if previous_week_close else 0

            # Performance metrics from daily history
            daily_close = daily["Close"].astype(float)
            # Match close-to-close periods using the last close on/before each anchor.
            # A one-month download's first row is not necessarily the one-month anchor.
            perf_hist = tk.history(period="2y", interval="1d", auto_adjust=False)
            perf_close = perf_hist["Close"].astype(float)
            as_of = daily.index[-1]
            month_anchor = as_of - pd.DateOffset(months=1)
            month_base = perf_close.loc[perf_close.index <= month_anchor]
            year_start = as_of.replace(month=1, day=1, hour=0, minute=0, second=0)
            year_base = perf_close.loc[perf_close.index < year_start]
            perf_1m = ((price / float(month_base.iloc[-1])) - 1) * 100 if not month_base.empty else None
            perf_ytd = ((price / float(year_base.iloc[-1])) - 1) * 100 if not year_base.empty else None

            # SMAs from daily data (use a longer fetch for SMA200)
            sma_hist = tk.history(period="1y", interval="1d", auto_adjust=False)
            sma_close = sma_hist["Close"].astype(float) if not sma_hist.empty else daily_close
            sma5 = float(sma_close.tail(5).mean()) if len(sma_close) >= 5 else None
            sma20 = float(sma_close.tail(20).mean()) if len(sma_close) >= 20 else None
            sma50 = float(sma_close.tail(50).mean()) if len(sma_close) >= 50 else None
            sma200 = float(sma_close.tail(200).mean()) if len(sma_close) >= 200 else None

            info = tk.info or {}
            rows.append({
                "ticker": symbol,
                "name": symbol,
                "description": info.get("shortName", symbol),
                "close": price,
                "change": change_pct,
                "volume": volume,
                "relative_volume": rel_vol,
                "market_cap_basic": 0,
                "sector": "Miscellaneous",
                "recommendation_mark": None,
                "EMA8|1W": ema8,
                "EMA13|1W": ema13,
                "EMA21|1W": ema21,
                "Perf.W": perf_1w,
                "Perf.1M": perf_1m,
                "Perf.YTD": perf_ytd,
                "SMA5": sma5,
                "SMA20": sma20,
                "SMA50": sma50,
                "SMA200": sma200,
                "price_earnings_ttm": None,
                "earnings_per_share_forecast_next_fy": None,
                "earnings_per_share_diluted_yoy_growth_ttm": None,
            })
            print(f"    {symbol}: ${price:.2f} (8W: {ema8:.2f}, 13W: {ema13:.2f}, 21W: {ema21:.2f})")

        if rows:
            return pd.DataFrame(rows)
        return pd.DataFrame()

    except ImportError:
        print("    yfinance not installed, cannot fall back")
        return pd.DataFrame()
    except Exception as e:
        print(f"    yfinance fallback failed: {e}")
        return pd.DataFrame()


def fetch_vix_data(date_str):
    """Fetch current VIX level from Yahoo Finance via yfinance."""
    try:
        import yfinance as yf
        vix = yf.Ticker("^VIX")
        hist = vix.history(period="5d")
        if hist.empty:
            print("  Warning: No VIX data returned")
            return
        hist = hist.loc[hist.index.strftime("%Y-%m-%d") <= date_str]
        if hist.empty or hist.index[-1].strftime("%Y-%m-%d") != date_str:
            print(f"  Warning: No dated VIX bar for {date_str}")
            return
        last_close = float(hist["Close"].iloc[-1])
        prev_close = float(hist["Close"].iloc[-2]) if len(hist) >= 2 else last_close
        change_pct = ((last_close - prev_close) / prev_close) * 100 if prev_close else 0
        print(f"  VIX: {last_close:.2f} ({change_pct:+.2f}%)")
        vix_filepath = os.path.join(CSV_DIR, f"VIX_{date_str}.json")
        os.makedirs(CSV_DIR, exist_ok=True)
        with open(vix_filepath, "w") as f:
            json.dump({"level": round(last_close, 2), "change": round(change_pct, 2)}, f)
    except ImportError:
        print("  Warning: yfinance not installed, skipping VIX fetch")
    except Exception as e:
        print(f"  Warning: Failed to fetch VIX: {e}")


def run_process_ema(btc_only=False):
    """Run process_ema.py to generate scanner_data.json."""
    script = os.path.join(SCRIPT_DIR, "process_ema.py")
    print(f"\nRunning process_ema.py...")
    result = subprocess.run(
        [sys.executable, script] + (["--btc-only"] if btc_only else []),
        capture_output=True,
        text=True,
    )
    print(result.stdout)
    if result.returncode != 0:
        print(f"Error: {result.stderr}")
        return False
    return True


def main(argv=None, now=None):
    parser = argparse.ArgumentParser(
        description="Fetch Weekly EMA data from TradingView scanner API"
    )
    parser.add_argument(
        "--process",
        action="store_true",
        help="Also run process_ema.py after fetching",
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Assert the completed session date (YYYY-MM-DD); cannot relabel live data",
    )
    args = parser.parse_args(argv)

    date_str = equity_fetch_session(now)
    if args.date and args.date != date_str:
        parser.error("--date must match today's completed NYSE session; live data cannot be backdated")
    if date_str is None:
        print("No newly closed New York session today — retaining equities and refreshing BTC only")
        return 0 if not args.process or run_process_ema(btc_only=True) else 1

    filename = f"Weekly EMA Values_{date_str}.csv"
    filepath = os.path.join(CSV_DIR, filename)

    print(f"Weekly EMA Fetcher — {date_str}")
    print("=" * 50)

    # Fetch from API
    df = fetch_data()

    # Convert to CSV format
    rows = build_csv_rows(df)
    print(f"  {len(rows)} stocks ready for export")

    # Write CSV
    write_csv(rows, filepath)

    # Fetch index ETFs (SPY, QQQ)
    index_df = fetch_index_data()
    index_rows = build_csv_rows(index_df)
    if index_rows:
        index_filename = f"Index_ETFs_{date_str}.csv"
        index_filepath = os.path.join(CSV_DIR, index_filename)
        write_csv(index_rows, index_filepath)

    # Fetch VIX data
    print("Fetching VIX data...")
    fetch_vix_data(date_str)

    # Optionally run the processor
    if args.process and not run_process_ema():
        return 1

    print("\nDone!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
