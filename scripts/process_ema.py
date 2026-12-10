#!/usr/bin/env python3
"""
Weekly EMA Strategy Scanner Processor
Reads TradingView CSV export and generates scanner_data.json for the website.

Usage: python3 scripts/process_ema.py
  - Finds the most recent CSV in csv/ folder
  - Outputs data/scanner_data.json
"""

import argparse
import csv
import json
import glob
import hashlib
import math
import os
import re
from statistics import median
from datetime import datetime, timedelta, timezone
from collections import defaultdict, OrderedDict

if __package__:
    from .market_sessions import exchange_sessions, last_completed_session, utc_now
    from .scanner_summary import summary_matches_snapshot
else:
    from market_sessions import exchange_sessions, last_completed_session, utc_now
    from scanner_summary import summary_matches_snapshot

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
CSV_DIR = os.path.join(PROJECT_DIR, "csv")
OUTPUT_FILE = os.path.join(PROJECT_DIR, "data", "scanner_data.json")
BTC_CSV = os.path.join(PROJECT_DIR, "data.csv")

CROSSOVER_THRESHOLD = 1.0  # percent
TOP_N = 300  # Filter to top N stocks by market cap
BREADTH_FIELDS = (
    ("above_5d", "sma5"), ("above_20d", "sma20"),
    ("above_50d", "sma50"), ("above_200d", "sma200"),
)


def is_common_stock(ticker):
    """Exclude preferred shares, depositary receipts, and foreign OTC tickers."""
    # Preferred shares such as BAC/PK and MS/PE.
    if "/" in ticker:
        return False
    # Five-letter foreign OTC tickers such as MURGF.
    if len(ticker) == 5 and ticker.endswith("F"):
        return False
    # Preferred shares without a slash, such as WFCNP, JPMPR, and BRKPR.
    if re.match(r"^[A-Z]{2,4}(PR|NP|P)$", ticker) and len(ticker) >= 4:
        return False
    return True


def _date_from_path(filepath):
    """Extract the YYYY-MM-DD date string embedded in a CSV filename."""
    m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(filepath))
    return m.group(1) if m else ""


def find_latest_csv(now=None):
    pattern = os.path.join(CSV_DIR, "Weekly EMA Values_*.csv")
    files = glob.glob(pattern)
    if not files:
        raise FileNotFoundError(f"No Weekly EMA CSV files found in {CSV_DIR}")
    completed = last_completed_session(now)
    dates = [_date_from_path(path) for path in files if _date_from_path(path)]
    sessions = set(_exchange_sessions(min(dates + [completed]), completed))
    files = [path for path in files if _date_from_path(path) in sessions]
    if not files:
        raise FileNotFoundError(f"No completed-session EMA snapshot available through {completed}")
    return max(files, key=_date_from_path)


def find_latest_index_csv(data_date=None):
    """Find the most recent Index ETF CSV."""
    pattern = os.path.join(CSV_DIR, "Index_ETFs_*.csv")
    files = glob.glob(pattern)
    if data_date:
        files = [path for path in files if _date_from_path(path) == data_date]
    if not files:
        return None
    return max(files, key=_date_from_path)


def extract_date_from_filename(filepath):
    basename = os.path.basename(filepath)
    match = re.search(r"(\d{4}-\d{2}-\d{2})", basename)
    if match:
        return match.group(1)
    return datetime.now().strftime("%Y-%m-%d")


def pct_diff(a, b):
    if b == 0:
        return 0
    return ((a - b) / b) * 100


def classify_signal(price, ema8, ema13, ema21):
    bull_stack = ema8 > ema13 > ema21
    bear_stack = ema8 < ema13 < ema21

    if bull_stack:
        if price > ema8:
            return "Full Bull"
        elif price > ema13:
            return "Bull Pullback \u2192 13W"
        elif price > ema21:
            return "Bull Pullback \u2192 21W"
        else:
            return "Bull Breakdown"
    elif bear_stack:
        if price < ema8:
            return "Full Bear"
        elif price < ema13:
            return "Bear Rally \u2192 13W"
        else:
            return "Bear Rally above 13W"
    else:
        if price > ema21:
            return "Bullish (unstacked)"
        else:
            return "Bearish (unstacked)"


def parse_csv(filepath):
    stocks = []
    with open(filepath, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                symbol = row["Symbol"].strip()
                name = row.get("Description", "").strip()
                price = float(row["Price"])
                mkt_cap_raw = float(row.get("Market capitalization", 0))
                mkt_cap_b = round(mkt_cap_raw / 1e9, 1)

                ema8_col = "Exponential Moving Average (8) 1 week"
                ema13_col = "Exponential Moving Average (13) 1 week"
                ema21_col = "Exponential Moving Average (21) 1 week"

                ema8_val = row.get(ema8_col, "").strip()
                ema13_val = row.get(ema13_col, "").strip()
                ema21_val = row.get(ema21_col, "").strip()

                if not ema8_val or not ema13_val or not ema21_val:
                    continue

                ema8 = float(ema8_val)
                ema13 = float(ema13_val)
                ema21 = float(ema21_val)
                # All downstream classifications and percentages use the same
                # two-decimal values displayed in the scanner.
                price = round(price, 2)
                ema8 = round(ema8, 2)
                ema13 = round(ema13, 2)
                ema21 = round(ema21, 2)

                sector = row.get("Sector", "").strip()
                analyst = row.get("Analyst Rating", "").strip()
                chg_1d = float(row.get("Price Change % 1 day", 0) or 0)
                chg_1w = float(
                    row.get("Performance % 1 week", "")
                    or row.get("Change from Open % 1 week", 0)
                    or 0
                )
                chg_1m = float(row.get("Performance % 1 month", 0) or 0)
                chg_ytd = float(row.get("Performance % YTD", 0) or 0)
                rel_vol = float(row.get("Relative Volume 1 day", 0) or 0)

                # Daily SMAs for breadth calculation
                def _safe_float(val):
                    try:
                        v = float(val) if val else None
                        return v if v is not None and v == v else None
                    except (ValueError, TypeError):
                        return None
                sma5 = _safe_float(row.get("SMA 5", "").strip() if row.get("SMA 5") else "")
                sma20 = _safe_float(row.get("SMA 20", "").strip() if row.get("SMA 20") else "")
                sma50 = _safe_float(row.get("SMA 50", "").strip() if row.get("SMA 50") else "")
                sma200 = _safe_float(row.get("SMA 200", "").strip() if row.get("SMA 200") else "")

                high_52w = _safe_float(row.get("52 Week High"))
                if high_52w is not None and (not math.isfinite(high_52w) or high_52w <= 0):
                    high_52w = None
                below_52w_high_pct = round((1 - price / high_52w) * 100, 2) if high_52w else None

                # Next-fiscal-year P/E: price / next fiscal-year EPS forecast.
                pe_ttm_raw = row.get("PE Ratio TTM", "").strip()
                eps_fwd_raw = (
                    row.get("EPS Forecast Next FY", "")
                    or row.get("EPS Forecast Next Qtr", "")
                ).strip()
                try:
                    pe_val = float(pe_ttm_raw) if pe_ttm_raw else None
                    pe_ttm = round(pe_val, 1) if pe_val is not None and pe_val == pe_val else None  # NaN check
                except (ValueError, TypeError):
                    pe_ttm = None
                try:
                    eps_fwd = float(eps_fwd_raw) if eps_fwd_raw else None
                    if eps_fwd is not None and eps_fwd != eps_fwd:  # NaN check
                        eps_fwd = None
                except (ValueError, TypeError):
                    eps_fwd = None
                # A quarterly forecast is not a next-fiscal-year estimate.
                eps_is_annual = bool(row.get("EPS Forecast Next FY", ""))
                denominator = eps_fwd if eps_is_annual else None
                fwd_pe = round(price / denominator, 1) if denominator and denominator > 0 else None

                # PEG ratio: next-FY P/E / EPS growth rate (YoY TTM).
                eps_growth_raw = row.get("EPS Growth YoY TTM", "").strip()
                try:
                    eps_growth = float(eps_growth_raw) if eps_growth_raw else None
                    if eps_growth is not None and eps_growth != eps_growth:  # NaN check
                        eps_growth = None
                except (ValueError, TypeError):
                    eps_growth = None
                peg_raw = round(fwd_pe / eps_growth, 2) if fwd_pe and eps_growth and eps_growth > 0 else None
                peg = peg_raw if peg_raw is not None and 0 < peg_raw <= 5 else None

                signal = classify_signal(price, ema8, ema13, ema21)

                price_vs_8w = round(pct_diff(price, ema8), 2)
                price_vs_13w = round(pct_diff(price, ema13), 2)
                price_vs_21w = round(pct_diff(price, ema21), 2)
                ema8_vs_13 = round(pct_diff(ema8, ema13), 2)
                ema13_vs_21 = round(pct_diff(ema13, ema21), 2)
                spread_score = round(ema8_vs_13 + ema13_vs_21, 2)

                stocks.append({
                    "symbol": symbol,
                    "name": name,
                    "price": price,
                    "high_52w": high_52w,
                    "below_52w_high_pct": below_52w_high_pct,
                    "mkt_cap_b": mkt_cap_b,
                    "ema8": ema8,
                    "ema13": ema13,
                    "ema21": ema21,
                    "sector": sector,
                    "analyst": analyst,
                    "chg_1d": round(chg_1d, 2),
                    "chg_1w": round(chg_1w, 2),
                    "chg_1m": round(chg_1m, 2),
                    "chg_ytd": round(chg_ytd, 2),
                    "rel_vol": round(rel_vol, 2),
                    "signal": signal,
                    "price_vs_8w": price_vs_8w,
                    "price_vs_13w": price_vs_13w,
                    "price_vs_21w": price_vs_21w,
                    "ema8_vs_13": ema8_vs_13,
                    "ema13_vs_21": ema13_vs_21,
                    "spread_score": spread_score,
                    "pe_ttm": pe_ttm,
                    "fwd_pe": fwd_pe,
                    "peg": peg,
                    "next_fy_eps": round(eps_fwd, 4) if eps_is_annual and eps_fwd else None,
                    "eps_growth_yoy_ttm": round(eps_growth, 4) if eps_growth else None,
                    "sma5": sma5,
                    "sma20": sma20,
                    "sma50": sma50,
                    "sma200": sma200,
                })
            except (ValueError, KeyError):
                continue

    return stocks


def build_dashboard(stocks):
    signal_order = [
        "Full Bull", "Bullish (unstacked)",
        "Bull Pullback \u2192 13W", "Bull Pullback \u2192 21W",
        "Bear Rally above 13W", "Bear Rally \u2192 13W",
        "Bearish (unstacked)", "Full Bear", "Bull Breakdown"
    ]
    total = len(stocks)
    counts = defaultdict(list)
    for s in stocks:
        counts[s["signal"]].append(s)

    signals = []
    for sig in signal_order:
        group = counts.get(sig, [])
        count = len(group)
        avg_vs_21w = 0
        if group:
            avg_vs_21w = round(sum(s["price_vs_21w"] for s in group) / len(group), 2)
        signals.append({
            "signal": sig,
            "count": count,
            "pct": round(count / total, 3) if total > 0 else 0,
            "avg_vs_21w": avg_vs_21w,
        })

    return {"signals": signals, "total": total}


def build_full_scanner(stocks):
    sorted_stocks = sorted(stocks, key=lambda s: s["price_vs_21w"], reverse=True)
    for i, s in enumerate(sorted_stocks):
        s["rank"] = i + 1
    return sorted_stocks


def build_pullbacks(stocks):
    pullback_signals = {
        "Bull Pullback \u2192 13W", "Bull Pullback \u2192 21W", "Bull Breakdown"
    }
    filtered = [s for s in stocks if s["signal"] in pullback_signals]
    signal_priority = {
        "Bull Pullback \u2192 13W": 0,
        "Bull Pullback \u2192 21W": 1,
        "Bull Breakdown": 2,
    }
    # Classify volume quality
    for s in filtered:
        rv = s.get("rel_vol", 0)
        if rv < 0.8:
            s["vol_quality"] = "Low Vol"
        elif rv > 1.5:
            s["vol_quality"] = "High Vol"
        else:
            s["vol_quality"] = "Normal Vol"
    return sorted(filtered, key=lambda s: (signal_priority.get(s["signal"], 9), -s["price_vs_21w"]))


def build_momentum_leaders(stocks):
    full_bull = [s for s in stocks if s["signal"] == "Full Bull"]
    return sorted(full_bull, key=lambda s: s["spread_score"], reverse=True)


def build_bear_list(stocks):
    full_bear = [s for s in stocks if s["signal"] == "Full Bear"]
    return sorted(full_bear, key=lambda s: s["price_vs_8w"])


def build_best_opportunities(stocks):
    """
    Find stocks with attractive PEG ratios that represent opportunistic buys.
    Criteria: PEG 0-2.0, next-FY PE < 30, Market cap > $50B, analyst Buy or Strong Buy.
    Adds buy zone levels based on SMA support.
    """
    buy_ratings = {"Buy", "Strong buy"}
    candidates = []
    for s in stocks:
        peg = s.get("peg")
        fwd_pe = s.get("fwd_pe")
        mkt_cap = s.get("mkt_cap_b", 0)
        analyst = s.get("analyst", "")

        if not (peg and 0 < peg < 2.0 and fwd_pe and fwd_pe < 30 and mkt_cap >= 50 and analyst in buy_ratings):
            continue

        # Calculate distance from key SMAs for buy zone context
        price = s["price"]
        sma50 = s.get("sma50")
        sma200 = s.get("sma200")
        pct_from_50 = round(((price - sma50) / sma50) * 100, 1) if sma50 else None
        pct_from_200 = round(((price - sma200) / sma200) * 100, 1) if sma200 else None


        candidates.append({
            **s,
            "pct_from_50": pct_from_50,
            "pct_from_200": pct_from_200,
        })

    # Sort by PEG (cheapest growth-adjusted first)
    return sorted(candidates, key=lambda s: s["peg"])


def build_outperformers(stocks, index_context):
    """Find stocks outperforming SPY on both 1W and YTD basis."""
    spy = next((s for s in index_context if s["symbol"] == "SPY"), None)
    if not spy:
        return []

    spy_1w = spy.get("chg_1w", 0)
    spy_ytd = spy.get("chg_ytd", 0)

    outperformers = []
    for s in stocks:
        alpha_1w = round(s["chg_1w"] - spy_1w, 2)
        alpha_ytd = round(s.get("chg_ytd", 0) - spy_ytd, 2)
        if alpha_1w > 0 and alpha_ytd > 0:
            outperformers.append({
                **s,
                "spy_1w": spy_1w,
                "spy_ytd": spy_ytd,
                "alpha_1w": alpha_1w,
                "alpha_ytd": alpha_ytd,
            })

    return sorted(outperformers, key=lambda s: s["alpha_ytd"], reverse=True)


# Legacy breadth_history.csv mixes universes and is retained only as an archive.
BREADTH_HISTORY = os.path.join(PROJECT_DIR, "data", "breadth_top300_history.csv")


def _exchange_sessions(start, end):
    """NYSE session dates; no weekend/holiday rows or gap compression."""
    return exchange_sessions(start, end)



def select_top_stocks(stocks):
    return sorted(
        (s for s in stocks if is_common_stock(s["symbol"])),
        key=lambda s: s["mkt_cap_b"], reverse=True,
    )[:TOP_N]


def measure_breadth(stocks):
    totals = {key: {"above": 0, "valid": 0} for key, _ in BREADTH_FIELDS}
    for stock in stocks:
        for key, field in BREADTH_FIELDS:
            value = stock.get(field)
            if value is not None and math.isfinite(value) and value > 0:
                totals[key]["valid"] += 1
                if stock["price"] > value:
                    totals[key]["above"] += 1
    current = {
        key: round(t["above"] / t["valid"] * 100, 1) if t["valid"] else None
        for key, t in totals.items()
    }
    return current, {key: t["valid"] for key, t in totals.items()}


def build_breadth_context(stocks, data_date, snapshot_path=None, now=None, capture=None):
    """Calculate market breadth: % of stocks above each daily SMA."""
    current, counts = measure_breadth(stocks)
    _append_breadth_history(data_date, current, snapshot_path, now, capture=capture)

    # Load history and compute historical stats
    history = [row for row in _load_breadth_history() if row["date"] <= data_date]
    stats = _compute_breadth_stats(history, current)

    return {
        **current,
        "total_stocks": len(stocks),
        "valid_counts": counts,
        **({"verified_session": data_date, "captured_at": capture["captured_at"]} if capture else {}),
        "history_basis": "Retained top-300 snapshot universe; legacy mixed-universe history excluded. Dates are snapshot dates, not independently verified vendor close timestamps.",
        "stats": stats,
        "guidance": _compute_breadth_guidance(history, current, data_date),
    }


def _breadth_condition(row):
    values = [row.get(field) for field in ("above_50d", "above_200d")]
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 100 for v in values):
        return "unavailable"
    short, long = values
    if short == 50 or long == 50:
        return "midpoint"
    if short > 50:
        return "broad" if long > 50 else "recovery"
    return "caution" if long > 50 else "concern"


def _compute_breadth_guidance(history, current, data_date):
    """Descriptive state with calendar-aware persistence and five-session changes."""
    condition = _breadth_condition(current)
    start = min([data_date] + [row["date"] for row in history])
    sessions = _exchange_sessions(start, data_date)
    rows = {row["date"]: row for row in history if row["date"] <= data_date}
    count = 0
    changes = {field: None for field in ("above_50d", "above_200d")}
    # A snapshot on a closed exchange day cannot extend a session streak.
    if sessions and sessions[-1] == data_date:
        rows[data_date] = current
        if condition != "unavailable":
            for date in reversed(sessions):
                if date not in rows or _breadth_condition(rows[date]) != condition:
                    break
                count += 1
        if len(sessions) >= 6:
            previous = rows.get(sessions[-6], {})
            for field in changes:
                old, new = previous.get(field), current.get(field)
                if all(isinstance(v, (int, float)) and math.isfinite(v) and 0 <= v <= 100 for v in (old, new)):
                    changes[field] = round(new - old, 1)
    return {"condition": condition, "consecutive_sessions": count,
            "change_5_sessions": changes, "as_of": data_date}


def _compute_breadth_stats(history, current):
    """Compute historical percentiles, extremes, and composite breadth score."""
    # A common complete-observation window keeps component percentiles comparable.
    history = [row for row in history if all(row.get(f) is not None for f in ("above_5d", "above_20d", "above_50d", "above_200d"))]
    if len(history) < 30:
        return None

    fields = ["above_5d", "above_20d", "above_50d", "above_200d"]
    labels = {
        "above_5d": "% > 5D MA",
        "above_20d": "% > 20D MA",
        "above_50d": "% > 50D MA",
        "above_200d": "% > 200D MA",
    }

    indicators = []
    percentile_scores = []

    for field in fields:
        values = sorted([h[field] for h in history if h.get(field) is not None])
        if not values or current.get(field) is None:
            continue

        cur = current[field]
        n = len(values)

        # Percentile rank of current reading
        rank = sum(1 for v in values if v <= cur)
        percentile = round(rank / n * 100, 1)
        percentile_scores.append(percentile)

        # Historical stats
        hist_min = min(values)
        hist_max = max(values)
        hist_avg = round(sum(values) / n, 1)
        hist_median = median(values)

        # Quintile thresholds (20th/80th percentile — typical rebound/decline zones)
        p10 = values[int(n * 0.10)]
        p20 = values[int(n * 0.20)]
        p80 = values[min(int(n * 0.80), n - 1)]
        p90 = values[min(int(n * 0.90), n - 1)]

        # Zone classification
        if cur <= p10:
            zone = "Extreme Oversold"
        elif cur <= p20:
            zone = "Oversold"
        elif cur >= p90:
            zone = "Extreme Overbought"
        elif cur >= p80:
            zone = "Overbought"
        else:
            zone = "Neutral"

        indicators.append({
            "field": field,
            "label": labels[field],
            "current": cur,
            "percentile": percentile,
            "zone": zone,
            "hist_min": round(hist_min, 1),
            "hist_max": round(hist_max, 1),
            "hist_avg": hist_avg,
            "hist_median": round(hist_median, 1),
            "p10": round(p10, 1),
            "p20": round(p20, 1),
            "p80": round(p80, 1),
            "p90": round(p90, 1),
            "data_points": n,
        })

    # Composite breadth score: average of percentile ranks (0-100)
    if not percentile_scores:
        return None
    composite = round(sum(percentile_scores) / len(percentile_scores), 1)

    # Composite zone
    if composite <= 10:
        composite_zone = "Extreme Oversold"
    elif composite <= 20:
        composite_zone = "Oversold"
    elif composite <= 40:
        composite_zone = "Weak"
    elif composite <= 60:
        composite_zone = "Neutral"
    elif composite <= 80:
        composite_zone = "Healthy"
    elif composite <= 90:
        composite_zone = "Overbought"
    else:
        composite_zone = "Extreme Overbought"

    # Forward-return analysis: what historically happens after readings this low/high
    # Pass the computed indicator zones so forward returns uses the same classification
    indicator_zones = {ind["field"]: ind["zone"] for ind in indicators}
    forward_analysis = _compute_forward_returns(history, current, fields, indicator_zones)

    return {
        "indicators": indicators,
        "composite_score": composite,
        "composite_zone": composite_zone,
        "history_days": len(history),
        "history_start": history[0]["date"],
        "history_end": history[-1]["date"],
        "horizon_basis": "NYSE sessions; missing target observations excluded; overlapping observations are not independent",
        "forward_returns": forward_analysis,
    }


def _compute_forward_returns(history, current, fields, indicator_zones):
    """Compute what historically happens N days after breadth hits current levels.

    Uses the same zone classification from the stats table (percentile-based)
    to determine direction. Only shows forward returns for indicators that are
    actually in an oversold or overbought zone — skips Neutral indicators.
    """
    labels = {
        "above_5d": "% > 5D MA",
        "above_20d": "% > 20D MA",
        "above_50d": "% > 50D MA",
        "above_200d": "% > 200D MA",
    }
    horizons = [5, 10, 20, 60]
    results = []

    for field in fields:
        zone = indicator_zones.get(field, "Neutral")

        # Determine direction from the zone classification (same as stats table)
        if zone in ("Extreme Oversold", "Oversold"):
            is_low = True
            direction = "oversold"
        elif zone in ("Extreme Overbought", "Overbought"):
            is_low = False
            direction = "overbought"
        else:
            # Neutral — skip this indicator, no signal
            continue

        # Build ordered list of (index, value) for valid data points
        valid = [(i, h[field]) for i, h in enumerate(history) if h.get(field) is not None]
        if len(valid) < 100:
            continue

        cur = current[field]
        threshold = cur

        # Join to exact exchange-session targets rather than shifting retained rows.
        forward = {h: [] for h in horizons}
        by_date = {row["date"]: row for row in history}
        sessions = _exchange_sessions(history[0]["date"], history[-1]["date"])
        session_index = {date: i for i, date in enumerate(sessions)}
        for idx, val in valid:
            if not ((is_low and val <= threshold) or (not is_low and val >= threshold)):
                continue
            pos = session_index.get(history[idx]["date"])
            if pos is None:
                continue
            for h in horizons:
                if pos + h >= len(sessions):
                    continue
                future_val = by_date.get(sessions[pos + h], {}).get(field)
                if future_val is not None:
                    forward[h].append(future_val - val)

        # Summarize
        horizon_stats = []
        for h in horizons:
            changes = forward[h]
            if not changes:
                continue
            if is_low:
                pct_revert = round(sum(1 for c in changes if c > 0) / len(changes) * 100, 0)
            else:
                pct_revert = round(sum(1 for c in changes if c < 0) / len(changes) * 100, 0)

            horizon_stats.append({
                "days": h,
                "occurrences": len(changes),
                "avg_change": round(sum(changes) / len(changes), 1),
                "median_change": round(median(changes), 1),
                "pct_revert": pct_revert,
            })

        results.append({
            "field": field,
            "label": labels[field],
            "current": cur,
            "direction": direction,
            "zone": zone,
            "threshold": round(threshold, 1),
            "horizons": horizon_stats,
        })

    return results


def _append_breadth_history(data_date, current, snapshot_path=None, now=None, capture=None):
    """Append today's breadth reading to history CSV, deduplicating on date."""
    if data_date > last_completed_session(now) or data_date not in _exchange_sessions(data_date, data_date):
        return  # Do not turn weekend/holiday snapshots into trading observations.
    fieldnames = ["date", "above_5d", "above_20d", "above_50d", "above_200d"]
    rows = []

    # Read existing
    if os.path.exists(BREADTH_HISTORY):
        with open(BREADTH_HISTORY, "r") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row["date"] != data_date:
                    rows.append(row)

    # Guard: don't append data older than latest existing entry
    if not capture and rows and data_date < rows[-1]["date"]:
        print(f"WARNING: Skipping breadth append — {data_date} is older than latest ({rows[-1]['date']})")
        return

    # Add today
    rows.append({
        "date": data_date,
        "above_5d": current["above_5d"],
        "above_20d": current["above_20d"],
        "above_50d": current["above_50d"],
        "above_200d": current["above_200d"],
    })

    # Sort by date
    rows.sort(key=lambda r: r["date"])

    # Write back
    os.makedirs(os.path.dirname(BREADTH_HISTORY), exist_ok=True)
    with open(BREADTH_HISTORY, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)

    # Record the exact retained input used for this observation. Same-date refreshes
    # replace the prior digest; absent input must never retain a stale source claim.
    manifest_path = BREADTH_HISTORY.replace(".csv", ".provenance.json")
    manifest = {
        "universe": "Top 300 eligible common stocks by snapshot market cap",
        "date_basis": "Snapshot filename date; exchange sessions only. Vendor close timestamps unverified. No holiday relabeling or gap filling.",
        "legacy_excluded": "data/breadth_history.csv has mixed, unrecoverable universe provenance",
        "sources": [],
    }
    if os.path.exists(manifest_path):
        with open(manifest_path) as handle:
            manifest = json.load(handle)
    manifest["sources"] = [source for source in manifest["sources"] if source["date"] != data_date]
    snapshot_path = snapshot_path or os.path.join(CSV_DIR, f"Weekly EMA Values_{data_date}.csv")
    if os.path.isfile(snapshot_path) and _date_from_path(snapshot_path) == data_date:
        with open(snapshot_path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        manifest["sources"].append({
            "date": data_date,
            "snapshot": os.path.relpath(snapshot_path, PROJECT_DIR),
            "sha256": digest,
            **({key: capture[key] for key in ("captured_at", "valid_counts", "total_stocks")} if capture else {}),
        })
        manifest["sources"].sort(key=lambda source: source["date"])
    else:
        print(f"WARNING: No matching retained source for breadth observation {data_date}; no source digest recorded")
    with open(manifest_path, "w") as handle:
        json.dump(manifest, handle, indent=2)


def _load_breadth_history(days=None):
    """Load last N days of breadth history for charting."""
    if not os.path.exists(BREADTH_HISTORY):
        return []

    rows = []
    with open(BREADTH_HISTORY, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            try:
                rows.append({
                    "date": row["date"],
                    "above_5d": float(row["above_5d"]) if row.get("above_5d") else None,
                    "above_20d": float(row["above_20d"]) if row.get("above_20d") else None,
                    "above_50d": float(row["above_50d"]) if row.get("above_50d") else None,
                    "above_200d": float(row["above_200d"]) if row.get("above_200d") else None,
                })
            except (KeyError, ValueError) as e:
                print(f"  Skipping malformed breadth row: {row} ({e})")
                continue

    return rows[-days:] if days else rows


def build_sector_heatmap(stocks):
    sectors = defaultdict(list)
    for s in stocks:
        if s["sector"]:
            sectors[s["sector"]].append(s)

    bullish_signals = {
        "Full Bull", "Bullish (unstacked)",
        "Bull Pullback \u2192 13W", "Bull Pullback \u2192 21W"
    }
    bearish_signals = {"Full Bear", "Bearish (unstacked)", "Bear Rally \u2192 13W", "Bear Rally above 13W"}
    pullback_signals = {"Bull Pullback \u2192 13W", "Bull Pullback \u2192 21W", "Bull Breakdown"}

    heatmap = []
    for sector, group in sectors.items():
        n = len(group)
        full_bull = sum(1 for s in group if s["signal"] == "Full Bull")
        all_bullish = sum(1 for s in group if s["signal"] in bullish_signals)
        all_bearish = sum(1 for s in group if s["signal"] in bearish_signals)
        pullbacks = sum(1 for s in group if s["signal"] in pullback_signals)

        bull_pct = round(all_bullish / n * 100, 1) if n else 0
        bear_pct = round(all_bearish / n * 100, 1) if n else 0
        net_score = round(bull_pct - bear_pct, 1)

        avg_vs_21w = round(sum(s["price_vs_21w"] for s in group) / n, 2) if n else 0
        avg_vs_8w = round(sum(s["price_vs_8w"] for s in group) / n, 2) if n else 0

        heatmap.append({
            "sector": sector,
            "count": n,
            "full_bull": full_bull,
            "all_bullish": all_bullish,
            "all_bearish": all_bearish,
            "pullbacks": pullbacks,
            "bull_pct": bull_pct,
            "bear_pct": bear_pct,
            "net_score": net_score,
            "avg_vs_21w": avg_vs_21w,
            "avg_vs_8w": avg_vs_8w,
        })

    return sorted(heatmap, key=lambda s: s["net_score"], reverse=True)


def build_crossover_alerts(stocks):
    alerts = []
    for s in stocks:
        gap_8_13 = abs(s["ema8_vs_13"])
        gap_13_21 = abs(s["ema13_vs_21"])

        if gap_8_13 < CROSSOVER_THRESHOLD or gap_13_21 < CROSSOVER_THRESHOLD:
            alert_parts = []
            if gap_8_13 < CROSSOVER_THRESHOLD:
                if s["ema8"] > s["ema13"]:
                    alert_parts.append(
                        f"8W just above 13W ({gap_8_13:.2f}%) \u2014 bearish cross risk"
                    )
                else:
                    alert_parts.append(
                        f"8W just below 13W ({gap_8_13:.2f}%) \u2014 bullish cross potential"
                    )
            if gap_13_21 < CROSSOVER_THRESHOLD:
                if s["ema13"] > s["ema21"]:
                    alert_parts.append(
                        f"13W just above 21W ({gap_13_21:.2f}%) \u2014 bearish cross risk"
                    )
                else:
                    alert_parts.append(
                        f"13W just below 21W ({gap_13_21:.2f}%) \u2014 bullish cross potential"
                    )

            alerts.append({
                **s,
                "gap_8_13": round(gap_8_13, 2),
                "gap_13_21": round(gap_13_21, 2),
                "alert": "; ".join(alert_parts),
            })

    return sorted(alerts, key=lambda s: min(s["gap_8_13"], s["gap_13_21"]))


def build_index_context(data_date=None):
    """Load and process index ETF data (SPY, QQQ) if available."""
    index_csv = find_latest_index_csv(data_date)
    if not index_csv:
        print("No index ETF CSV found, skipping index context")
        return []

    index_stocks = parse_csv(index_csv)
    context = []
    for s in index_stocks:
        # Build crossover alert (same logic as build_crossover_alerts)
        gap_8_13 = abs(s["ema8_vs_13"])
        gap_13_21 = abs(s["ema13_vs_21"])
        alert_parts = []
        if gap_8_13 < CROSSOVER_THRESHOLD:
            if s["ema8"] > s["ema13"]:
                alert_parts.append(f"8W just above 13W ({gap_8_13:.2f}%) \u2014 bearish cross risk")
            else:
                alert_parts.append(f"8W just below 13W ({gap_8_13:.2f}%) \u2014 bullish cross potential")
        if gap_13_21 < CROSSOVER_THRESHOLD:
            if s["ema13"] > s["ema21"]:
                alert_parts.append(f"13W just above 21W ({gap_13_21:.2f}%) \u2014 bearish cross risk")
            else:
                alert_parts.append(f"13W just below 21W ({gap_13_21:.2f}%) \u2014 bullish cross potential")

        # Classify volume quality
        rv = s.get("rel_vol", 0)
        if rv < 0.8:
            vol_quality = "Low Vol"
        elif rv > 1.5:
            vol_quality = "High Vol"
        else:
            vol_quality = "Normal Vol"

        context.append({
            "symbol": s["symbol"],
            "name": s["name"],
            "price": s["price"],
            "ema8": s["ema8"],
            "ema13": s["ema13"],
            "ema21": s["ema21"],
            "signal": s["signal"],
            "price_vs_8w": s["price_vs_8w"],
            "price_vs_13w": s["price_vs_13w"],
            "price_vs_21w": s["price_vs_21w"],
            "ema8_vs_13": s["ema8_vs_13"],
            "ema13_vs_21": s["ema13_vs_21"],
            "spread_score": s["spread_score"],
            "chg_1d": s["chg_1d"],
            "chg_1w": s["chg_1w"],
            "chg_1m": s["chg_1m"],
            "chg_ytd": s.get("chg_ytd", 0),
            "rel_vol": s.get("rel_vol", 0),
            "vol_quality": vol_quality,
            "crossover_alert": "; ".join(alert_parts) if alert_parts else None,
        })
    # Enforce fixed order: SPY, QQQ, then any others
    order = {"SPY": 0, "QQQ": 1}
    context.sort(key=lambda s: order.get(s["symbol"], 99))
    print(f"Loaded {len(context)} index ETFs: {', '.join(s['symbol'] for s in context)}")
    return context


GENESIS_MS = datetime(2009, 1, 3, tzinfo=timezone.utc).timestamp() * 1000  # BTC genesis date
RISK_WINDOW = 1460  # 4-year rolling window (days)
MIN_REGRESSION_OBSERVATIONS = 30
ENV_UPPER_A = 4.6
ENV_UPPER_B = -1.10
ENV_LOWER = -0.45
ENV_MIN_MAX = 0.05
STRUCTURAL_RISK_FLOOR = 0.005


def _norm_cdf(z):
    """Gaussian CDF via Abramowitz & Stegun approximation (matches risk-metric.html)."""
    t = 1.0 / (1.0 + 0.2316419 * abs(z))
    d = 0.3989422804 * math.exp(-z * z / 2)
    p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.8212560 + t * 1.330274))))
    return 1 - p if z > 0 else p


def _calc_btc_risk(daily):
    """Calculate BTC Combined Risk Score matching risk-metric.html logic.

    Returns dict with risk_combo, risk_mm, risk_zs, fair_value, dev_pct, zone, zone_color
    or None if insufficient data.
    """
    # Build points with log-log values
    pts = []
    for date, price in daily:
        ms = date.timestamp() * 1000
        days = (ms - GENESIS_MS) / 864e5
        if days > 0 and price > 0:
            pts.append({
                "days": days,
                "log_days": math.log10(days),
                "log_price": math.log10(price),
                "price": price,
            })

    if len(pts) < RISK_WINDOW:
        return None

    n = len(pts)

    def fit_regression(end_exclusive):
        sx = sy = sxy = sxx = 0
        for p in pts[:end_exclusive]:
            sx += p["log_days"]
            sy += p["log_price"]
            sxy += p["log_days"] * p["log_price"]
            sxx += p["log_days"] * p["log_days"]
        count = end_exclusive
        slope = (count * sxy - sx * sy) / (count * sxx - sx * sx)
        intercept = (sy - slope * sx) / count
        return slope, intercept

    slope, intercept = fit_regression(n)

    # Calculate residuals and structural risk (decaying envelope)
    for i, p in enumerate(pts):
        asof_slope, asof_intercept = fit_regression(max(MIN_REGRESSION_OBSERVATIONS, i + 1))
        p["reg_log_price"] = asof_slope * p["log_days"] + asof_intercept
        p["reg_price"] = 10 ** p["reg_log_price"]
        p["residual"] = p["log_price"] - p["reg_log_price"]
        env_max = max(ENV_MIN_MAX, ENV_UPPER_A + ENV_UPPER_B * p["log_days"])
        env_range = env_max - ENV_LOWER
        structural_raw = (p["residual"] - ENV_LOWER) / env_range
        p["risk_mm"] = min(1, max(STRUCTURAL_RISK_FLOOR, structural_raw))

    # Momentum risk: compare each point to the prior rolling window.
    residuals = [p["residual"] for p in pts]
    r_sum = 0.0
    r_sum_sq = 0.0
    for i in range(n):
        cnt = min(i, RISK_WINDOW)
        if cnt >= 180:
            mean = r_sum / cnt
            vari = max(0.0001, r_sum_sq / cnt - mean * mean)
            std = math.sqrt(vari)
            z = (residuals[i] - mean) / std
            pts[i]["risk_zs"] = _norm_cdf(z)
        else:
            pts[i]["risk_zs"] = 0.5
        r_sum += residuals[i]
        r_sum_sq += residuals[i] * residuals[i]
        if i >= RISK_WINDOW:
            r_sum -= residuals[i - RISK_WINDOW]
            r_sum_sq -= residuals[i - RISK_WINDOW] * residuals[i - RISK_WINDOW]

    # Combined risk (geometric mean)
    for p in pts:
        p["risk_combo"] = math.sqrt(p["risk_mm"] * p["risk_zs"])

    last = pts[-1]
    risk_combo = round(last["risk_combo"], 3)
    fair_value = round(last["reg_price"], 2)
    dev_pct = round((last["price"] / last["reg_price"] - 1) * 100, 1)

    # Zone classification — must match risk-metric.html chart bands (0.20/0.40/0.50/0.60/0.80)
    if risk_combo < 0.20:
        zone, zone_color = "Accumulate", "#2563eb"
    elif risk_combo < 0.40:
        zone, zone_color = "Neutral", "#10b981"
    elif risk_combo < 0.50:
        zone, zone_color = "HODL", "#e6bf50"
    elif risk_combo < 0.60:
        zone, zone_color = "Caution", "#f68f1d"
    elif risk_combo < 0.80:
        zone, zone_color = "Overvalued", "#eb713a"
    else:
        zone, zone_color = "Euphoria", "#ef4444"

    return {
        "risk_combo": risk_combo,
        "risk_mm": round(last["risk_mm"], 3),
        "risk_zs": round(last["risk_zs"], 3),
        "fair_value": fair_value,
        "dev_pct": dev_pct,
        "zone": zone,
        "zone_color": zone_color,
    }


def _calc_ema(closes, period):
    """Calculate EMA from a list of closes. Seed with SMA of first `period` values."""
    if len(closes) < period:
        return None
    sma = sum(closes[:period]) / period
    mult = 2.0 / (period + 1)
    ema = sma
    for close in closes[period:]:
        ema = (close - ema) * mult + ema
    return ema


def _find_nearest_price(daily, target_date):
    """Find the price closest to target_date (looking backward)."""
    for date, price in reversed(daily):
        if date <= target_date:
            return price
    return daily[0][1]  # fallback to earliest


def build_btc_context():
    """Calculate BTC weekly EMA context from data.csv (daily BTC prices)."""
    if not os.path.exists(BTC_CSV):
        print("No data.csv found, skipping BTC context")
        return None

    # Load daily data (no header row — just date,price per line)
    daily = []
    with open(BTC_CSV, "r") as f:
        reader = csv.reader(f)
        for row in reader:
            try:
                date = datetime.strptime(row[0], "%Y-%m-%d")
                price = float(row[1])
                if price > 0:
                    daily.append((date, price))
            except (ValueError, IndexError):
                continue

    if len(daily) < 200:  # need enough history for 21-week EMA
        print(f"Not enough BTC data for EMA calculation ({len(daily)} rows)")
        return None

    # Resample to weekly closes (ISO week, last price per week)
    weekly = OrderedDict()
    for date, price in daily:
        yr, wk, _ = date.isocalendar()
        key = (yr, wk)
        weekly[key] = price  # last value per week wins

    weekly_closes = list(weekly.values())

    # Calculate EMAs on weekly closes
    ema8 = _calc_ema(weekly_closes, 8)
    ema13 = _calc_ema(weekly_closes, 13)
    ema21 = _calc_ema(weekly_closes, 21)

    if not all([ema8, ema13, ema21]):
        print("Failed to calculate BTC EMAs")
        return None

    current_price = daily[-1][1]
    prev_price = daily[-2][1] if len(daily) >= 2 else current_price

    # 1D change
    chg_1d = round(pct_diff(current_price, prev_price), 2)

    # 1W change
    target_1w = daily[-1][0] - timedelta(days=7)
    price_1w = _find_nearest_price(daily, target_1w)
    chg_1w = round(pct_diff(current_price, price_1w), 2)

    # 1M change
    target_1m = daily[-1][0] - timedelta(days=30)
    price_1m = _find_nearest_price(daily, target_1m)
    chg_1m = round(pct_diff(current_price, price_1m), 2)

    price = round(current_price, 2)
    ema8 = round(ema8, 2)
    ema13 = round(ema13, 2)
    ema21 = round(ema21, 2)

    signal = classify_signal(price, ema8, ema13, ema21)

    price_vs_8w = round(pct_diff(price, ema8), 2)
    price_vs_13w = round(pct_diff(price, ema13), 2)
    price_vs_21w = round(pct_diff(price, ema21), 2)
    ema8_vs_13 = round(pct_diff(ema8, ema13), 2)
    ema13_vs_21 = round(pct_diff(ema13, ema21), 2)
    spread_score = round(ema8_vs_13 + ema13_vs_21, 2)

    # Crossover alert
    gap_8_13 = abs(ema8_vs_13)
    gap_13_21 = abs(ema13_vs_21)
    alert_parts = []
    if gap_8_13 < CROSSOVER_THRESHOLD:
        if ema8 > ema13:
            alert_parts.append(f"8W just above 13W ({gap_8_13:.2f}%) \u2014 bearish cross risk")
        else:
            alert_parts.append(f"8W just below 13W ({gap_8_13:.2f}%) \u2014 bullish cross potential")
    if gap_13_21 < CROSSOVER_THRESHOLD:
        if ema13 > ema21:
            alert_parts.append(f"13W just above 21W ({gap_13_21:.2f}%) \u2014 bearish cross risk")
        else:
            alert_parts.append(f"13W just below 21W ({gap_13_21:.2f}%) \u2014 bullish cross potential")

    # Calculate Combined Risk Score
    risk_data = _calc_btc_risk(daily)

    result = {
        "symbol": "BTC",
        "name": "Bitcoin",
        "as_of": daily[-1][0].strftime("%Y-%m-%d"),
        "price": price,
        "ema8": ema8,
        "ema13": ema13,
        "ema21": ema21,
        "signal": signal,
        "price_vs_8w": price_vs_8w,
        "price_vs_13w": price_vs_13w,
        "price_vs_21w": price_vs_21w,
        "ema8_vs_13": ema8_vs_13,
        "ema13_vs_21": ema13_vs_21,
        "spread_score": spread_score,
        "chg_1d": chg_1d,
        "chg_1w": chg_1w,
        "chg_1m": chg_1m,
        "crossover_alert": "; ".join(alert_parts) if alert_parts else None,
    }

    if risk_data:
        result.update(risk_data)

    return result


def build_vix_context(data_date=None):
    """Load latest VIX data from csv/VIX_*.json if available."""
    pattern = os.path.join(CSV_DIR, "VIX_*.json")
    files = glob.glob(pattern)
    if data_date:
        files = [path for path in files if _date_from_path(path) == data_date]
    if not files:
        return None
    latest = max(files, key=_date_from_path)
    try:
        with open(latest, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return None


def _write_output(output):
    os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
    with open(OUTPUT_FILE, "w") as handle:
        json.dump(output, handle, indent=2)


def main(argv=None, now=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--btc-only", action="store_true", help="Keep the completed equity snapshot unchanged")
    parser.add_argument("--verified-capture", help="Verified capture manifest in the scanner CSV directory")
    args = parser.parse_args(argv)
    if args.verified_capture and args.btc_only:
        parser.error("--verified-capture and --btc-only cannot be combined")
    now = utc_now(now)
    capture = None
    csv_path = None
    if args.verified_capture:
        if __package__:
            from .breadth_capture import verify_package
        else:
            from breadth_capture import verify_package
        capture, package_source = verify_package(args.verified_capture, now)
        csv_path = os.path.join(CSV_DIR, package_source.name)
        with open(csv_path, "rb") as source:
            if hashlib.sha256(source.read()).hexdigest() != capture["sha256"]:
                raise ValueError("Installed snapshot does not match verified capture")

    completed = last_completed_session(now)
    existing = {}
    if os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE) as handle:
            existing = json.load(handle)
    existing_date = existing.get("meta", {}).get("date")
    if existing.get("meta"):
        existing["meta"]["latest_completed_session"] = completed
    if "ai_summary" in existing and not summary_matches_snapshot(existing["ai_summary"], existing.get("meta", {})):
        del existing["ai_summary"]
    existing_is_completed = bool(
        existing_date and existing_date <= completed
        and existing_date in _exchange_sessions(existing_date, existing_date)
    )

    btc_context = build_btc_context()
    if btc_context:
        btc_context["generated_at"] = now.isoformat()
    if args.btc_only and existing_is_completed:
        if btc_context:
            existing["index_context"] = [
                row for row in existing.get("index_context", []) if row["symbol"] != "BTC"
            ] + [btc_context]
            existing["meta"]["index_etfs"] = [row["symbol"] for row in existing["index_context"]]
        _write_output(existing)
        print(f"Retained equity snapshot for {existing_date}; refreshed BTC independently")
        return

    # Also repair a legacy weekend/future-dated payload from a retained snapshot.
    csv_path = csv_path or find_latest_csv(now)
    data_date = extract_date_from_filename(csv_path)
    print(f"Processing: {os.path.basename(csv_path)}")

    all_stocks = parse_csv(csv_path)
    print(f"Parsed {len(all_stocks)} stocks from CSV")

    stocks = select_top_stocks(all_stocks)
    print(f"Filtered to top {len(stocks)} by market cap")

    if capture and existing_is_completed and data_date < existing_date:
        current, _ = measure_breadth(stocks)
        _append_breadth_history(data_date, current, csv_path, now, capture=capture)
        print(f"Recovered {data_date} into the archive without replacing {existing_date}")
        return

    # Load index ETF context
    index_context = build_index_context(data_date)

    # Add BTC context from data.csv
    if btc_context:
        index_context.append(btc_context)
        print(f"Added BTC context: {btc_context['signal']} at ${btc_context['price']:,.0f}")

    # Add VIX context
    vix_context = build_vix_context(data_date)
    if vix_context:
        print(f"Added VIX context: {vix_context['level']}")

    # Guard against date regression. A newly generated equity snapshot must
    # receive its own summary; never carry a briefing forward from older inputs.
    if existing_is_completed and data_date < existing_date:
        print(f"WARNING: Skipping write — new data ({data_date}) is older than existing ({existing_date})")
        return

    output = {
        "meta": {
            "date": data_date,
            "latest_completed_session": completed,
            "total_stocks": len(stocks),
            "generated_at": now.isoformat(),
            "index_etfs": [s["symbol"] for s in index_context],
        },
        "index_context": index_context,
        "dashboard": build_dashboard(stocks),
        "full_scanner": build_full_scanner(stocks),
        "pullbacks": build_pullbacks(stocks),
        "momentum_leaders": build_momentum_leaders(stocks),
        "bear_list": build_bear_list(stocks),
        "best_opportunities": build_best_opportunities(stocks),
        "outperformers": build_outperformers(stocks, index_context),
        "sector_heatmap": build_sector_heatmap(stocks),
        "crossover_alerts": build_crossover_alerts(stocks),
        "breadth_context": build_breadth_context(stocks, data_date, csv_path, now, capture=capture),
    }

    if vix_context:
        output["vix_context"] = vix_context

    _write_output(output)

    print(f"Output: {OUTPUT_FILE}")
    print(f"  Dashboard: {len(output['dashboard']['signals'])} signal categories")
    print(f"  Full Scanner: {len(output['full_scanner'])} stocks")
    print(f"  Pullbacks: {len(output['pullbacks'])} setups")
    print(f"  Momentum Leaders: {len(output['momentum_leaders'])} stocks")
    print(f"  Bear List: {len(output['bear_list'])} stocks")
    print(f"  Best Opportunities: {len(output['best_opportunities'])} stocks")
    print(f"  Outperformers: {len(output['outperformers'])} stocks beating SPY")
    print(f"  Sector Heatmap: {len(output['sector_heatmap'])} sectors")
    print(f"  Crossover Alerts: {len(output['crossover_alerts'])} alerts")
    bc = output["breadth_context"]
    print(f"  Breadth: 5D={bc['above_5d']}% | 20D={bc['above_20d']}% | 50D={bc['above_50d']}% | 200D={bc['above_200d']}%")


if __name__ == "__main__":
    main()
