"""纸面运行（paper mode）：只读信号层，执行层模拟，不产生任何下单指令。

禁止（写进代码也写进交付说明）：自适应参数、自我学习、多 AI 互评、新闻层、
券商接口、任何“买入 X 股”的订单文本。R1-R4 一行不改。

与生产的唯一差异在执行层：成交价 = T+1 开盘，成本 = 真实摩擦（costs.one_way）。
信号、出场、R2 切换全部调用 src.signals 的同一实现，不许复制第二份。
"""
import datetime as dt
import os
import urllib.request
from pathlib import Path

import pandas as pd

try:
    from . import costs, fetch, signals
except ImportError:  # 直接 python src/paper.py 时
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from src import costs, fetch, signals

COOLDOWN = 10  # 出场后同标的冷却（与 backtest_v2 一致）


def load_frames(cfg: dict, datalen: int) -> dict:
    out = {}
    for sym in cfg["symbols"]:
        rows = fetch.fetch_sina(sym, datalen=datalen)
        df = pd.DataFrame(rows).set_index("trade_date").sort_index()
        out[sym] = {"df": df, "kind": cfg["symbols"][sym]["kind"],
                    "name": cfg["symbols"][sym]["name"]}
    return out


def _frames(data: dict, cfg: dict) -> dict:
    p = cfg["params"]
    return {sym: signals.compute_feature_frame(d["df"], p) for sym, d in data.items()}


def _daily_candidates(frames: dict, cfg: dict, t: int, prev_choice,
                      cooldown: dict | None = None):
    """T 日收盘信号；只返回 buy，且受 R2 与冷却约束。"""
    p = cfg["params"]
    gold = [float(frames[s]["mom20"].iloc[t]) for s, m in cfg["symbols"].items()
            if m["kind"] == "gold" and not pd.isna(frames[s]["mom20"].iloc[t])]
    broad = [float(frames[s]["mom20"].iloc[t]) for s, m in cfg["symbols"].items()
             if m["kind"] == "broad" and not pd.isna(frames[s]["mom20"].iloc[t])]
    if not gold or not broad:
        return None, []
    choice = signals.r2_choice(sum(gold) / len(gold), sum(broad) / len(broad),
                               prev_choice, p["switch_edge"])
    out = []
    for sym, meta in cfg["symbols"].items():
        fr = frames[sym]
        if pd.isna(fr["ma60"].iloc[t]) or pd.isna(fr["prev_close"].iloc[t]):
            continue
        if cooldown is not None and t - cooldown.get(sym, -10 ** 9) < COOLDOWN:
            continue
        f = signals.features_at(fr, t, sym)
        sig = signals.decide(f, False, p)
        if sig.direction == "buy" and meta["kind"] == choice:
            out.append((sym, f.mom20, sig))
    return choice, out


def replay(conn, cfg: dict, data: dict, start: str = "2018-01-01") -> dict:
    """历史逐日回放，补齐 paper_positions / paper_equity；与 backtest_v2 B 同源。"""
    p, lot = cfg["params"], cfg["lot_size"]
    cap = float(cfg["capital"])
    alloc = cap * cfg["max_weight"]
    frames = _frames(data, cfg)
    idx = data["510300"]["df"].index
    start_i = next((i for i, d in enumerate(idx) if d >= start), None)
    if start_i is None:
        raise SystemExit(f"数据最早 {idx[0]}，晚于起始日 {start}")

    conn.execute("DELETE FROM paper_positions")
    conn.execute("DELETE FROM paper_equity")
    cash = cap
    pos = None          # dict(id, symbol, qty, entry_price, entry_signal_date, entry_cost)
    pending = None      # ("buy", sym, signal_date) / ("sell", signal_date)
    peak = cap
    cooldown = {s: -10 ** 9 for s in cfg["symbols"]}
    r2_prev = None
    trades = []
    trade_list = []

    for t in range(start_i, len(idx)):
        d = idx[t]
        if pending:
            kind, sym_or_none, sig_date = pending
            if kind == "sell" and pos:
                px = float(data[pos["symbol"]]["df"]["open"].iloc[t])
                amount = px * pos["qty"]
                cost = costs.one_way(amount, pos["symbol"])
                cash += amount - cost
                conn.execute(
                    "UPDATE paper_positions SET status='closed', exit_signal_date=?, "
                    "exit_price=?, exit_cost=? WHERE id=?",
                    (sig_date, px, cost, pos["id"]))
                cooldown[pos["symbol"]] = t
                trades.append({"sym": pos["symbol"], "entry_t": pos["entry_t"], "exit_t": t})
                trade_list.append({"symbol": pos["symbol"],
                                   "entry_signal_date": pos["entry_signal_date"],
                                   "entry_price": pos["entry_price"],
                                   "exit_signal_date": sig_date,
                                   "exit_price": px})
                pos = None
            elif kind == "buy" and sym_or_none and pos is None:
                sym = sym_or_none
                px = float(data[sym]["df"]["open"].iloc[t])
                qty = int(alloc // (px * lot)) * lot if px > 0 else 0
                if qty > 0:
                    amount = qty * px
                    cost = costs.one_way(amount, sym)
                    cash -= amount + cost
                    cur = conn.execute(
                        "INSERT INTO paper_positions(symbol, entry_signal_date, entry_price, "
                        "qty, entry_cost, status, note) VALUES(?,?,?,?,?,'open',?)",
                        (sym, sig_date, px, qty, cost, "paper replay"))
                    pos = {"id": cur.lastrowid, "symbol": sym, "qty": qty,
                           "entry_t": t, "entry_signal_date": sig_date,
                           "entry_price": px, "entry_cost": cost}
            pending = None

        close_t = float(frames["510300"]["close"].iloc[t])
        pos_close = float(frames[pos["symbol"]]["close"].iloc[t]) if pos else 0.0
        equity = cash + (pos["qty"] * pos_close if pos else 0.0)
        peak = max(peak, equity)
        conn.execute(
            "INSERT OR REPLACE INTO paper_equity(trade_date, cash, market_value, equity, drawdown) "
            "VALUES(?,?,?,?,?)",
            (d, round(cash, 4), round(equity - cash, 4), round(equity, 4),
             round(equity / peak - 1, 6)))

        if t == len(idx) - 1:
            break
        choice, cands = _daily_candidates(frames, cfg, t, r2_prev, cooldown)
        r2_prev = choice if choice is not None else r2_prev
        if pos:
            if signals.exit_hit(frames[pos["symbol"]], t, "B"):
                pending = ("sell", None, idx[t])
        elif cands:
            best = max(cands, key=lambda x: x[1])
            pending = ("buy", best[0], idx[t])

    conn.commit()
    eq = conn.execute("SELECT equity FROM paper_equity ORDER BY trade_date").fetchall()
    return {"start": idx[start_i], "end": idx[-1], "trades": len(trades),
            "final": round(float(eq[-1]["equity"]), 2) if eq else cap,
            "days": len(eq), "trade_list": trade_list}


def _last_equity(conn, default: float):
    row = conn.execute(
        "SELECT cash, equity FROM paper_equity ORDER BY trade_date DESC LIMIT 1").fetchone()
    return (float(row["cash"]) if row else default), (float(row["equity"]) if row else default)


def run_daily(conn, cfg: dict, data: dict | None = None, push: bool = True) -> str:
    """每天 19:00 跑一次：先按今日开盘结算昨日信号，再算今日信号、记净值、出日报。"""
    cap = float(cfg["capital"])
    alloc = cap * cfg["max_weight"]
    lot = cfg["lot_size"]
    data = data or load_frames(cfg, datalen=320)
    frames = _frames(data, cfg)
    idx = data["510300"]["df"].index
    t = len(idx) - 1
    today = idx[t]
    if pd.isna(frames["510300"]["ma60"].iloc[t]):
        raise SystemExit("数据不足 60 日，先跑 --replay 或补数据")
    if t < 1:
        raise SystemExit("数据不足两日")
    tprev = t - 1

    pos = conn.execute(
        "SELECT * FROM paper_positions WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
    cash, _ = _last_equity(conn, cap)
    actions = []
    # 同一天重跑不重复结算（幂等）
    already = conn.execute("SELECT 1 FROM paper_equity WHERE trade_date=?", (today,)).fetchone() is not None

    # 1) 结算昨日出场信号：今日开盘卖出
    if not already and pos and signals.exit_hit(frames[pos["symbol"]], tprev, "B"):
        px = float(data[pos["symbol"]]["df"]["open"].iloc[t])
        amount = px * pos["qty"]
        cost = costs.one_way(amount, pos["symbol"])
        conn.execute(
            "UPDATE paper_positions SET status='closed', exit_signal_date=?, "
            "exit_price=?, exit_cost=? WHERE id=?", (idx[tprev], px, cost, pos["id"]))
        cash += amount - cost
        actions.append(f"纸面平仓 {pos['symbol']}（T+1 开盘 {px:.3f}，成本 {cost:.4f} 元）")
        pos = None

    # 2) 结算昨日买入信号：今日开盘买入（昨日收盘后已知）
    if not already and pos is None:
        _, cands = _daily_candidates(frames, cfg, tprev, None)
        if cands:
            sym = max(cands, key=lambda x: x[1])[0]
            px = float(data[sym]["df"]["open"].iloc[t])
            qty = int(alloc // (px * lot)) * lot if px > 0 else 0
            if qty > 0:
                amount = qty * px
                cost = costs.one_way(amount, sym)
                conn.execute(
                    "INSERT INTO paper_positions(symbol, entry_signal_date, entry_price, qty, "
                    "entry_cost, status, note) VALUES(?,?,?,?,?,'open',?)",
                    (sym, idx[tprev], px, qty, cost, "paper live"))
                cash -= amount + cost
                actions.append(f"纸面开仓 {sym}（T+1 开盘 {px:.3f}，{qty} 份，成本 {cost:.4f} 元）")
                pos = conn.execute(
                    "SELECT * FROM paper_positions WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()

    # 3) 今日收盘信号（只报告，明日开盘才记账）
    holding = pos["symbol"] if pos else None
    if holding:
        if signals.exit_hit(frames[holding], t, "B"):
            signal_text = f"exit {holding}（B 版出场条件成立，明日开盘结算）"
        else:
            sig = signals.decide(signals.features_at(frames[holding], t, holding), True,
                                 cfg["params"], frame=frames[holding], t=t)
            signal_text = f"{sig.direction} {holding}（{sig.rule}）"
    else:
        _, cands = _daily_candidates(frames, cfg, t, None)
        if cands:
            sym, _, sig = max(cands, key=lambda x: x[1])
            signal_text = f"buy {sym}（{sig.rule}）"
        else:
            below = all(float(frames[s]["close"].iloc[t]) < float(frames[s]["ma60"].iloc[t])
                        for s in cfg["symbols"])
            signal_text = "none（4 只全低于 MA60）" if below else "none（无 R1+R3 / R4+R1）"

    peak = conn.execute("SELECT MAX(equity) FROM paper_equity").fetchone()[0] or cap
    mv = pos["qty"] * float(frames[pos["symbol"]]["close"].iloc[t]) if pos else 0.0
    equity = cash + mv
    peak = max(peak, equity)
    conn.execute(
        "INSERT OR REPLACE INTO paper_equity(trade_date, cash, market_value, equity, drawdown) "
        "VALUES(?,?,?,?,?)",
        (today, round(cash, 4), round(mv, 4), round(equity, 4), round(equity / peak - 1, 6)))

    month = today[:7]
    year = today[:4]
    n_month = conn.execute(
        "SELECT COUNT(*) FROM paper_positions WHERE substr(entry_signal_date,1,7)=?",
        (month,)).fetchone()[0]
    n_year = conn.execute(
        "SELECT COUNT(*) FROM paper_positions WHERE substr(entry_signal_date,1,4)=?",
        (year,)).fetchone()[0]
    cost_year = conn.execute(
        "SELECT COALESCE(SUM(entry_cost),0)+COALESCE(SUM(exit_cost),0) FROM paper_positions "
        "WHERE substr(entry_signal_date,1,4)=?", (year,)).fetchone()[0]
    # 今日只要任一标的填过就算填过，避免持仓切换造成“假没填”
    filled = conn.execute(
        "SELECT COUNT(*) FROM paper_journal WHERE trade_date=?", (today,)).fetchone()[0]
    conn.commit()

    if filled:
        journal_line = f"你的记录：已填 {filled} 条"
    else:
        journal_line = "你的记录：今天没填 ← 补一条"

    text = (
        f"📄 纸面日报 {today}\n"
        f"信号：{signal_text}\n"
        f"今日动作：{'；'.join(actions) if actions else '无'}\n"
        f"纸面净值：{equity:,.2f}  回撤 {equity / peak - 1:+.1%}\n"
        f"成交：本月 {n_month} 笔 / 本年 {n_year} 笔\n"
        f"{journal_line}\n"
        f"本年成本估算：{cost_year:.2f} 元（{cost_year / cap:.2%}）"
    )
    if push:
        _push(cfg, text)
    return text


def _push(cfg: dict, text: str) -> None:
    env = (cfg.get("push") or {}).get("webhook_env")
    url = os.environ.get(env) if env else None
    if not url:
        return
    body = '{"msgtype":"text","text":{"content":%s}}' % _json_str(text)
    req = urllib.request.Request(url, data=body.encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:  # 推送失败不影响账本
        print(f"推送失败（账本已记）：{e}")


def _json_str(s: str) -> str:
    import json
    return json.dumps(s, ensure_ascii=False)
