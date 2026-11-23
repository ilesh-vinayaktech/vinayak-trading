-- The rise-odds basket signal (rule D, frozen 2026-11-22; algo/market/rise_tilt.py, research in scripts/study_rise_odds_tilt.py): a BUY / HOLD / SELL call per held stock.
-- Weekly (the first session of each ISO week): hold the stocks whose rise-odds rank is 95 or more, and keep a held stock while its rank stays at 80 or more; equal weight.
-- The rule is stateful across the stocks, so the table is remade whole each night from the stored rise odds. Only stocks held (or bought or sold that day) have a row.
CREATE TABLE rise_tilt_signal (
  day           DATE     NOT NULL,           -- IST trading day the call is as of (known at that day's close; acted on at the next open)
  instrument_id BIGINT   NOT NULL,
  action        TEXT     NOT NULL CHECK (action IN ('BUY', 'HOLD', 'SELL')),
  pct           REAL     CHECK (pct BETWEEN 0 AND 100), -- the stock's rise-odds rank that day (100 = the most likely to beat the median stock); null when it was not scored
  in_position   BOOLEAN  NOT NULL,           -- held after this day's decision
  entry_day     DATE,                        -- the day the held position was bought (null on SELL)
  rule_version  TEXT     NOT NULL,           -- 'tilt1'
  PRIMARY KEY (day, instrument_id)
);
CREATE INDEX rise_tilt_signal_instrument ON rise_tilt_signal (instrument_id, day);
