-- One Telegram chat per portal user, linked by a one-time token the user starts from the portal (purpose TELEGRAM).
-- telegram_sent remembers which order events were already pushed, so a restart never repeats an alert.
ALTER TABLE portal_token DROP CONSTRAINT portal_token_purpose_check;
ALTER TABLE portal_token ADD CONSTRAINT portal_token_purpose_check CHECK (purpose IN ('INVITE', 'RESET', 'TELEGRAM'));

CREATE TABLE telegram_link (
  user_id   UUID PRIMARY KEY REFERENCES portal_user(user_id),
  chat_id   BIGINT NOT NULL UNIQUE,
  linked_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE telegram_sent (
  ref     TEXT PRIMARY KEY,  -- '<order_id>:<status>'
  sent_at TIMESTAMPTZ NOT NULL
);
