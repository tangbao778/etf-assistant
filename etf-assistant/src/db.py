"""SQLite 连接、初始化、append-only 账本。"""
import hashlib
import json
import sqlite3
from pathlib import Path

SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(conn: sqlite3.Connection, schema_path: Path = SCHEMA) -> None:
    conn.executescript(Path(schema_path).read_text(encoding="utf-8"))
    conn.commit()
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    missing = {"ledger_no_update", "ledger_no_delete"} - names
    if missing:
        raise RuntimeError(f"ledger 触发器缺失（库被重建过？）: {missing}；请从备份恢复并核对 digest")


def append_ledger(conn: sqlite3.Connection, ts: str, signal_id: int | None,
                  action: str, payload: dict) -> str:
    last = conn.execute("SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
    prev = last["hash"] if last else "0" * 64
    body = json.dumps({"ts": ts, "signal_id": signal_id, "action": action,
                       "payload": payload, "prev": prev},
                      ensure_ascii=False, sort_keys=True)
    h = hashlib.sha256(body.encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO ledger(ts,signal_id,action,payload,prev_hash,hash) VALUES(?,?,?,?,?,?)",
        (ts, signal_id, action, json.dumps(payload, ensure_ascii=False), prev, h))
    return h


def open_position(conn: sqlite3.Connection, symbol: str):
    return conn.execute(
        "SELECT * FROM positions WHERE symbol=? AND status='open' "
        "ORDER BY position_id DESC LIMIT 1", (symbol,)).fetchone()
