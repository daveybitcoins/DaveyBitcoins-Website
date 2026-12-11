"""Verify completed-session selection before a TradingView row is published."""

import unittest
from datetime import datetime

import pandas as pd

from scripts import scanner_bars as bars


class DatedBars(unittest.TestCase):
    def row(self, day="2026-12-10", going_to="2026-12-11", weekly_day="2026-12-07", prior_week="2026-11-30"):
        targets = {
            "ticker": "NASDAQ:TEST", "time": bars.utc_open(going_to), "time[1]": bars.utc_open(day),
            "time|1W": bars.utc_open(weekly_day), "time[1]|1W": bars.utc_open(prior_week),
            "close": 110, "close|1W": 110, "close[1]": 100, "close[1]|1W": 100,
            "relative_volume": 0.05, "volume": 20, "volume[1]": 500, "average_volume_10d_calc[2]": 400,
            "Perf.W": 10, "Perf.W[1]": 2, "SMA50": 111, "SMA50[1]": 99,
        }
        for n in bars.WEEKLY_PERIODS:
            targets[f"EMA{n}[1]|1W"] = 90
            targets[f"EMA{n}|1W"] = 90 + (110 - 90) * 2 / (n + 1)
        return targets

    def normalize(self, row, session="2026-12-10"):
        return bars.snapshots(pd.DataFrame([row]), session).iloc[0]

    def test_selects_regular_bar_not_next_day_overnight_price(self):
        out = self.normalize(self.row())
        self.assertEqual(out[bars.BAR_TIME], bars.utc_open("2026-12-10"))
        self.assertEqual(out[bars.BAR_OFFSET], 1)
        self.assertEqual(out["close"], 100)
        self.assertEqual(out["volume"], 500)
        self.assertEqual(out["relative_volume"], 1.25)
        self.assertEqual(out["SMA50"], 99)
        self.assertEqual(out["Perf.W"], 2)
        self.assertAlmostEqual(out["EMA13|1W"], 90 + (100 - 90) / 7)

    def test_new_week_uses_the_completed_weekly_bar(self):
        row = self.row("2026-12-11", "2026-12-14", "2026-12-14", "2026-12-07")
        out = self.normalize(row, "2026-12-11")
        self.assertEqual(out[bars.BAR_OFFSET], 1)
        self.assertEqual(out["EMA21|1W"], 90)
        self.assertEqual(out["close"], 100)

    def test_current_regular_quote_with_matching_daily_and_weekly_close(self):
        row = self.row(going_to="2026-12-10")
        out = self.normalize(row)
        self.assertEqual(out[bars.BAR_OFFSET], 0)
        self.assertEqual(out["close"], 110)

    def test_undated_forged_or_mixed_timeframes_remain_unverified(self):
        clean = self.row()
        for changed in (
            {"time[1]": None}, {"time": bars.utc_open("2026-12-14")},
            {"close|1W": 130}, {"EMA21|1W": 1000},
            {"time": bars.utc_open("2026-12-10"), "time|1W": bars.utc_open("2026-11-30")},
        ):
            with self.subTest(changed=changed):
                self.assertIsNone(self.normalize({**clean, **changed})[bars.BAR_TIME])

    def test_delay_early_close_and_midnight(self):
        for timestamp, expected in [
            ("2026-12-11T05:01:00+00:00", "2026-12-10"),
            ("2026-11-27T18:15:59+00:00", None),
            ("2026-11-27T18:16:00+00:00", "2026-11-27"),
            ("2026-12-25T22:00:00+00:00", "2026-12-24"),
        ]:
            self.assertEqual(bars.ready_session(datetime.fromisoformat(timestamp)), expected)
