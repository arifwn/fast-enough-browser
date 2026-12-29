#!/bin/sh
# Remakes the expected outputs with node 26.15.0:  sh generate.sh PYTHON
set -eu
cd "$(dirname "$0")"
python=${1:-python3}
work=$(mktemp -d)
mkfifo "$work/stdin"
"$python" server.py < "$work/stdin" > "$work/ports" &
server=$!
exec 3> "$work/stdin"
until [ -s "$work/ports" ]; do sleep 0.1; done
node client_cases.js "$(cat "$work/ports")" > client_cases.json
exec 3>&-
wait "$server"
node api_cases.js > api_cases.json
node server_cases.js > server_cases.json
node https_cases.js > https_cases.json
