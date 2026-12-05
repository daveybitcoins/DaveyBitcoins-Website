"""Regression tests for the dividend scanner's direct TradingView transport."""

import io
import json
import unittest
from unittest.mock import patch

from scripts import fetch_dividends
from scripts import fetch_ema


def scanner_response(*rows):
    return io.StringIO(json.dumps({
        "totalCount": len(rows),
        "data": [{"s": ticker, "d": values} for ticker, values in rows],
    }))


class DividendScannerTests(unittest.TestCase):
    @patch.object(fetch_ema.urllib.request, "urlopen")
    def test_stock_and_fund_queries_preserve_schema_and_dedup(self, urlopen):
        stock = ["EXAMPLE", "Stock version", "NYSE", 10, "Finance", 1e9, 4, .1, 40, .4]
        duplicate = ["EXAMPLE", "Fund version", "AMEX", 20, None, None, 2, .1, None, .4]
        fund = ["FUND", "Distinct fund", "AMEX", 20, None, None, 2, .1, None, .4]
        urlopen.side_effect = [
            scanner_response(("NYSE:EXAMPLE", stock)),
            scanner_response(("AMEX:EXAMPLE", duplicate), ("AMEX:FUND", fund)),
        ]

        result = fetch_dividends.fetch_tv_data()

        self.assertEqual(result.columns.tolist(), ["ticker", *fetch_dividends.TV_FIELDS])
        self.assertEqual(result["name"].tolist(), ["EXAMPLE", "FUND"])
        self.assertEqual(result["description"].tolist(), ["Stock version", "Distinct fund"])
        for call, security_type in zip(urlopen.call_args_list, ["stock", "fund"], strict=True):
            request = call.args[0]
            payload = json.loads(request.data)
            self.assertEqual(request.full_url, "https://scanner.tradingview.com/america/scan")
            self.assertEqual(payload["columns"], fetch_dividends.TV_FIELDS)
            self.assertEqual(payload["range"], [0, 5000])
            self.assertEqual(payload["sort"]["sortBy"], "dividends_yield")
            self.assertEqual(payload["sort"]["sortOrder"], "desc")
            filters = {item["left"]: (item["operation"], item["right"]) for item in payload["filter"]}
            self.assertEqual(filters.pop("dividends_yield"), ("greater", 0))
            self.assertEqual(filters.pop("exchange"), ("in_range", ["NYSE", "NASDAQ", "AMEX", "CBOE"]))
            self.assertEqual(filters.pop("type"), ("equal", security_type))
            self.assertEqual(filters, {"is_primary": ("equal", True)} if security_type == "stock" else {})

    @patch.object(fetch_ema.urllib.request, "urlopen")
    def test_bad_fund_response_keeps_stocks(self, urlopen):
        stock = ["EXAMPLE", "Stock version", "NYSE", 10, "Finance", 1e9, 4, .1, 40, .4]
        urlopen.side_effect = [
            scanner_response(("NYSE:EXAMPLE", stock)),
            scanner_response(("AMEX:FUND", ["malformed"])),
        ]

        self.assertEqual(fetch_dividends.fetch_tv_data()["name"].tolist(), ["EXAMPLE"])

    @patch.object(fetch_ema.urllib.request, "urlopen")
    def test_bad_stock_response_is_not_silently_published(self, urlopen):
        urlopen.return_value = scanner_response(("NYSE:EXAMPLE", ["malformed"]))

        with self.assertRaisesRegex(ValueError, "Invalid TradingView scanner row"):
            fetch_dividends.fetch_tv_data()
        urlopen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
