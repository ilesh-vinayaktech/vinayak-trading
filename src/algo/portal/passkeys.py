# ruff: noqa: E501
"""Passkeys for the fingerprint lock (WebAuthn). A person registers a passkey on their phone: the phone keeps the private key and checks the fingerprint before every signature; the server keeps only the
PUBLIC key. To unlock a session the server issues a one-time challenge bound to that session, the phone signs it after a fingerprint check, and the signature is verified here (key, origin, relying-party id,
user verification, and a sign counter that must not go back). The cryptography is the `webauthn` library's; this module owns the challenges, the storage and the rules."""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import psycopg
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

CHALLENGE_TTL = timedelta(minutes=5)
RP_NAME = "Vinayak Trading Research Console"


class PasskeyError(ValueError):
    """The registration or unlock was not accepted. The message is safe to show; it never says which check failed."""


def relying_party(public_url: str) -> tuple[str, str]:
    """(relying-party id, origin) from the site's public URL: the passkey is bound to this domain and works nowhere else."""
    u = urlsplit(public_url)
    if not u.hostname:
        raise ValueError(f"not a URL with a host: {public_url!r}")
    return u.hostname, f"{u.scheme}://{u.netloc}"


def _challenge_of(credential: dict[str, Any]) -> bytes:
    """The challenge the phone signed, read from its clientDataJSON (the library then checks it is the one we expect)."""
    raw = credential["response"]["clientDataJSON"]
    data = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    return base64url_to_bytes(data["challenge"])


def _issue(
    conn: psycopg.Connection,
    user_id: UUID,
    purpose: str,
    session_id: UUID | None,
    challenge: bytes,
    now: datetime,
) -> None:
    conn.execute("DELETE FROM portal_webauthn_challenge WHERE expires_at < %s", (now,))
    conn.execute(
        "INSERT INTO portal_webauthn_challenge (challenge, user_id, purpose, session_id, expires_at) VALUES (%s,%s,%s,%s,%s)",
        (challenge, user_id, purpose, session_id, now + CHALLENGE_TTL),
    )


def _consume(
    conn: psycopg.Connection,
    challenge: bytes,
    user_id: UUID,
    purpose: str,
    session_id: UUID | None,
    now: datetime,
) -> None:
    """Single use: the row is deleted whether or not the signature then checks out. A challenge for another person, purpose or session finds nothing."""
    row = conn.execute(
        "DELETE FROM portal_webauthn_challenge WHERE challenge=%s AND user_id=%s AND purpose=%s AND session_id IS NOT DISTINCT FROM %s AND expires_at > %s RETURNING 1",
        (challenge, user_id, purpose, session_id, now),
    ).fetchone()
    if row is None:
        raise PasskeyError("That request is no longer valid. Start again.")


def registration_options(
    conn: psycopg.Connection,
    user_id: UUID,
    email: str,
    display_name: str,
    *,
    public_url: str,
    now: datetime,
) -> dict[str, Any]:
    rp_id, _ = relying_party(public_url)
    have = [
        PublicKeyCredentialDescriptor(id=bytes(r[0]))
        for r in conn.execute(
            "SELECT credential_id FROM portal_passkey WHERE user_id=%s", (user_id,)
        ).fetchall()
    ]
    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_id=user_id.bytes,
        user_name=email,
        user_display_name=display_name,
        exclude_credentials=have,  # the same phone is not registered twice
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,  # this phone's own sensor, not a USB key
            resident_key=ResidentKeyRequirement.DISCOURAGED,  # device-bound, not a synced passkey
            user_verification=UserVerificationRequirement.REQUIRED,  # the fingerprint (or the phone's screen lock) must be checked
        ),
    )
    _issue(conn, user_id, "REGISTER", None, options.challenge, now)
    return json.loads(options_to_json(options))  # type: ignore[no-any-return]


def register(
    conn: psycopg.Connection,
    user_id: UUID,
    credential: dict[str, Any],
    label: str,
    *,
    public_url: str,
    now: datetime,
) -> None:
    rp_id, origin = relying_party(public_url)
    try:
        challenge = _challenge_of(credential)
    except (KeyError, TypeError, ValueError) as e:
        raise PasskeyError("That request is not valid.") from e
    _consume(conn, challenge, user_id, "REGISTER", None, now)
    try:
        v = verify_registration_response(
            credential=credential,
            expected_challenge=challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=True,
        )
    except Exception as e:  # noqa: BLE001  the library raises many kinds; none of them may leak which check failed
        raise PasskeyError("The phone's answer was not accepted.") from e
    transports = [
        str(t)
        for t in (credential.get("response", {}).get("transports") or [])
        if isinstance(t, str)
    ][:6]
    conn.execute(
        "INSERT INTO portal_passkey (credential_id, user_id, public_key, sign_count, transports, label, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (
            v.credential_id,
            user_id,
            v.credential_public_key,
            v.sign_count,
            transports,
            label.strip()[:60] or "This phone",
            now,
        ),
    )


def authentication_options(
    conn: psycopg.Connection, user_id: UUID, session_id: UUID, *, public_url: str, now: datetime
) -> dict[str, Any]:
    rp_id, _ = relying_party(public_url)
    allow = [
        PublicKeyCredentialDescriptor(id=bytes(r[0]))
        for r in conn.execute(
            "SELECT credential_id FROM portal_passkey WHERE user_id=%s", (user_id,)
        ).fetchall()
    ]
    if not allow:
        raise PasskeyError("No passkey is registered.")
    options = generate_authentication_options(
        rp_id=rp_id, allow_credentials=allow, user_verification=UserVerificationRequirement.REQUIRED
    )
    _issue(conn, user_id, "UNLOCK", session_id, options.challenge, now)
    return json.loads(options_to_json(options))  # type: ignore[no-any-return]


def verify_unlock(
    conn: psycopg.Connection,
    user_id: UUID,
    session_id: UUID,
    credential: dict[str, Any],
    *,
    public_url: str,
    now: datetime,
) -> None:
    rp_id, origin = relying_party(public_url)
    try:
        challenge = _challenge_of(credential)
        cred_id = base64url_to_bytes(credential["rawId"])
    except (KeyError, TypeError, ValueError) as e:
        raise PasskeyError("That request is not valid.") from e
    _consume(conn, challenge, user_id, "UNLOCK", session_id, now)
    row = conn.execute(
        "SELECT public_key, sign_count FROM portal_passkey WHERE credential_id=%s AND user_id=%s",
        (cred_id, user_id),
    ).fetchone()
    if row is None:
        raise PasskeyError("That passkey is not registered for you.")
    try:
        v = verify_authentication_response(
            credential=credential, expected_challenge=challenge, expected_rp_id=rp_id, expected_origin=origin,
            credential_public_key=bytes(row[0]), credential_current_sign_count=int(row[1]), require_user_verification=True,
        )  # fmt: skip
    except Exception as e:  # noqa: BLE001
        raise PasskeyError("The phone's answer was not accepted.") from e
    conn.execute(
        "UPDATE portal_passkey SET sign_count=%s, last_used_at=%s WHERE credential_id=%s",
        (v.new_sign_count, now, cred_id),
    )


def listing(conn: psycopg.Connection, user_id: UUID) -> list[dict[str, Any]]:
    """What a person may see of their passkeys: a name and dates. Never the key or the counter."""
    return [
        {
            "id": bytes_to_base64url(bytes(r[0])),
            "label": r[1],
            "created_at": r[2].isoformat(),
            "last_used_at": None if r[3] is None else r[3].isoformat(),
        }
        for r in conn.execute(
            "SELECT credential_id, label, created_at, last_used_at FROM portal_passkey WHERE user_id=%s ORDER BY created_at",
            (user_id,),
        ).fetchall()
    ]


def remove(conn: psycopg.Connection, user_id: UUID, credential_id: str) -> bool:
    try:
        raw = base64url_to_bytes(credential_id)
    except ValueError:
        return False
    return (
        conn.execute(
            "DELETE FROM portal_passkey WHERE credential_id=%s AND user_id=%s", (raw, user_id)
        ).rowcount
        == 1
    )


def count(conn: psycopg.Connection, user_id: UUID) -> int:
    row = conn.execute(
        "SELECT count(*) FROM portal_passkey WHERE user_id=%s", (user_id,)
    ).fetchone()
    return int(row[0]) if row else 0
