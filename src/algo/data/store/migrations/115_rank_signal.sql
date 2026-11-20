-- The rank signal: a daily BUY / HOLD / WATCH / SELL call from a frozen rule (algo/market/rank_signal.py, research in scripts/study_fresh_technical.py).
-- A model ranks the day's liquid stocks by their expected 20-session return against the others; the best not held are bought until 20 are held, and a held
-- stock is sold after two closes in a row outside the top 25% (or out of the universe). Walk-forward: a year's model saw only rows before that year.
CREATE TABLE rank_signal_model (
  version      TEXT        PRIMARY KEY,      -- 'rank1-2025': the rule and the year it scores
  scores_year  INTEGER     NOT NULL UNIQUE,
  train_before DATE        NOT NULL,         -- trained on rows dated before this day (1 January less 22 sessions)
  trained_at   TIMESTAMPTZ NOT NULL,
  n_rows       INTEGER     NOT NULL,
  features     TEXT[]      NOT NULL,         -- the feature names, in the order the model was fitted on
  payload      BYTEA       NOT NULL,         -- the LightGBM model as text; read back only after its hash matches
  sha256       TEXT        NOT NULL
);
CREATE TABLE rank_signal (
  day           DATE     NOT NULL,           -- IST trading day the call is as of (made the next morning, once the US close is in; acted on at the next open)
  instrument_id BIGINT   NOT NULL,
  score         REAL,                        -- the model's score (null: a held stock that left the liquid universe)
  rank_pct      REAL     CHECK (rank_pct BETWEEN 0 AND 100), -- where the score ranks among the day's stocks (100 = the best); null as above
  action        TEXT     NOT NULL CHECK (action IN ('BUY', 'HOLD', 'WATCH', 'SELL', 'NONE')),
  in_position   BOOLEAN  NOT NULL,           -- held after this day's decision
  entry_day     DATE,                        -- the day the held position was bought (null while flat)
  sell_signals  SMALLINT NOT NULL CHECK (sell_signals >= 0), -- sell signals in a row so far (2 = SELL)
  model_version TEXT     NOT NULL REFERENCES rank_signal_model (version),
  PRIMARY KEY (day, instrument_id)
);
CREATE INDEX rank_signal_instrument ON rank_signal (instrument_id, day);
