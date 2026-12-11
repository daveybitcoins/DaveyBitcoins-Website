import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

from scripts import update_genesis_watch as watch


class GenesisWatchTest(unittest.TestCase):
    def test_calendar_early_close_holiday(self):
        def at(day, hour, minute):
            return datetime(2026, 12, day, hour, minute, tzinfo=timezone.utc)
        self.assertEqual(watch.ready_session(at(24, 18, 39)), "2026-12-23")
        self.assertEqual(watch.ready_session(at(24, 18, 40)), "2026-12-24")
        self.assertEqual(watch.ready_session(at(25, 22, 0)), "2026-12-24")

    def fixture(self, price):
        start = datetime(2026, 10, 1, 13, 30, tzinfo=timezone.utc)
        timestamps = [int((start + timedelta(days=i)).timestamp()) for i in range(20)]
        day = (start + timedelta(days=19)).date().isoformat()
        prices = [100.0] * 19 + [price]
        payload = {
            "meta": {"exchangeTimezoneName": "America/New_York", "currency":"USD", "symbol": "FOO"},
            "timestamp": timestamps,
            "indicators": {"quote": [{"high": prices, "low": prices, "close": prices, "volume": [100000]*20}]},
        }
        return dict(symbol="FOO", name="Foo", anchor="2026-10-01", shares_b=0.05), payload, day, timestamps[-1]

    def test_both_sides_and_outside(self):
        for price in (95, 105, 115):
            i, data, session, opening = self.fixture(price)
            ok, row = watch.summary(i, data, session, opening)
            self.assertTrue(ok)
            if price == 115:
                self.assertIsNone(row)
            else:
                self.assertEqual(row["distance_pct"] < 0, price < 100)

    def test_wrong_epoch_or_missing_session_rejected(self):
        i, data, session, opening = self.fixture(104)
        with self.assertRaisesRegex(ValueError, "regular-session time"):
            watch.summary(i, data, session, opening+60)
        with self.assertRaisesRegex(ValueError, "missing latest"):
            watch.summary(i, data, "2026-10-21", opening+86400)

    def test_outage_does_not_replace_snapshot(self):
        i, _, d, opening = self.fixture(105)
        with self.assertRaisesRegex(ValueError, "retain last good"):
            watch.build_snapshot([i], d, opening, fetch=lambda item, day: {})
