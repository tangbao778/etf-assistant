"""backtest_v2：控制变量实验。

版本：
  A 原版出场 close<MA20 或 MA20<MA60；每日重排
  B 出场 close<MA60 连续 3 日 或 MA20 下穿 MA60 死叉；每日重排
  C 同 B 出场；每月首个交易日重排
  D 4 只等权买入持有；E 黄金买入持有
成本：0.10% / 0.30% / 0.55% / 1.20%（往返，单边一半）
规则：T 收盘信号、T+1 开盘成交；出场后同标的冷却 10 个交易日；无最短持有约束。
"""
import json
import statistics
import sys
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
TIERS = (0.001, 0.003, 0.0055, 0.012)
START = "2018-01-02"
COOLDOWN = 10


def load_data() -> dict:
    data = {}
    for sym, meta in SYMBOLS.items():
        rows = fetch.fetch_sina(sym, datalen=3000)
        df = pd.DataFrame(rows).set_index("trade_date").sort_index()
        data[sym] = {**meta, "df": df}
    lens = {s: len(d["df"]) for s, d in data.items()}
    firsts = {s: d["df"].index[0] for s, d in data.items()}
    lasts = {s: d["df"].index[-1] for s, d in data.items()}
    print("数据:", lens, "| 最早:", firsts, "| 最新:", lasts)
    return data


def features(df: pd.DataFrame) -> pd.DataFrame:
    return signals.compute_feature_frame(df, P)


def exit_hit(f: pd.DataFrame, t: int, version: str) -> bool:
    return signals.exit_hit(f, t, version)


def run(data: dict, version: str, cost_rt: float) -> dict:
    feats = {s: features(d["df"]) for s, d in data.items()}
    idx = data["510300"]["df"].index
    n = len(idx)
    start = next(i for i, d in enumerate(idx) if d >= START)
    oneway = cost_rt / 2

    cash, shares, sym, entry_px, entry_t = 1.0, 0.0, None, None, None
    pending = None
    equity, trades = [], []
    r2_prev, switches = None, 0
    cooldown = {s: -10 ** 9 for s in SYMBOLS}
    holding_days = 0

    for t in range(start, n):
        if pending:
            if pending[0] == "sell" and sym:
                px = float(data[sym]["df"]["open"].iloc[t]) * (1 - oneway)
                cash = shares * px
                trades.append({"symbol": sym, "entry_t": entry_t, "exit_t": t,
                               "entry": entry_px, "exit": px,
                               "pnl": px / entry_px - 1, "days": t - entry_t})
                cooldown[sym] = t
                shares, sym, entry_px, entry_t = 0.0, None, None, None
            elif pending[0] == "buy" and pending[1]:
                s = pending[1]
                px = float(data[s]["df"]["open"].iloc[t]) * (1 + oneway)
                shares, cash = cash / px, 0.0
                sym, entry_px, entry_t = s, px, t
            pending = None

        close_t = {s: float(feats[s]["close"].iloc[t]) for s in SYMBOLS}
        equity.append(cash + (shares * close_t[sym] if sym else 0.0))
        if sym:
            holding_days += 1

        gold = [float(feats[s]["mom20"].iloc[t]) for s in SYMBOLS if SYMBOLS[s]["kind"] == "gold"]
        broad = [float(feats[s]["mom20"].iloc[t]) for s in SYMBOLS if SYMBOLS[s]["kind"] == "broad"]
        choice = signals.r2_choice(sum(gold) / len(gold), sum(broad) / len(broad),
                                   r2_prev, P["switch_edge"])
        if r2_prev is not None and choice != r2_prev:
            switches += 1
        r2_prev = choice

        if t >= n - 1:
            break
        if sym:
            if exit_hit(feats[sym], t, version):
                pending = ("sell", None)
        else:
            month_start = (t == start) or (idx[t][:7] != idx[t - 1][:7])
            if version != "C" or month_start:
                cands = []
                for s in SYMBOLS:
                    if t - cooldown[s] < COOLDOWN:
                        continue
                    f = feats[s]
                    close = close_t[s]
                    r1 = close > f["ma20"].iloc[t] > f["ma60"].iloc[t]
                    r3 = f["vol_ratio"].iloc[t] >= P["vol_confirm"] and close > f["close"].iloc[t - 1]
                    r4 = f["pos"].iloc[t] <= P["pos_low"] and close > f["ma20"].iloc[t]
                    if r1 and (r3 or r4) and SYMBOLS[s]["kind"] == choice:
                        cands.append((s, float(f["mom20"].iloc[t])))
                if cands:
                    pending = ("buy", max(cands, key=lambda x: x[1])[0])

    eq = pd.Series(equity, index=idx[start:])
    ret = float(eq.iloc[-1] / eq.iloc[0] - 1)
    years = len(eq) / 242
    cagr = (1 + ret) ** (1 / years) - 1 if years > 0 else 0
    mdd = float((eq / eq.cummax() - 1).min())

    ew = sum(data[s]["df"]["close"].astype(float) / data[s]["df"]["close"].iloc[start]
             for s in SYMBOLS) / len(SYMBOLS)
    ew = ew.iloc[start:]
    bear = ew < ew.rolling(200).mean()
    held = pd.Series(0, index=idx[start:])
    for tr in trades:
        held.iloc[tr["entry_t"] - start: tr["exit_t"] - start + 1] = 1
    bear_days = int(bear.sum())
    cash_bear = 1 - float(held[bear].mean()) if bear_days else None

    pnls = [tr["pnl"] for tr in trades]
    days = [tr["days"] for tr in trades]
    return {
        "version": version, "cost_rt": cost_rt,
        "final": float(eq.iloc[-1]), "ret": ret, "cagr": float(cagr), "mdd": mdd,
        "trades": len(trades),
        "trade_list": trades,
        "median_days": statistics.median(days) if days else None,
        "avg_days": statistics.mean(days) if days else None,
        "win_rate": sum(1 for p in pnls if p > 0) / len(pnls) if pnls else None,
        "pnls": pnls,
        "by_symbol": {s: sum(1 for tr in trades if tr["symbol"] == s) for s in SYMBOLS},
        "switches": switches,
        "exposure": round(holding_days / len(eq), 3),
        "bear_days": bear_days,
        "cash_bear": round(cash_bear, 3) if cash_bear is not None else None,
        "equity": [round(float(x), 4) for x in eq.tolist()],
    }


def benchmark(data: dict, kind: str, cost_rt: float) -> dict:
    idx = data["510300"]["df"].index
    start = next(i for i, d in enumerate(idx) if d >= START)
    oneway = cost_rt / 2
    if kind == "D":
        vals = []
        for s in SYMBOLS:
            df = data[s]["df"]
            vals.append(float(df["close"].iloc[-1]) / (float(df["open"].iloc[start]) * (1 + oneway)))
        final = sum(vals) / len(vals)
    else:
        df = data["518880"]["df"]
        final = float(df["close"].iloc[-1]) / (float(df["open"].iloc[start]) * (1 + oneway))
    ret = final - 1
    eq = pd.Series([1.0 + ret * 0] * (len(idx) - start), index=idx[start:])
    return {"final": final, "ret": ret, "cagr": (1 + ret) ** (242 / len(eq)) - 1,
            "mdd": None, "trades": 1, "median_days": len(eq), "exposure": 1.0,
            "equity": []}


def pnl_stats(pnls: list[float]) -> dict:
    n = len(pnls)
    if n < 2:
        return {"n": n, "mean": None, "median": None, "sd": None, "t": None, "lo": None, "hi": None}
    mean = statistics.mean(pnls)
    sd = statistics.stdev(pnls)
    se = sd / (n ** 0.5)
    return {"n": n, "mean": mean, "median": statistics.median(pnls), "sd": sd,
            "t": mean / se if se else None, "lo": mean - 1.96 * se, "hi": mean + 1.96 * se}


def breakeven(results: list[dict]) -> float | None:
    pts = sorted(((r["cost_rt"], r["final"]) for r in results), key=lambda x: x[0])
    for (c1, f1), (c2, f2) in zip(pts, pts[1:]):
        if (f1 - 1) * (f2 - 1) <= 0 and f1 != f2:
            return c1 + (1 - f1) / (f2 - f1) * (c2 - c1)
    return None


def main() -> int:
    data = load_data()
    versions = ["A", "B", "C"]
    res = {v: [run(data, v, c) for c in (0.0,) + TIERS] for v in versions}
    bench = {k: {c: benchmark(data, k, c) for c in TIERS} for k in ("D", "E")}

    print("\n## 主表")
    print("| 版本 | 成本 | 笔数 | 持有中位 | 年化 | 最大回撤 | 超额vsD | 超额vsE | 盈亏平衡 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for v in versions:
        be = breakeven(res[v])
        cur = {r["cost_rt"]: r for r in res[v]}
        for c in TIERS:
            r = cur[c]
            ex_d = r["ret"] - bench["D"][c]["ret"]
            ex_e = r["ret"] - bench["E"][c]["ret"]
            be_s = f"{be:.2%}" if be is not None else ">1.20%"
            print(f"| {v} | {c:.2%} | {r['trades']} | {r['median_days']} | {r['cagr']:.2%} | "
                  f"{r['mdd']:.2%} | {ex_d:+.2%} | {ex_e:+.2%} | {be_s} |")
    for k in ("D", "E"):
        for c in TIERS:
            b = bench[k][c]
            print(f"| {k} | {c:.2%} | 1 | — | {b['cagr']:.2%} | — | — | — | — |")

    print("\n## 诊断1：分品种笔数（0.30% 档）")
    for v in versions:
        r = next(x for x in res[v] if abs(x["cost_rt"] - 0.003) < 1e-12)
        print(v, r["by_symbol"], "总笔数", r["trades"])

    print("\n## 诊断2：持仓占比/熊市空仓（0.30% 档）")
    for v in versions:
        r = next(x for x in res[v] if abs(x["cost_rt"] - 0.003) < 1e-12)
        print(v, "exposure", r["exposure"], "bear_days", r["bear_days"],
              "cash_bear", r["cash_bear"], "R2切换", r["switches"])

    print("\n## 诊断3：单笔盈亏分布（0.30% 档，含双边成本）")
    for v in versions:
        r = next(x for x in res[v] if abs(x["cost_rt"] - 0.003) < 1e-12)
        st = pnl_stats(r["pnls"])
        fmt = lambda x: "—" if x is None else f"{x:+.2%}"
        print(f"{v}: n={st['n']} mean={fmt(st['mean'])} median={fmt(st['median'])} "
              f"sd={fmt(st['sd'])} t={st['t']:.2f} 95%CI=[{fmt(st['lo'])}, {fmt(st['hi'])}]")

    print("\n## 预注册判据")
    c = next(x for x in res["C"] if abs(x["cost_rt"] - 0.003) < 1e-12)
    ex = c["ret"] - bench["D"][0.003]["ret"]
    print(f"C@0.30%: 笔数={c['trades']}, 超额vsD={ex:+.2%}")
    if c["trades"] < 12:
        print("结论作废：C 笔数 < 12，先去补数据。")
    elif ex > 0 and c["trades"] >= 24:
        print("判定：有讨论价值，进入下一步。")
    else:
        print("判定：无效，停止迭代，转记录工具。")

    c120 = next(x for x in res["C"] if abs(x["cost_rt"] - 0.012) < 1e-12)
    print(f"C@1.20%: final={c120['final']:.4f}, 收益={c120['ret']:+.2%}, "
          f"超额vsD={c120['ret'] - bench['D'][0.012]['ret']:+.2%}, "
          f"超额vsE={c120['ret'] - bench['E'][0.012]['ret']:+.2%}")

    Path("backtest_v2_equity.json").write_text(
        json.dumps({"window": [idx0(data), data['510300']['df'].index[-1]],
                    "A": {str(r['cost_rt']): r['equity'] for r in res['A']},
                    "B": {str(r['cost_rt']): r['equity'] for r in res['B']},
                    "C": {str(r['cost_rt']): r['equity'] for r in res['C']},
                    "bench_D": {str(c): bench['D'][c]['final'] for c in TIERS},
                    "bench_E": {str(c): bench['E'][c]['final'] for c in TIERS}},
                   ensure_ascii=False))
    print("\n净值序列: backtest_v2_equity.json")
    return 0


def idx0(data: dict) -> str:
    idx = data["510300"]["df"].index
    return idx[next(i for i, d in enumerate(idx) if d >= START)]


if __name__ == "__main__":
    raise SystemExit(main())
