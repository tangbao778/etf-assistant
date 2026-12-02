-- schema.sql —— 新库直接按 v2 结构建表；旧库迁移见 migrate_v1_to_v2.sql
PRAGMA journal_mode=WAL;

-- 唯一键含 revision：数据修正靠“作废旧版 + 追加新版”，绝不物理删除
CREATE TABLE IF NOT EXISTS etf_daily(
  symbol        TEXT NOT NULL,
  trade_date    TEXT NOT NULL,
  revision      INTEGER NOT NULL DEFAULT 0,
  open          REAL, high REAL, low REAL, close REAL,
  volume        REAL, amount REAL,
  amount_approx INTEGER NOT NULL DEFAULT 0,  -- 1 = volume*close 近似
  fetched_at    TEXT NOT NULL,
  void          INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(symbol, trade_date, revision)
);
CREATE INDEX IF NOT EXISTS idx_daily ON etf_daily(symbol, trade_date);

-- 只读最新有效版本
CREATE VIEW IF NOT EXISTS v_daily AS
SELECT * FROM etf_daily d
WHERE d.void = 0
  AND d.revision = (SELECT MAX(revision) FROM etf_daily x
                    WHERE x.symbol = d.symbol AND x.trade_date = d.trade_date
                      AND x.void = 0);

CREATE TABLE IF NOT EXISTS quality_flag(
  symbol     TEXT NOT NULL,
  trade_date TEXT NOT NULL,
  flag       TEXT NOT NULL,   -- missing / gap / zero_vol / ex_div_suspect / amount_approx
  detail     TEXT,
  created_at TEXT NOT NULL,
  PRIMARY KEY(symbol, trade_date, flag)
);

CREATE TABLE IF NOT EXISTS signal(
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol       TEXT NOT NULL,
  trade_date   TEXT NOT NULL,
  rule         TEXT NOT NULL,
  direction    TEXT NOT NULL,  -- buy/add/hold/observe/reduce/exit/none
  reason       TEXT NOT NULL,
  invalidation TEXT NOT NULL,
  params_json  TEXT NOT NULL,
  revision     INTEGER NOT NULL DEFAULT 0,
  void         INTEGER NOT NULL DEFAULT 0,
  created_at   TEXT NOT NULL,
  UNIQUE(symbol, trade_date, rule, revision)
);

-- 状态源：持仓只从这里查，不从 ledger 反推
CREATE TABLE IF NOT EXISTS positions(
  position_id     INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol          TEXT NOT NULL,
  entry_date      TEXT NOT NULL,
  entry_price     REAL NOT NULL,
  qty             INTEGER NOT NULL,
  entry_signal_id INTEGER,
  status          TEXT NOT NULL DEFAULT 'open',  -- open / closed
  exit_date       TEXT,
  exit_price      REAL,
  exit_signal_id  INTEGER,
  note            TEXT
);
CREATE INDEX IF NOT EXISTS idx_pos_open ON positions(status, symbol);

-- 审计流水：append-only（trigger 兜底；DROP TABLE 由启动检查 + 外部 digest 兜底）
CREATE TABLE IF NOT EXISTS ledger(
  seq       INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        TEXT NOT NULL,
  signal_id INTEGER,
  action    TEXT NOT NULL,   -- candidate / executed / exit / void
  payload   TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review(
  signal_id   INTEGER NOT NULL,
  horizon     INTEGER NOT NULL,   -- 1 / 5 / 20
  settle_date TEXT,
  outcome     TEXT,               -- correct / invalidated / unknown
  pnl_sign    TEXT,               -- + / - / 0 / null
  captured_ret REAL,              -- T+1 开盘 -> T+N 收盘
  overnight_gap REAL,             -- T 收盘 -> T+1 开盘（不可捕获，只记账）
  note        TEXT,
  PRIMARY KEY(signal_id, horizon)
);

CREATE TABLE IF NOT EXISTS run_log(
  run_id     TEXT PRIMARY KEY,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status     TEXT,                -- ok / failed / stopped
  detail     TEXT
);

CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger
BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;

CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger
BEGIN SELECT RAISE(ABORT,'ledger is append-only'); END;

-- ---- 纸面运行（m00448）----
-- 只记账、不产生下单指令；与生产的唯一差异是执行层：T+1 开盘价 + 真实摩擦成本。
CREATE TABLE IF NOT EXISTS paper_positions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  symbol TEXT NOT NULL,
  entry_signal_date TEXT NOT NULL,   -- T 日，出信号那天
  entry_price REAL NOT NULL,         -- T+1 开盘价
  qty INTEGER NOT NULL,              -- 整手
  entry_cost REAL NOT NULL,          -- 含 5 元最低的真实成本
  status TEXT NOT NULL DEFAULT 'open',
  exit_signal_date TEXT,
  exit_price REAL,
  exit_cost REAL,
  note TEXT
);
CREATE INDEX IF NOT EXISTS idx_pp_open ON paper_positions(status, symbol);

CREATE TABLE IF NOT EXISTS paper_journal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trade_date TEXT NOT NULL,
  symbol TEXT NOT NULL,
  signal_direction TEXT NOT NULL,   -- 系统算出来的
  signal_reason TEXT,
  would_trade TEXT NOT NULL CHECK(would_trade IN ('yes','no','unsure')),
  my_reason TEXT NOT NULL,          -- 我的理由，一句话，空字符串拒绝写入
  created_at TEXT NOT NULL DEFAULT (datetime('now','+8 hours'))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_journal ON paper_journal(trade_date, symbol);

CREATE TABLE IF NOT EXISTS paper_equity(
  trade_date TEXT PRIMARY KEY,
  cash REAL NOT NULL,
  market_value REAL NOT NULL,
  equity REAL NOT NULL,
  drawdown REAL NOT NULL
);
