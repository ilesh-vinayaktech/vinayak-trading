# ruff: noqa: E501
"""The passkey module on its own: which domain a passkey is bound to, that a challenge is single use and cannot cross purpose, person or session, and that nothing secret is ever listed."""

from datetime import UTC, datetime, timedelta

import pytest

from algo.core.clock import SimClock
from algo.data.store.migrate import migrate
from algo.portal import passkeys, sessions
from tests.support.portal import add_user
from tests.support.webauthn_soft import SoftAuthenticator

pytestmark = pytest.mark.integration
NOW = datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
URL = "http://localhost:3000"


@pytest.fixture
def env(conn):
    migrate(conn)
    clock = SimClock(NOW)
    a = add_user(conn, clock, "TRADER", "a@example.com")
    b = add_user(conn, clock, "TRADER", "b@example.com")
    token, _ = sessions.create(conn, a, now=NOW, mfa_verified=True, ip=None, user_agent=None)
    sid = sessions.lookup(conn, token, NOW).session_id
    return conn, a, b, sid


def test_a_passkey_is_bound_to_the_sites_domain_and_origin():
    assert passkeys.relying_party("https://trading.vinayaktechnocrats.com") == (
        "trading.vinayaktechnocrats.com",
        "https://trading.vinayaktechnocrats.com",
    )
    assert passkeys.relying_party("http://localhost:3000/some/path") == (
        "localhost",
        "http://localhost:3000",
    )  # the port is part of the origin, not of the id
    with pytest.raises(ValueError):
        passkeys.relying_party("not a url")


def register(conn, uid, phone=None, now=NOW):
    phone = phone or SoftAuthenticator()
    options = passkeys.registration_options(
        conn, uid, "a@example.com", "A", public_url=URL, now=now
    )
    passkeys.register(conn, uid, phone.register(options), "phone", public_url=URL, now=now)
    return phone


def test_registration_asks_for_this_phones_own_sensor_with_the_fingerprint_checked_and_skips_what_is_already_registered(
    env,
):
    conn, a, _, _ = env
    first = register(conn, a)
    options = passkeys.registration_options(conn, a, "a@example.com", "A", public_url=URL, now=NOW)
    assert options["authenticatorSelection"]["authenticatorAttachment"] == "platform"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert options["authenticatorSelection"]["residentKey"] == "discouraged"
    assert [c["id"] for c in options["excludeCredentials"]] == [first.id]


def test_a_challenge_for_one_purpose_person_or_session_cannot_be_used_for_another(env):
    conn, a, b, sid = env
    phone = register(conn, a)
    reg = passkeys.registration_options(conn, a, "a@example.com", "A", public_url=URL, now=NOW)
    # a REGISTER challenge presented as an unlock
    with pytest.raises(passkeys.PasskeyError):
        passkeys.verify_unlock(conn, a, sid, phone.assertion(reg), public_url=URL, now=NOW)
    # an UNLOCK challenge of person A presented by person B
    opts = passkeys.authentication_options(conn, a, sid, public_url=URL, now=NOW)
    with pytest.raises(passkeys.PasskeyError):
        passkeys.verify_unlock(conn, b, sid, phone.assertion(opts), public_url=URL, now=NOW)
    # and the same challenge from another session of A
    with pytest.raises(passkeys.PasskeyError):
        other = sessions.lookup(
            conn,
            sessions.create(conn, a, now=NOW, mfa_verified=True, ip=None, user_agent=None)[0],
            NOW,
        ).session_id
        passkeys.verify_unlock(conn, a, other, phone.assertion(opts), public_url=URL, now=NOW)


def test_a_challenge_expires_after_five_minutes_and_is_cleaned_up(env):
    conn, a, _, sid = env
    phone = register(conn, a)
    opts = passkeys.authentication_options(conn, a, sid, public_url=URL, now=NOW)
    with pytest.raises(passkeys.PasskeyError):
        passkeys.verify_unlock(
            conn,
            a,
            sid,
            phone.assertion(opts),
            public_url=URL,
            now=NOW + passkeys.CHALLENGE_TTL + timedelta(seconds=1),
        )
    passkeys.authentication_options(
        conn, a, sid, public_url=URL, now=NOW + timedelta(hours=1)
    )  # asking again sweeps the expired ones
    assert (
        conn.execute(
            "SELECT count(*) FROM portal_webauthn_challenge WHERE expires_at < %s",
            (NOW + timedelta(hours=1),),
        ).fetchone()[0]
        == 0
    )


def test_a_phone_whose_counter_goes_back_is_refused_as_a_possible_clone(env):
    conn, a, _, sid = env
    phone = register(conn, a)
    for n in (5, 6):
        opts = passkeys.authentication_options(conn, a, sid, public_url=URL, now=NOW)
        passkeys.verify_unlock(
            conn, a, sid, phone.assertion(opts, sign_count=n), public_url=URL, now=NOW
        )
    opts = passkeys.authentication_options(conn, a, sid, public_url=URL, now=NOW)
    with pytest.raises(passkeys.PasskeyError):
        passkeys.verify_unlock(
            conn, a, sid, phone.assertion(opts, sign_count=3), public_url=URL, now=NOW
        )  # lower than the last one seen


def test_unlocking_needs_a_registered_passkey_and_the_listing_never_holds_a_key(env):
    conn, a, b, sid = env
    with pytest.raises(passkeys.PasskeyError):
        passkeys.authentication_options(
            conn, a, sid, public_url=URL, now=NOW
        )  # nothing to unlock with
    register(conn, a)
    assert passkeys.count(conn, a) == 1 and passkeys.count(conn, b) == 0
    (row,) = passkeys.listing(conn, a)
    assert set(row) == {"id", "label", "created_at", "last_used_at"}
    assert passkeys.remove(conn, b, row["id"]) is False  # not b's to remove
    assert passkeys.remove(conn, a, "%%%not-base64") is False
    assert passkeys.remove(conn, a, row["id"]) is True and passkeys.count(conn, a) == 0
