"""Source reconciliation safeguards; no network needed."""
import unittest
from datetime import date
from unittest.mock import patch
from scripts import fetch_spy_valuation as valuation

class Page:
    def __init__(self, text): self.text = text
    def extract_text(self): return self.text

class Reader:
    def __init__(self, text): self.pages = [Page(text)]

class SpyValuationTests(unittest.TestCase):
    def test_annual_growth_wording_from_november_and_december_reports(self):
        for current, expected in (
            ('analysts are projecting earnings growth of 33.7%', 33.7),
            ('analysts are predicting (year-over-year) earnings growth of 34.4%', 34.4),
            ('S&P 500 companies are expected to report year-over-year growth in earnings\nof 34.4%', 34.4),
        ):
            text = ('The forward 12-month P/E ratio for the S&P 500 is 17.5.\n'
                    f'For CY 2026, {current}.\n'
                    'For CY 2027, analysts are projecting earnings growth of 16.5%.')
            with self.subTest(current=current), patch.object(valuation, 'PdfReader', return_value=Reader(text)):
                self.assertEqual(valuation.extract_factset_metrics(b'', 2026), (17.5, expected, 16.5))

    def test_quarter_and_unrelated_year_do_not_replace_missing_calendar_year(self):
        text = ('The forward 12-month P/E ratio for the S&P 500 is 17.5.\n'
                'For Q4 2026, analysts are projecting earnings growth of 29.5%.\n'
                'For CY 2025, analysts are projecting earnings growth of 26.0%.\n'
                'For CY 2027, analysts are projecting earnings growth of 16.5%.')
        with patch.object(valuation, 'PdfReader', return_value=Reader(text)):
            with self.assertRaisesRegex(RuntimeError, 'current- and next-year'):
                valuation.extract_factset_metrics(b'', 2026)

    def test_explicit_report_close_instead_of_guessed_weekday(self):
        sample = 'The bottom-up target price for the S&P 500 is 9240.59, which is 19.3% above the closing price of 7747.71.'
        with patch.object(valuation, 'PdfReader', return_value=Reader(sample)):
            self.assertEqual(valuation.extract_reference_close(b''), 7747.71)
    def test_missing_report_close_fails_closed(self):
        with patch.object(valuation, 'PdfReader', return_value=Reader('No reference close.')):
            with self.assertRaises(RuntimeError): valuation.extract_reference_close(b'')
    def test_approximate_eps_and_unknown_reference_date_are_explicit(self):
        record = valuation.build_record(date(2026,9,4),'report',19.5,31.5,15.0,None,7747.71)
        self.assertEqual(record['forward_12m_eps'],397.32)
        self.assertIsNone(record['reference_close_date'])
        self.assertIn('Approximate',record['forward_eps_basis'])
        self.assertIn('Illustrative',record['calendar_eps_basis'])
    def test_spy_eps_uses_same_session_not_tenth_of_spx(self):
        report, session = date(2026, 12, 11), date(2026, 12, 10)
        rows = [{"observation_date": "2026-12-10", "SP500": "7046.57"}]
        self.assertEqual(valuation.match_reference_session(rows, report, 7046.57), session)
        with self.assertRaisesRegex(RuntimeError, "unique"):
            valuation.match_reference_session(rows * 2, report, 7046.57)
        data = valuation.build_record(report, "report", 16.6, 34.4, 16.3, session, 7046.57)
        spy = [{"date": "2026-12-11", "price": "705.29"}, {"date": "2026-12-10", "price": "703.500000"}]
        with self.assertRaisesRegex(RuntimeError, "Missing"):
            valuation.normalize_to_spy(data, spy[:1], session)
        self.assertEqual(valuation.normalize_to_spy(data, spy, session)["forward_12m_eps_spy"], 42.379518)
        self.assertEqual(data["forward_12m_eps"], 424.49)

    def test_new_year_requires_reviewed_anchor(self):
        with self.assertRaises(RuntimeError):
            valuation.build_record(date(2027,1,8),'report',19.5,10,10,None,7747.71)

if __name__ == '__main__': unittest.main()
