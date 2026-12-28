#!/bin/sh
# Write what Node 26.15.0 prints for each *_cases.js beside it.
set -e
cd "$(dirname "$0")"
for script in *_cases.js; do
  node --no-warnings "$script" > "${script%.js}.json"
done
