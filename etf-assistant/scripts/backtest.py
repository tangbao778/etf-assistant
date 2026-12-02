"""带成本回测：4 只 ETF × 700 个交易日。

口径：
- 信号在 T 收盘算出，T+1 开盘成交；持仓按收盘价盯市。
- 成本档 = 往返总成本（0.1% / 0.3% / 0.55%），单边收一半。
- 只做多、同一时间最多 1 只；R2 用黄金 vs 宽基 3% 滞后带；"取最强"按 mom20。
- 熊市定义：4 只等权指数 < 其 200 日均线；统计熊市日空仓占比。
"""
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import fetch, signals

SYMBOLS = {
    "510300": {"name": "沪深300ETF", "kind": "broad"},
    "510500": {"name": "中证500ETF", "kind": "broad"},
    "159915": {"name": "创业板ETF", "kind": "broad"},
    "518880": {"name": "黄金ETF", "kind": "gold"},
}
P = {"ma_fast": 20, "ma_slow": 60, "mom_n": 20, "vol_n": 20, "vol_confirm": 1.2,
     "vol_fade": 0.8, "pos_low": 0.25, "pos_high": 0.8, "switch_edge": 0.03}
WINDOW = 700
TIERS = (0.001, 0.003, 0.0055)
EXTRA = (0.01, 0.015, 0.02, 0.03)


def load_data() -> dict:
    data = {}
    for sym, meta in SYMBOLS.items():
        rows = fetch.fetch_sina(sym, datalen=900)
        df = pd.DataFrame(rows).set_index("trade_date").sort_index()
        data[sym] = {**meta, "df": df}
    return data


def features(df: pd.DataFrame) -> pd.DataFrame:
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    amount = df["amount"].astype(float)
    lo = low.rolling(P["ma_fast"]).min()
    hi = high.rolling(P["ma_fast"]).max()
    return pd.DataFrame({
        "close": close,
        "ma20": close.rolling(P["ma_fast"]).mean(),
        "ma60": close.rolling(P["ma_slow"]).mean(),
        "mom20": close / close.shift(P["mom_n"]) - 1,
        "vol_ratio": amount / amount.rolling(P["vol_n"]).mean(),
        "pos": (close - lo) / (hi - lo),
    })


def run(data: dict, cost_rt: float, window: int = WINDOW) -> dict:
    feats = {s: features(d["df"]) for s, d in data.items()}
    idx = data["510300"]["df"].index
    n = len(idx)
    start = n - window
    oneway = cost_rt / 2

    cash, shares, sym, entry_px, entry_t = 1.0, 0.0, None, None, None
    pending = None          # ("buy", sym) / ("sell", None)
    equity, trades = [], []
    r2_prev, switches, choice_hist = None, 0, []
    buy_signal_days = 0
    holding_days = 0

    for t in range(start, n):
        # 1) 执行上一日收盘产生的订单（T+1 开盘）
        if pending and t + 0 < n:
            if pending[0] == "sell" and sym:
                px = float(data[sym]["df"]["open"].iloc[t]) * (1 - oneway)
                cash = shares * px
                pnl = px / entry_px - 1
                trades.append({"symbol": sym, "entry_t": entry_t, "exit_t": t,
                               "entry": entry_px, "exit": px, "pnl": pnl,
                               "days": t - entry_t})
                shares, sym, entry_px, entry_t = 0.0, None, None, None
            elif pending[0] == "buy" and pending[1]:
                s = pending[1]
                px = float(data[s]["df"]["open"].iloc[t]) * (1 + oneway)
                shares = cash / px
                cash = 0.0
                sym, entry_px, entry_t = s, px, t
            pending = None

        # 2) 盯市
        close_t = {s: float(feats[s]["close"].iloc[t]) for s in SYMBOLS}
        eq = cash + (shares * close_t[sym] if sym else 0.0)
        equity.append(eq)
        if sym:
            holding_days += 1

        # 3) 收盘出信号
        gold = [float(feats[s]["mom20"].iloc[t]) for s in SYMBOLS if SYMBOLS[s]["kind"] == "gold"]
        broad = [float(feats[s]["mom20"].iloc[t]) for s in SYMBOLS if SYMBOLS[s]["kind"] == "broad"]
        choice = signals.r2_choice(sum(gold) / len(gold), sum(broad) / len(broad),
                                   r2_prev, P["switch_edge"])
        if r2_prev is not None and choice != r2_prev:
            switches += 1
        r2_prev = choice
        choice_hist.append(choice)

        if t >= n - 1:
            break
        if sym:
            f = feats[sym]
            r1 = close_t[sym] > f["ma20"].iloc[t] > f["ma60"].iloc[t]
            exit_now = (not r1) or (f["pos"].iloc[t] >= P["pos_high"] and f["mom20"].iloc[t] < 0)
            if exit_now:
                pending = ("sell", None)
        else:
            cands = []
            for s in SYMBOLS:
                f = feats[s]
                close = close_t[s]
                r1 = close > f["ma20"].iloc[t] > f["ma60"].iloc[t]
                r3 = f["vol_ratio"].iloc[t] >= P["vol_confirm"] and close > f["close"].iloc[t - 1]
                r4 = f["pos"].iloc[t] <= P["pos_low"] and close > f["ma20"].iloc[t]
                if r1 and (r3 or r4) and SYMBOLS[s]["kind"] == choice:
                    cands.append((s, float(f["mom20"].iloc[t])))
            if cands:
                buy_signal_days += 1
                pending = ("buy", max(cands, key=lambda x: x[1])[0])

    eq = pd.Series(equity, index=idx[start:])
    ret = float(eq.iloc[-1] / eq.iloc[0] - 1)
    years = len(eq) / 242
    cagr = (1 + ret) ** (1 / years) - 1 if years > 0 else 0
    mdd = float((eq / eq.cummax() - 1).min())

    # 熊市：4 只等权指数 < MA200
    ew = sum(data[s]["df"]["close"].astype(float) / data[s]["df"]["close"].iloc[start]
             for s in SYMBOLS) / len(SYMBOLS)
    ew = ew.iloc[start:]
    ma200 = ew.rolling(200).mean()
    bear = ew < ma200
    bear_days = int(bear.sum())
    # 逐日是否持仓
    held = pd.Series(0, index=idx[start:])
    pos = 0
    j = 0
    for tr in trades:
        held.iloc[tr["entry_t"] - start: tr["exit_t"] - start + 1] = 1
    cash_ratio_bear = 1 - float(held[bear].mean()) if bear_days else None

    wins = [tr["pnl"] for tr in trades if tr["pnl"] > 0]
    losses = [tr["pnl"] for tr in trades if tr["pnl"] <= 0]
    return {
        "cost_rt": cost_rt,
        "final": round(float(eq.iloc[-1]), 4),
        "ret": round(ret, 4),
        "cagr": round(float(cagr), 4),
        "mdd": round(mdd, 4),
        "trades": len(trades),
        "win_rate": round(len(wins) / len(trades), 3) if trades else None,
        "avg_days": round(sum(tr["days"] for tr in trades) / len(trades), 1) if trades else None,
        "avg_pnl": round(sum(tr["pnl"] for tr in trades) / len(trades), 4) if trades else None,
        "avg_win": round(sum(wins) / len(wins), 4) if wins else None,
        "avg_loss": round(sum(losses) / len(losses), 4) if losses else None,
        "by_symbol": dict(Counter(tr["symbol"] for tr in trades)),
        "buy_signal_days": buy_signal_days,
        "switches": switches,
        "gold_days": int(sum(1 for c in choice_hist if c == "gold")),
        "bear_days": bear_days,
        "cash_ratio_bear": round(cash_ratio_bear, 3) if cash_ratio_bear is not None else None,
        "exposure": round(holding_days / len(eq), 3),
        "equity": [round(float(x), 4) for x in eq.tolist()],
    }


def main() -> int:
    data = load_data()
    idx = data["510300"]["df"].index
    start = len(idx) - WINDOW
    ew = sum(data[s]["df"]["close"].astype(float) / data[s]["df"]["close"].iloc[start]
             for s in SYMBOLS) / len(SYMBOLS)
    ew = ew.iloc[start:]
    print(f"窗口: {idx[start]} ~ {idx[-1]}，{WINDOW} 个交易日")
    print(f"等权买入持有: {ew.iloc[-1]:.4f}（{ew.iloc[-1] - 1:+.2%}）")
    for s in SYMBOLS:
        c = data[s]["df"]["close"].astype(float)
        print(f"  单只B&H {s} {SYMBOLS[s]['name']}: {c.iloc[-1] / c.iloc[start]:.4f}"
              f"（{c.iloc[-1] / c.iloc[start] - 1:+.2%}）")
    results = [run(data, c) for c in (0.0,) + TIERS + EXTRA]
    rows = []
    for r in results:
        rows.append({k: r[k] for k in ("cost_rt", "final", "ret", "cagr", "mdd", "trades",
                                       "win_rate", "avg_days", "avg_pnl", "buy_signal_days",
                                       "switches", "gold_days", "bear_days",
                                       "cash_ratio_bear", "exposure")})
    print(pd.DataFrame(rows).to_string(index=False))

    def breakeven(target: float):
        for a, b in zip(results, results[1:]):
            if (a["final"] - target) * (b["final"] - target) <= 0 and a["final"] != b["final"]:
                w = (target - a["final"]) / (b["final"] - a["final"])
                return a["cost_rt"] + w * (b["cost_rt"] - a["cost_rt"])
        return None

    be_zero = breakeven(1.0)
    be_bh = breakeven(float(ew.iloc[-1]))
    print("盈亏平衡（final=1）:", f"{be_zero:.4%}" if be_zero is not None else "超出扫描区间")
    print("与等权B&H打平的成本:", f"{be_bh:.4%}" if be_bh is not None else "超出扫描区间")
    Path("backtest_equity.json").write_text(
        json.dumps({"window": [idx[start], idx[-1]],
                    "benchmark_final": round(float(ew.iloc[-1]), 4),
                    "tiers": {str(r["cost_rt"]): r["equity"] for r in results}}, ensure_ascii=False))
    print("净值曲线已写: backtest_equity.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
