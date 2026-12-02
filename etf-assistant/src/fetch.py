"""数据层：新浪日线 + revision 修正 + 交易日判断（不建 calendar 文件）。"""
import json
import sqlite3
import urllib.request

SINA = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        "CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={n}")
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}


class DataError(Exception):
    pass


def sina_symbol(code: str) -> str:
    """510300 -> sh510300；159915 -> sz159915；已带前缀则原样返回。"""
    c = str(code).strip().lower()
    if c[:2] in ("sh", "sz"):
        return c
    return ("sh" if c[0] in "569" else "sz") + c


def fetch_sina(symbol: str, timeout: int = 15, datalen: int = 320) -> list[dict]:
    req = urllib.request.Request(
        SINA.format(sym=sina_symbol(symbol), n=datalen), headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
    except Exception as e:
        raise DataError(f"{symbol}: 请求失败 {e}") from e
    try:
        raw = json.loads(text)
    except Exception as e:
        raise DataError(f"{symbol}: 非 JSON（可能是 503/WAF 页面）") from e
    if not isinstance(raw, list) or not raw:
        raise DataError(f"{symbol}: 空数据")
    rows = []
    for it in raw:
        try:
            close = float(it["close"])
            rows.append({
                "trade_date": it["day"],
                "open": float(it["open"]), "high": float(it["high"]),
                "low": float(it["low"]), "close": close,
                "volume": float(it["volume"]),
                "amount": round(float(it["volume"]) * close, 2),  # 新浪无成交额，近似
            })
        except (KeyError, ValueError) as e:
            raise DataError(f"{symbol}: 字段缺失 {it}") from e
    return rows


def latest_trade_date(conn: sqlite3.Connection, symbol: str) -> str | None:
    row = conn.execute(
        "SELECT MAX(trade_date) FROM v_daily WHERE symbol=?", (symbol,)).fetchone()
    return row[0] if row and row[0] else None


def upsert_daily(conn: sqlite3.Connection, symbol: str, rows: list[dict], fetched_at: str) -> int:
    """修正判断：close 偏差 >0.5% 才作废旧版本并写新 revision；否则跳过。"""
    written = 0
    for r in rows:
        prev = conn.execute(
            "SELECT close, MAX(revision) FROM etf_daily WHERE symbol=? AND trade_date=? AND void=0",
            (symbol, r["trade_date"])).fetchone()
        amt = r.get("amount") or round(r["volume"] * r["close"], 2)
        if prev and prev[0] is not None:
            old_close, old_rev = prev[0], prev[1] or 0
            if abs(r["close"] - old_close) / old_close <= 0.005:
                continue
            conn.execute("UPDATE etf_daily SET void=1 WHERE symbol=? AND trade_date=? AND void=0",
                         (symbol, r["trade_date"]))
            rev = old_rev + 1
        else:
            rev = 0
        conn.execute(
            "INSERT INTO etf_daily(symbol,trade_date,revision,open,high,low,close,volume,amount,"
            "amount_approx,fetched_at,void) VALUES(?,?,?,?,?,?,?,?,?,?,?,0)",
            (symbol, r["trade_date"], rev, r["open"], r["high"], r["low"],
             r["close"], r["volume"], amt, 1, fetched_at))
        written += 1
    return written
