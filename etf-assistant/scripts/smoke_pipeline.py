"""端到端冒烟：抓 4 只 ETF -> 特征 -> 规则 -> 订单。不依赖 yaml / DeepSeek。"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import fetch, push, signals

SYMBOLS = {
    "510300": {"name": "沪深300ETF", "kind": "broad"},
    "510500": {"name": "中证500ETF", "kind": "broad"},
    "159915": {"name": "创业板ETF", "kind": "broad"},
    "518880": {"name": "黄金ETF", "kind": "gold"},
}
P = {"ma_fast": 20, "ma_slow": 60, "mom_n": 20, "vol_n": 20, "vol_confirm": 1.2,
     "vol_fade": 0.8, "pos_low": 0.25, "pos_high": 0.8, "switch_edge": 0.03}
CAPITAL, MAX_WEIGHT, LOT = 2000, 0.5, 100


def main() -> int:
    cands = []
    for sym, meta in SYMBOLS.items():
        rows = fetch.fetch_sina(sym)
        df = pd.DataFrame(rows).set_index("trade_date").sort_index()
        cands.append({"symbol": sym, **meta, "df": df})
    results, choice = signals.evaluate(cands, None, None, P)
    print(f"latest={cands[0]['df'].index[-1]}  R2 choice={choice}")
    for c, f, s in results:
        print(f"  {c['symbol']} {c['name']}: {s.direction} [{s.rule}] {s.reason}")
    best = signals.best_order(results)
    if not best:
        print("今日无 buy 信号")
        return 0
    c, f, sig = best
    plan = signals.lot_plan(CAPITAL * MAX_WEIGHT, f.close, LOT)
    weight = plan["amount"] / CAPITAL * 100
    cost = signals.trade_cost(plan["amount"], 0.00025, 5)  # 仅演示：不免五
    print(push.render(sig, plan, weight, cost, "（冒烟未调用 LLM）", 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
