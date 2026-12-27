import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from update_equity_closes import completed_cutoff, reconcile, refresh


def frame(*bars):
    return pd.DataFrame({"Close": [p for _, p in bars]},
                        index=pd.to_datetime([d for d, _ in bars]))


class EquityCloseTests(unittest.TestCase):
    def test_early_close_and_vix_buffer(self):
        at = lambda h, m: datetime(2026, 12, 24, h, m, tzinfo=timezone.utc)
        self.assertEqual(completed_cutoff("qqq", at(18, 1)), date(2026, 12, 23))
        self.assertEqual(completed_cutoff("qqq", at(18, 21)), date(2026, 12, 24))
        self.assertEqual(completed_cutoff("vix", at(18, 21)), date(2026, 12, 23))
        self.assertEqual(completed_cutoff("vix", at(18, 36)), date(2026, 12, 24))
        self.assertEqual(completed_cutoff("qqq", datetime(2026, 12, 25, 21, tzinfo=timezone.utc)), date(2026, 12, 24))

    def test_correct_old_close_and_fill_gap_without_intraday(self):
        existing = {date(2026, 12, 21): "677.99", date(2026, 12, 23): "677.00"}
        source = frame(("2026-12-21", 677.99), ("2026-12-22", 669.19),
                       ("2026-12-23", 677.26), ("2026-12-24", 700.00))
        result = reconcile(existing, source, "qqq", date(2026, 12, 21), date(2026, 12, 23))
        self.assertEqual(result[date(2026, 12, 22)], "669.19")
        self.assertEqual(result[date(2026, 12, 23)], "677.26")
        self.assertNotIn(date(2026, 12, 24), result)

    def test_reject_latest_valid_but_missing_intermediate_session(self):
        for source in (frame(("2026-12-21", 1), ("2026-12-23", 3)),
                       frame(("2026-12-21", 1), ("2026-12-22", float("nan")), ("2026-12-23", 3))):
            with self.subTest(source=source):
                with self.assertRaisesRegex(RuntimeError, "2026, 12, 22"):
                    reconcile({date(2026, 12, 21): "1.00", date(2026, 12, 22): "2.00"},
                              source, "qqq", date(2026, 12, 21), date(2026, 12, 23))

    def test_failed_refresh_preserves_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data_qqq.csv"
            original = "date,price\n2026-12-21,677.99\n2026-12-22,667.77\n"
            path.write_text(original)
            with self.assertRaises(RuntimeError):
                refresh("qqq", lambda **kw: frame(("2026-12-21", 677.99), ("2026-12-23", 677.26)),
                        now=datetime(2026, 12, 24, 1, tzinfo=timezone.utc), root=d)
            self.assertEqual(path.read_text(), original)

    def test_vix_reconciles_older_rows_and_permits_valid_holiday_observation(self):
        existing = {date(2026, 11, 27): "23.81", date(2026, 11, 30): "21.96",
                    date(2026, 12, 1): "19.26", date(2026, 12, 2): "18.38"}
        source = frame(("2026-11-26", 20.0), ("2026-11-27", 23.76), ("2026-11-30", 21.85),
                       ("2026-12-01", 19.08), ("2026-12-02", 18.21))
        result = reconcile(existing, source, "vix", date(2026, 11, 26), date(2026, 12, 2))
        self.assertEqual([result[d] for d in sorted(existing)], ["23.76", "21.85", "19.08", "18.21"])
        self.assertEqual(result[date(2026, 11, 26)], "20.00")

    def test_official_vix_restatement_survives_two_stale_refreshes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data_vix.csv"
            original = ("date,price\n2026-11-25,28.29\n2026-11-27,23.81\n"
                        "2026-11-30,21.96\n2026-12-01,19.26\n2026-12-02,18.38\n")
            corrected = ("date,price\n2026-11-25,28.29\n2026-11-27,23.76\n"
                         "2026-11-30,21.85\n2026-12-01,19.08\n2026-12-02,18.21\n")
            path.write_text(original)
            source = frame(("2026-11-25", 28.29), ("2026-11-27", 23.809999),
                           ("2026-11-30", 21.959999), ("2026-12-01", 19.26), ("2026-12-02", 18.379999))
            now = datetime(2026, 12, 2, 23, tzinfo=timezone.utc)
            for _ in range(2):
                refresh("vix", lambda **kw: source, now=now, root=d)
                self.assertEqual(path.read_text(), corrected)
            for invalid in (source.drop(pd.Timestamp("2026-11-27")),
                            source.assign(Close=[28.29, 24.01, 21.96, 19.26, 18.38])):
                with self.assertRaises(RuntimeError):
                    refresh("vix", lambda **kw: invalid, now=now, root=d)
                self.assertEqual(path.read_text(), corrected)
            unchanged = reconcile({date(2026, 11, 25): "28.29"}, source, "qqq", date(2026, 11, 25), date(2026, 12, 2))
            self.assertEqual(unchanged[date(2026, 11, 27)], "23.81")

    def test_reject_invalid_previous_row_if_latest_not_final(self):
        with self.assertRaisesRegex(RuntimeError, "beyond completed cutoff"):
            reconcile({date(2026, 12, 24): "680.00"}, frame(("2026-12-23", 677.26)),
                      "qqq", date(2026, 12, 23), date(2026, 12, 23))


if __name__ == "__main__":
    unittest.main()
