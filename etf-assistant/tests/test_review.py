import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.review import cross_table, settle

P = {"ma_fast": 20, "ma_slow": 60}


def make_df(closes, opens):
    n = len(closes)
    idx = pd.date_range("2026-01-01", periods=n, freq="D").strftime("%Y-%m-%d")
    return pd.DataFrame({
        "open": opens,
        "high": [max(o, c) * 1.01 for o, c in zip(opens, closes)],
        "low": [min(o, c) * 0.99 for o, c in zip(opens, closes)],
        "close": closes,
    }, index=idx)


class ReviewTest(unittest.TestCase):
    def test_gap_split(self):
        closes = [100.0] * 66 + [115.0, 120.0, 121.0]
        opens = [100.0] * 66 + [110.0, 115.0, 120.0]
        df = make_df(closes, opens)
        r = settle(df, str(df.index[65]), 3, P)
        self.assertEqual(r["outcome"], "correct")
        self.assertEqual(r["pnl_sign"], "+")
        self.assertAlmostEqual(r["overnight_gap"], 0.10, places=4)     # 不可捕获
        self.assertAlmostEqual(r["captured_ret"], 121 / 110 - 1, places=4)  # 可捕获

    def test_invalidated(self):
        closes = [100.0] * 66 + [90.0, 85.0, 80.0]
        opens = [100.0] * 66 + [85.0, 90.0, 85.0]
        df = make_df(closes, opens)
        r = settle(df, str(df.index[65]), 3, P)
        self.assertEqual(r["outcome"], "invalidated")
        self.assertEqual(r["pnl_sign"], "-")

    def test_cross_table(self):
        rows = [{"outcome": "correct", "pnl_sign": "+"},
                {"outcome": "correct", "pnl_sign": "-"},
                {"outcome": "invalidated", "pnl_sign": "-"}]
        t = cross_table(rows)
        self.assertEqual(t[("correct", "+")], 1)
        self.assertEqual(t[("correct", "-")], 1)
        self.assertEqual(t[("invalidated", "-")], 1)


if __name__ == "__main__":
    unittest.main()
