"""每日编排：抓数 -> 特征 -> 规则 -> 整手 -> 推送。"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

try:
    from . import db, fetch, push, signals
    from .critic import PROMPT, build_input
except ImportError:  # 直接 python src/main.py 时
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from src import db, fetch, push, signals
    from src.critic import PROMPT, build_input


def load_config(path: str) -> dict:
    try:
        import yaml
    except ImportError as e:
        raise SystemExit("需要 PyYAML：python -m pip install pyyaml") from e
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    cfg["symbols"] = {str(k): v for k, v in cfg["symbols"].items()}  # 510300 被 YAML 读成 int
    return cfg


def rows_to_df(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows).set_index("trade_date").sort_index()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(Path(__file__).resolve().parent.parent / "config.yaml"))
    ap.add_argument("--db", default=str(Path(__file__).resolve().parent.parent / "etf.db"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--print-prompt", action="store_true")
    ap.add_argument("--paper", action="store_true", help="纸面模式：只记账、不产生下单指令")
    ap.add_argument("--replay", nargs="?", const="2018-01-01", default=None,
                    help="历史回放补齐纸面账本，默认从 2018-01-01 起")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    p = cfg["params"]
    now = dt.datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    today = dt.datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()

    conn = db.connect(args.db)
    db.init_db(conn)
    if args.paper or args.replay:
        from . import paper
        if args.replay:
            data = paper.load_frames(cfg, datalen=3000)
            res = paper.replay(conn, cfg, data, args.replay)
            print(f"纸面回放 {res['start']} ~ {res['end']}：{res['trades']} 笔，"
                  f"净值 {res['final']:,.2f}，{res['days']} 个交易日")
        else:
            print(paper.run_daily(conn, cfg))
        return 0
    cands = []
    for sym, meta in cfg["symbols"].items():
        rows = fetch.fetch_sina(sym)
        if rows[-1]["trade_date"] != today:
            print(f"{today} 非交易日或数据未更新（最新 {rows[-1]['trade_date']}），退出")
            return 0
        if not args.dry_run:
            fetch.upsert_daily(conn, sym, rows, now)
        cands.append({"symbol": sym, "name": meta["name"], "kind": meta["kind"],
                      "df": rows_to_df(rows)})

    holding = conn.execute(
        "SELECT symbol FROM positions WHERE status='open' ORDER BY position_id DESC LIMIT 1").fetchone()
    hs = holding["symbol"] if holding else None
    prev = None
    if hs:
        prev = "gold" if cfg["symbols"][hs]["kind"] == "gold" else "broad"

    results, choice = signals.evaluate(cands, hs, prev, p)
    print(f"R2 二元选择：{choice}；持仓：{hs or '无'}")
    for c, f, s in results:
        print(f"  {c['symbol']} {c['name']}: {s.direction} [{s.rule}] {s.reason}")

    best = signals.best_order(results)
    if not best:
        print("今日无 buy 信号")
        return 0
    c, f, sig = best
    cash = cfg["capital"] * cfg["max_weight"]
    plan = signals.lot_plan(cash, f.close, cfg["lot_size"])
    weight = plan["amount"] / cfg["capital"] * 100
    cost = signals.trade_cost(plan["amount"], cfg["commission_rate"], cfg["min_commission"])
    prompt = PROMPT + "\n输入：\n" + json.dumps(
        build_input(f, sig, plan, weight, cost, p), ensure_ascii=False, indent=1)
    if args.print_prompt:
        print(prompt)
    seq = (conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM ledger").fetchone()[0])
    text = push.render(sig, plan, weight, cost, "（待 critic）", seq)
    print(text)
    if not args.dry_run:
        cur = conn.execute(
            "INSERT INTO signal(symbol,trade_date,rule,direction,reason,invalidation,params_json,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (sig.symbol, sig.date, sig.rule, sig.direction, sig.reason, sig.invalidation,
             json.dumps(p, ensure_ascii=False), now))
        db.append_ledger(conn, now, cur.lastrowid, "candidate",
                         {"symbol": sig.symbol, "direction": sig.direction,
                          "plan": plan, "cost": cost})
        conn.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
