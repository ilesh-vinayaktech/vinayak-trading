-- The fingerprint lock (2026-11-23). A person registers a passkey on their phone (WebAuthn; the phone checks the fingerprint). A session can then be put under an app lock: after a chosen time away, or when the
-- app asks, the server refuses every request except the unlock ones until the passkey signs a fresh challenge. Only the PUBLIC key is stored.
CREATE TABLE portal_passkey (
  credential_id BYTEA PRIMARY KEY,
  user_id       UUID NOT NULL REFERENCES portal_user(user_id),
  public_key    BYTEA NOT NULL,
  sign_count    BIGINT NOT NULL DEFAULT 0,
  transports    TEXT[] NOT NULL DEFAULT '{}',
  label         TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 60),
  created_at    TIMESTAMPTZ NOT NULL,
  last_used_at  TIMESTAMPTZ
);
CREATE INDEX portal_passkey_user ON portal_passkey (user_id);

-- One-time challenges. An unlock challenge belongs to the session that asked for it, so another session cannot use it.
CREATE TABLE portal_webauthn_challenge (
  challenge  BYTEA PRIMARY KEY,
  user_id    UUID NOT NULL REFERENCES portal_user(user_id),
  purpose    TEXT NOT NULL CHECK (purpose IN ('REGISTER', 'UNLOCK')),
  session_id UUID REFERENCES portal_session(session_id),
  expires_at TIMESTAMPTZ NOT NULL
);

ALTER TABLE portal_session
  ADD COLUMN app_lock_after_s INTEGER CHECK (app_lock_after_s IN (120, 300, 900, 3600)),  -- NULL: no lock on this session
  ADD COLUMN locked_at        TIMESTAMPTZ,                                                 -- set: locked until the passkey unlocks it
  ADD COLUMN unlock_failures  SMALLINT NOT NULL DEFAULT 0;
