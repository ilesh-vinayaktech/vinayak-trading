-- The momentum x delivery signal: a BUY / HOLD / SELL call per held stock from a frozen rule (algo/market/momentum_signal.py, research in scripts/study_mom_delivery.py).
-- Monthly: the best by rank(12-1 month return) + rank(60-session delivery %) fill 20 slots; a held stock is sold after its first close under its 100-session average.
-- The rule is stateful across all stocks, so the table is remade whole each night. Only stocks held (or bought or sold that day) have a row; a flat stock has none.
CREATE TABLE momentum_signal (
  day           DATE     NOT NULL,           -- IST trading day the call is as of (known at that day's close; acted on at the next open)
  instrument_id BIGINT   NOT NULL,
  action        TEXT     NOT NULL CHECK (action IN ('BUY', 'HOLD', 'SELL')),
  score         REAL,                        -- the composite score on the BUY day (null otherwise)
  rank_pct      REAL     CHECK (rank_pct BETWEEN 0 AND 100), -- where it ranked among the day's scored stocks on the BUY day (100 = the best)
  in_position   BOOLEAN  NOT NULL,           -- held after this day's decision
  entry_day     DATE,                        -- the day the held position was bought (null on SELL)
  rule_version  TEXT     NOT NULL,           -- 'momdel1'
  PRIMARY KEY (day, instrument_id)
);
CREATE INDEX momentum_signal_instrument ON momentum_signal (instrument_id, day);
