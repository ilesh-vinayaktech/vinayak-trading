#!/usr/bin/env bash
# Push this checkout to the production server and restart what changed. Run from the repo root on the development machine.
# usage: scripts/deploy_server.sh [--no-web]     (--no-web skips the frontend rebuild when only Python changed)
# Never copies .env, data/, .venv, node_modules or .next (the server has its own). rsync never deletes, so files that git removed or renamed since the
# server's last commit are removed by name (deleted_since): a renamed file left behind once broke the server's build. See docs/server-ops.md.
# Sourcing this file only defines the functions (tests/unit/test_deploy_script.py); it runs nothing.
set -euo pipefail
SERVER_DIR=/home/algo/Work/trading
# What the deploy never copies, so it must never remove either.
PROTECTED='^(data/|mutants/|\.env$|\.venv/|node_modules/|frontend/node_modules/|frontend/\.next/|\.claude/settings\.local\.json$)'

# Tracked files git removed (or renamed away) between commit $1 and $2. Nothing when $1 is not a commit of this checkout (first deploy, another machine): never guess.
deleted_since() {
  local old="$1" new="$2"
  git cat-file -e "$old^{commit}" 2>/dev/null || return 0
  git diff --name-only --no-renames --diff-filter=D "$old" "$new" | grep -Ev "$PROTECTED" | grep -Fv '..' || true
}

main() {
  HOST="${DEPLOY_HOST:-hyperhr}"
  WEB=1
  [ "${1:-}" = "--no-web" ] && WEB=0

  # rsync sends the CURRENT DIRECTORY to production: refuse anywhere but this project's root (2026-11-23: a test sourced this file in a scratch repo and copied it to the server).
  [ -f scripts/deploy_server.sh ] && [ -f src/algo/__init__.py ] && [ -f pyproject.toml ] && [ "$(git rev-parse --show-toplevel)" = "$PWD" ] || { echo "run this from the repo root of the trading project; refusing to send $PWD to $HOST"; exit 1; }
  [ -z "$(git status --porcelain)" ] || { echo "commit first: the server must run a commit you can name"; exit 1; }

  OLD=$(ssh "$HOST" "sudo -u algo git -C $SERVER_DIR rev-parse HEAD" 2>/dev/null || true)   # the commit the server runs now, read BEFORE rsync replaces its .git

  # anchored excludes: a bare "data/" would also skip frontend/app/data/
  rsync -a \
    --exclude /data/ --exclude /.env --exclude .venv --exclude node_modules --exclude .next --exclude /mutants \
    --exclude __pycache__ --exclude '.*_cache' --exclude '.coverage*' --exclude '*.dump' --exclude .claude/settings.local.json \
    --chown=algo:algo ./ "$HOST:$SERVER_DIR/"

  if [ -n "$OLD" ]; then
    GONE=$(deleted_since "$OLD" HEAD)
    if [ -n "$GONE" ]; then
      echo "removing from the server what git removed since $OLD:"; echo "$GONE" | sed 's/^/  /'
      echo "$GONE" | ssh "$HOST" "sudo -u algo xargs -r -d '\n' -I{} rm -f -- '$SERVER_DIR/{}'"
    fi
  fi

  ssh "$HOST" "sudo -iu algo env WEB=$WEB bash -s" <<'REMOTE'
set -euo pipefail
export PATH=$HOME/.local/bin:$PATH XDG_RUNTIME_DIR=/run/user/$(id -u)
cd ~/Work/trading
set -a; . ./.env; set +a
uv sync --quiet
uv run python -c "import os,psycopg; from algo.data.store.migrate import migrate; print('migrations applied:', migrate(psycopg.connect(os.environ['ALGO_DB_URL'], autocommit=True)))"
uv run python scripts/install_job_timers.py >/dev/null   # unit files may have changed
systemctl --user daemon-reload
if [ "$WEB" = 1 ]; then
  if ! (cd frontend && npm ci --silent && NODE_OPTIONS=--max-old-space-size=3072 npx next build >"$HOME/next-build.log" 2>&1); then
    tail -40 "$HOME/next-build.log"
    echo "WEB BUILD FAILED. The web service was NOT restarted and the site may be down until a build succeeds (the build starts by clearing .next). Fix it and deploy again."
    exit 1
  fi
  systemctl --user restart algo-web
fi
systemctl --user restart algo-api algo-bot
RUNNING=$(uv run python -c "import os,psycopg; print(psycopg.connect(os.environ['ALGO_DB_URL']).execute(\"select count(*) from study_run where status='RUNNING'\").fetchone()[0])")
if [ "$RUNNING" = 0 ]; then systemctl --user restart algo-worker; else echo "worker NOT restarted: $RUNNING study running (restart it later: systemctl --user restart algo-worker)"; fi
sleep 8
systemctl --user is-active algo-api algo-web algo-worker algo-bot algo-feed.timer
curl -s -o /dev/null -w "api %{http_code} (401 is right)\n" http://127.0.0.1:8000/api/intel/progress
curl -s -o /dev/null -w "web %{http_code}\n" http://127.0.0.1:3000/
echo "now at: $(git log --oneline -1)"
REMOTE
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi
