#!/usr/bin/env bash
# Push this checkout to the production server and restart what changed. Run from the repo root on the development machine.
# usage: scripts/deploy_server.sh [--no-web]     (--no-web skips the frontend rebuild when only Python changed)
# Never copies .env, data/, .venv, node_modules or .next (the server has its own) and never deletes anything on the server.
# See docs/server-ops.md.
set -euo pipefail
HOST="${DEPLOY_HOST:-hyperhr}"
WEB=1
[ "${1:-}" = "--no-web" ] && WEB=0

[ -z "$(git status --porcelain)" ] || { echo "commit first: the server must run a commit you can name"; exit 1; }

# anchored excludes: a bare "data/" would also skip frontend/app/data/
rsync -a \
  --exclude /data/ --exclude /.env --exclude .venv --exclude node_modules --exclude .next --exclude /mutants \
  --exclude __pycache__ --exclude '.*_cache' --exclude '.coverage*' --exclude '*.dump' --exclude .claude/settings.local.json \
  --chown=algo:algo ./ "$HOST:/home/algo/Work/trading/"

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
  (cd frontend && npm ci --silent && NODE_OPTIONS=--max-old-space-size=3072 npx next build >/dev/null)
  systemctl --user restart algo-web
fi
systemctl --user restart algo-api algo-bot
RUNNING=$(docker exec algo-dev psql -U postgres -d algo -Atc "select count(*) from study_run where status='RUNNING'")
if [ "$RUNNING" = 0 ]; then systemctl --user restart algo-worker; else echo "worker NOT restarted: $RUNNING study running (restart it later: systemctl --user restart algo-worker)"; fi
sleep 8
systemctl --user is-active algo-api algo-web algo-worker algo-bot algo-feed.timer
curl -s -o /dev/null -w "api %{http_code} (401 is right)\n" http://127.0.0.1:8000/api/intel/progress
echo "now at: $(git log --oneline -1)"
REMOTE
