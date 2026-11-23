# ruff: noqa: E501
"""Server-side sessions. The browser holds an opaque random token in a cookie; the database holds only its SHA-256, so a
database leak does not hand out live sessions. Idle and absolute lifetimes are enforced on every lookup."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import psycopg

IDLE = timedelta(minutes=30)
ABSOLUTE = timedelta(hours=12)
LOCK_CHOICES = (
    120,
    300,
    900,
    3600,
)  # seconds away before the app lock engages (the first is "when I leave": the app also locks itself at once)
LOCKED_IDLE = timedelta(
    days=14
)  # a session under an app lock is protected by the fingerprint, not by a short timeout, so it may live long
LOCKED_ABSOLUTE = timedelta(days=30)
MAX_UNLOCK_FAILURES = 5
TOUCH_EVERY = timedelta(seconds=60)  # last_seen is written at most once a minute per session


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Session:
    session_id: UUID
    user_id: UUID
    email: str
    display_name: str
    role: str
    mfa_verified: bool
    totp_enabled: bool
    must_change_password: bool
    csrf_token_hash: str
    expires_at: datetime
    locked: bool = False
    app_lock_after_s: int | None = None


def create(
    conn: psycopg.Connection,
    user_id: UUID,
    *,
    now: datetime,
    mfa_verified: bool,
    ip: str | None,
    user_agent: str | None,
) -> tuple[str, str]:
    """(session token, csrf token): both are shown to the browser once and never stored in clear."""
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO portal_session (token_hash, user_id, csrf_token_hash, mfa_verified, created_at, last_seen_at, expires_at, ip, user_agent)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            digest(token),
            user_id,
            digest(csrf),
            mfa_verified,
            now,
            now,
            now + ABSOLUTE,
            ip,
            (user_agent or "")[:300] or None,
        ),
    )
    return token, csrf


def lookup(conn: psycopg.Connection, token: str, now: datetime) -> Session | None:
    row = conn.execute(
        "SELECT s.session_id, s.user_id, u.email, u.display_name, u.role, s.mfa_verified, u.totp_enabled,"
        " u.must_change_password, s.csrf_token_hash, s.expires_at, s.last_seen_at, s.app_lock_after_s, s.locked_at"
        " FROM portal_session s JOIN portal_user u USING (user_id)"
        " WHERE s.token_hash=%s AND s.revoked_at IS NULL AND u.status='ACTIVE' AND s.expires_at > %s"
        " AND s.last_seen_at > %s - CASE WHEN s.app_lock_after_s IS NULL THEN %s::interval ELSE %s::interval END",
        (digest(token), now, now, IDLE, LOCKED_IDLE),
    ).fetchone()
    if row is None:
        return None
    last_seen, after, locked_at = row[10], row[11], row[12]
    locked = locked_at is not None
    if after is not None and not locked and now - last_seen >= timedelta(seconds=after):
        conn.execute(
            "UPDATE portal_session SET locked_at=%s WHERE session_id=%s", (now, row[0])
        )  # away too long: it stays locked until the passkey unlocks it
        locked = True
    if not locked and now - last_seen >= TOUCH_EVERY:
        conn.execute("UPDATE portal_session SET last_seen_at=%s WHERE session_id=%s", (now, row[0]))
    return Session(
        row[0], row[1], row[2], row[3], row[4], row[5], row[6], row[7], row[8], row[9],
        locked=locked, app_lock_after_s=after,
    )  # fmt: skip


def enable_app_lock(
    conn: psycopg.Connection, session_id: UUID, after_s: int, now: datetime
) -> None:
    if after_s not in LOCK_CHOICES:
        raise ValueError(f"after_s must be one of {LOCK_CHOICES}")
    conn.execute(
        "UPDATE portal_session SET app_lock_after_s=%s, locked_at=NULL, unlock_failures=0, last_seen_at=%s, expires_at=%s WHERE session_id=%s",
        (after_s, now, now + LOCKED_ABSOLUTE, session_id),
    )


def disable_app_lock(conn: psycopg.Connection, session_id: UUID, now: datetime) -> None:
    """Back to an ordinary session: the short idle timeout applies again from now, and its absolute life is shortened to what an ordinary session gets."""
    conn.execute(
        "UPDATE portal_session SET app_lock_after_s=NULL, locked_at=NULL, unlock_failures=0, last_seen_at=%s, expires_at=LEAST(expires_at, %s) WHERE session_id=%s",
        (now, now + ABSOLUTE, session_id),
    )


def lock_now(conn: psycopg.Connection, session_id: UUID, now: datetime) -> bool:
    """Lock at once (the app was left). False when the session has no app lock to apply."""
    return (
        conn.execute(
            "UPDATE portal_session SET locked_at=COALESCE(locked_at, %s) WHERE session_id=%s AND app_lock_after_s IS NOT NULL",
            (now, session_id),
        ).rowcount
        == 1
    )


def unlock(conn: psycopg.Connection, session_id: UUID, now: datetime) -> None:
    conn.execute(
        "UPDATE portal_session SET locked_at=NULL, unlock_failures=0, last_seen_at=%s WHERE session_id=%s",
        (now, session_id),
    )


def record_unlock_failure(conn: psycopg.Connection, session_id: UUID, now: datetime) -> int:
    """Count a failed unlock; at MAX_UNLOCK_FAILURES the session is ended, so only the password and the second factor can start another. Returns the count."""
    n = conn.execute(
        "UPDATE portal_session SET unlock_failures=unlock_failures+1 WHERE session_id=%s RETURNING unlock_failures",
        (session_id,),
    ).fetchone()
    count = int(n[0]) if n else MAX_UNLOCK_FAILURES
    if count >= MAX_UNLOCK_FAILURES:
        revoke(conn, session_id, now)
    return count


def drop_app_lock_for_user(conn: psycopg.Connection, user_id: UUID, now: datetime) -> None:
    """No passkey is left to unlock with: every one of the person's sessions leaves the lock rather than being stuck behind it."""
    conn.execute(
        "UPDATE portal_session SET app_lock_after_s=NULL, locked_at=NULL, unlock_failures=0, last_seen_at=%s, expires_at=LEAST(expires_at, %s) WHERE user_id=%s AND revoked_at IS NULL",
        (now, now + ABSOLUTE, user_id),
    )


def csrf_ok(session: Session, provided: str | None) -> bool:
    return bool(provided) and hmac.compare_digest(digest(provided or ""), session.csrf_token_hash)


def revoke(conn: psycopg.Connection, session_id: UUID, now: datetime) -> None:
    conn.execute(
        "UPDATE portal_session SET revoked_at=%s WHERE session_id=%s AND revoked_at IS NULL",
        (now, session_id),
    )


def revoke_user_sessions(
    conn: psycopg.Connection, user_id: UUID, now: datetime, *, keep: UUID | None = None
) -> int:
    return conn.execute(
        "UPDATE portal_session SET revoked_at=%s WHERE user_id=%s AND revoked_at IS NULL AND session_id IS DISTINCT FROM %s",
        (now, user_id, keep),
    ).rowcount


def active_for(conn: psycopg.Connection, user_id: UUID, now: datetime) -> list[dict[str, object]]:
    rows = conn.execute(
        "SELECT session_id, created_at, last_seen_at, expires_at, ip, user_agent FROM portal_session"
        " WHERE user_id=%s AND revoked_at IS NULL AND expires_at > %s AND last_seen_at > %s ORDER BY created_at DESC",
        (user_id, now, now - IDLE),
    ).fetchall()
    keys = ("session_id", "created_at", "last_seen_at", "expires_at", "ip", "user_agent")
    return [dict(zip(keys, r, strict=True)) for r in rows]
