# Running the production server (hyperhr)

Written for the owner. The server is **`ssh hyperhr`** (shared with other apps), the app lives under the `algo` user in `/home/algo/Work/trading`,
and the public address is **https://trading.vinayaktechnocrats.com** (Cloudflare -> nginx -> the web app on `127.0.0.1:3000`).
How it was first built is in `docs/deploy-prod.md`; this page is for every day after that.

## 1. Open a shell as the app user

```bash
ssh -t hyperhr 'sudo -iu algo'
export XDG_RUNTIME_DIR=/run/user/$(id -u)      # needed once per login, otherwise systemctl --user says "Failed to connect to bus"
cd ~/Work/trading
```

One-off commands without a shell: `ssh hyperhr "sudo -iu algo env XDG_RUNTIME_DIR=/run/user/1002 systemctl --user is-active algo-api"`.

## 2. What runs where

| Thing | Name (systemd `--user` unit) | Port | Notes |
|---|---|---|---|
| API | `algo-api` | 127.0.0.1:8000 | reads the code once at start: restart after every deploy |
| Console | `algo-web` | 127.0.0.1:3000 | Next.js 16, needs `next build` after a frontend change |
| Study worker | `algo-worker` | none | about 2 GB when a study runs; never restart it while a study is RUNNING |
| Telegram bot | `algo-bot` | none | registers the webhook `https://trading.vinayaktechnocrats.com/api/telegram/webhook`, sends alerts |
| Live feed | `algo-feed` (started by `algo-feed.timer` at 08:00 IST) | none | Kite WebSocket to 1-minute bars until 15:35 IST |
| Scheduled jobs | `algo-job-<name>.timer` -> `algo-job@<name>.service` | none | 41 timers, from `src/algo/jobs/registry.py` |
| Database | docker container `algo-dev` (TimescaleDB 16; `algo` is not in the `docker` group, so run `docker` as `root`) | 127.0.0.1:5433 | files in the host folder `/srv/algo/postgres` (they survive removing Docker; moved there 2026-11-27); password in `data/secrets/pg_password` |
| nginx + TLS | `/etc/nginx/sites-available/trading.vinayaktechnocrats.com` | 80/443 | certbot renews by itself (`certbot renew --dry-run` to test) |

Every morning on a trading day: open the console's **Kite** page and Connect before 08:15 IST. Zerodha's token dies at 06:00 IST and cannot be
refreshed by a program. If you forget, the feed waits and checks every 30 seconds (`docs/runbooks/kite-token-refresh-failure.md`).

## 3. Redeploy (send your changes to the server)

On the development machine, from the repo root, with everything committed:

```bash
scripts/deploy_server.sh            # code + migrations + frontend build + restarts
scripts/deploy_server.sh --no-web   # Python-only change: skips the (slow) frontend rebuild
```

It refuses to run with uncommitted changes (the server must run a commit you can name), rsyncs the code (never `.env`, `data/`, `.venv`,
`node_modules`, `.next`; it never deletes anything on the server), runs `uv sync`, applies new migrations, regenerates the job units, rebuilds
the console, restarts `algo-api`, `algo-bot`, `algo-web`, and restarts `algo-worker` only when no study is RUNNING. It ends by printing the
service states and the commit now on the server.

Not restarted by the script: **the feed**. After a change to `src/algo/live/`, restart it outside market hours:
`systemctl --user restart algo-feed` (a restart inside the session loses a few seconds of ticks; the gap can be filled, section 7).

Run the tests on the development machine first (`make check`), never on the server. The server has 7.6 GB of memory shared with other apps (8 GB swap
added); a frontend build needs about 3 GB, so avoid deploying while a big study runs.

Check what the server runs: `ssh hyperhr 'sudo -u algo git -C /home/algo/Work/trading log --oneline -1'`.

## 4. Sync data (not code)

Code travels with `deploy_server.sh`. **Data does not**: the server's database and raw lake are its own and keep growing from its own jobs. Do not
copy a development dump over it (that would replace the server's newer rows). If you ever need to, the procedure is `docs/deploy-prod.md` section 7
(restore with `timescaledb_pre_restore()` / `post_restore()`); take a server dump first (`uv run python scripts/run_job.py db-backup`).

**Backups and disk.** The server disk is 150 GB and shared with other apps; the database is about 32 GB, the lake 12 GB and the swap 8 GB. A
dump is about 6 GB, so `.env` on the server sets `ALGO_BACKUP_KEEP_DAYS=1`: the nightly `db-backup` (23:00 IST) keeps only the two newest dumps
(the job default is 14 days; the variable overrides it). Keep a copy OFF the server by pulling it from the development machine when you want one
(there is deliberately no timer on the development machine):

```bash
rsync -a --ignore-existing hyperhr:/home/algo/Work/trading/data/backups/ data/backups-prod/
```

**Copy to OVH.** After the dump, `db-backup` copies it with `rclone` to `ALGO_BACKUP_REMOTE` and removes copies there older than
`ALGO_BACKUP_REMOTE_KEEP_DAYS` days (default 14). Without that variable nothing is uploaded. All of it is in the server's `.env`:

```bash
ALGO_BACKUP_REMOTE=ovh:<bucket>/trading
ALGO_BACKUP_REMOTE_KEEP_DAYS=14
RCLONE_CONFIG_OVH_TYPE=s3
RCLONE_CONFIG_OVH_PROVIDER=Other
RCLONE_CONFIG_OVH_ENDPOINT=https://s3.<region>.io.cloud.ovh.net/
RCLONE_CONFIG_OVH_REGION=<region>
RCLONE_CONFIG_OVH_ACCESS_KEY_ID=<key>
RCLONE_CONFIG_OVH_SECRET_ACCESS_KEY=<secret>
RCLONE_CONFIG_OVH_NO_CHECK_BUCKET=true
```

Check it: `systemctl --user start algo-job@db-backup` (about 25 minutes), then
`set -a; . ./.env; set +a; rclone ls "$ALGO_BACKUP_REMOTE"`.

Watch the disk: `ssh hyperhr 'df -h /'` (the `disk-check` job alerts at 90%, and `/health` in Telegram shows it).

Copy one-off raw files from the development lake (add-only, never overwrites):
`rsync -a --ignore-existing --chown=algo:algo data/lake/ hyperhr:/home/algo/Work/trading/data/lake/`

## 5. Look at logs

```bash
journalctl --user -u algo-api -n 100 --no-pager        # also: algo-web, algo-worker, algo-bot, algo-feed
journalctl --user -u algo-feed -f                      # follow live (Ctrl-C to stop)
journalctl --user -u algo-job@bhavcopy-daily -n 50 --no-pager     # last runs of one job
journalctl --user -u 'algo-job@*' --since today --no-pager | grep -iE "fail|error"
sudo journalctl -u nginx -n 50 --no-pager              # as root: ssh hyperhr
tail -f /var/log/nginx/error.log                       # as root
```

The console's **System** page shows the job runs and data freshness too. `uv run python scripts/check_stale.py` gives the data-freshness verdict.

## 6. Check and run the jobs

```bash
systemctl --user is-active algo-api algo-web algo-worker algo-bot algo-feed.timer     # all "active"
systemctl --user list-timers --all | grep algo-job        # 41 timers with their next run time
systemctl --user --failed                                  # job runs that failed (empty is good)
systemctl --user start algo-job@bhavcopy-daily.service     # run one job now
systemctl --user reset-failed                              # clear old failure marks after a fix
```

Paper trading timers (`paper-run`, `paper-orders`, `paper-reconcile`) are enabled; stop one with `systemctl --user disable --now algo-job-paper-run.timer`.

## 7. Things that went wrong before, and the fix

- **Every job failed with "No such file or directory: 'uv'"**: the job unit had no `~/.local/bin` on PATH. Fixed in `src/algo/jobs/registry.py` and
  covered by a test; if it ever returns, rerun `uv run python scripts/install_job_timers.py && systemctl --user daemon-reload`.
- **"N headlines have waited over 30 min for the Laya model" (`live-data-check`)**: the headline scorer is not set up on the server. One-time setup, as `algo`:
  `cd ~/Work/trading/tools/laya && npm install`, then once by hand `echo '[{"id":"a","text":"Nifty hits a record high"}]' | node score.mjs` (downloads the 1.6 GB model
  into `~/.cache/receptron-laya`, needs about 2 GB of memory, a few minutes), then `systemctl --user start algo-job@news-feed.service` to score the waiting headlines.
  Done on 2026-11-23. `rsync` does not carry `node_modules` or the model, so a rebuilt server needs this again.
- **"GIFT Nifty's 08:45 reading is not in" (`live-data-check`)**: the `ingest_global` job had not run that morning (for example the server was not up yet at 08:45).
  It reads the real 08:45 minute candle from Kite, so it can be filled afterwards: `uv run python scripts/ingest_global.py gift` (needs the day's Kite connection; safe to repeat).
- **Feed not running mid-day** (for example after a server reboot or a late start): `systemctl --user start algo-feed`, then fill today's holes
  from Kite: `uv run python scripts/backfill_live_bars_today.py` (about 15 minutes) and `uv run python scripts/load_index_minutes.py --days 0`.
  Both are safe to repeat and never overwrite a complete minute.
- **`paper-run` fails with "Exception occurred in preexec_fn"**: Ubuntu 24.04 refuses the user namespace the strategy sandbox uses to cut off the network.
  Fixed 2026-12-07 for this one job only (do not turn off `kernel.apparmor_restrict_unprivileged_userns`). A rebuilt server needs it again, as root:
  `install -d -o root -g algo -m 0750 /usr/local/lib/algo && install -o root -g algo -m 0750 /usr/bin/env /usr/local/lib/algo/sandbox-run`; write
  `/etc/apparmor.d/algo-sandbox` and load it with `apparmor_parser -r`:

  ```
  abi <abi/4.0>,
  include <tunables/global>
  profile algo-sandbox /usr/local/lib/algo/sandbox-run flags=(unconfined) {
    userns,
  }
  ```

  Then as `algo`, in `~/.config/systemd/user/algo-job@paper-run.service.d/sandbox.conf` (followed by `systemctl --user daemon-reload`):

  ```
  [Service]
  ExecStart=
  ExecStart=/bin/bash -c 'set -a; . ./.env; set +a; exec /usr/local/lib/algo/sandbox-run /home/algo/.local/bin/uv run python scripts/run_job.py %i'
  ```

  Running `run_paper.py --sandbox` by hand also needs the `/usr/local/lib/algo/sandbox-run` prefix.
- **Telegram `/start` does nothing**: check `journalctl --user -u algo-bot -n 5`. "webhook NOT set" means the token is wrong
  (a BotFather token has a colon: `123456789:AA...`) or the domain does not reach the server. Fix `ALGO_TELEGRAM_TOKEN` in `.env`, then restart `algo-bot`.
- **Login redirects to localhost:3000**: `middleware.ts` builds the redirect from the proxy's `Host` and `X-Forwarded-Proto`; nginx must keep sending both.
- **Out of memory**: swap is `/swapfile` (8 GB, `swapon --show`). Check `free -h`; the study worker and a frontend build are the big users.

## 8. The Telegram bot (what you can type)

Connect once from the console (Account, Security, Connect Telegram). Then, in the chat (the buttons under the message box send the same commands):

| Command | What it does |
|---|---|
| `/orders` | each order waiting for you, with **Approve / Reject** buttons, then a count and today's fills |
| `/quote RELIANCE` | one decision card: price, returns, trend, activity, value, quality, growth, holders, swing score, rise odds, hold signal, coming events, news |
| `/watch` | your watchlist with today's move and the move since you added each stock |
| `/watch RELIANCE TCS` | add one or more stocks (the same watchlist as the console) |
| `/unwatch RELIANCE` | remove a stock |
| `/signals` | the latest day's top rise-odds picks (a ranking, not a promise) |
| `/pnl`, `/positions` | EVERYTHING you have: the paper account (simulated), the live account (the platform's own fills) and your real Zerodha account read just now, including shares you bought by hand (each holding is tagged `platform` or `manual`). The Live figures are already inside Zerodha's, so they are shown but not added to them. Read only: the bot cannot place an order. If Zerodha is not connected today (the token ends 06:00 IST) it says so and still shows the platform's own books |
| `/status` | orders waiting for you |
| `/health` | operator chat only: feed, Kite session, failing jobs, processes, studies, disk, memory |
| `/stop` | disconnect |

Approving from the chat runs the same risk checks and order path as the console and is audited; a real-money (LIVE) order is never decided from a chat.
The bot also sends a morning brief (08:58 IST on trading days) and an after-close summary, and **tells you when the Notes of a stock on your watchlist change**
(checked every 5 minutes): one message per stock listing the new notes and the ones that went away. A stock's first look is silent (adding a stock never floods the
chat), a stock is not alerted more than once in 30 minutes (changes pile up into one message), and a drifting number such as the RSI is not a change, but a new
headline, deal, insider filing or corporate action is. If it goes quiet: `journalctl --user -u algo-bot -n 20`.

## 9. The server around the app

- The box is shared: nginx also serves other sites, a host PostgreSQL listens on 5432, Kafka and imgproxy run in docker. Do not touch those; the app
  only uses ports 3000, 8000 and 5433 on loopback and one nginx site file.
- The `meet.hyperhr.ai` site was disabled (symlink removed from `sites-enabled`; the file is still in `sites-available`). `coturn` was left running.
- No firewall is configured (it is a shared server): the app ports are loopback-only, which is what keeps them private. Never publish 3000, 8000 or 5433.
- `.env` is `/home/algo/Work/trading/.env` (mode 600). The **vault key** `ALGO_VAULT_KEYS` in it encrypts every stored broker secret; keep an offline copy.
