import unittest
from datetime import date, timedelta

from scripts.update_sector_etfs import ema, sector_row


class SectorEtfTest(unittest.TestCase):
    def setUp(self):
        days = [date(2025, 1, 6) + timedelta(days=i) for i in range(7 * 55)]
        self.days = [day.isoformat() for day in days if day.weekday() < 5]
        self.ts = list(range(1, len(self.days) + 1))
        self.regular = dict(zip(self.days, self.ts))
        close = [100] * (len(self.days) - 1) + [90]
        high = [110] * len(self.days)
        high[0] = 200  # Outside the trailing-high window.
        self.result = {
            "meta": {"symbol": "XLV", "currency": "USD", "exchangeTimezoneName": "America/New_York"},
            "timestamp": self.ts,
            "indicators": {"quote": [{"high": high, "close": close}]},
        }

    def analyze(self, transform=lambda stamp: stamp):
        from datetime import datetime
        from scripts.update_sector_etfs import NY
        timestamps = [int(datetime.fromisoformat(d + "T09:30:00").replace(tzinfo=NY).timestamp()) for d in self.days]
        self.result["timestamp"] = transform(timestamps[:])
        return sector_row("XLV", self.result, dict(zip(self.days, timestamps)), self.days[5])

    def test_trailing_window_and_ema(self):
        row = self.analyze()
        self.assertEqual(row["high_52w"], 110)
        self.assertAlmostEqual(row["from_high_pct"], -18.181818, places=6)
        self.assertEqual(row["chg_1d"], -10)
        self.assertEqual(row["trend"], "Bearish")
        self.assertEqual(ema([100] * 55, 21), 100)

    def test_missing_current_close_preserves_last_verified_snapshot(self):
        self.result["indicators"]["quote"][0]["close"][-1] = None
        with self.assertRaisesRegex(ValueError, "invalid OHLC"):
            self.analyze()

    def test_invalid_regular_timestamp_rejected(self):
        with self.assertRaisesRegex(ValueError, "invalid regular-session"):
            self.analyze(lambda dates: dates[:-1] + [dates[-1] + 60])
