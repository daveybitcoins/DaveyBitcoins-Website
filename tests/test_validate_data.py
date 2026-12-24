import csv
import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from scripts import validate_data


class ValidateDataTests(unittest.TestCase):
    def test_spy_valuation_reconciles_forward_eps(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            payload = {
                "as_of": "2026-09-04",
                "source": "FactSet Earnings Insight",
                "source_url": "https://advantage.factset.com/report.pdf",
                "reported_forward_pe": 19.5,
                "reference_close_date": "2026-09-02",
                "reference_spx_close": 7666.6,
                "forward_12m_eps": 393.16,
                "actual_year": 2025,
                "actual_eps": 271.23,
                "current_year": 2026,
                "current_year_growth_pct": 31.5,
                "current_year_eps": 356.68,
                "next_year": 2027,
                "next_year_growth_pct": 15.0,
                "next_year_eps": 410.18,
            }
            (root / "data" / "spy_valuation.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )
            with mock.patch.object(validate_data, "ROOT_DIR", str(root)):
                validate_data.validate_valuation(today=date(2026, 9, 7))
                payload["forward_12m_eps"] = 373.08
                (root / "data" / "spy_valuation.json").write_text(
                    json.dumps(payload), encoding="utf-8"
                )
                with self.assertRaisesRegex(ValueError, "does not reconcile"):
                    validate_data.validate_valuation(today=date(2026, 9, 7))

    def test_freshness_rejects_stale_and_future_dates(self):
        today = date(2026, 7, 31)

        validate_data.require_fresh_date("2026-07-27", "market data", 4, today)

        with self.assertRaisesRegex(ValueError, "is stale"):
            validate_data.require_fresh_date(
                "2026-07-26", "market data", 4, today
            )
        with self.assertRaisesRegex(ValueError, "in the future"):
            validate_data.require_fresh_date(
                "2026-08-01", "market data", 4, today
            )
        with self.assertRaisesRegex(ValueError, "invalid date"):
            validate_data.parse_date("2026-02-30", "market data")

    def _write_price_fixture(self, root, feed, last):
        path = root / validate_data.PRICE_FEEDS[feed]
        days = [last - timedelta(days=i) for i in range(1000)]
        values = [d.isoformat() + ",100" + (",100" if feed == "spy" else "") for d in reversed(days)]
        header = "date,price,total_return_index" if feed == "spy" else "date,price"
        path.write_text(header + "\n" + "\n".join(values) + "\n")
        if feed == "spy":
            (root / "data").mkdir(exist_ok=True)
            (root / "data/spy_history_metadata.json").write_text(json.dumps({
                "first_date": min(days).isoformat(), "last_date": last.isoformat(),
                "rows": len(days), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }))

    def test_independent_price_feed_validation_and_stock_holiday(self):
        # Christmas Day closed for NYSE, but Christmas Eve UTC BTC candle is complete.
        now = datetime.fromisoformat("2026-12-25T01:00:00+00:00")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.object(validate_data, "ROOT_DIR", str(root)):
                # Equity failure (missing SPY et al.) cannot block BTC.
                self._write_price_fixture(root, "btc", date(2026, 12, 24))
                validate_data.validate_price_feed("btc", now)
                with self.assertRaisesRegex(ValueError, "data_spy.csv is missing"):
                    validate_data.validate_price_feed("spy", now)
                # Reverse failure does not block SPY, QQQ or VIX.
                (root / "data.csv").unlink()
                for feed in ("spy", "qqq", "vix"):
                    self._write_price_fixture(root, feed, date(2026, 12, 24))
                    validate_data.validate_price_feed(feed, now)
                with self.assertRaisesRegex(ValueError, "data.csv is missing"):
                    validate_data.validate_price_feed("btc", now)
                # One newest row that looks fresh but is one completed day short fails.
                self._write_price_fixture(root, "btc", date(2026, 12, 23))
                with self.assertRaisesRegex(ValueError, "stale"):
                    validate_data.validate_price_feed("btc", now)
                # SPY metadata must correspond to this exact file.
                (root / "data/spy_history_metadata.json").write_text("{}")
                with self.assertRaisesRegex(ValueError, "metadata missing keys"):
                    validate_data.validate_price_feed("spy", now)

    def test_price_feed_post_close_buffers_and_early_close(self):
        for feed, after in [("qqq", "18:20"), ("vix", "18:35")]:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with mock.patch.object(validate_data, "ROOT_DIR", str(root)):
                    self._write_price_fixture(root, feed, date(2026, 12, 23))
                    validate_data.validate_price_feed(feed, datetime.fromisoformat("2026-12-24T18:10:00+00:00"))
                    # Prior session is not acceptable when the buffer has expired.
                    now = datetime.fromisoformat(f"2026-12-24T{after}:01+00:00")
                    with self.assertRaisesRegex(ValueError, "stale"):
                        validate_data.validate_price_feed(feed, now)
                    self._write_price_fixture(root, feed, date(2026, 12, 24))
                    validate_data.validate_price_feed(feed, now)
                    # Reject a row written before the session's publication window.
                    with self.assertRaisesRegex(ValueError, "future"):
                        validate_data.validate_price_feed(feed, datetime.fromisoformat("2026-12-24T18:10:00+00:00"))

    def test_scanner_checks_every_row(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            today = date(2026, 12, 11)
            rows = [self.scanner_row(index) for index in range(100)]
            rows[-1]["price"] = "not-a-number"
            scanner = {
                "meta": {"date": today.isoformat(), "total_stocks": len(rows)},
                "dashboard": self.scanner_dashboard(rows),
                "full_scanner": rows,
                "sector_heatmap": [],
            }
            (root / "data" / "scanner_data.json").write_text(
                json.dumps(scanner), encoding="utf-8"
            )

            with mock.patch.object(validate_data, "ROOT_DIR", str(root)):
                with self.assertRaisesRegex(ValueError, "row 100 invalid price"):
                    validate_data.validate_scanner(now=datetime.fromisoformat("2026-12-11T22:00:00+00:00"))

    def test_scanner_session_validation_handles_close_and_long_weekends(self):
        rows = [self.scanner_row(index) for index in range(100)]
        scanner = {
            "meta": {"date": "2026-11-23", "total_stocks": len(rows)},
            "dashboard": self.scanner_dashboard(rows),
            "full_scanner": rows,
            "sector_heatmap": [],
        }
        with mock.patch.object(validate_data, "load_json", return_value=scanner):
            with self.assertRaisesRegex(ValueError, "completed NYSE session"):
                validate_data.validate_scanner(now=datetime.fromisoformat("2026-11-23T01:23:00+00:00"))
            validate_data.validate_scanner(now=datetime.fromisoformat("2026-11-23T21:01:00+00:00"))
            scanner["meta"]["date"] = "2026-11-22"
            with self.assertRaisesRegex(ValueError, "completed NYSE session"):
                validate_data.validate_scanner(now=datetime.fromisoformat("2026-11-23T21:01:00+00:00"))
            # Tuesday before the close after Labor Day: Friday is still current.
            scanner["meta"]["date"] = "2026-09-04"
            validate_data.validate_scanner(now=datetime.fromisoformat("2026-09-08T15:00:00+00:00"))
    def test_dividends_check_every_payment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            today = datetime.now(timezone.utc).date()
            required_symbols = ["AAPL", "T", "O", "SCHD", "JEPI", "TDAQ", "IAUI"]
            symbols = required_symbols + [f"S{index}" for index in range(93)]
            tickers = {
                symbol: {
                    "name": f"Company {symbol}",
                    "dividend_yield": 2.5,
                    "dividend_rate": 1.0,
                    "frequency": "quarterly",
                    "last_payments": [
                        {"ex_date": today.isoformat(), "amount": 0.25}
                    ],
                }
                for symbol in symbols
            }
            tickers[symbols[-1]]["last_payments"][0]["amount"] = -1
            dividends = {
                "meta": {
                    "date": today.isoformat(),
                    "total_tickers": len(tickers),
                },
                "tickers": tickers,
            }
            (root / "data" / "dividend_data.json").write_text(
                json.dumps(dividends), encoding="utf-8"
            )

            with mock.patch.object(validate_data, "ROOT_DIR", str(root)):
                with self.assertRaisesRegex(ValueError, "invalid amount"):
                    validate_data.validate_dividends()

    def validate_dividend_fixture(self, target):
        today = datetime.now(timezone.utc).date().isoformat()
        symbols = ["AAPL", "T", "O", "SCHD", "JEPI", "TDAQ", "IAUI"] + [f"S{index}" for index in range(93)]
        tickers = {symbol: {"name": symbol, "dividend_yield": 1, "dividend_rate": 1, "frequency": "quarterly", "last_payments": [{"ex_date": today, "amount": .25}]} for symbol in symbols}
        tickers["AAPL"].update(target)
        payload = {"meta": {"date": today, "total_tickers": len(tickers)}, "tickers": tickers}
        with mock.patch.object(validate_data, "load_json", return_value=payload):
            validate_data.validate_dividends()

    def test_dividends_allow_distinct_same_date_events_and_reconcile_recurring_sum(self):
        today = datetime.now(timezone.utc).date().isoformat()
        self.validate_dividend_fixture({
            "annualization_method": "latest_payment", "dividend_rate": 3,
            "last_payments": [
                {"event_id": "regular", "ex_date": today, "amount": .5, "distribution_type": "CD"},
                {"event_id": "second_regular", "ex_date": today, "amount": .25, "distribution_type": "CD"},
                {"event_id": "supplemental", "ex_date": today, "amount": 2, "distribution_type": "SC"},
            ],
        })

    def test_dividends_reject_duplicate_events_with_and_without_provider_ids(self):
        for provider_id in [None, "same-provider-id"]:
            with self.subTest(provider_id=provider_id):
                payment = {"ex_date": datetime.now(timezone.utc).date().isoformat(), "amount": .25}
                if provider_id:
                    payment["event_id"] = provider_id
                with self.assertRaisesRegex(ValueError, "duplicates a distribution event"):
                    self.validate_dividend_fixture({"last_payments": [payment, dict(payment)]})

    def test_dividends_reject_positive_recurring_rate_for_liquidated_instrument(self):
        with self.assertRaisesRegex(ValueError, "liquidation cannot produce recurring income"):
            self.validate_dividend_fixture({"instrument_status": {"status": "liquidated"}, "dividend_rate": 100})
        # Historical liquidation cash remains valid with a zero recurring rate.
        self.validate_dividend_fixture({"instrument_status": {"status": "liquidated"}, "dividend_rate": 0,
            "last_payments": [{"ex_date": datetime.now(timezone.utc).date().isoformat(), "amount": 100, "distribution_type": "liquidation"}]})

    @staticmethod
    def scanner_row(index):
        return {
            "symbol": f"S{index}",
            "name": f"Stock {index}",
            "price": 100,
            "sector": "Technology",
            "signal": "Full Bull",
            "ema8": 99,
            "ema13": 98,
            "ema21": 97,
            "rank": index + 1,
            "price_vs_8w": 1.01,
            "price_vs_13w": 2.04,
            "price_vs_21w": 3.09,
            "ema8_vs_13": 1.02,
            "ema13_vs_21": 1.03,
            "spread_score": 2.05,
        }

    @staticmethod
    def scanner_dashboard(rows):
        return {
            "total": len(rows),
            "signals": [{"signal": "Full Bull", "count": len(rows), "pct": 1.0}],
        }


if __name__ == "__main__":
    unittest.main()
