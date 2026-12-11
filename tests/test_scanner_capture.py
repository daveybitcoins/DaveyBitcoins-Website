"""Inputs must survive failed publication without recreating a historical scan."""

import json
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from scripts import scanner_capture as capture, fetch_ema, process_ema, scanner_bars


def instant(value):
    return datetime.fromisoformat(value)


DAY = "2026-12-09"
AFTER_CLOSE = instant("2026-12-09T22:00:00+00:00")
BEFORE_MIDNIGHT = instant("2026-12-10T04:59:59+00:00")
AFTER_MIDNIGHT = instant("2026-12-10T05:00:00+00:00")


def stock_rows(session=DAY):
    opening = scanner_bars.utc_open(session)
    for i in range(300):
        yield {
            "Symbol": f"E{i:03d}", "Description": f"Stock {i}",
            "Price": 110 if i < 189 else 90, "Market capitalization": 90000000000 - i,
            "Exponential Moving Average (8) 1 week": 100,
            "Exponential Moving Average (13) 1 week": 100,
            "Exponential Moving Average (21) 1 week": 100,
            "SMA 5": 100, "SMA 20": 100, "SMA 50": 100,
            "SMA 200": "", scanner_bars.BAR_TIME: opening, scanner_bars.BAR_OFFSET: 0,
        }


class ScannerCapture(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.repo = self.temp / "repo"
        self.csv_dir = self.repo / "csv"
        self.output = self.repo / "data/scanner.json"
        self.artifact = self.temp / "artifact"
        for name, value in (
            ("CSV_DIR", self.csv_dir), ("PROJECT_DIR", self.repo),
            ("OUTPUT_FILE", self.output),
        ):
            stack.enter_context(patch.object(process_ema, name, str(value)))
        stack.enter_context(patch.object(process_ema, "build_btc_context", return_value=None))
        self.fetch = stack.enter_context(patch.object(fetch_ema, "fetch_data"))
        self.session = DAY
        def remember(frame, session):
            self.session = session
            return frame
        stack.enter_context(patch.object(scanner_bars, "snapshots", side_effect=remember))
        self.rows = stack.enter_context(patch.object(fetch_ema, "build_csv_rows",
                                                    side_effect=lambda *_: list(stock_rows(self.session))))

    def record(self, instant_=BEFORE_MIDNIGHT):
        return capture.capture(self.artifact, clock=lambda: instant_)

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
        data = json.loads(self.output.read_text())
        self.assertEqual(data["meta"]["date"], DAY)
        self.assertEqual(data["meta"]["source_sha256"], capture.digest(source))
        self.assertEqual(data["meta"]["captured_at"], BEFORE_MIDNIGHT.isoformat())
        self.assertEqual(len(data["full_scanner"]), 300)
        self.assertNotIn("breadth_context", data)
        self.assertIsNone(self.record(AFTER_CLOSE))  # Never replace an accepted close on retry.
        self.fetch.assert_called_once()

    def test_thin_capture_never_gets_manifest_and_cannot_overwrite(self):
        self.rows.side_effect = lambda *_: list(stock_rows())[:299]
        with self.assertRaisesRegex(ValueError, "300 distinct"):
            self.record()
        self.assertFalse((self.artifact / capture.MANIFEST).exists())
        self.assertFalse(self.output.exists())

    def test_duplicate_symbols_are_rejected_even_if_300_rows(self):
        rows = list(stock_rows())
        rows[1]["Symbol"] = rows[0]["Symbol"]
        self.rows.side_effect = lambda *_: rows
        with self.assertRaisesRegex(ValueError, "300 distinct"):
            self.record()

    def test_fresh_capture_can_cross_midnight_and_keep_the_completed_date(self):
        times = iter((BEFORE_MIDNIGHT, AFTER_MIDNIGHT))
        self.assertEqual(capture.capture(self.artifact, clock=lambda: next(times)), DAY)
        manifest, _ = capture.verify_package(self.artifact / capture.MANIFEST, AFTER_MIDNIGHT)
        self.assertEqual(manifest["captured_at"], AFTER_MIDNIGHT.isoformat())
        self.assertEqual(manifest["regular_bar_open"], scanner_bars.utc_open(DAY))

    def test_exchange_advancing_during_request_rejects_capture(self):
        times = iter((AFTER_MIDNIGHT, instant("2026-12-10T22:00:00+00:00")))
        with self.assertRaisesRegex(ValueError, "changed during capture"):
            capture.capture(self.artifact, clock=lambda: next(times))

    def test_single_mixed_or_missing_daily_timestamp_rejects_entire_scan(self):
        for timestamp in ("", scanner_bars.utc_open("2026-12-10")):
            rows = list(stock_rows())
            rows[1][scanner_bars.BAR_TIME] = timestamp
            self.rows.side_effect = lambda *_: rows
            with self.assertRaisesRegex(ValueError, "lack a dated regular bar"):
                self.record()
            self.assertFalse((self.artifact / capture.MANIFEST).exists())
            self.assertFalse(self.output.exists())

    def test_modified_content_and_metadata_are_rejected(self):
        self.record()
        manifest_path = self.artifact / capture.MANIFEST
        payload = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps({**payload, "total_stocks": 200}))
        with self.assertRaisesRegex(ValueError, "coverage does not match"):
            capture.publish(self.artifact, AFTER_MIDNIGHT)
        manifest_path.write_text(json.dumps(payload))
        with (self.artifact / capture.stock_name(DAY)).open("ab") as file:
            file.write(b"\n")
        with self.assertRaisesRegex(ValueError, "checksum"):
            capture.publish(self.artifact, AFTER_MIDNIGHT)
        self.assertFalse(self.output.exists())

    def test_older_artifact_cannot_replace_a_newer_scanner(self):
        self.record()
        later = self.temp / "later"
        later_time = instant("2026-12-10T22:00:00+00:00")
        capture.capture(later, clock=lambda: later_time)
        capture.publish(later, later_time)
        existing = self.output.read_bytes()
        capture.publish(self.artifact, later_time)
        self.assertEqual(self.output.read_bytes(), existing)
        self.assertFalse((self.csv_dir / capture.stock_name(DAY)).exists())
        self.assertTrue(capture.published("2026-12-10"))


if __name__ == "__main__":
    unittest.main()
