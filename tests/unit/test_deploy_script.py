"""scripts/deploy_server.sh never deletes on the server (rsync without --delete), so it works out which tracked files git removed since the server's last commit and removes just those.
2026-11-23: a renamed frontend file stayed on the server and broke its build."""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/deploy_server.sh"


def sh(cwd: Path, cmd: str) -> str:
    return subprocess.run(
        ["bash", "-c", cmd], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def repo(tmp_path: Path) -> Path:
    sh(tmp_path, "git init -q . && git config user.email t@t && git config user.name t")
    for f in (
        "keep.txt",
        "gone.txt",
        "old/name.tsx",
        "data/kept-by-server.csv",
        ".env",
        "src/algo/x.py",
    ):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(f)
    sh(tmp_path, "git add -A -f && git commit -qm one")
    return tmp_path


def removed(r: Path, old: str) -> list[str]:
    return sh(r, f"source {SCRIPT}; deleted_since {old} HEAD").split()


def test_a_deleted_file_and_the_old_name_of_a_renamed_file_are_to_be_removed(tmp_path):
    r = repo(tmp_path)
    old = sh(r, "git rev-parse HEAD").strip()
    sh(
        r,
        "git rm -q gone.txt && git mv old/name.tsx old/new.tsx && echo more >> keep.txt && git add -A && git commit -qm two",
    )
    assert sorted(removed(r, old)) == [
        "gone.txt",
        "old/name.tsx",
    ]  # the renamed file's NEW name stays, a changed file stays


def test_what_the_deploy_never_copies_is_never_removed_even_if_git_dropped_it(tmp_path):
    r = repo(tmp_path)
    old = sh(r, "git rev-parse HEAD").strip()
    sh(r, "git rm -q -f data/kept-by-server.csv .env && git commit -qm two")
    assert removed(r, old) == []  # the server's own data and .env are not ours to delete


def test_nothing_changed_or_an_unknown_old_commit_removes_nothing(tmp_path):
    r = repo(tmp_path)
    head = sh(r, "git rev-parse HEAD").strip()
    assert removed(r, head) == []
    assert (
        removed(r, "0" * 40) == []
    )  # the server's commit is not in this checkout (first deploy, other machine): do not guess


def test_sourcing_the_script_runs_nothing(tmp_path):
    r = repo(tmp_path)
    assert (
        sh(r, f"source {SCRIPT}; echo ok").strip() == "ok"
    )  # no rsync, no ssh, no 'commit first' check


def test_running_it_anywhere_but_the_project_root_is_refused_before_anything_is_sent(tmp_path):
    """The incident: rsync sends the current directory to production. From a scratch repo the script must stop at once (no ssh, no rsync)."""
    r = repo(tmp_path)
    out = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=r,
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "DEPLOY_HOST": "invalid.example"},
    )
    assert out.returncode == 1 and "refusing to send" in out.stdout
    assert "rsync" not in out.stderr and "ssh" not in out.stderr  # it never got as far as trying


def test_the_deploy_needs_no_docker_access_for_the_app_user():
    """The app user on the server is not in the docker group (that group is root), so nothing the deploy runs as that user may call docker."""
    assert "docker" not in SCRIPT.read_text()
