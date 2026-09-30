#!/usr/bin/env bash
# End-to-end check of the Docker demo: dry run, apply, idempotent rerun, report e-mail.
set -euo pipefail

run() { docker compose run --rm stocksync stocksync "$@"; }
stats() { curl -sf localhost:8000/_mock/stats; }
field() { python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }

set +e
run run; dry=$?
set -e
[[ $dry -eq 0 || $dry -eq 3 ]] || { echo "dry run failed ($dry)"; exit 1; }
[[ $(stats | field stock_updates) == 0 ]] || { echo "dry run sent something"; exit 1; }

set +e
run run --apply; applied=$?
set -e
[[ $applied -eq 0 || $applied -eq 3 ]] || { echo "apply failed ($applied)"; exit 1; }
updated=$(stats | field products_updated)
[[ $updated -gt 0 ]] || { echo "apply sent nothing"; exit 1; }

set +e
run run --apply --no-fetch; rerun=$?
set -e
[[ $rerun -eq 0 || $rerun -eq 3 ]] || { echo "rerun failed ($rerun)"; exit 1; }
[[ $(stats | field products_updated) == "$updated" ]] || { echo "rerun changed stock"; exit 1; }

curl -sf localhost:8025/api/v1/messages | python3 -c "
import json, sys
messages = json.load(sys.stdin)['messages']
assert messages, 'no report e-mail'
subject = messages[-1]['Subject']
assert 'Stany zaktualizowane' in subject, subject
print('report e-mail:', subject)
"
echo "demo OK: $updated products updated, rerun sent nothing"
