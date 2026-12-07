# ruff: noqa: E501
"""One runner for every scheduled job: a lock (no overlap), a log file, retries, and an alert on failure or skip.

A problem is alerted once: a job that runs every few minutes stays quiet while its output (numbers aside) is unchanged. It alerts
again when the output changes or a new day starts, and says "OK again" at the next success.

A job is a list of steps (commands); the first failing step fails the attempt and the whole job is retried, so "retry until
published" is just [load, check-data-is-current] with retries. Exit code 75 from a step means "skipped, not failed" (e.g. no
Kite session): alerted, not retried. Times and the clock are injected; nothing here reads the system clock.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from algo.core.clock import Clock

IST = ZoneInfo("Asia/Kolkata")
EX_SKIP = 75
Alert = Callable[[str], None]


@dataclass(frozen=True)
class JobRun:
    """How one run of a job ended (kept so the portal can show when each job last ran)."""

    job: str
    started_at: datetime
    finished_at: datetime
    status: str  # ok | failed | skipped
    attempts: int
    detail: str  # why it failed or was skipped; empty when ok


Record = Callable[[JobRun], None]


@dataclass(frozen=True)
class Job:
    name: str
    calendar: str  # systemd OnCalendar, Indian time
    steps: tuple[
        tuple[str, ...], ...
    ]  # {today} {d1} {d7} {d30} {d120} (IST dates; see MAX_LOOKBACK_DAYS) and {db} are filled in
    description: str
    timeout_s: int = 3600  # per step
    retries: int = 0
    retry_wait_s: int = 600
    needs_kite: bool = False


MAX_LOOKBACK_DAYS = (
    400  # a catch-up window never reaches back further than this, whatever the history says
)
WINDOWS = (1, 7, 30, 120)


def _windows(today: date, last_success: datetime | None) -> dict[str, str]:
    """The start date of each {dN} window. Normally N days back; after missed runs it reaches back to the day before the last
    successful run, so the next run covers everything since then (a loader skips what is already stored). Never shorter than N."""
    floor = (
        None if last_success is None else last_success.astimezone(IST).date() - timedelta(days=1)
    )
    oldest = today - timedelta(days=MAX_LOOKBACK_DAYS)
    out = {}
    for n in WINDOWS:
        start = today - timedelta(days=n)
        out[f"d{n}"] = max(min(start, floor) if floor else start, oldest).isoformat()
    return out


def _feed_ok(session_ok: Callable[[datetime], bool] | None, now: datetime) -> bool:
    """The portal's data feed counts as a Kite session; a check that cannot be made is "no session"."""
    if session_ok is None:
        return False
    try:
        return session_ok(now)
    except Exception:  # noqa: BLE001  the database being down must skip the job, not crash the runner
        return False


def _operator_chats(env: Mapping[str, str]) -> list[str]:
    """Every active admin's linked chat (from the database) plus the hand-set ALGO_TELEGRAM_CHAT. An alert about the database being down must still go out, so with no answer from it the hand-set chat is all there is."""
    url = env.get("ALGO_DB_URL")
    if url:
        try:
            import psycopg

            from algo.portal import telegram

            with psycopg.connect(
                url, connect_timeout=5, options="-c default_transaction_read_only=on"
            ) as conn:
                return [str(c) for c in telegram.operator_chats(conn, env)]
        except Exception:  # noqa: BLE001  any failure here must not stop the alert
            pass
    chat, own_id = (
        env.get("ALGO_TELEGRAM_CHAT", ""),
        env.get("ALGO_TELEGRAM_TOKEN", "").split(":")[0],
    )
    return [chat] if chat and chat != own_id else []


def telegram_alert(
    env: Mapping[str, str], *, chats: Callable[[], Sequence[int | str]] | None = None
) -> Alert:
    """Telegram to every active admin who linked their chat (and to ALGO_TELEGRAM_CHAT if set) when ALGO_TELEGRAM_TOKEN is set; otherwise, or with nobody to tell, the text goes to stdout (journal).
    A chat Telegram refuses is reported with Telegram's own reason and does not stop the others. `chats` replaces the lookup (tests)."""
    token = env.get("ALGO_TELEGRAM_TOKEN")

    def send(text: str) -> None:
        who = (
            [str(c) for c in chats()]
            if chats is not None
            else _operator_chats(env)
            if token
            else []
        )
        if not (token and who):
            print(f"ALERT: {text}", flush=True)
            return
        refused = []
        for chat in who:
            body = json.dumps({"chat_id": chat, "text": text}).encode()
            req = urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage",
                body,
                {"Content-Type": "application/json"},
            )
            try:
                urllib.request.urlopen(req, timeout=20).read()  # noqa: S310 (fixed https URL)
            except urllib.error.HTTPError as e:
                try:
                    why = json.loads(e.read() or b"{}").get("description") or str(e)
                except ValueError:
                    why = str(e)
                refused.append(f"chat {chat}: {why}")
            except OSError as e:  # an alert that cannot be sent must not hide the job result
                refused.append(f"chat {chat}: {e}")
        if refused:
            print(f"ALERT (telegram failed: {'; '.join(refused)}): {text}", flush=True)

    return send


def run_job(
    job: Job,
    *,
    clock: Clock,
    alert: Alert,
    lock_dir: Path,
    log_dir: Path,
    env: Mapping[str, str] | None = None,
    run: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    record: Record = lambda _run: None,
    session_ok: Callable[[datetime], bool] | None = None,
    last_success: Callable[[str], datetime | None] = lambda _name: None,
) -> int:
    """0 = ok, 1 = failed, EX_SKIP = skipped, 0 with no work = another run holds the lock."""
    env = os.environ if env is None else env
    now = clock.now()

    def done(status: str, attempts: int, detail: str = "") -> None:
        try:
            record(JobRun(job.name, now, clock.now(), status, attempts, detail))
        except Exception as e:  # noqa: BLE001  a history that cannot be written must not hide the result
            print(f"could not record the run of {job.name}: {e}", flush=True)

    today = now.astimezone(IST).date()
    fill = {
        "today": today.isoformat(),
        **_windows(today, last_success(job.name)),
        "db": env.get("ALGO_DB_URL", ""),
    }
    lock_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / f"{job.name}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # the previous run is still going; do not stack a second one
        alerted = lock_dir / f"{job.name}.alerted"

        def alert_once(what: str, text: str) -> None:
            # ponytail: marked as told even if Telegram could not be reached; the next day tells again
            lines = sorted(set(re.sub(r"\d+", "#", what).splitlines()))
            key = "\n".join([today.isoformat(), *lines])
            if not alerted.exists() or alerted.read_text() != key:
                alert(text)
                alerted.write_text(key)

        if job.needs_kite and not _feed_ok(session_ok, now):
            alert_once(
                "no valid Kite session",
                f"{job.name}: SKIPPED, no valid Kite session (log in via the portal; tokens expire 06:00 IST)",
            )
            done("skipped", 0, "no valid Kite session")
            return EX_SKIP
        log = log_dir / f"{job.name}_{today:%Y%m%d}.log"
        last = ""
        for attempt in range(job.retries + 1):
            if attempt:
                sleep(job.retry_wait_s)
            code = 0
            with log.open("ab") as f:
                start = f.tell()  # this attempt's output begins here
                for step in job.steps:
                    argv = [a.format(**fill) for a in step]
                    f.write(f"$ {' '.join(step)}\n".encode())  # the template: {db} holds a password
                    f.flush()
                    try:
                        code = run(
                            argv,
                            stdout=f,
                            stderr=subprocess.STDOUT,
                            timeout=job.timeout_s,
                            env=dict(env),
                        ).returncode
                    except subprocess.TimeoutExpired:
                        code = 124
                    if code:
                        last = (
                            f"{next((a for a in step if a.endswith('.py')), step[0])} exited {code}"
                        )
                        break
            if code == 0:
                if alerted.exists():
                    alert(f"{job.name}: OK again")
                    alerted.unlink()
                done("ok", attempt + 1)
                return 0
            said = log.read_bytes()[start:].decode(errors="replace")
            if code == EX_SKIP:
                alert_once(said, f"{job.name}: SKIPPED ({last}). Log: {log}")
                done("skipped", attempt + 1, last)
                return EX_SKIP
        alert_once(
            said, f"{job.name}: FAILED after {job.retries + 1} attempt(s): {last}. Log: {log}"
        )
        done("failed", job.retries + 1, last)
        return 1
