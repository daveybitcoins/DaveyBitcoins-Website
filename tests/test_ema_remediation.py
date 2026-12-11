#!/usr/bin/env python3
"""Behavior checks for scanner calculations and exchange sessions."""
import unittest
from scripts import process_ema as model


class ScannerCorrections(unittest.TestCase):
    def test_nyse_holidays_and_weekends_are_not_observations(self):
        self.assertEqual(model._exchange_sessions('2026-09-04', '2026-09-08'), ['2026-09-04', '2026-09-08'])
        self.assertEqual(model._exchange_sessions('2026-04-02', '2026-04-06'), ['2026-04-02', '2026-04-06'])
        self.assertEqual(model._exchange_sessions('2026-09-07', '2026-09-07'), [])

    def test_screen_preserves_source_growth_without_reverse_rounded_peg(self):
        stock = dict(symbol='TEST', peg=.01, fwd_pe=8.5, mkt_cap_b=60, analyst='Buy', price=10, eps_growth_yoy_ttm=899.6351)
        row = model.build_best_opportunities([stock])[0]
        self.assertEqual(row['eps_growth_yoy_ttm'], 899.6351)
        self.assertNotIn('implied_growth', row)

if __name__ == '__main__':
    unittest.main()
