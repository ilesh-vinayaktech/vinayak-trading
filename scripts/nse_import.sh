#!/usr/bin/env bash
# Run on the development machine. Sends NSE pages you saved from your browser to the server and loads them there.
# usage: scripts/nse_import.sh links      open each link, Ctrl+S into ~/Downloads (keep the suggested name)
#        scripts/nse_import.sh            load the newest saved copy of each page from ~/Downloads
#        scripts/nse_import.sh FILE...    load exactly these files
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="${DEPLOY_HOST:-hyperhr}"

if [ "${1:-}" = links ]; then
  PATH=$HOME/.local/bin:$PATH exec uv run python scripts/import_nse_saved.py --links
fi

files=("$@")
if [ $# = 0 ]; then
  for name in fiidiiTradeReact corporates-corporateActions corporate-board-meetings; do
    newest=$(ls -t "$HOME/Downloads/$name"* 2>/dev/null | head -1 || true)
    [ -n "$newest" ] && files+=("$newest")
  done
fi
[ ${#files[@]} -gt 0 ] || { echo "no saved NSE pages in $HOME/Downloads; see: $0 links"; exit 1; }

dir=$(ssh "$HOST" 'd=$(mktemp -d) && chmod 755 "$d" && echo "$d"')
trap 'ssh "$HOST" "rm -rf -- $dir"' EXIT
scp -qp "${files[@]}" "$HOST:$dir/"   # -p keeps the time you saved the page
ssh "$HOST" "chmod 644 $dir/* && sudo -iu algo bash -c 'export PATH=\$HOME/.local/bin:\$PATH; cd ~/Work/trading && set -a && . ./.env && set +a && uv run python scripts/import_nse_saved.py $dir/*'"
