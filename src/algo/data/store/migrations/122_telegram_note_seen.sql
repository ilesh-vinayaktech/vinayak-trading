-- What each linked chat was last told about a watched stock's Notes (the chips on the chart and watchlist), so the bot can say when they change.
-- seen maps a note's identity to its text; the first look at a stock only records it (no alert), and a row goes when the stock leaves the watchlist.
CREATE TABLE telegram_note_seen (
  chat_id       BIGINT NOT NULL,
  instrument_id BIGINT NOT NULL REFERENCES instrument(instrument_id),
  seen          JSONB NOT NULL,
  alerted_at    TIMESTAMPTZ,
  checked_at    TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (chat_id, instrument_id)
);
