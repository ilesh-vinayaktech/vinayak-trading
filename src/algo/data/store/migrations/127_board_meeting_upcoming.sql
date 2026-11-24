-- Board meetings NSE companies have announced (2026-11-24): results, dividends, buy-backs and fund raising a few days to weeks ahead. Information for the order screens and stock notes
-- (a results meeting is a gap risk), kept apart from the price tables and REPLACED whole by each daily load so a moved meeting leaves no stale copy.
CREATE TABLE board_meeting_upcoming (
  instrument_id BIGINT NOT NULL REFERENCES instrument(instrument_id),
  meeting_date  DATE NOT NULL,
  kind          TEXT NOT NULL CHECK (kind IN ('results', 'meeting')),
  purpose       TEXT NOT NULL,
  description   TEXT NOT NULL DEFAULT '',
  announced_at  TIMESTAMPTZ,
  fetched_at    TIMESTAMPTZ NOT NULL,
  PRIMARY KEY (instrument_id, meeting_date, purpose)
);
CREATE INDEX board_meeting_upcoming_by_date ON board_meeting_upcoming (meeting_date);
