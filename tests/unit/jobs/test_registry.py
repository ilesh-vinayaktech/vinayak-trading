from algo.jobs.registry import JOBS, render_units


def test_unique_names_and_units_rendered():
    assert len({j.name for j in JOBS}) == len(JOBS)
    units = render_units("/app", "/uv")
    assert len(units) == len(JOBS) + 1
    assert "WorkingDirectory=/app" in units["algo-job@.service"]
    t = units["algo-job-bhavcopy-daily.timer"]
    assert (
        "Persistent=true" in t
        and "Unit=algo-job@bhavcopy-daily.service" in t
        and "18:30 Asia/Kolkata" in t
    )


def test_a_job_can_find_uv_because_the_unit_puts_its_folder_on_path():
    # run_job.py starts `uv` itself; a systemd unit has a bare PATH, so without this every job fails with "No such file: uv"
    svc = render_units("/app", "/home/algo/.local/bin/uv")["algo-job@.service"]
    assert "Environment=PATH=/home/algo/.local/bin:/usr/local/bin:/usr/bin:/bin" in svc


def test_every_script_a_job_runs_exists():
    from pathlib import Path

    for j in JOBS:
        for s in j.steps:
            for a in s:
                if a.endswith(".py"):
                    assert Path(a).exists(), a


def test_a_job_can_run_on_several_schedules_and_the_news_job_does():
    t = render_units("/app", "/uv")["algo-job-news-feed.timer"]
    lines = [ln for ln in t.splitlines() if ln.startswith("OnCalendar=")]
    assert lines == [
        "OnCalendar=Mon..Fri *-*-* 09..15:00/5:00 Asia/Kolkata",
        "OnCalendar=Mon..Fri *-*-* 00..08,16..23:20 Asia/Kolkata",
        "OnCalendar=Sat,Sun *-*-* *:20 Asia/Kolkata",
    ]
    one = render_units("/app", "/uv")["algo-job-bhavcopy-daily.timer"]
    assert one.count("OnCalendar=") == 1  # a single-schedule job is unchanged


def test_every_schedule_is_valid_to_systemd():
    import shutil
    import subprocess

    import pytest

    if shutil.which("systemd-analyze") is None:
        pytest.skip("systemd-analyze is not installed")
    for j in JOBS:
        for expr in j.calendar.split(";"):
            done = subprocess.run(
                ["systemd-analyze", "calendar", expr.strip()],
                capture_output=True,
                text=True,
                check=False,
            )  # noqa: S603, S607
            assert done.returncode == 0, f"{j.name}: {expr!r}: {done.stderr.strip()[:200]}"


def test_the_nightly_dump_keeps_14_days_unless_the_server_says_fewer():
    # the production disk cannot hold 14 dumps of 6 GB: ALGO_BACKUP_KEEP_DAYS (from .env, which the unit sources) shortens it
    job = next(j for j in JOBS if j.name == "db-backup")
    cmd = job.steps[0][2].format(
        today="2026-11-23", db="x"
    )  # the runner formats every argument: the shell's ${...} must survive that
    assert "-mtime +${ALGO_BACKUP_KEEP_DAYS:-14} -delete" in cmd and "-mtime +14" not in cmd


def _upload(tmp_path, env, rclone_exit=0):
    """Run the db-backup upload step with a stand-in rclone that records how it was called."""
    import subprocess

    calls = tmp_path / "calls"
    stub = tmp_path / "rclone"
    stub.write_text(f'#!/bin/sh\necho "$@" >> {calls}\nexit {rclone_exit}\n')
    stub.chmod(0o755)
    job = next(j for j in JOBS if j.name == "db-backup")
    argv = [a.format(today="2026-11-23", db="x") for a in job.steps[1]]
    done = subprocess.run(  # noqa: S603
        argv, env={"PATH": f"{tmp_path}:/usr/bin:/bin", **env}, check=False
    )
    return done.returncode, calls.read_text().splitlines() if calls.exists() else []


def test_without_a_remote_the_dump_is_not_uploaded(tmp_path):
    assert _upload(tmp_path, {}) == (0, [])


def test_with_a_remote_the_dump_is_uploaded_and_only_old_dumps_there_are_removed(tmp_path):
    code, calls = _upload(tmp_path, {"ALGO_BACKUP_REMOTE": "ovh:bucket/trading"})
    assert code == 0
    assert calls == [
        "copy data/backups/algo_2026-11-23.dump ovh:bucket/trading",
        "delete --min-age 14d --max-depth 1 --include algo_*.dump ovh:bucket/trading",
    ]


def test_a_failed_upload_fails_the_job_and_removes_nothing(tmp_path):
    code, calls = _upload(tmp_path, {"ALGO_BACKUP_REMOTE": "ovh:b/t"}, rclone_exit=1)
    assert code != 0 and len(calls) == 1


def _clock_minutes(calendar):
    import re

    h, m = re.search(r"(\d\d):(\d\d) Asia/Kolkata", calendar).groups()
    return int(h) * 60 + int(m)


def test_the_evening_paper_decision_waits_for_the_signals_it_decides_on():
    """2026-11-23: paper-run ran at 21:30 and market-zone, which builds the rise-odds, rise-tilt, hold and momentum signals some strategies decide on, at 21:45. The rise-tilt account therefore errored
    ('no rise odds scores') every night and the whole job alerted."""
    by = {j.name: j for j in JOBS}
    assert (
        _clock_minutes(by["paper-run"].calendar) >= _clock_minutes(by["market-zone"].calendar) + 30
    )
    assert (
        by["paper-run"].retries >= 2
    )  # a slow market-zone (a model retrain takes minutes) must not become an alert: the run waits and tries again
    assert by["paper-run"].retry_wait_s >= 600


def test_the_minute_bars_are_checked_and_repaired_every_evening():
    job = next(j for j in JOBS if j.name == "kite-minute-candles")
    (step,) = job.steps
    assert "scripts/kite_load_minutes.py" in step and "--repair-days" in step and "--all" in step
    assert job.needs_kite and job.timeout_s >= 2 * 3600
