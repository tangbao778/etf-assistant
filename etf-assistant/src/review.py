"""复盘：收益拆隔夜跳空 + correct×pnl 两维（m00235 修复）。"""
from collections import Counter

import pandas as pd


def settle(df: pd.DataFrame, signal_date: str, horizon: int, p: dict) -> dict:
    """df 为含 open/high/low/close 的日线（按日期升序）。
    可捕获收益 = T+1 开盘 -> T+N 收盘；T 收盘 -> T+1 开盘 只记 overnight_gap。"""
    if signal_date not in df.index:
        return {"outcome": "unknown", "note": "信号日不在数据里"}
    i = df.index.get_loc(signal_date)
    if i + horizon >= len(df):
        return {"outcome": "unknown", "note": "样本未走完"}
    close = df["close"].astype(float)
    ma20 = close.rolling(p["ma_fast"]).mean()
    ma60 = close.rolling(p["ma_slow"]).mean()
    seg = slice(i + 1, i + horizon + 1)
    invalidated = bool(((close.iloc[seg] < ma20.iloc[seg]) |
                        (ma20.iloc[seg] < ma60.iloc[seg])).any())
    entry_open = float(df["open"].iloc[i + 1])
    prev_close = float(close.iloc[i])
    tn_close = float(close.iloc[i + horizon])
    gap = entry_open / prev_close - 1
    ret = tn_close / entry_open - 1
    pnl = "+" if ret > 0.001 else ("-" if ret < -0.001 else "0")
    return {
        "outcome": "invalidated" if invalidated else "correct",
        "pnl_sign": pnl,
        "captured_ret": round(ret, 6),
        "overnight_gap": round(gap, 6),
        "settle_date": str(df.index[i + horizon]),
        "note": "",
    }


def cross_table(reviews: list[dict]) -> dict[tuple[str, str], int]:
    """周报用：correct/invalidated/unknown × +/-/0 的计数（不是单一正确率）。"""
    return dict(Counter((r.get("outcome") or "unknown", r.get("pnl_sign") or "?")
                        for r in reviews))
