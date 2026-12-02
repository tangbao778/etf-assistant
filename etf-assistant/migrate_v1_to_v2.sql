-- v1 -> v2 迁移：唯一键变更必须整表重建（SQLite 不支持 ALTER 约束）
BEGIN;

CREATE TABLE etf_daily_v2(
  symbol TEXT NOT NULL, trade_date TEXT NOT NULL,
  revision INTEGER NOT NULL DEFAULT 0,
  open REAL, high REAL, low REAL, close REAL,
  volume REAL, amount REAL,
  amount_approx INTEGER NOT NULL DEFAULT 0,
  fetched_at TEXT NOT NULL,
  void INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(symbol, trade_date, revision)
);
INSERT INTO etf_daily_v2(symbol,trade_date,revision,open,high,low,close,volume,amount,amount_approx,fetched_at,void)
SELECT symbol,trade_date,0,open,high,low,close,volume,amount,1,fetched_at,0 FROM etf_daily;
DROP TABLE etf_daily;
ALTER TABLE etf_daily_v2 RENAME TO etf_daily;
CREATE INDEX IF NOT EXISTS idx_daily ON etf_daily(symbol, trade_date);

CREATE VIEW IF NOT EXISTS v_daily AS
SELECT * FROM etf_daily d
WHERE d.void = 0
  AND d.revision = (SELECT MAX(revision) FROM etf_daily x
                    WHERE x.symbol = d.symbol AND x.trade_date = d.trade_date AND x.void = 0);

CREATE TABLE signal_v2(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL, trade_date TEXT NOT NULL, rule TEXT NOT NULL,
  direction TEXT NOT NULL, reason TEXT NOT NULL, invalidation TEXT NOT NULL,
  params_json TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
  void INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
  UNIQUE(symbol, trade_date, rule, revision)
);
INSERT INTO signal_v2(symbol,trade_date,rule,direction,reason,invalidation,params_json,created_at)
SELECT symbol,trade_date,rule,direction,reason,invalidation,params_json,created_at FROM signal;
DROP TABLE signal;
ALTER TABLE signal_v2 RENAME TO signal;

COMMIT;
