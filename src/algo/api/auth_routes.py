# ruff: noqa: E501
"""Sign-in, sign-out and the signed-in user's own security settings."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from algo.api.security import CSRF_COOKIE, CurrentUser, PortalSettings, Principal, WConn, client_ip
from algo.portal import accounts, audit, passkeys, sessions, users
from algo.portal.passwords import PasswordPolicyError
from algo.portal.rbac import permissions_of

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(
        max_length=256
    )  # bounded so a huge value cannot be used to burn hashing time
    totp_code: str | None = Field(default=None, max_length=32)


class PasswordBody(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


class ForgotBody(BaseModel):
    email: str = Field(max_length=254)


class TokenPasswordBody(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(max_length=256)


class CodeBody(BaseModel):
    code: str = Field(max_length=32)


class PasskeyBody(BaseModel):
    credential: dict[str, Any]
    label: str = Field(default="This phone", max_length=60)


class UnlockBody(BaseModel):
    credential: dict[str, Any]


class LockBody(BaseModel):
    after_s: Literal[
        120, 300, 900, 3600
    ]  # seconds away before the lock engages; must match sessions.LOCK_CHOICES


def user_payload(p: Principal) -> dict[str, Any]:
    s = p.session
    if (
        s.locked
    ):  # a session under the app lock shows only who it is for: no address, no permissions
        return {"id": str(s.user_id), "name": s.display_name, "locked": True}
    return {
        "id": str(s.user_id),
        "email": s.email,
        "name": s.display_name,
        "role": s.role,
        "permissions": sorted(p.permissions),
        "mfa_enabled": s.totp_enabled,
        "enrolment_required": p.enrolment_required,
        "must_change_password": s.must_change_password,
        "locked": False,
    }


def _set_cookies(
    response: Response,
    settings: PortalSettings,
    token: str,
    csrf: str,
    *,
    locked_life: bool = False,
) -> None:
    """`locked_life`: a session under the app lock lives as long as the lock allows (the fingerprint protects it), not 12 hours."""
    life = int((sessions.LOCKED_ABSOLUTE if locked_life else sessions.ABSOLUTE).total_seconds())
    response.set_cookie(
        settings.cookie_name,
        token,
        max_age=life,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    # readable by the page's script so it can echo the value in a header; useless to another site
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=life,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/login")
def login(body: LoginBody, request: Request, response: Response, conn: WConn) -> dict[str, Any]:
    st: PortalSettings = request.app.state.portal
    now = st.clock.now()
    r = accounts.authenticate(
        conn,
        st.hasher,
        st.ring,
        email=body.email,
        password=body.password,
        totp_code=body.totp_code,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
        now=now,
    )
    conn.commit()  # keep the attempt record and audit entry even when the answer below is an error
    if r.status == "blocked":
        raise HTTPException(
            429, "Too many attempts. Try again in a few minutes.", headers={"Retry-After": "900"}
        )
    if r.status == "mfa_required":
        return {"mfa_required": True}
    if r.status == "mfa_invalid":
        raise HTTPException(401, "That code is not valid.")
    if r.status != "ok" or r.token is None or r.csrf is None:
        raise HTTPException(401, "Invalid email or password.")
    _set_cookies(response, st, r.token, r.csrf)
    s = sessions.lookup(conn, r.token, now)
    assert s is not None
    return {
        "user": user_payload(
            Principal(s, permissions_of(s.role), accounts.needs_enrolment(s.role, s.totp_enabled))
        )
    }


@router.post("/logout")
def logout(request: Request, response: Response, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    sessions.revoke(conn, who.session.session_id, st.clock.now())
    audit.record(
        conn,
        now=st.clock.now(),
        action="auth.logout",
        actor_user_id=who.session.user_id,
        actor_label=who.session.email,
        ip=client_ip(request),
    )
    response.delete_cookie(st.cookie_name, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(who: CurrentUser) -> dict[str, Any]:
    return {"user": user_payload(who)}


@router.post("/password")
def change_password(
    body: PasswordBody, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    try:
        accounts.change_password(
            conn,
            st.hasher,
            user_id=who.session.user_id,
            current=body.current,
            new=body.new,
            now=st.clock.now(),
            keep_session=who.session.session_id,
        )
    except (accounts.AccountError, PasswordPolicyError) as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": True}


@router.post("/mfa/enrol")
def mfa_enrol(request: Request, who: CurrentUser, conn: WConn) -> dict[str, str]:
    st: PortalSettings = request.app.state.portal
    try:
        secret, uri = accounts.begin_mfa_enrolment(conn, st.ring, user_id=who.session.user_id)
    except accounts.AccountError as e:
        raise HTTPException(409, str(e)) from e
    return {"secret": secret, "uri": uri}


@router.post("/mfa/confirm")
def mfa_confirm(
    body: CodeBody, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, list[str]]:
    st: PortalSettings = request.app.state.portal
    try:
        codes = accounts.confirm_mfa(
            conn, st.ring, user_id=who.session.user_id, code=body.code, now=st.clock.now()
        )
    except accounts.AccountError as e:
        raise HTTPException(422, str(e)) from e
    return {"recovery_codes": codes}


@router.get("/sessions")
def list_sessions(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    st: PortalSettings = request.app.state.portal
    rows = sessions.active_for(conn, who.session.user_id, st.clock.now())
    return {
        "sessions": [
            {
                **{k: (str(v) if k == "session_id" else v) for k, v in r.items()},
                "current": r["session_id"] == who.session.session_id,
            }
            for r in rows
        ]
    }


@router.delete("/sessions/{session_id}")
def end_session(
    session_id: UUID, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    owned = conn.execute(
        "SELECT 1 FROM portal_session WHERE session_id=%s AND user_id=%s",
        (session_id, who.session.user_id),
    ).fetchone()
    if owned is None:
        raise HTTPException(
            404, "No such session"
        )  # also what another user's session id looks like
    sessions.revoke(conn, session_id, st.clock.now())
    audit.record(
        conn,
        now=st.clock.now(),
        action="auth.session_revoked",
        actor_user_id=who.session.user_id,
        target_type="session",
        target_id=str(session_id),
    )
    return {"ok": True}


@router.post("/forgot")
def forgot_password(body: ForgotBody, request: Request, conn: WConn) -> dict[str, bool]:
    """Always the same answer, so it cannot be used to find out who has an account."""
    st: PortalSettings = request.app.state.portal
    users.request_reset(conn, st.mailer, st.public_url, email=body.email, now=st.clock.now())
    return {"ok": True}


@router.post("/accept-invite")
def accept_invite(body: TokenPasswordBody, request: Request, conn: WConn) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    try:
        users.accept_invite(
            conn, st.hasher, token=body.token, password=body.password, now=st.clock.now()
        )
    except (users.UserError, PasswordPolicyError) as e:
        conn.commit()  # a refused attempt still spends the link: guessing gets no second try
        raise HTTPException(getattr(e, "status", 422), str(e)) from e
    return {"ok": True}


@router.post("/reset-password")
def reset_password(body: TokenPasswordBody, request: Request, conn: WConn) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    try:
        users.complete_reset(
            conn, st.hasher, token=body.token, password=body.password, now=st.clock.now()
        )
    except (users.UserError, PasswordPolicyError) as e:
        conn.commit()
        raise HTTPException(getattr(e, "status", 422), str(e)) from e
    return {"ok": True}


# ---- the fingerprint lock (2026-11-23) ------------------------------------------------------------------------------


def _public_url(request: Request) -> str:
    return str(request.app.state.portal.public_url)


def _who(request: Request, who: Principal, action: str, conn: Any, **extra: Any) -> None:
    st: PortalSettings = request.app.state.portal
    audit.record(
        conn,
        now=st.clock.now(),
        action=action,
        actor_user_id=who.session.user_id,
        actor_label=who.session.email,
        ip=client_ip(request),
        **extra,
    )


@router.get("/lock")
def lock_status(who: CurrentUser, conn: WConn) -> dict[str, Any]:
    after = who.session.app_lock_after_s
    return {
        "passkeys": passkeys.listing(conn, who.session.user_id),
        "lock": {"enabled": after is not None, "after_s": after},
        "choices": list(sessions.LOCK_CHOICES),
    }


@router.post("/passkeys/options")
def passkey_options(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    st: PortalSettings = request.app.state.portal
    s = who.session
    return passkeys.registration_options(
        conn,
        s.user_id,
        s.email,
        s.display_name,
        public_url=_public_url(request),
        now=st.clock.now(),
    )


@router.post("/passkeys")
def passkey_add(
    body: PasskeyBody, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    try:
        passkeys.register(
            conn,
            who.session.user_id,
            body.credential,
            body.label,
            public_url=_public_url(request),
            now=st.clock.now(),
        )
    except passkeys.PasskeyError as e:
        conn.commit()  # the challenge is spent even though this answer was refused
        raise HTTPException(400, str(e)) from e
    _who(request, who, "auth.passkey_added", conn)
    return {"ok": True}


@router.delete("/passkeys/{credential_id}")
def passkey_remove(
    credential_id: str, request: Request, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    if not passkeys.remove(conn, who.session.user_id, credential_id):
        raise HTTPException(404, "No such passkey")
    if passkeys.count(conn, who.session.user_id) == 0:
        sessions.drop_app_lock_for_user(
            conn, who.session.user_id, st.clock.now()
        )  # nothing left to unlock with: leave the lock rather than be stuck behind it
    _who(request, who, "auth.passkey_removed", conn)
    return {"ok": True}


@router.post("/lock/enable")
def lock_enable(
    body: LockBody, request: Request, response: Response, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    if passkeys.count(conn, who.session.user_id) == 0:
        raise HTTPException(400, "Add a fingerprint on this phone first.")
    sessions.enable_app_lock(conn, who.session.session_id, body.after_s, st.clock.now())
    token, csrf = request.cookies.get(st.cookie_name), request.cookies.get(CSRF_COOKIE)
    if token and csrf:
        _set_cookies(response, st, token, csrf, locked_life=True)
    _who(request, who, "auth.lock_enabled", conn)
    return {"ok": True}


@router.post("/lock/disable")
def lock_disable(
    request: Request, response: Response, who: CurrentUser, conn: WConn
) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    sessions.disable_app_lock(conn, who.session.session_id, st.clock.now())
    token, csrf = request.cookies.get(st.cookie_name), request.cookies.get(CSRF_COOKIE)
    if token and csrf:
        _set_cookies(response, st, token, csrf)
    _who(request, who, "auth.lock_disabled", conn)
    return {"ok": True}


@router.post("/lock")
def lock_now(request: Request, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    if not sessions.lock_now(conn, who.session.session_id, st.clock.now()):
        raise HTTPException(400, "The lock is not turned on for this session.")
    return {"ok": True}


@router.post("/unlock/options")
def unlock_options(request: Request, who: CurrentUser, conn: WConn) -> dict[str, Any]:
    st: PortalSettings = request.app.state.portal
    try:
        return passkeys.authentication_options(
            conn,
            who.session.user_id,
            who.session.session_id,
            public_url=_public_url(request),
            now=st.clock.now(),
        )
    except passkeys.PasskeyError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/unlock")
def unlock(body: UnlockBody, request: Request, who: CurrentUser, conn: WConn) -> dict[str, bool]:
    st: PortalSettings = request.app.state.portal
    now = st.clock.now()
    try:
        passkeys.verify_unlock(
            conn,
            who.session.user_id,
            who.session.session_id,
            body.credential,
            public_url=_public_url(request),
            now=now,
        )
    except passkeys.PasskeyError as e:
        failures = sessions.record_unlock_failure(conn, who.session.session_id, now)
        _who(request, who, "auth.unlock_failed", conn)
        conn.commit()  # the failure count and the spent challenge must survive the error below
        raise HTTPException(
            401,
            "Fingerprint not accepted."
            + (" Sign in again." if failures >= sessions.MAX_UNLOCK_FAILURES else ""),
        ) from e
    sessions.unlock(conn, who.session.session_id, now)
    _who(request, who, "auth.unlocked", conn)
    return {"ok": True}
