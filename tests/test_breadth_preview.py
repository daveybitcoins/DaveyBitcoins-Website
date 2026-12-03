import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from scripts import refresh_breadth


class BreadthPreview(unittest.TestCase):
    def test_preview_keeps_completed_snapshot_and_history(self):
        saved = {'meta': {'date': '2026-12-01'}, 'breadth_context': {'above_200d': 50}, 'full_scanner': [{'symbol':'OLD'}]}
        stocks = [{'symbol': f'T{i}', 'mkt_cap_b': 400-i, 'price': 20 if i < 150 else 5,
                   'sma5': 10, 'sma20':10, 'sma50':10, 'sma200':10} for i in range(300)]
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)/'scanner.json'; output.write_text(json.dumps(saved))
            with patch.object(refresh_breadth.process_ema, 'OUTPUT_FILE', str(output)), \
                 patch.object(refresh_breadth.fetch_ema, 'fetch_data'), \
                 patch.object(refresh_breadth.fetch_ema, 'build_csv_rows', return_value=[]), \
                 patch.object(refresh_breadth.fetch_ema, 'write_csv'), \
                 patch.object(refresh_breadth.process_ema, 'parse_csv', return_value=stocks), \
                 patch.object(refresh_breadth.process_ema, '_append_breadth_history') as append:
                refresh_breadth.refresh(datetime(2026,12,3,15,tzinfo=timezone.utc))
                updated = json.loads(output.read_text())
                preview = updated.pop('breadth_preview')
                self.assertEqual(updated, saved)
                self.assertEqual(preview['above_200d'], 50)
                self.assertTrue(preview['provisional'])
                append.assert_not_called()
                stocks.pop()
                before = output.read_text()
                with self.assertRaises(ValueError):
                    refresh_breadth.refresh(datetime(2026,12,3,15,tzinfo=timezone.utc))
                self.assertEqual(output.read_text(), before)

    def test_current_completed_snapshot_is_never_overridden(self):
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/'scanner.json'; output.write_text(json.dumps({'meta':{'date':'2026-12-03'}}))
            with patch.object(refresh_breadth.process_ema,'OUTPUT_FILE',str(output)), patch.object(refresh_breadth.fetch_ema,'fetch_data') as fetch:
                refresh_breadth.refresh(datetime(2026,12,3,22,tzinfo=timezone.utc))
                fetch.assert_not_called()
