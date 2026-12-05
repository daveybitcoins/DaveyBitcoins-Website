import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location("btc_closes", Path(__file__).resolve().parents[1] / "scripts/update_btc_closes.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CompletedCloseTests(unittest.TestCase):
    def test_excludes_open_candle_and_uses_close_not_low(self):
        start = datetime(2026, 12, 4, tzinfo=timezone.utc)
        end = datetime(2026, 12, 5, tzinfo=timezone.utc)
        candles = [
            [end.timestamp(), 40000, 46000, 45442, 41000, 1],
            [start.timestamp(), 41679, 53527.59, 52753.08, 45442.63, 1],
        ]
        self.assertEqual(module.completed_closes(candles, start, end),
                         {"2026-12-04": "45442.63"})

    def test_missing_completed_day_fails(self):
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            module.completed_closes([], datetime(2026, 12, 4, tzinfo=timezone.utc),
                                    datetime(2026, 12, 5, tzinfo=timezone.utc))


if __name__ == "__main__":
    unittest.main()
