"""信号层：4 条规则 + direction 枚举 + 整手/成本。

direction 枚举（spec v2，m00235 修复项）:
  buy     空仓 + R1 + R3（趋势+量能确认）；或空仓 + R1 + R4（低位回踩）
  add     保留，2000 元档默认不触发
  hold    有仓 + R1 仍成立
  observe 空仓 + R1 成立但 R3 未确认
  reduce  有仓 + pos>=pos_high 且 mom20<0
  exit    有仓 + R1 失效
  none    无信号
"""
from dataclasses import dataclass, asdict
import pandas as pd

DIRECTIONS = ("buy", "add", "hold", "observe", "reduce", "exit", "none")


@dataclass
class Features:
    symbol: str
    date: str
    close: float
    prev_close: float
    ma20: float
    ma60: float
    mom20: float
    vol_ratio: float
    pos: float

    def as_dict(self) -> dict:
        return {k: (round(v, 6) if isinstance(v, float) else v) for k, v in asdict(self).items()}


@dataclass
class Signal:
    symbol: str
    date: str
    direction: str
    rule: str
    reason: str
    invalidation: str


def compute_features(df: pd.DataFrame, symbol: str, p: dict) -> Features:
    need = int(p["ma_slow"]) + 2
    if len(df) < need:
        raise ValueError(f"{symbol}: 数据不足，{len(df)} < {need}")
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    amount = df["amount"].astype(float)
    ma20 = float(close.rolling(p["ma_fast"]).mean().iloc[-1])
    ma60 = float(close.rolling(p["ma_slow"]).mean().iloc[-1])
    mom20 = float(close.iloc[-1] / close.iloc[-1 - p["mom_n"]] - 1)
    vol_ratio = float(amount.iloc[-1] / amount.rolling(p["vol_n"]).mean().iloc[-1])
    lo = float(low.rolling(p["ma_fast"]).min().iloc[-1])
    hi = float(high.rolling(p["ma_fast"]).max().iloc[-1])
    pos = (float(close.iloc[-1]) - lo) / (hi - lo) if hi > lo else 0.5
    return Features(symbol, str(df.index[-1]), float(close.iloc[-1]), float(close.iloc[-2]),
                    ma20, ma60, mom20, vol_ratio, pos)


def decide(f: Features, holding: bool, p: dict,
           frame: pd.DataFrame | None = None, t: int | None = None) -> Signal:
    r1 = f.close > f.ma20 > f.ma60
    r3 = f.vol_ratio >= p["vol_confirm"] and f.close > f.prev_close
    r4 = f.pos <= p["pos_low"] and f.close > f.ma20
    pos_high = f.pos >= p["pos_high"]
    if holding:
        # 出场统一走 B 版（与 backtest_v2 / paper 同源，消除口径分裂）
        if frame is None or t is None:
            raise ValueError("持仓出场统一用 signals.exit_hit(B)：decide(holding=True) 必须传 frame 和 t")
        if exit_hit(frame, t, "B"):
            d, rule, inv = "exit", "B", "收盘重新站上 MA60 且未出现 MA20 下穿 MA60 后再议"
        elif pos_high and f.mom20 < 0:
            d, rule, inv = "reduce", "R4高位", "收盘站上 MA20 且 pos 回落到 0.8 以下"
        else:
            d, rule, inv = "hold", "R1", "B 版出场：连续 3 日收盘<MA60，或 MA20 下穿 MA60"
    elif r1 and r3:
        d, rule, inv = "buy", "R1+R3", "收盘跌破 MA20 或 MA20<MA60"
    elif r4 and r1:
        d, rule, inv = "buy", "R4+R1", "收盘跌破 MA20 或 MA20<MA60"
    elif r1:
        d, rule, inv = "observe", "R1", "跌破 MA20"
    else:
        d, rule, inv = "none", "", ""
    reason = (f"收盘 {f.close:.2f}，MA20 {f.ma20:.2f}，MA60 {f.ma60:.2f}，"
              f"mom20 {f.mom20 * 100:.1f}%，量比 {f.vol_ratio:.2f}，pos {f.pos * 100:.0f}%")
    return Signal(f.symbol, f.date, d, rule, reason, inv)


def r2_choice(gold_mom: float, broad_mom: float, prev: str | None, edge: float) -> str:
    """黄金 vs 宽基的二元选择，带滞后带：黄金强 edge 以上才切。"""
    if prev == "gold":
        return "broad" if gold_mom < broad_mom - edge else "gold"
    return "gold" if gold_mom > broad_mom + edge else "broad"


def evaluate(cands: list[dict], holding_symbol: str | None, prev_choice: str | None, p: dict):
    """cands: [{symbol,name,kind,df}]；返回 (结果列表[(cand,feat,sig)], choice)。"""
    frames = {c["symbol"]: compute_feature_frame(c["df"], p) for c in cands}
    feats = {sym: features_at(fr, len(fr) - 1, sym) for sym, fr in frames.items()}
    gold = [feats[c["symbol"]].mom20 for c in cands if c["kind"] == "gold"]
    broad = [feats[c["symbol"]].mom20 for c in cands if c["kind"] == "broad"]
    choice = r2_choice(sum(gold) / len(gold), sum(broad) / len(broad), prev_choice, p["switch_edge"]) if gold and broad else None
    out = []
    for c in cands:
        sym = c["symbol"]
        f = feats[sym]
        sig = decide(f, holding=(sym == holding_symbol), p=p,
                     frame=frames[sym], t=len(frames[sym]) - 1)
        # R2 只约束“新开仓”的品种选择；已持仓按自身 R1 管理
        if choice and c["kind"] != choice and sym != holding_symbol and sig.direction in ("buy", "observe"):
            continue
        out.append((c, f, sig))
    return out, choice


def best_order(results) -> tuple | None:
    buys = [r for r in results if r[2].direction == "buy"]
    return max(buys, key=lambda r: r[1].mom20) if buys else None


def lot_plan(cash: float, price: float, lot: int) -> dict:
    lots = int(cash // (price * lot)) if price > 0 else 0
    amount = round(lots * lot * price, 2)
    return {"lots": lots, "qty": lots * lot, "amount": amount}


def trade_cost(amount: float, rate: float | None, min_commission: float | None) -> float | None:
    """ETF 无印花税；rate 为 null 时返回 None（推送显示成本未知）。"""
    if rate is None:
        return None
    if amount <= 0:
        return 0.0
    side = amount * rate
    if min_commission is not None:
        side = max(side, min_commission)
    return round(2 * side, 2)


def compute_feature_frame(df: pd.DataFrame, p: dict) -> pd.DataFrame:
    """整段特征帧，供回测/纸面逐日回放共用（不由第二份实现）。"""
    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    amount = df["amount"].astype(float)
    lo = low.rolling(p["ma_fast"]).min()
    hi = high.rolling(p["ma_fast"]).max()
    pos = (close - lo) / (hi - lo)
    return pd.DataFrame({
        "close": close,
        "prev_close": close.shift(1),
        "ma20": close.rolling(p["ma_fast"]).mean(),
        "ma60": close.rolling(p["ma_slow"]).mean(),
        "mom20": close / close.shift(p["mom_n"]) - 1,
        "vol_ratio": amount / amount.rolling(p["vol_n"]).mean(),
        "pos": pos,
    })


def features_at(frame: pd.DataFrame, t: int, symbol: str) -> Features:
    row = frame.iloc[t]
    return Features(symbol, str(frame.index[t]), float(row["close"]), float(row["prev_close"]),
                    float(row["ma20"]), float(row["ma60"]), float(row["mom20"]),
                    float(row["vol_ratio"]), float(row["pos"]))


def exit_hit(frame: pd.DataFrame, t: int, version: str = "B") -> bool:
    """出场判定（单一实现，回测与纸面共用）。"""
    if version == "A":
        return bool(frame["close"].iloc[t] < frame["ma20"].iloc[t]
                    or frame["ma20"].iloc[t] < frame["ma60"].iloc[t])
    low3 = all(frame["close"].iloc[t - k] < frame["ma60"].iloc[t - k] for k in range(3))
    death = (frame["ma20"].iloc[t] < frame["ma60"].iloc[t]
             and frame["ma20"].iloc[t - 1] >= frame["ma60"].iloc[t - 1])
    return bool(low3 or death)
