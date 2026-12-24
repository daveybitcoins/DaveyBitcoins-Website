"""Keep independent feed publication and validation boundaries in CI."""
import re
import unittest
from pathlib import Path


class PriceWorkflowTests(unittest.TestCase):
    def test_each_feed_updates_validates_and_commits_only_its_own_files(self):
        content = (
            Path(__file__).resolve().parents[1] / ".github/workflows/update-csv.yml"
        ).read_text()
        self.assertTrue(content.startswith("name: Update price data\n"))
        self.assertIn("cancel-in-progress: false", content)
        self.assertNotIn("FINNHUB", content)
        self.assertNotIn("--prices", content)
        # Each job starts from the published branch; GitHub evaluates always()
        # even when a predecessor fails. Serial publication prevents races
        # between these four independent feeds without hiding failed jobs.
        blocks = dict(re.findall(r"^  (btc|spy|qqq|vix):\n(.*?)(?=^  \w+:\n|\Z)",
                                content, re.MULTILINE | re.DOTALL))
        self.assertEqual(set(blocks), {"btc", "spy", "qqq", "vix"})
        specs = [
            ("btc", None, "scripts/update_btc_closes.py", "data.csv"),
            ("spy", "btc", "scripts/rebuild_spy_history.py",
             "data_spy.csv data/spy_history_metadata.json"),
            ("qqq", "spy", "scripts/update_equity_closes.py --qqq", "data_qqq.csv"),
            ("vix", "qqq", "scripts/update_equity_closes.py --vix", "data_vix.csv"),
        ]
        for key, previous, script, files in specs:
            with self.subTest(feed=key):
                block = blocks[key]
                self.assertIn("ref: main", block)
                self.assertIn("github.ref == 'refs/heads/main'", block)
                if previous:
                    self.assertIn(f"needs: {previous}", block)
                    self.assertIn("if: ${{ always() && !cancelled() && github.ref == 'refs/heads/main' }}", block)
                self.assertIn("for attempt in 1 2 3", block)
                self.assertIn("403 Client Error", block)
                self.assertIn(f"if python {script}", block)
                self.assertIn(f"scripts/validate_data.py --price-feed {key}", block)
                self.assertIn(f"git add -- {files}\n", block)
                self.assertEqual(block.count("git add -- "), 1)
                self.assertEqual(block.count("git push origin HEAD:main"), 1)
                self.assertLess(block.index("for attempt in 1 2 3"),
                                block.index("scripts/validate_data.py --price-feed"))
                self.assertLess(block.index("scripts/validate_data.py --price-feed"),
                                block.index("git add -- "))
                # Failed refresh/validation steps must not publish partial data.
                self.assertNotIn("continue-on-error", block)
                self.assertEqual(block.count("if: ${{ always() && !cancelled() && github.ref == 'refs/heads/main' }}"),
                                 int(bool(previous)))


if __name__ == "__main__":
    unittest.main()
