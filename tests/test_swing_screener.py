import unittest

import pandas as pd

from swing_screener import inspect


class SwingScreenerTest(unittest.TestCase):
    def setUp(self):
        dates = pd.bdate_range("2025-01-01", periods=230)
        self.candles = pd.DataFrame({
            "date": dates, "open": 100.0, "high": [102.0] * 229 + [111.0],
            "low": 99.0, "close": [100.0] * 229 + [110.0],
            "volume": [1000.0] * 229 + [1500.0],
        })
        self.benchmark = self.candles.assign(close=100.0)

    def test_breakout_uses_previous_20_sessions_excluding_signal_bar(self):
        result = inspect(self.candles, self.benchmark)
        self.assertEqual(result["volume_ratio"], 1.5)
        self.assertIn("breakout", result["matches"])
        self.candles.loc[229, "volume"] = 1499
        self.assertNotIn("breakout", inspect(self.candles, self.benchmark)["matches"])

    def test_unmatched_latest_session_has_no_result(self):
        self.assertIsNone(inspect(self.candles.iloc[:-1], self.benchmark))

    def test_missing_comparison_session_has_no_result(self):
        self.assertIsNone(inspect(self.candles.drop(225), self.benchmark))

    def test_unchanged_stock_can_return_an_empty_match_set(self):
        candles = self.candles.assign(close=100.0, high=110.0, low=90.0, volume=1000.0)
        self.assertFalse(inspect(candles, self.benchmark)["matches"])


if __name__ == "__main__":
    unittest.main()
