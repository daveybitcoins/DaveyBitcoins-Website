"""Inputs must survive failed publication without recreating a historical scan."""

import csv
import json
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from scripts import breadth_capture as capture, fetch_ema, process_ema


def instant(value):
    return datetime.fromisoformat(value)


DAY = "2026-12-09"
AFTER_CLOSE = instant("2026-12-09T22:00:00+00:00")
BEFORE_MIDNIGHT = instant("2026-12-10T04:59:59+00:00")
AFTER_MIDNIGHT = instant("2026-12-10T05:00:00+00:00")


def stock_rows(valid=298):
    for i in range(300):
        yield {
            "Symbol": f"E{i:03d}", "Description": f"Stock {i}",
            "Price": 110 if i < 189 else 90, "Market capitalization": 90000000000 - i,
            "Exponential Moving Average (8) 1 week": 100,
            "Exponential Moving Average (13) 1 week": 100,
            "Exponential Moving Average (21) 1 week": 100,
            "SMA 5": 100, "SMA 20": 100, "SMA 50": 100,
            "SMA 200": 100 if i < valid else "",
        }


class BreadthCapture(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.repo = self.temp / "repo"
        self.csv_dir = self.repo / "csv"
        self.archive = self.repo / "data/breadth.csv"
        self.output = self.repo / "data/scanner.json"
        self.artifact = self.temp / "artifact"
        for name, value in (
            ("CSV_DIR", self.csv_dir), ("PROJECT_DIR", self.repo),
            ("BREADTH_HISTORY", self.archive), ("OUTPUT_FILE", self.output),
        ):
            stack.enter_context(patch.object(process_ema, name, str(value)))
        stack.enter_context(patch.object(process_ema, "build_btc_context", return_value=None))
        self.fetch = stack.enter_context(patch.object(fetch_ema, "fetch_data"))
        self.rows = stack.enter_context(patch.object(fetch_ema, "build_csv_rows",
                                                    side_effect=lambda _: list(stock_rows())))

    def record(self, instant_=BEFORE_MIDNIGHT):
        return capture.capture(self.artifact, clock=lambda: instant_)

    def archive_rows(self):
        with self.archive.open(newline="") as handle:
            return list(csv.DictReader(handle))

    def test_artifact_recovers_after_midnight_without_a_second_live_fetch(self):
        self.assertEqual(self.record(), DAY)
        source = self.artifact / capture.stock_name(DAY)
        saved = source.read_bytes()
        # A publish that fails before commit must not damage the durable source.
        with patch.object(process_ema, "main", side_effect=RuntimeError("publish failed")):
            with self.assertRaisesRegex(RuntimeError, "publish failed"):
                capture.publish(self.artifact, AFTER_MIDNIGHT)
        self.assertEqual(source.read_bytes(), saved)
        self.assertFalse(capture.published(DAY))
        capture.publish(self.artifact, AFTER_MIDNIGHT)
        self.assertEqual((self.csv_dir / source.name).read_bytes(), saved)
        self.assertTrue(capture.published(DAY))
        self.assertEqual(self.archive_rows()[0]["above_200d"], "63.4")
        data = json.loads(self.output.read_text())
        self.assertEqual(data["meta"]["date"], DAY)
        self.assertEqual(data["breadth_context"]["valid_counts"]["above_200d"], 298)
        manifest = json.loads(self.archive.with_suffix(".provenance.json").read_text())
        self.assertEqual(manifest["sources"][0]["sha256"], capture.digest(source))
        self.assertEqual(manifest["sources"][0]["captured_at"], BEFORE_MIDNIGHT.isoformat())
        self.assertIsNone(self.record(AFTER_CLOSE))  # Never replace an accepted close on retry.
        self.fetch.assert_called_once()

    def test_thin_capture_never_gets_manifest_and_cannot_overwrite(self):
        self.rows.side_effect = lambda _: list(stock_rows(1))
        with self.assertRaisesRegex(ValueError, "Inadequate breadth coverage"):
            self.record()
        self.assertFalse((self.artifact / capture.MANIFEST).exists())
        self.assertFalse(self.archive.exists())

    def test_duplicate_symbols_are_rejected_even_if_300_rows(self):
        rows = list(stock_rows())
        rows[1]["Symbol"] = rows[0]["Symbol"]
        self.rows.side_effect = lambda _: rows
        with self.assertRaisesRegex(ValueError, "300 distinct"):
            self.record()

    def test_holiday_next_day_and_fetch_crossing_midnight_are_not_backdated(self):
        self.assertIsNone(self.record(AFTER_MIDNIGHT))
        self.assertIsNone(self.record(instant("2026-12-25T21:30:00+00:00")))
        self.fetch.assert_not_called()
        times = iter((BEFORE_MIDNIGHT, AFTER_MIDNIGHT))
        with self.assertRaisesRegex(ValueError, "outside"):
            capture.capture(self.artifact, clock=lambda: next(times))
        self.assertFalse((self.artifact / capture.MANIFEST).exists())

    def test_modified_content_and_metadata_are_rejected(self):
        self.record()
        manifest_path = self.artifact / capture.MANIFEST
        payload = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps({**payload, "valid_counts": {}}))
        with self.assertRaisesRegex(ValueError, "coverage does not match"):
            capture.publish(self.artifact, AFTER_MIDNIGHT)
        manifest_path.write_text(json.dumps(payload))
        with (self.artifact / capture.stock_name(DAY)).open("ab") as file:
            file.write(b"\n")
        with self.assertRaisesRegex(ValueError, "checksum"):
            capture.publish(self.artifact, AFTER_MIDNIGHT)
        self.assertFalse(self.archive.exists())

    def test_late_recovery_inserts_only_real_gap_and_keeps_newer_scanner(self):
        self.record()
        later = self.temp / "later"
        later_time = instant("2026-12-10T22:00:00+00:00")
        capture.capture(later, clock=lambda: later_time)
        capture.publish(later, later_time)
        existing = self.output.read_bytes()
        capture.publish(self.artifact, later_time)
        self.assertEqual(self.output.read_bytes(), existing)
        self.assertEqual([row["date"] for row in self.archive_rows()], [DAY, "2026-12-10"])
        self.assertTrue(capture.published(DAY))


if __name__ == "__main__":
    unittest.main()
