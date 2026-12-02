import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.critic import build_input, validate
from src.signals import Features, Signal

P = {"ma_fast": 20, "ma_slow": 60, "vol_confirm": 1.2, "pos_low": 0.25}
F = Features("510300", "2026-12-02", 4.15, 4.10, 4.00, 3.90, 0.068, 2.5, 0.7)
S = Signal("510300", "2026-12-02", "buy", "R1+R3", "x", "y")
PLAN = {"lots": 2, "qty": 200, "amount": 830.0}
INP = build_input(F, S, PLAN, 41.5, 10.0, P)


class CriticTest(unittest.TestCase):
    def test_matching_numbers_ok(self):
        ok, bad = validate("结论：mom20=6.8%，量比 2.50；计划 2 手，金额 830 元", INP)
        self.assertTrue(ok, bad)

    def test_rounded_percent_rejected(self):
        ok, bad = validate("风险：近 7% 涨幅", INP)
        self.assertFalse(ok)
        self.assertIn("7%", bad)

    def test_suggestion_exempt(self):
        ok, bad = validate("建议：等回踩。[建议] 再跌 2% 再看", INP)
        self.assertTrue(ok, bad)

    def test_date_ignored(self):
        ok, bad = validate("结论：2026-12-02 收盘价 4.15", INP)
        self.assertTrue(ok, bad)


if __name__ == "__main__":
    unittest.main()
