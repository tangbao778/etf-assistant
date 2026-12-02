"""paper_journal 填写入口：python -m src.journal 510300 yes "理由"。"""
import argparse
import datetime as dt
import sqlite3
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

try:
    from . import db, fetch, signals
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from src import db, fetch, signals


def insert_journal(conn, trade_date: str, symbol: str, signal_direction: str,
                   signal_reason: str, would_trade: str, my_reason: str) -> int:
    if would_trade not in ("yes", "no", "unsure"):
        raise ValueError("would_trade 只能是 yes / no / unsure")
    if not my_reason or not my_reason.strip():
        raise ValueError("my_reason 不能为空：写一句你的理由")
    cur = conn.execute(
        "INSERT INTO paper_journal(trade_date, symbol, signal_direction, signal_reason, "
        "would_trade, my_reason) VALUES(?,?,?,?,?,?)",
        (trade_date, symbol, signal_direction, signal_reason, would_trade, my_reason.strip()))
    conn.commit()
    return cur.lastrowid


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol", help="510300 / 510500 / 159915 / 518880")
    ap.add_argument("verdict", choices=("yes", "no", "unsure"))
    ap.add_argument("reason", help="一句话理由，空字符串拒绝写入")
    ap.add_argument("--config", default=str(Path(__file__).resolve().parent.parent / "config.yaml"))
    ap.add_argument("--db", default=str(Path(__file__).resolve().parent.parent / "etf.db"))
    args = ap.parse_args(argv)
    if not args.reason.strip():
        print("理由不能为空", file=sys.stderr)
        return 2

    from src.main import load_config  # 复用配置读取
    cfg = load_config(args.config)
    p = cfg["params"]
    today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()

    rows = fetch.fetch_sina(args.symbol, datalen=120)
    df = pd.DataFrame(rows).set_index("trade_date").sort_index()
    frame = signals.compute_feature_frame(df, p)
    f = signals.features_at(frame, len(frame) - 1, args.symbol)
    conn = db.connect(args.db)
    db.init_db(conn)
    holding = conn.execute(
        "SELECT 1 FROM paper_positions WHERE status='open' AND symbol=?", (args.symbol,)).fetchone()
    sig = signals.decide(f, holding=bool(holding), p=p,
                         frame=frame, t=len(frame) - 1)
    try:
        insert_journal(conn, today, args.symbol, sig.direction, sig.reason,
                       args.verdict, args.reason)
    except sqlite3.IntegrityError:
        print(f"{today} {args.symbol} 已经填过，不覆盖", file=sys.stderr)
        return 1
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(f"已记录 {today} {args.symbol} {sig.direction} / {args.verdict}：{args.reason.strip()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
