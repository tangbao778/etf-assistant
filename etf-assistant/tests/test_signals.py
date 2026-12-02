import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.signals import (DIRECTIONS, compute_feature_frame, compute_features,
                         decide, lot_plan, r2_choice, trade_cost)

P = {"ma_fast": 20, "ma_slow": 60, "mom_n": 20, "vol_n": 20, "vol_confirm": 1.2,
     "vol_fade": 0.8, "pos_low": 0.25, "pos_high": 0.8, "switch_edge": 0.03}


def make_df(closes, last_vol=1.0):
    n = len(closes)
    idx = pd.date_range("2026-01-01", periods=n, freq="D").strftime("%Y-%m-%d")
    close = pd.Series(closes, index=idx, dtype=float)
    vol = pd.Series([1.0] * n, index=idx)
    vol.iloc[-1] = last_vol
    return pd.DataFrame({"open": close, "high": close * 1.005, "low": close * 0.995,
                         "close": close, "volume": vol, "amount": vol * close})


class SignalTest(unittest.TestCase):
    def uptrend(self):
        return [3.5 + 0.02 * i for i in range(90)]

    def test_buy_with_volume(self):
        f = compute_features(make_df(self.uptrend(), last_vol=3.0), "510300", P)
        s = decide(f, holding=False, p=P)
        self.assertEqual(s.direction, "buy")
        self.assertEqual(s.rule, "R1+R3")

    def test_observe_without_volume(self):
        f = compute_features(make_df(self.uptrend(), last_vol=1.0), "510300", P)
        self.assertEqual(decide(f, holding=False, p=P).direction, "observe")

    def test_hold_and_exit(self):
        ups = self.uptrend()
        df = make_df(ups)
        frame = compute_feature_frame(df, P)
        f = compute_features(df, "510300", P)
        self.assertEqual(decide(f, holding=True, p=P, frame=frame, t=len(frame) - 1).direction, "hold")
        fallen = ups[:-5] + [ups[-6] * (0.95 ** k) for k in range(1, 6)]
        df2 = make_df(fallen)
        frame2 = compute_feature_frame(df2, P)
        f2 = compute_features(df2, "510300", P)
        self.assertEqual(decide(f2, holding=True, p=P, frame=frame2, t=len(frame2) - 1).direction, "exit")

    def test_b_exit_holds_where_r1_would_exit(self):
        """收盘跌破 MA20 但仍在 MA60 上方、且未死叉：R1 会 exit，B 版必须 hold。"""
        ups = self.uptrend()
        df = make_df(ups[:-2] + [ups[-3] * 0.96, ups[-2] * 0.96])
        frame = compute_feature_frame(df, P)
        f = compute_features(df, "510300", P)
        self.assertLess(f.close, f.ma20)          # R1 已破
        self.assertGreater(f.close, f.ma60)       # B 版未触发
        s = decide(f, holding=True, p=P, frame=frame, t=len(frame) - 1)
        self.assertEqual(s.direction, "hold")
        self.assertEqual(s.rule, "R1")

    def test_lot_plan_2000_capital(self):
        plan = lot_plan(1000, 4.15, 100)
        self.assertEqual(plan["lots"], 2)
        self.assertEqual(plan["qty"], 200)
        self.assertAlmostEqual(plan["amount"], 830.0)
        self.assertAlmostEqual(830 / 2000 * 100, 41.5)

    def test_cost_min_commission(self):
        self.assertAlmostEqual(trade_cost(830, 0.00025, 5), 10.0)      # 5 元最低 ×2
        self.assertAlmostEqual(trade_cost(830, 0.00025, None), 0.415, delta=0.01)  # 免五
        self.assertIsNone(trade_cost(830, None, 5))                     # 费率未知

    def test_r2_hysteresis(self):
        self.assertEqual(r2_choice(0.10, 0.08, None, 0.03), "broad")    # 差 2% 不切
        self.assertEqual(r2_choice(0.12, 0.08, None, 0.03), "gold")     # 差 4% 切
        self.assertEqual(r2_choice(0.10, 0.09, "gold", 0.03), "gold")   # 带内保持
        self.assertIn("buy", DIRECTIONS)
        self.assertIn("exit", DIRECTIONS)


if __name__ == "__main__":
    unittest.main()
