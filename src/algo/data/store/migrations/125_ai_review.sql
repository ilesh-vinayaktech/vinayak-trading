-- AI review of a stock (2026-11-24). A language model reads PUBLIC market data about one stock (bars, levels, fundamentals, signals, headlines; never anything about the account) and says where it expects
-- the stock over the next `horizon_days` sessions, with its own confidence figure (the model's number, kept for analysis: it is NOT a calibrated probability). Every review is kept so it can be scored
-- afterwards against what the stock did; one review per stock, day, model and prompt version (asking again returns it, which also spares the rate limit).
CREATE TABLE ai_review (
  review_id      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  instrument_id  BIGINT NOT NULL REFERENCES instrument(instrument_id),
  as_of          DATE NOT NULL,                 -- the last daily bar the model saw
  model          TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  direction      TEXT NOT NULL CHECK (direction IN ('up', 'down', 'sideways')),
  confidence     SMALLINT NOT NULL CHECK (confidence BETWEEN 0 AND 100),
  horizon_days   SMALLINT NOT NULL CHECK (horizon_days BETWEEN 1 AND 60),
  summary        TEXT NOT NULL,
  detail         JSONB NOT NULL,                -- reasons, risks, what would change its mind
  facts_hash     TEXT NOT NULL,                 -- fingerprint of the data it was given (what was seen can be checked later)
  tokens         INTEGER,
  seconds        REAL,
  created_at     TIMESTAMPTZ NOT NULL,
  -- scoring, filled in once `horizon_days` sessions have passed
  scored_at      TIMESTAMPTZ,
  stock_return   NUMERIC,                       -- close-to-close over the horizon, as a fraction
  market_return  NUMERIC,                       -- NIFTY 500 over the same sessions
  hit            BOOLEAN,                       -- the direction call was right (see algo/ai_review/score.py); NULL when it could not be scored (a split in the window)
  UNIQUE (instrument_id, as_of, model, prompt_version)
);
CREATE INDEX ai_review_unscored ON ai_review (as_of) WHERE scored_at IS NULL;

-- One row per request sent to the model provider: the rate limit (40 a minute on the free tier) is counted from here, so it holds across the API, the scoring job and any second worker.
CREATE TABLE llm_call (
  call_id   BIGSERIAL PRIMARY KEY,
  called_at TIMESTAMPTZ NOT NULL,
  purpose   TEXT NOT NULL
);
CREATE INDEX llm_call_at ON llm_call (called_at);
