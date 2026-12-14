#!/usr/bin/env python3
"""Refresh the SPY dashboard's forward-earnings anchor from FactSet."""

import csv
import io
import json
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from pypdf import PdfReader


ROOT_DIR = Path(__file__).resolve().parents[1]
OUTPUT_PATH = ROOT_DIR / "data" / "spy_valuation.json"
ACTUAL_YEAR = 2025
ACTUAL_EPS = 271.23
REPORT_BASE = (
    "https://advantage.factset.com/hubfs/Website/Resources%20Section/"
    "Research%20Desk/Earnings%20Insight/EarningsInsight_"
)


def report_candidates(today):
    """Return recent Thursday/Friday report dates, newest first."""
    for days_ago in range(0, 22):
        candidate = today - timedelta(days=days_ago)
        if candidate.weekday() in (3, 4):
            yield candidate


def download_latest_report(today=None):
    today = today or datetime.now(timezone.utc).date()
    headers = {"User-Agent": "DaveyBitcoins valuation updater/1.0"}
    for report_date in report_candidates(today):
        url = REPORT_BASE + report_date.strftime("%m%d%y") + ".pdf"
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers=headers), timeout=30
            ) as response:
                payload = response.read()
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError):
            continue
        if payload.startswith(b"%PDF"):
            return report_date, url, payload
    raise RuntimeError("No FactSet Earnings Insight PDF found in the last 22 days")


def extract_factset_metrics(pdf_bytes, report_year):
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
    pe_match = re.search(
        r"forward\s+12-month\s+P/E\s+ratio\s+for\s+the\s+S&P\s+500\s+is\s+([0-9]+(?:\.[0-9]+)?)",
        text,
        flags=re.IGNORECASE,
    )
    if not pe_match:
        raise RuntimeError("Could not find the S&P 500 forward P/E in the FactSet report")
    reported_pe = float(pe_match.group(1))
    if not 10 <= reported_pe <= 40:
        raise RuntimeError(f"Implausible forward P/E parsed from FactSet: {reported_pe}")
    growth_matches = {
        int(year): float(growth)
        for year, growth in re.findall(
            r"For\s+CY\s+(\d{4}),\s+(?:"
            r"analysts\s+are\s+(?:projecting|predicting)\s+(?:\(year-over-year\)\s+)?earnings\s+growth"
            r"|S&P\s+500\s+companies\s+are\s+expected\s+to\s+report\s+year-over-year\s+growth\s+in\s+earnings"
            r")\s+of\s+(-?[0-9]+(?:\.[0-9]+)?)%",
            text,
            flags=re.IGNORECASE,
        )
    }
    if report_year not in growth_matches or report_year + 1 not in growth_matches:
        raise RuntimeError("Could not find current- and next-year earnings growth in FactSet")
    return reported_pe, growth_matches[report_year], growth_matches[report_year + 1]


def extract_reference_close(pdf_bytes):
    """Tie the index anchor to the report itself, never a guessed weekday.

    This closing price appears in the report's target-price comparison. Dividing
    by its rounded P/E remains an approximate derived EPS, not FactSet's EPS feed.
    """
    text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
    match = re.search(r"bottom-up\s+target\s+price\s+for\s+the\s+S&P\s+500\s+is\s+[\d,.]+,?\s+which\s+is\s+[-\d.]+%\s+(?:above|below)\s+the\s+closing\s+price\s+of\s+([\d,]+(?:\.\d+)?)", text, re.IGNORECASE)
    if not match:
        raise RuntimeError("No explicit S&P 500 reference close in report; preserve previous valuation")
    value = float(match.group(1).replace(',', ''))
    if not 1000 < value < 50000:
        raise RuntimeError("Implausible report reference close")
    return value


def build_record(report_date, source_url, reported_pe, current_growth, next_growth, close_date, spx_close):
    if report_date.year != ACTUAL_YEAR + 1:
        raise RuntimeError("Update ACTUAL_YEAR and ACTUAL_EPS before processing a new calendar year")
    current_eps = ACTUAL_EPS * (1 + current_growth / 100)
    next_eps = current_eps * (1 + next_growth / 100)
    return {
        "as_of": report_date.isoformat(),
        "source": "FactSet Earnings Insight",
        "source_url": source_url,
        "reported_forward_pe": round(reported_pe, 2),
        "reference_close_date": close_date.isoformat() if close_date else None,
        "reference_close_basis": "Explicit closing price in report target-price comparison; trading date not inferred",
        "forward_eps_basis": "Approximate: report reference close divided by rounded reported forward P/E",
        "calendar_eps_basis": "Illustrative growth roll-forward from a maintained 2025 EPS assumption; not extracted current bottom-up dollar estimates",
        "reference_spx_close": round(spx_close, 2),
        "forward_12m_eps": round(spx_close / reported_pe, 2),
        "actual_year": ACTUAL_YEAR,
        "actual_eps": ACTUAL_EPS,
        "current_year": report_date.year,
        "current_year_growth_pct": current_growth,
        "current_year_eps": round(current_eps, 2),
        "next_year": report_date.year + 1,
        "next_year_growth_pct": next_growth,
        "next_year_eps": round(next_eps, 2),
    }


def match_reference_session(rows, report_date, spx_close):
    """Find one matching completed S&P 500 close, not an assumed weekday."""
    start = report_date - timedelta(days=10)
    dates = []
    for row in rows:
        session = date.fromisoformat(row["observation_date"])
        if start <= session <= report_date and row["SP500"] == f"{spx_close:.2f}":
            dates.append(session)
    if len(dates) != 1:
        raise RuntimeError("FactSet reference close did not match a unique FRED SP500 session")
    return dates[0]


def normalize_to_spy(record, spy_rows, session):
    close = next((float(row["price"]) for row in spy_rows if row["date"] == session.isoformat()), None)
    if close is None or not 0.08 < close / record["reference_spx_close"] < 0.12:
        raise RuntimeError("Missing or invalid SPY close on the FactSet reference session")
    record.update(
        reference_close_date=session.isoformat(),
        reference_close_basis="FactSet SPX session identified in the report or matched to FRED SP500; SPY uses the saved close without dividend adjustment",
        reference_spy_close=round(close, 2),
        forward_12m_eps_spy=round(round(close, 2) / record["reported_forward_pe"], 6),
        forward_eps_spy_basis="Approximate SPY-equivalent earnings: matched SPY close divided by FactSet's rounded S&P 500 forward P/E",
    )
    return record


def explicit_reference_session(pdf_bytes, report_date, spx_close):
    text = " ".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf_bytes)).pages)
    pattern = (r"On\s+([A-Z][a-z]+\s+\d{1,2}),\s+the\s+bottom-up\s+target\s+price"
               r"\s+for\s+the\s+S&P\s+500\s+(?:was|is)\s+[\d,.]+,?\s+which\s+"
               r"(?:was|is)\s+[-\d.]+%\s+(?:above|below)\s+the\s+closing\s+price"
               r"\s+of\s+([\d,]+\.\d{2})")
    for match in re.finditer(pattern, text):
        if float(match[2].replace(",", "")) == spx_close:
            for year in (report_date.year, report_date.year - 1):
                session = datetime.strptime(f"{match[1]} {year}", "%B %d %Y").date()
                if 0 <= (report_date - session).days <= 10:
                    return session
    return None


def main():
    report_date, source_url, pdf_bytes = download_latest_report()
    reported_pe, current_growth, next_growth = extract_factset_metrics(pdf_bytes, report_date.year)
    spx_close = extract_reference_close(pdf_bytes)
    session = explicit_reference_session(pdf_bytes, report_date, spx_close)
    if session is None:
        fred_url = ("https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500"
                    f"&cosd={report_date - timedelta(days=10)}&coed={report_date}")
        request = urllib.request.Request(fred_url, headers={"User-Agent": "DaveyBitcoins valuation updater/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response:
            session = match_reference_session(csv.DictReader(response.read().decode("utf-8-sig").splitlines()),
                                              report_date, spx_close)
    record = build_record(report_date, source_url, reported_pe, current_growth, next_growth, session, spx_close)
    with (ROOT_DIR / "data_spy.csv").open(newline="", encoding="utf-8-sig") as source:
        normalize_to_spy(record, csv.DictReader(source), session)

    if OUTPUT_PATH.exists() and json.loads(OUTPUT_PATH.read_text()) == record:
        print(f"SPY valuation already current through {record['as_of']}")
        return 0
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(
        f"Updated SPY valuation through {record['as_of']}: "
        f"{record['reported_forward_pe']}x, forward EPS ${record['forward_12m_eps']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
