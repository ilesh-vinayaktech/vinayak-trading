# ruff: noqa: E501
"""The fingerprint lock: a passkey registered on the phone, and a session that the server refuses to serve until that passkey signs a fresh challenge. Enforced at the API, so a stolen cookie alone is useless."""

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from algo.core.clock import SimClock
from algo.data.store.migrate import migrate
from tests.support.portal import add_user, make_app, settings, sign_in
from tests.support.webauthn_soft import SoftAuthenticator

pytestmark = pytest.mark.integration
START = datetime(2026, 11, 23, 10, 0, tzinfo=UTC)
DATA = "/api/paper/account"  # a data route: anything but the lock's own routes


@pytest.fixture
def env(conn, pg_url, tmp_path):
    migrate(conn)
    clock = SimClock(START)
    app = make_app(pg_url, tmp_path, portal=settings(clock))
    uid = add_user(conn, clock, "TRADER", "jane@example.com")
    return conn, app, clock, uid, sign_in(app, "jane@example.com")


def register(c, phone=None, label="My phone"):
    phone = phone or SoftAuthenticator()
    options = c.post("/api/auth/passkeys/options").json()
    r = c.post("/api/auth/passkeys", json={"credential": phone.register(options), "label": label})
    assert r.status_code == 200, r.text
    return phone


def locked_app(env, after=300):
    conn, app, clock, uid, c = env
    phone = register(c)
    assert c.post("/api/auth/lock/enable", json={"after_s": after}).status_code == 200
    return conn, app, clock, uid, c, phone


def unlock(c, phone, **kw):
    options = c.post("/api/auth/unlock/options").json()
    return c.post("/api/auth/unlock", json={"credential": phone.assertion(options, **kw)})


# --- registering a passkey -------------------------------------------------------------------------------------------
def test_a_passkey_is_registered_after_signing_in_and_listed_without_any_key_material(env):
    conn, app, clock, uid, c = env
    from fastapi.testclient import TestClient

    assert TestClient(app).post("/api/auth/passkeys/options").status_code in (401, 403)
    phone = register(c, label="Jane's phone")
    got = c.get("/api/auth/lock").json()
    assert [p["label"] for p in got["passkeys"]] == ["Jane's phone"] and got["passkeys"][0][
        "id"
    ] == phone.id
    assert set(got["passkeys"][0]) == {
        "id",
        "label",
        "created_at",
        "last_used_at",
    }  # never the public key or the counter
    assert got["lock"] == {"enabled": False, "after_s": None} and got["choices"] == [
        120,
        300,
        900,
        3600,
    ]
    assert (
        conn.execute(
            "SELECT count(*) FROM portal_audit WHERE action='auth.passkey_added'"
        ).fetchone()[0]
        == 1
    )


def test_registration_is_refused_when_anything_is_off_and_a_challenge_works_once(env):
    conn, app, clock, uid, c = env
    phone = SoftAuthenticator()

    def attempt(**kw):  # a fresh challenge each time: a refused answer spends its challenge
        options = c.post("/api/auth/passkeys/options").json()
        return c.post(
            "/api/auth/passkeys", json={"credential": phone.register(options, **kw), "label": "x"}
        )

    assert attempt(origin="https://evil.example").status_code == 400  # a look-alike site
    assert attempt(user_verified=False).status_code == 400  # the sensor did not check a person
    assert attempt(challenge="AAAA" * 11).status_code == 400  # a challenge we never issued
    options = c.post("/api/auth/passkeys/options").json()
    ok = {"credential": phone.register(options), "label": "Jane's phone"}
    assert c.post("/api/auth/passkeys", json=ok).status_code == 200
    assert c.post("/api/auth/passkeys", json=ok).status_code == 400  # the challenge was spent
    stale = c.post("/api/auth/passkeys/options").json()
    clock.advance(timedelta(minutes=6))
    assert (
        c.post(
            "/api/auth/passkeys",
            json={"credential": SoftAuthenticator().register(stale), "label": "late"},
        ).status_code
        == 400
    )  # expired after five minutes
    assert (
        c.get("/api/auth/lock").json()["passkeys"][0]["label"] == "Jane's phone"
        and len(c.get("/api/auth/lock").json()["passkeys"]) == 1
    )  # only the good one was stored


# --- turning the lock on -----------------------------------------------------------------------------------------------
def test_the_lock_needs_a_passkey_and_one_of_the_offered_times(env):
    conn, app, clock, uid, c = env
    assert (
        c.post("/api/auth/lock/enable", json={"after_s": 300}).status_code == 400
    )  # nothing to unlock with
    register(c)
    assert c.post("/api/auth/lock/enable", json={"after_s": 5}).status_code == 422
    r = c.post("/api/auth/lock/enable", json={"after_s": 900})
    assert r.status_code == 200 and c.get("/api/auth/lock").json()["lock"] == {
        "enabled": True,
        "after_s": 900,
    }
    assert (
        "max-age=2592000" in r.headers["set-cookie"].lower()
    )  # a locked session may live 30 days: the fingerprint, not a timeout, protects it


# --- the lock ------------------------------------------------------------------------------------------------------------
def test_away_longer_than_the_chosen_time_locks_the_session_and_only_the_unlock_routes_answer(env):
    conn, app, clock, uid, c, phone = locked_app(env, after=300)
    assert c.get(DATA).status_code != 423  # in use: not locked
    clock.advance(timedelta(minutes=4))
    assert c.get(DATA).status_code != 423  # away, but not long enough
    clock.advance(timedelta(minutes=6))  # now away 6 minutes since the last request
    r = c.get(DATA)
    assert r.status_code == 423 and r.json()["detail"] == "locked"
    assert (
        c.get(DATA).status_code == 423
    )  # and it stays locked: asking again does not count as being back
    me = c.get("/api/auth/me").json()["user"]
    assert (
        me["locked"] is True and "permissions" not in me and "email" not in me
    )  # a locked session shows only who it is for
    assert c.get("/api/auth/lock").status_code == 423  # even its own settings are behind the lock
    assert c.post("/api/auth/passkeys/options").status_code == 423


def test_unlocking_with_the_fingerprint_gives_the_session_back_and_a_signature_works_once(env):
    conn, app, clock, uid, c, phone = locked_app(env)
    clock.advance(timedelta(minutes=10))
    assert c.get(DATA).status_code == 423
    options = c.post("/api/auth/unlock/options").json()
    cred = phone.assertion(options)
    assert c.post("/api/auth/unlock", json={"credential": cred}).status_code == 200
    assert (
        c.get(DATA).status_code != 423 and c.get("/api/auth/me").json()["user"]["locked"] is False
    )
    assert (
        conn.execute("SELECT sign_count FROM portal_passkey").fetchone()[0] == 1
    )  # the device's counter is kept
    clock.advance(timedelta(minutes=10))
    assert c.get(DATA).status_code == 423  # away again: locked again
    assert (
        c.post("/api/auth/unlock", json={"credential": cred}).status_code == 401
    )  # the old signature is a replay
    assert unlock(c, phone).status_code == 200


def test_an_unlock_that_is_wrong_in_any_way_fails_and_five_failures_end_the_session(env):
    conn, app, clock, uid, c, phone = locked_app(env)
    clock.advance(timedelta(minutes=10))
    thief = (
        SoftAuthenticator()
    )  # a different key, as if the cookie were stolen and an attacker brought their own passkey
    attempts = [
        dict(user_verified=False),  # the sensor did not verify a person
        dict(origin="https://evil.example"),
        dict(key=ec.generate_private_key(ec.SECP256R1())),  # signed with the wrong key
    ]
    for kw in attempts:
        assert unlock(c, phone, **kw).status_code == 401, kw
    assert c.get(DATA).status_code == 423  # still locked
    assert (
        unlock(c, thief).status_code == 401
    )  # a credential that was never registered for this user
    assert c.get("/api/auth/me").status_code == 200
    assert unlock(c, phone, user_verified=False).status_code == 401  # the fifth failure
    assert (
        c.get("/api/auth/me").status_code == 401
    )  # the session is gone: back to the password and the second factor
    assert (
        conn.execute(
            "SELECT count(*) FROM portal_audit WHERE action='auth.unlock_failed'"
        ).fetchone()[0]
        == 5
    )


def test_an_unlock_challenge_belongs_to_the_session_that_asked_for_it(env):
    conn, app, clock, uid, c, phone = locked_app(env)
    other = sign_in(app, "jane@example.com")  # a second session of the same person
    other.post("/api/auth/lock/enable", json={"after_s": 300})
    clock.advance(timedelta(minutes=10))
    options = c.post("/api/auth/unlock/options").json()
    cred = phone.assertion(options)
    assert (
        other.post("/api/auth/unlock", json={"credential": cred}).status_code == 401
    )  # a challenge from one session cannot unlock another
    assert c.post("/api/auth/unlock", json={"credential": cred}).status_code == 200


def test_the_lock_can_be_taken_now_and_a_locked_session_can_still_sign_out(env):
    conn, app, clock, uid, c, phone = locked_app(env, after=3600)
    assert c.post("/api/auth/lock").status_code == 200
    assert c.get(DATA).status_code == 423  # locked at once, not after an hour
    assert (
        c.post("/api/auth/logout").status_code == 200
    )  # the way out when the fingerprint will not work
    assert c.get("/api/auth/me").status_code == 401


def test_without_the_lock_a_session_behaves_as_before_and_with_it_survives_days_of_idle(env):
    conn, app, clock, uid, c = env
    assert c.post("/api/auth/lock").status_code == 400  # nothing to lock with the lock off
    other = sign_in(app, "jane@example.com")
    register(c)
    c.post("/api/auth/lock/enable", json={"after_s": 300})
    clock.advance(timedelta(days=3))
    assert (
        other.get("/api/auth/me").status_code == 401
    )  # the ordinary session timed out after 30 idle minutes
    assert (
        c.get("/api/auth/me").status_code == 200
    )  # the locked one is still there, behind its lock


def test_removing_the_last_passkey_turns_the_lock_off_and_nobody_else_can_remove_yours(env):
    conn, app, clock, uid, c, phone = locked_app(env)
    mallory_uid = add_user(conn, SimClock(START), "TRADER", "mallory@example.com")
    m = sign_in(app, "mallory@example.com")
    assert m.delete(f"/api/auth/passkeys/{phone.id}").status_code == 404
    assert c.delete(f"/api/auth/passkeys/{phone.id}").status_code == 200
    assert c.get("/api/auth/lock").json() == {
        "passkeys": [],
        "lock": {"enabled": False, "after_s": None},
        "choices": [120, 300, 900, 3600],
    }
    clock.advance(timedelta(minutes=30))
    assert (
        c.get(DATA).status_code != 423
    )  # no passkey left to unlock with, so no lock to be stuck behind
    assert mallory_uid != uid


def test_the_lock_can_be_turned_off_again(env):
    conn, app, clock, uid, c, phone = locked_app(env, after=300)
    assert c.post("/api/auth/lock/disable").status_code == 200
    assert c.get("/api/auth/lock").json()["lock"] == {"enabled": False, "after_s": None}
    clock.advance(
        timedelta(minutes=20)
    )  # away for four times the old lock time, but under an ordinary session's 30 minutes
    assert c.get(DATA).status_code != 423
    assert c.get("/api/auth/me").json()["user"]["locked"] is False
    assert c.post("/api/auth/lock").status_code == 400  # nothing to lock with the lock off
    clock.advance(timedelta(minutes=40))
    assert (
        c.get("/api/auth/me").status_code == 401
    )  # and it times out like any ordinary session again
