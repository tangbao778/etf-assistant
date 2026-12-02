"""纸面模式验收测试（m00448）。"""
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import costs, db, journal, paper, signals  # noqa: E402

CFG = {
    "symbols": {
        "510300": {"name": "沪深300ETF", "kind": "broad"},
        "510500": {"name": "中证500ETF", "kind": "broad"},
        "159915": {"name": "创业板ETF", "kind": "broad"},
        "518880": {"name": "黄金ETF", "kind": "gold"},
    },
    "params": {"ma_fast": 20, "ma_slow": 60, "mom_n": 20, "vol_n": 20,
               "vol_confirm": 1.2, "vol_fade": 0.8, "pos_low": 0.25,
               "pos_high": 0.8, "switch_edge": 0.03},
    "capital": 2000, "lot_size": 100, "max_weight": 0.5,
}


def _conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.init_db(conn)
    return conn


def _synthetic(days: int = 130, trend: float = 0.002) -> dict:
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range(end="2026-12-02", periods=days)]
    data = {}
    for sym in CFG["symbols"]:
        close = [4.0 * (1 + trend) ** i for i in range(days)]
        df = pd.DataFrame({
            "open": close, "high": [c * 1.005 for c in close],
            "low": [c * 0.995 for c in close], "close": close,
            "volume": [1e6] * days, "amount": [c * 1e6 for c in close],
        }, index=dates)
        data[sym] = {"df": df, "kind": CFG["symbols"][sym]["kind"],
                     "name": CFG["symbols"][sym]["name"]}
    return data


def test_cost_830():
    assert costs.one_way(830, "510300") == 5.0083
    assert costs.round_trip(830, "510300") == 10.0166
    # 159915 / 518880 不收过户费
    assert costs.one_way(830, "159915") == 5.0
    # 大额时按比例：10 万 -> 25 + 1 = 26
    assert costs.one_way(100000, "510300") == 26.0


def test_journal_rejects_empty_reason():
    conn = _conn()
    with pytest.raises(ValueError):
        journal.insert_journal(conn, "2026-12-03", "510300", "none", "", "yes", "   ")


def test_journal_unique_per_day():
    conn = _conn()
    journal.insert_journal(conn, "2026-12-03", "510300", "none", "", "yes", "看跌")
    with pytest.raises(sqlite3.IntegrityError):
        journal.insert_journal(conn, "2026-12-03", "510300", "none", "", "no", "再看")


def test_paper_daily_does_not_touch_production_tables():
    conn = _conn()
    conn.execute("INSERT INTO positions(symbol, entry_date, entry_price, qty, status) "
                 "VALUES('510300','2026-01-05',4.0,100,'closed')")
    db.append_ledger(conn, "2026-01-05T00:00:00", None, "executed", {"x": 1})
    conn.commit()
    before = (conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0],
              conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],
              conn.execute("SELECT COUNT(*) FROM signal").fetchone()[0])
    text = paper.run_daily(conn, CFG, data=_synthetic(), push=False)
    after = (conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0],
             conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],
             conn.execute("SELECT COUNT(*) FROM signal").fetchone()[0])
    assert before == after
    assert "你的记录：今天没填" in text
    assert "纸面净值" in text


def test_empty_day_equity_row_and_flat_equity():
    conn = _conn()
    data = _synthetic(trend=-0.002)
    text = paper.run_daily(conn, CFG, data=data, push=False)
    row = conn.execute("SELECT * FROM paper_equity ORDER BY trade_date DESC LIMIT 1").fetchone()
    assert row is not None
    assert row["equity"] == CFG["capital"]
    assert "none（4 只全低于 MA60）" in text


@pytest.mark.skipif(__import__("os").environ.get("ETF_REPLAY_TEST") != "1",
                    reason="需要联网，设置 ETF_REPLAY_TEST=1 才跑")
def test_replay_matches_backtest_b():
    import importlib.util
    spec = importlib.util.spec_from_file_location("bt2", ROOT / "scripts" / "backtest_v2.py")
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)

    data = {}
    for sym, meta in CFG["symbols"].items():
        rows = paper.fetch.fetch_sina(sym, datalen=3000)
        df = pd.DataFrame(rows).set_index("trade_date").sort_index()
        data[sym] = {**meta, "df": df}
    res = paper.replay(_conn(), CFG, data, "2018-01-01")
    ref = bt.run(data, "B", 0.003)

    got = {(t["symbol"], t["entry_signal_date"]): t["entry_price"] for t in res["trade_list"]}
    want = {}
    idx = data["510300"]["df"].index
    for tr in ref["trade_list"]:
        want[(tr["symbol"], idx[tr["entry_t"] - 1])] = tr["entry"] / 1.0015

    assert len(got) == len(want), f"笔数不一致 paper={len(got)} backtest={len(want)}"
    for k, v in want.items():
        assert k in got, f"缺少 {k}"
        assert abs(got[k] - v) <= 0.0011, f"{k} 价格差 {got[k] - v:.4f}"
